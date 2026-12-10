"""
RenderAttemptJobGuard — Integração operacional real do Windows Job Object e
Identidade Canônica (Watchdog Tasks 1–6) ao worker desktop_node.py.

Não reimplementa o Watchdog: utiliza diretamente Win32Api, JobObjectProcessManager,
CanonicalExecutionIdentity e IdentityValidator de desktop_worker/watchdog/.
"""
from __future__ import annotations

import json
import logging
import msvcrt
import os
import subprocess
import threading
import time
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Union
from uuid import uuid4

logger = logging.getLogger(__name__)

from desktop_worker.watchdog.identity import (
    CanonicalExecutionIdentity,
    IdentityStatus,
    IdentityValidator,
    IdentityVerificationResult,
)
from desktop_worker.watchdog.job_object import (
    CREATE_BREAKAWAY_FROM_JOB,
    ERROR_MORE_DATA,
    JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
    STILL_ACTIVE,
    WAIT_OBJECT_0,
    JobObjectProcessManager,
    Win32Api,
)


class TerminationEvidenceStatus(str, Enum):
    """Estados canônicos de evidência de terminação da árvore de processos."""

    TERMINATION_REQUESTED = "TERMINATION_REQUESTED"
    TERMINATION_ACCEPTED = "TERMINATION_ACCEPTED"
    PROCESS_TREE_TERMINATED = "PROCESS_TREE_TERMINATED"
    PROCESS_TREE_TERMINATION_INCONCLUSIVE = "PROCESS_TREE_TERMINATION_INCONCLUSIVE"


class JobObjectAssociationError(OSError):
    """Erro controlado levantado quando o processo suspenso não pode ser associado/validado no Job Object."""

    def __init__(
        self,
        message: str,
        *,
        stage: str,
        winerror: Optional[int] = None,
        aborted_cleanly: bool = True,
    ) -> None:
        super().__init__(message)
        self.stage = stage
        self.winerror = winerror
        self.aborted_cleanly = aborted_cleanly


class MonitoredJobProcess:
    """
    Wrapper compatível com Popen (pid, poll, wait, terminate, kill, stdout, stderr)
    para um processo real criado com CREATE_SUSPENDED, associado ao Windows Job Object
    da tentativa e somente então retomado via ResumeThread.
    """

    def __init__(
        self,
        *,
        api: Win32Api,
        pid: int,
        process_handle: int,
        identity: CanonicalExecutionIdentity,
        stdout_stream: Optional[Any] = None,
        stderr_stream: Optional[Any] = None,
    ) -> None:
        self._api = api
        self.pid = int(pid)
        self._handle = int(process_handle)
        self.identity = identity
        self.stdout = stdout_stream
        self.stderr = stderr_stream
        self.returncode: Optional[int] = None
        self._closed = False
        self._lock = threading.Lock()

    def poll(self) -> Optional[int]:
        with self._lock:
            if self.returncode is not None:
                return self.returncode
            if self._closed or not self._handle:
                return self.returncode
            wait_res = self._api.wait_for_single_object(self._handle, 0)
            if wait_res != WAIT_OBJECT_0:
                return None
            ok, code = self._api.get_exit_code_process(self._handle)
            if ok and code != STILL_ACTIVE:
                self.returncode = int(code)
            elif ok:
                return None
            else:
                self.returncode = -1
            return self.returncode

    def wait(self, timeout: Optional[float] = None) -> int:
        rc = self.poll()
        if rc is not None:
            return rc
        timeout_ms = 0xFFFFFFFF if timeout is None else max(0, int(float(timeout) * 1000))
        with self._lock:
            handle = self._handle
        if not handle:
            return self.returncode if self.returncode is not None else -1
        wait_res = self._api.wait_for_single_object(handle, timeout_ms)
        if wait_res == WAIT_OBJECT_0:
            rc = self.poll()
            return rc if rc is not None else 0
        raise subprocess.TimeoutExpired(cmd=f"pid={self.pid}", timeout=timeout or 0.0)

    def terminate(self) -> None:
        with self._lock:
            if self._closed or not self._handle:
                return
            self._api.terminate_process(self._handle, 1)

    def kill(self) -> None:
        self.terminate()

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            handle = self._handle
            self._handle = 0
            out_s = self.stdout
            err_s = self.stderr
            self.stdout = None
            self.stderr = None
        for stream in (out_s, err_s):
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass
        if handle:
            try:
                self._api.close_handle(handle)
            except Exception:
                pass


class RenderAttemptJobGuard:
    """
    Gerencia um Windows Job Object real (anônimo, KILL_ON_JOB_CLOSE, sem breakaway)
    associado exclusivamente a uma tentativa de execução (job_id, attempt_id, fencing_token).

    Garante:
    - Criação de subprocessos com CREATE_SUSPENDED (sem janela de corrida para descendentes).
    - Associação ao Job Object, validação de IsProcessInJob e identidade canônica (PID + FILETIME +
      attempt_id + fencing_token) ANTES de ResumeThread.
    - Em qualquer falha de associação/validação, o processo suspenso é encerrado e nunca executa.
    - Terminação atômica de toda a árvore de processos (incluindo netos) via TerminateJobObject,
      com evidência diferenciada (Termination requested / accepted / Process tree terminated / inconclusive).
    - Liberação determinística de handles sem vazamentos.
    """

    def __init__(
        self,
        *,
        job_id: str,
        attempt_id: str,
        fencing_token: int,
        worker_id: str,
        tenant_id: str = "",
        channel_id: str = "",
        execution_id: Optional[str] = None,
        api: Optional[Win32Api] = None,
        reconciler: Optional["UnconfirmedTerminationReconciler"] = None,
    ) -> None:
        self.execution_id = execution_id or str(uuid4())
        self.job_id = str(job_id)
        self.attempt_id = str(attempt_id)
        self.fencing_token = int(fencing_token)
        self.worker_id = str(worker_id)
        self.tenant_id = str(tenant_id or "default-tenant")
        self.channel_id = str(channel_id or "default-channel")
        self.logical_job_name = f"Local\\DCF_RENDER_{self.attempt_id}_{self.execution_id}"

        self._api = api or Win32Api()
        self._reconciler = reconciler
        self._validator = IdentityValidator(self._api)
        self._lock = threading.RLock()
        self._closed = False
        self._terminated = False
        self._termination_in_progress = False
        self._tracked_identities: Dict[int, CanonicalExecutionIdentity] = {}
        self._termination_evidences: List[Dict[str, Any]] = []
        self._launch_failures: List[Dict[str, Any]] = []
        self._last_termination_evidence: Optional[Dict[str, Any]] = None

        # Cria o Windows Job Object real no kernel (anônimo, KILL_ON_JOB_CLOSE, sem breakaway)
        self._job_handle: Optional[int] = self._api.create_job_object(None)
        if not self._job_handle:
            raise OSError(
                f"Falha ao criar Windows Job Object para attempt={self.attempt_id} "
                f"(winerr={self._api.get_last_error()})"
            )
        limit_flags = JobObjectProcessManager.build_limit_flags()
        ext_info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        ext_info.BasicLimitInformation.LimitFlags = limit_flags
        if not self._api.set_information_job_object(
            self._job_handle, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION, ext_info
        ):
            err = self._api.get_last_error()
            self._api.close_handle(self._job_handle)
            self._job_handle = None
            raise OSError(
                f"Falha ao configurar KILL_ON_JOB_CLOSE no Job Object (winerr={err})"
            )

    @property
    def job_handle(self) -> Optional[int]:
        return self._job_handle

    @property
    def is_closed(self) -> bool:
        return self._closed

    @property
    def is_terminated(self) -> bool:
        return self._terminated

    @property
    def termination_in_progress(self) -> bool:
        with self._lock:
            return self._termination_in_progress

    @property
    def tracked_identities(self) -> Dict[int, CanonicalExecutionIdentity]:
        with self._lock:
            return dict(self._tracked_identities)

    @property
    def termination_evidences(self) -> List[Dict[str, Any]]:
        with self._lock:
            return list(self._termination_evidences)

    @property
    def last_termination_evidence(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            return dict(self._last_termination_evidence) if self._last_termination_evidence else None

    @property
    def launch_failures(self) -> List[Dict[str, Any]]:
        with self._lock:
            return list(self._launch_failures)

    def build_subprocess_env(self, base_env: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        """Injeta marcadores canônicos da execução no ambiente de qualquer subprocesso filho."""
        env = dict(os.environ if base_env is None else base_env)
        env.update(
            {
                "DCF_EXECUTION_ID": self.execution_id,
                "DCF_ATTEMPT_ID": self.attempt_id,
                "DCF_JOB_ID": self.job_id,
                "DCF_TENANT_ID": self.tenant_id,
                "DCF_CHANNEL_ID": self.channel_id,
                "DCF_WORKER_ID": self.worker_id,
                "DCF_FENCING_TOKEN": str(self.fencing_token),
                "DCF_JOB_OBJECT_LOGICAL_NAME": self.logical_job_name,
            }
        )
        return env

    def _abort_suspended_process(
        self,
        process_handle: Optional[int],
        thread_handle: Optional[int],
    ) -> bool:
        """Encerra processo suspenso que falhou antes/durante ResumeThread e fecha handles."""
        aborted_cleanly = True
        try:
            if process_handle:
                try:
                    terminated = self._api.terminate_process(process_handle, 1)
                    wait_timeout = 3000 if terminated else 0
                    wait_res = self._api.wait_for_single_object(process_handle, wait_timeout)
                    if wait_res != WAIT_OBJECT_0:
                        aborted_cleanly = False
                except Exception:
                    aborted_cleanly = False
        finally:
            for h in (thread_handle, process_handle):
                if h:
                    try:
                        if not self._api.close_handle(h):
                            aborted_cleanly = False
                    except Exception:
                        aborted_cleanly = False
        return aborted_cleanly

    def _record_launch_failure(
        self,
        *,
        stage: str,
        reason: str,
        pid: Optional[int] = None,
        winerror: Optional[int] = None,
        aborted_cleanly: bool = True,
    ) -> None:
        self._launch_failures.append(
            {
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                "stage": stage,
                "reason": reason,
                "pid": pid,
                "winerror": winerror,
                "aborted_cleanly": aborted_cleanly,
                "attempt_id": self.attempt_id,
                "fencing_token": self.fencing_token,
                "job_id": self.job_id,
                "execution_id": self.execution_id,
            }
        )

    def launch_process_suspended(
        self,
        cmd: Union[str, Sequence[str]],
        *,
        cwd: Optional[str] = None,
        env: Optional[Dict[str, str]] = None,
        creation_flags: int = 0,
        capture_output: bool = True,
        pre_resume_hook: Optional[Callable[[CanonicalExecutionIdentity], None]] = None,
        expected_attempt_id: Optional[str] = None,
        expected_fencing_token: Optional[int] = None,
    ) -> MonitoredJobProcess:
        """
        Executa a sequência segura sem janela de corrida via desktop_worker/watchdog/job_object.py:
        1. Rejeita CREATE_BREAKAWAY_FROM_JOB e valida identidade da tentativa.
        2. Cria o processo com CREATE_SUSPENDED.
        3. Obtém handle e identidade canônica (PID + FILETIME).
        4. Associa o processo ao Job Object da tentativa.
        5. Confirma IsProcessInJob.
        6. Valida PID, FILETIME, attempt_id e fencing_token.
        7. Executa pre_resume_hook (opcional, ainda suspenso) e somente então ResumeThread.

        Se qualquer etapa falhar, encerra o processo suspenso, libera handles, registra evidência
        técnica e levanta JobObjectAssociationError sem permitir execução.
        """
        if creation_flags & CREATE_BREAKAWAY_FROM_JOB:
            raise ValueError("CREATE_BREAKAWAY_FROM_JOB é proibido.")

        if expected_attempt_id is not None and str(expected_attempt_id) != self.attempt_id:
            self._record_launch_failure(
                stage="validate_attempt_identity",
                reason=f"attempt_id divergente: esperado={self.attempt_id}, recebido={expected_attempt_id}",
            )
            raise JobObjectAssociationError(
                "Recusado: attempt_id divergente do RenderAttemptJobGuard.",
                stage="validate_attempt_identity",
            )

        if expected_fencing_token is not None and int(expected_fencing_token) != self.fencing_token:
            self._record_launch_failure(
                stage="validate_attempt_identity",
                reason=f"fencing_token divergente: esperado={self.fencing_token}, recebido={expected_fencing_token}",
            )
            raise JobObjectAssociationError(
                "Recusado: fencing_token divergente do RenderAttemptJobGuard.",
                stage="validate_attempt_identity",
            )

        command_line = cmd if isinstance(cmd, str) else subprocess.list2cmdline(list(cmd))
        proc_env = self.build_subprocess_env(env)

        out_r_fd: Optional[int] = None
        out_w_fd: Optional[int] = None
        err_r_fd: Optional[int] = None
        err_w_fd: Optional[int] = None
        stdout_handle: Optional[int] = None
        stderr_handle: Optional[int] = None

        process_handle: Optional[int] = None
        thread_handle: Optional[int] = None
        pid: Optional[int] = None

        def _close_fds(*fds: Optional[int]) -> None:
            for fd in fds:
                if fd is not None:
                    try:
                        os.close(fd)
                    except OSError:
                        pass

        with self._lock:
            if self._closed or self._terminated or self._termination_in_progress or not self._job_handle:
                self._record_launch_failure(
                    stage="guard_state_check",
                    reason="RenderAttemptJobGuard já encerrado ou em terminação; novo subprocesso recusado",
                )
                raise JobObjectAssociationError(
                    "RenderAttemptJobGuard já encerrado ou em terminação; novo subprocesso recusado.",
                    stage="guard_state_check",
                )

            try:
                if capture_output:
                    out_r_fd, out_w_fd = os.pipe()
                    err_r_fd, err_w_fd = os.pipe()
                    stdout_handle = msvcrt.get_osfhandle(out_w_fd)
                    stderr_handle = msvcrt.get_osfhandle(err_w_fd)

                # 1. Criar processo com CREATE_SUSPENDED (nunca CREATE_BREAKAWAY_FROM_JOB)
                proc_info = self._api.create_process_suspended(
                    command_line=command_line,
                    working_dir=cwd,
                    creation_flags=creation_flags,
                    env=proc_env,
                    stdout_handle=stdout_handle,
                    stderr_handle=stderr_handle,
                )
            except JobObjectAssociationError:
                raise
            except Exception as exc:
                _close_fds(out_r_fd, err_r_fd)
                out_r_fd = None
                err_r_fd = None
                self._record_launch_failure(
                    stage="create_process_suspended",
                    reason=f"Exceção inesperada antes/durante CreateProcessW: {exc}",
                )
                raise JobObjectAssociationError(
                    f"Exceção inesperada antes/durante CreateProcessW: {exc}",
                    stage="create_process_suspended",
                ) from exc
            finally:
                # Fecha write-ends no processo pai imediatamente após CreateProcessW
                _close_fds(out_w_fd, err_w_fd)
                out_w_fd = None
                err_w_fd = None

            if proc_info is None:
                err = self._api.get_last_error()
                _close_fds(out_r_fd, err_r_fd)
                self._record_launch_failure(
                    stage="create_process_suspended",
                    reason=f"CreateProcessW(CREATE_SUSPENDED) falhou (winerr={err})",
                    winerror=err,
                )
                raise JobObjectAssociationError(
                    f"CreateProcessW(CREATE_SUSPENDED) falhou (winerr={err})",
                    stage="create_process_suspended",
                    winerror=err,
                )

            process_handle = int(proc_info.hProcess)
            thread_handle = int(proc_info.hThread)
            pid = int(proc_info.dwProcessId)
            resumed = False

            try:
                # 2. Obter FILETIME (identidade canônica) enquanto ainda suspenso
                create_time = self._api.get_process_creation_time(process_handle)
                if not create_time:
                    err = self._api.get_last_error()
                    clean = self._abort_suspended_process(process_handle, thread_handle)
                    process_handle = None
                    thread_handle = None
                    _close_fds(out_r_fd, err_r_fd)
                    out_r_fd = None
                    err_r_fd = None
                    self._record_launch_failure(
                        stage="get_process_creation_time",
                        reason=f"GetProcessTimes falhou para PID={pid} (winerr={err})",
                        pid=pid,
                        winerror=err,
                        aborted_cleanly=clean,
                    )
                    raise JobObjectAssociationError(
                        f"Falha ao obter FILETIME para PID={pid} (winerr={err})",
                        stage="get_process_creation_time",
                        winerror=err,
                        aborted_cleanly=clean,
                    )

                # 3. Associar processo suspenso ao Job Object da tentativa
                assigned = self._api.assign_process_to_job_object(self._job_handle, process_handle)
                if not assigned:
                    err = self._api.get_last_error()
                    clean = self._abort_suspended_process(process_handle, thread_handle)
                    process_handle = None
                    thread_handle = None
                    _close_fds(out_r_fd, err_r_fd)
                    out_r_fd = None
                    err_r_fd = None
                    self._record_launch_failure(
                        stage="assign_process_to_job",
                        reason=f"AssignProcessToJobObject falhou para PID={pid} (winerr={err})",
                        pid=pid,
                        winerror=err,
                        aborted_cleanly=clean,
                    )
                    raise JobObjectAssociationError(
                        f"Falha ao associar PID={pid} ao Windows Job Object (winerr={err}); processo suspenso abortado sem executar.",
                        stage="assign_process_to_job",
                        winerror=err,
                        aborted_cleanly=clean,
                    )

                # 4. Confirmar IsProcessInJob
                ok_check, in_job = self._api.is_process_in_job(process_handle, self._job_handle)
                if not ok_check or not in_job:
                    err = self._api.get_last_error() if not ok_check else None
                    clean = self._abort_suspended_process(process_handle, thread_handle)
                    process_handle = None
                    thread_handle = None
                    _close_fds(out_r_fd, err_r_fd)
                    out_r_fd = None
                    err_r_fd = None
                    self._record_launch_failure(
                        stage="validate_is_process_in_job",
                        reason=f"IsProcessInJob falhou ou retornou False para PID={pid}",
                        pid=pid,
                        winerror=err,
                        aborted_cleanly=clean,
                    )
                    raise JobObjectAssociationError(
                        f"Validação IsProcessInJob falhou para PID={pid}; processo suspenso abortado.",
                        stage="validate_is_process_in_job",
                        winerror=err,
                        aborted_cleanly=clean,
                    )

                # 5. Construir e validar identidade canônica (PID, FILETIME, attempt_id, fencing_token)
                identity = CanonicalExecutionIdentity(
                    execution_id=self.execution_id,
                    attempt_id=self.attempt_id,
                    job_id=self.job_id,
                    tenant_id=self.tenant_id,
                    channel_id=self.channel_id,
                    worker_id=self.worker_id,
                    fencing_token=self.fencing_token,
                    pid=pid,
                    process_create_time=int(create_time),
                    job_object_name=self.logical_job_name,
                    browser_user_data_dir="",
                )
                ver = self._validator.verify(identity, job_handle=self._job_handle)
                if (
                    not ver.is_safe_to_target
                    or not ver.in_expected_job
                    or identity.attempt_id != self.attempt_id
                    or int(identity.fencing_token) != self.fencing_token
                ):
                    clean = self._abort_suspended_process(process_handle, thread_handle)
                    process_handle = None
                    thread_handle = None
                    _close_fds(out_r_fd, err_r_fd)
                    out_r_fd = None
                    err_r_fd = None
                    self._record_launch_failure(
                        stage="validate_canonical_identity",
                        reason=f"Validação de identidade falhou para PID={pid}: status={ver.status.value}",
                        pid=pid,
                        aborted_cleanly=clean,
                    )
                    raise JobObjectAssociationError(
                        f"Validação de identidade canônica falhou para PID={pid} ({ver.status.value}); processo suspenso abortado.",
                        stage="validate_canonical_identity",
                        aborted_cleanly=clean,
                    )

                # 6. Hook opcional antes de ResumeThread (permite comprovar em testes que ainda não executou)
                if pre_resume_hook is not None:
                    try:
                        pre_resume_hook(identity)
                    except Exception as exc:
                        clean = self._abort_suspended_process(process_handle, thread_handle)
                        process_handle = None
                        thread_handle = None
                        _close_fds(out_r_fd, err_r_fd)
                        out_r_fd = None
                        err_r_fd = None
                        self._record_launch_failure(
                            stage="pre_resume_hook",
                            reason=f"pre_resume_hook falhou para PID={pid}: {exc}",
                            pid=pid,
                            aborted_cleanly=clean,
                        )
                        raise JobObjectAssociationError(
                            f"pre_resume_hook falhou para PID={pid}: {exc}",
                            stage="pre_resume_hook",
                            aborted_cleanly=clean,
                        ) from exc

                # Registra identidade antes de liberar a execução
                self._tracked_identities[pid] = identity

                # 7. Somente agora executa ResumeThread
                suspend_count = self._api.resume_thread(thread_handle)
                if suspend_count == 0xFFFFFFFF or suspend_count < 0:
                    err = self._api.get_last_error()
                    self._tracked_identities.pop(pid, None)
                    clean = self._abort_suspended_process(process_handle, thread_handle)
                    process_handle = None
                    thread_handle = None
                    _close_fds(out_r_fd, err_r_fd)
                    out_r_fd = None
                    err_r_fd = None
                    self._record_launch_failure(
                        stage="resume_thread",
                        reason=f"ResumeThread falhou para PID={pid} (winerr={err})",
                        pid=pid,
                        winerror=err,
                        aborted_cleanly=clean,
                    )
                    raise JobObjectAssociationError(
                        f"ResumeThread falhou para PID={pid} (winerr={err}); processo abortado.",
                        stage="resume_thread",
                        winerror=err,
                        aborted_cleanly=clean,
                    )
                resumed = True

                # Fecha thread_handle após ResumeThread bem-sucedido (mantém apenas process_handle)
                try:
                    self._api.close_handle(thread_handle)
                except Exception:
                    pass
                thread_handle = None

                stdout_stream = os.fdopen(out_r_fd, "rb") if out_r_fd is not None else None
                out_r_fd = None
                stderr_stream = os.fdopen(err_r_fd, "rb") if err_r_fd is not None else None
                err_r_fd = None

                return MonitoredJobProcess(
                    api=self._api,
                    pid=pid,
                    process_handle=process_handle,
                    identity=identity,
                    stdout_stream=stdout_stream,
                    stderr_stream=stderr_stream,
                )
            except JobObjectAssociationError:
                raise
            except Exception as exc:
                self._tracked_identities.pop(pid, None)
                if resumed:
                    # Pós-ResumeThread: o processo já pode ter criado descendentes.
                    # Não usar apenas TerminateProcess no processo principal; encerrar
                    # toda a árvore via Windows Job Object, verificar drenagem e preservar evidência.
                    clean = self._terminate_job_tree_after_resume_locked(
                        exit_code=1,
                        wait_timeout_sec=3.0,
                    )
                    if thread_handle:
                        try:
                            self._api.close_handle(thread_handle)
                        except Exception:
                            pass
                        thread_handle = None
                    if process_handle:
                        try:
                            self._api.close_handle(process_handle)
                        except Exception:
                            pass
                        process_handle = None
                else:
                    clean = self._abort_suspended_process(process_handle, thread_handle)
                    process_handle = None
                    thread_handle = None
                _close_fds(out_r_fd, err_r_fd)
                out_r_fd = None
                err_r_fd = None
                self._record_launch_failure(
                    stage="unexpected_launch_exception",
                    reason=f"Exceção inesperada no lançamento suspenso (resumed={resumed}) para PID={pid}: {exc}",
                    pid=pid,
                    aborted_cleanly=clean,
                )
                raise JobObjectAssociationError(
                    f"Exceção inesperada no lançamento suspenso para PID={pid}: {exc}",
                    stage="unexpected_launch_exception",
                    aborted_cleanly=clean,
                ) from exc

    def _terminate_job_tree_after_resume_locked(
        self,
        *,
        exit_code: int = 1,
        wait_timeout_sec: float = 3.0,
    ) -> bool:
        """
        Encerra toda a árvore de processos via TerminateJobObject quando ocorre
        exceção após ResumeThread (com self._lock já adquirido), verifica a árvore
        e preserva evidência de terminação confirmada ou inconclusiva.
        """
        requested_at = datetime.now(timezone.utc).isoformat()
        if self._closed or not self._job_handle:
            return False

        self._termination_in_progress = True
        ok_terminate = self._api.terminate_job_object(self._job_handle, int(exit_code))
        terminate_err = None if ok_terminate else self._api.get_last_error()

        evidence: Dict[str, Any] = {
            "attempt_id": self.attempt_id,
            "fencing_token": self.fencing_token,
            "job_id": self.job_id,
            "execution_id": self.execution_id,
            "requested_at_utc": requested_at,
            "phases": [TerminationEvidenceStatus.TERMINATION_REQUESTED.value],
            "termination_requested": True,
            "termination_accepted": bool(ok_terminate),
            "terminate_winerror": terminate_err,
            "tracked_identity_checks": [],
            "active_pids_after": None,
            "active_processes_after": None,
            "pid_list_truncated": False,
            "final_status": TerminationEvidenceStatus.PROCESS_TREE_TERMINATION_INCONCLUSIVE.value,
            "reason": "",
        }

        if not ok_terminate:
            evidence["phases"].append(TerminationEvidenceStatus.PROCESS_TREE_TERMINATION_INCONCLUSIVE.value)
            evidence["reason"] = f"TerminateJobObject pós-resume retornou False (winerr={terminate_err})."
            self._termination_evidences.append(evidence)
            self._last_termination_evidence = evidence
            return False

        evidence["phases"].append(TerminationEvidenceStatus.TERMINATION_ACCEPTED.value)

        deadline = time.monotonic() + max(0.2, float(wait_timeout_sec))
        confirmed_terminated = False
        last_pids: List[int] = []
        last_active_count: Optional[int] = None
        last_truncated = False
        last_reason = "Timeout aguardando encerramento dos processos no Job Object pós-resume."

        while True:
            acct_ok, acct_info, acct_err = self._api.query_basic_accounting(self._job_handle)
            pids_ok, pids, truncated, pids_err = self._query_active_pids_with_truncation()
            last_pids = pids
            last_truncated = truncated
            last_active_count = int(acct_info.ActiveProcesses) if (acct_ok and acct_info is not None) else None

            if not acct_ok or acct_info is None:
                last_reason = f"Falha ao consultar BasicAccountingInformation pós-resume (winerr={acct_err})."
                break
            if truncated or not pids_ok:
                last_reason = f"Falha ou truncamento ao consultar PIDs ativos pós-resume (truncated={truncated}, winerr={pids_err})."
                break
            if last_active_count == 0 and len(pids) == 0:
                confirmed_terminated = True
                last_reason = "Confirmado ActiveProcesses == 0 e lista de PIDs ativos vazia pós-resume."
                break
            if time.monotonic() >= deadline:
                last_reason = (
                    f"Timeout aguardando drenagem do Job Object pós-resume: "
                    f"active_processes={last_active_count}, active_pids={pids}."
                )
                break
            time.sleep(0.05)

        evidence["active_pids_after"] = list(last_pids)
        evidence["active_processes_after"] = last_active_count
        evidence["pid_list_truncated"] = last_truncated
        evidence["reason"] = last_reason

        if confirmed_terminated:
            evidence["final_status"] = TerminationEvidenceStatus.PROCESS_TREE_TERMINATED.value
            evidence["phases"].append(TerminationEvidenceStatus.PROCESS_TREE_TERMINATED.value)
            self._terminated = True
        else:
            evidence["final_status"] = TerminationEvidenceStatus.PROCESS_TREE_TERMINATION_INCONCLUSIVE.value
            evidence["phases"].append(TerminationEvidenceStatus.PROCESS_TREE_TERMINATION_INCONCLUSIVE.value)

        self._termination_evidences.append(evidence)
        self._last_termination_evidence = evidence
        return confirmed_terminated

    def assign_subprocess(self, proc: subprocess.Popen) -> CanonicalExecutionIdentity:
        """
        Compatibilidade legada: associa um Popen já existente ao Job Object.
        Para novos lançamentos sem janela de corrida, utilizar launch_process_suspended().
        """
        with self._lock:
            if self._closed or self._terminated or self._termination_in_progress or not self._job_handle:
                raise RuntimeError("RenderAttemptJobGuard já encerrado ou em terminação; novo subprocesso recusado")

            proc_handle = int(getattr(proc, "_handle", 0) or 0)
            if not proc_handle:
                raise RuntimeError(f"Subprocesso PID={proc.pid} sem handle Win32 válido")

            assigned = self._api.assign_process_to_job_object(self._job_handle, proc_handle)
            if not assigned:
                err = self._api.get_last_error()
                raise OSError(
                    f"Falha ao associar PID={proc.pid} ao Windows Job Object (winerr={err})"
                )

            ok_check, in_job = self._api.is_process_in_job(proc_handle, self._job_handle)
            if not ok_check or not in_job:
                raise OSError(f"Validação IsProcessInJob falhou para PID={proc.pid}")

            create_time = self._api.get_process_creation_time(proc_handle) or 0
            identity = CanonicalExecutionIdentity(
                execution_id=self.execution_id,
                attempt_id=self.attempt_id,
                job_id=self.job_id,
                tenant_id=self.tenant_id,
                channel_id=self.channel_id,
                worker_id=self.worker_id,
                fencing_token=self.fencing_token,
                pid=int(proc.pid),
                process_create_time=int(create_time),
                job_object_name=self.logical_job_name,
                browser_user_data_dir="",
            )
            self._tracked_identities[int(proc.pid)] = identity
            return identity

    def verify_child_identity(self, identity: CanonicalExecutionIdentity) -> IdentityVerificationResult:
        """Valida via Watchdog IdentityValidator se um PID ainda corresponde exatamente à identidade canônica."""
        if (
            identity.attempt_id != self.attempt_id
            or identity.job_id != self.job_id
            or int(identity.fencing_token) != self.fencing_token
        ):
            return IdentityVerificationResult(
                status=IdentityStatus.NOT_IN_JOB,
                pid=identity.pid,
                expected_create_time=identity.process_create_time,
                in_expected_job=False,
                reason="Tentativa/job/fencing_token divergente do guard atual",
            )
        return self._validator.verify(identity, job_handle=self._job_handle)

    def _query_active_pids_with_truncation(self, capacity: int = 64, max_retries: int = 3) -> tuple[bool, List[int], bool, Optional[int]]:
        """Consulta PIDs ativos no Job Object com redimensionamento em caso de ERROR_MORE_DATA."""
        with self._lock:
            handle = self._job_handle
            closed = self._closed
        if not handle or closed:
            return False, [], False, None

        current_capacity = max(1, capacity)
        last_pids: List[int] = []
        for _ in range(max_retries + 1):
            ok, info, err = self._api.query_process_id_list(handle, capacity=current_capacity)
            if not ok:
                if err == ERROR_MORE_DATA:
                    current_capacity *= 2
                    continue
                return False, last_pids, False, err
            assigned = int(getattr(info, "NumberOfAssignedProcesses", 0) or 0)
            returned = int(getattr(info, "NumberOfProcessIdsInList", 0) or 0)
            pids = [int(info.ProcessIdList[i]) for i in range(returned)]
            last_pids = pids
            if assigned > returned:
                current_capacity = max(assigned, current_capacity * 2)
                continue
            return True, pids, False, None
        return False, last_pids, True, ERROR_MORE_DATA

    def list_active_pids(self) -> List[int]:
        """Consulta diretamente no kernel Windows a lista real de PIDs ativos no Job Object."""
        ok, pids, _truncated, _err = self._query_active_pids_with_truncation()
        return pids if ok else []

    def terminate(
        self,
        exit_code: int = 1,
        *,
        expected_attempt_id: Optional[str] = None,
        expected_fencing_token: Optional[int] = None,
        wait_timeout_sec: float = 3.0,
    ) -> bool:
        """
        Valida a identidade da tentativa e encerra atomicamente toda a árvore de
        processos associada ao Windows Job Object via TerminateJobObject.

        Diferencia explicitamente:
        - Termination requested
        - Termination accepted
        - Process tree terminated (somente após confirmar lista vazia e ActiveProcesses == 0)
        - Process tree termination inconclusive
        """
        if expected_attempt_id is not None and str(expected_attempt_id) != self.attempt_id:
            return False
        if expected_fencing_token is not None and int(expected_fencing_token) != self.fencing_token:
            return False

        requested_at = datetime.now(timezone.utc).isoformat()
        tracked_checks: List[Dict[str, Any]] = []

        with self._lock:
            if self._closed or not self._job_handle:
                return False

            # Marca termination_in_progress irreversivelmente para impedir novos lançamentos
            # mesmo que a verificação da árvore resulte inconclusiva.
            self._termination_in_progress = True

            # Valida identidades rastreadas antes da terminação para preservar evidência
            for pid, ident in list(self._tracked_identities.items()):
                ver = self._validator.verify(ident, job_handle=self._job_handle)
                tracked_checks.append(
                    {
                        "pid": pid,
                        "status": ver.status.value,
                        "in_expected_job": ver.in_expected_job,
                    }
                )

            ok_terminate = self._api.terminate_job_object(self._job_handle, int(exit_code))
            terminate_err = None if ok_terminate else self._api.get_last_error()

        evidence: Dict[str, Any] = {
            "attempt_id": self.attempt_id,
            "fencing_token": self.fencing_token,
            "job_id": self.job_id,
            "execution_id": self.execution_id,
            "requested_at_utc": requested_at,
            "phases": [TerminationEvidenceStatus.TERMINATION_REQUESTED.value],
            "termination_requested": True,
            "termination_accepted": bool(ok_terminate),
            "terminate_winerror": terminate_err,
            "tracked_identity_checks": tracked_checks,
            "active_pids_after": None,
            "active_processes_after": None,
            "pid_list_truncated": False,
            "final_status": TerminationEvidenceStatus.PROCESS_TREE_TERMINATION_INCONCLUSIVE.value,
            "reason": "",
        }

        if not ok_terminate:
            evidence["phases"].append(TerminationEvidenceStatus.PROCESS_TREE_TERMINATION_INCONCLUSIVE.value)
            evidence["reason"] = f"TerminateJobObject retornou False (winerr={terminate_err})."
            with self._lock:
                self._termination_evidences.append(evidence)
                self._last_termination_evidence = evidence
            return False

        evidence["phases"].append(TerminationEvidenceStatus.TERMINATION_ACCEPTED.value)

        # Não declara sucesso apenas porque TerminateJobObject retornou True:
        # verifica lista de PIDs ativos e BasicAccountingInformation no kernel.
        deadline = time.monotonic() + max(0.2, float(wait_timeout_sec))
        confirmed_terminated = False
        last_pids: List[int] = []
        last_active_count: Optional[int] = None
        last_truncated = False
        last_reason = "Timeout aguardando encerramento dos processos no Job Object."

        while True:
            with self._lock:
                handle = self._job_handle
                closed = self._closed
            if closed or not handle:
                last_reason = "Job handle fechado durante verificação pós-terminação."
                break

            acct_ok, acct_info, acct_err = self._api.query_basic_accounting(handle)
            pids_ok, pids, truncated, pids_err = self._query_active_pids_with_truncation()
            last_pids = pids
            last_truncated = truncated
            last_active_count = int(acct_info.ActiveProcesses) if (acct_ok and acct_info is not None) else None

            if not acct_ok or acct_info is None:
                last_reason = f"Falha ao consultar BasicAccountingInformation (winerr={acct_err})."
                break
            if truncated or not pids_ok:
                last_reason = f"Falha ou truncamento ao consultar PIDs ativos (truncated={truncated}, winerr={pids_err})."
                break

            if last_active_count == 0 and len(pids) == 0:
                confirmed_terminated = True
                last_reason = "Confirmado ActiveProcesses == 0 e lista de PIDs ativos vazia."
                break

            if time.monotonic() >= deadline:
                last_reason = (
                    f"Timeout aguardando drenagem do Job Object: "
                    f"active_processes={last_active_count}, active_pids={pids}."
                )
                break
            time.sleep(0.05)

        evidence["active_pids_after"] = list(last_pids)
        evidence["active_processes_after"] = last_active_count
        evidence["pid_list_truncated"] = last_truncated
        evidence["reason"] = last_reason

        if confirmed_terminated:
            evidence["final_status"] = TerminationEvidenceStatus.PROCESS_TREE_TERMINATED.value
            evidence["phases"].append(TerminationEvidenceStatus.PROCESS_TREE_TERMINATED.value)
            with self._lock:
                self._terminated = True
                self._termination_evidences.append(evidence)
                self._last_termination_evidence = evidence
            return True

        evidence["final_status"] = TerminationEvidenceStatus.PROCESS_TREE_TERMINATION_INCONCLUSIVE.value
        evidence["phases"].append(TerminationEvidenceStatus.PROCESS_TREE_TERMINATION_INCONCLUSIVE.value)
        with self._lock:
            self._termination_evidences.append(evidence)
            self._last_termination_evidence = evidence
        return False

    def close(self) -> None:
        """Fecha o handle do Windows Job Object de forma idempotente e sem vazamento."""
        if hasattr(self._api, "get_unconfirmed_terminations") and hasattr(
            self._api, "reconcile_unconfirmed_termination"
        ):
            try:
                for pid in list(self._api.get_unconfirmed_terminations().keys()):
                    self._api.reconcile_unconfirmed_termination(pid, timeout_ms=1000)
            except Exception:
                pass
            try:
                remaining = self._api.get_unconfirmed_terminations()
                if remaining:
                    reconciler = self._reconciler or get_unconfirmed_termination_reconciler()
                    reconciler.adopt(self._api)
            except Exception as exc:
                logger.error(
                    "Falha ao transferir pendências inconclusivas no encerramento do guard: %s",
                    exc,
                )
        with self._lock:
            if self._closed:
                return
            self._closed = True
            handle = self._job_handle
            self._job_handle = None
        if handle:
            self._api.close_handle(handle)

    def __enter__(self) -> "RenderAttemptJobGuard":
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()


def _sanitize_scope_token(value: Optional[str], fallback: str) -> str:
    raw = (value or "").strip()
    if not raw:
        return fallback
    cleaned = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in raw)
    return cleaned or fallback


def default_registry_path(
    worker_id: Optional[str] = None,
    tenant_id: Optional[str] = None,
) -> Path:
    """
    Retorna o caminho persistente padrão, estável e isolado por instância/tenant
    para o registro de ownership de terminações não confirmadas.
    """
    explicit = os.getenv("DCF_OWNERSHIP_REGISTRY_PATH")
    if explicit and explicit.strip():
        return Path(explicit.strip())
    base_dir = Path(
        os.getenv("DCF_STATE_DIR")
        or (Path.home() / ".dark_channel_factory" / "state")
    )
    w_tok = _sanitize_scope_token(
        worker_id or os.getenv("WORKER_ID") or os.getenv("COMPUTERNAME"),
        "default_worker",
    )
    t_tok = _sanitize_scope_token(
        tenant_id or os.getenv("TENANT_ID"),
        "default_tenant",
    )
    return base_dir / t_tok / f"unconfirmed_terminations_{w_tok}.json"


class UnconfirmedTerminationReconciler:
    """
    Componente vivo de longo prazo responsável por assumir o ownership de
    pendências em `_unconfirmed_terminations` após o encerramento de um
    `RenderAttemptJobGuard`, mantendo a instância de `Win32Api` e os handles
    vivos até a reconciliação definitiva ou encerramento do worker.
    """

    SCHEMA_VERSION = 2

    def __init__(
        self,
        *,
        retry_interval_seconds: float = 2.0,
        reconcile_timeout_ms: int = 1000,
        max_shutdown_attempts: int = 3,
        max_reconcile_attempts: int = 20,
        registry_path: Optional[Union[str, Path]] = None,
    ) -> None:
        self._retry_interval_seconds = max(0.01, float(retry_interval_seconds))
        self._reconcile_timeout_ms = max(1, int(reconcile_timeout_ms))
        self._max_shutdown_attempts = max(1, int(max_shutdown_attempts))
        self._max_reconcile_attempts = max(1, int(max_reconcile_attempts))
        self._registry_path = (
            Path(registry_path) if registry_path is not None else default_registry_path()
        )
        self._lock = threading.RLock()
        self._reconcile_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._apis: Dict[int, Any] = {}
        self._attempts: Dict[tuple[int, int], int] = {}
        self._escalated: set[tuple[int, int]] = set()
        self._preserved_ownership: Dict[tuple[int, int], Dict[str, Any]] = {}
        self._thread: Optional[threading.Thread] = None
        self._shutdown_called = False
        self._operational_failure = False
        self._last_shutdown_result: Optional[Dict[str, Any]] = None

    def adopt(self, api: Any) -> bool:
        """Assume o ownership de uma instância `Win32Api` com pendências."""
        if not hasattr(api, "get_unconfirmed_terminations") or not hasattr(
            api, "reconcile_unconfirmed_termination"
        ):
            return False
        pending = api.get_unconfirmed_terminations()
        if not pending:
            return False
        with self._lock:
            if self._shutdown_called:
                logger.error(
                    "Reconciler já encerrado; impossível adotar pendências (pids=%s)",
                    list(pending.keys()),
                )
                return False
            api_id = id(api)
            self._apis[api_id] = api
            logger.warning(
                "Reconciler: ownership transferido para pendências inconclusivas (api_id=%s, pids=%s)",
                api_id,
                list(pending.keys()),
            )
            if self._thread is None or not self._thread.is_alive():
                self._stop_event.clear()
                self._thread = threading.Thread(
                    target=self._run_loop,
                    name="UnconfirmedTerminationReconciler",
                    daemon=False,
                )
                self._thread.start()
            return True

    def reconcile_once(self) -> Dict[str, Any]:
        """Executa uma rodada controlada de reconciliação para todas as APIs adotadas."""
        with self._reconcile_lock:
            with self._lock:
                apis = list(self._apis.items())

            reconciled_pids: List[int] = []
            failed_pids: List[int] = []

            for api_id, api in apis:
                try:
                    pending = api.get_unconfirmed_terminations()
                except Exception as exc:
                    logger.error("Reconciler: erro ao consultar pendências (api_id=%s): %s", api_id, exc)
                    continue

                if not pending:
                    with self._lock:
                        self._apis.pop(api_id, None)
                    continue

                for pid in list(pending.keys()):
                    key = (api_id, pid)
                    with self._lock:
                        if key in self._escalated:
                            continue
                        attempt_num = self._attempts.get(key, 0) + 1
                        self._attempts[key] = attempt_num
                    logger.info(
                        "Reconciler: tentativa #%d de reconciliação para pid=%s (api_id=%s)",
                        attempt_num,
                        pid,
                        api_id,
                    )
                    try:
                        ok = bool(
                            api.reconcile_unconfirmed_termination(
                                pid, timeout_ms=self._reconcile_timeout_ms
                            )
                        )
                    except Exception as exc:
                        logger.error(
                            "Reconciler: exceção na tentativa #%d para pid=%s (api_id=%s): %s",
                            attempt_num,
                            pid,
                            api_id,
                            exc,
                        )
                        ok = False

                    if ok:
                        logger.info(
                            "Reconciler: pid=%s reconciliado e handles fechados com sucesso (tentativa #%d)",
                            pid,
                            attempt_num,
                        )
                        reconciled_pids.append(pid)
                        with self._lock:
                            self._attempts.pop(key, None)
                            self._escalated.discard(key)
                            self._preserved_ownership.pop(key, None)
                            self._persist_registry_locked()
                    else:
                        logger.warning(
                            "Reconciler: falha na tentativa #%d para pid=%s; handles preservados",
                            attempt_num,
                            pid,
                        )
                        failed_pids.append(pid)
                        if attempt_num >= self._max_reconcile_attempts:
                            entry = pending.get(pid, {})
                            with self._lock:
                                self._escalated.add(key)
                                self._operational_failure = True
                                self._preserved_ownership[key] = {
                                    "api_id": api_id,
                                    "pid": pid,
                                    "hProcess": entry.get("hProcess"),
                                    "hThread": entry.get("hThread"),
                                    "reason": "PERSISTENT_TERMINATE_FAILURE",
                                    "attempts": attempt_num,
                                    "host_pid": os.getpid(),
                                    "next_reconciler": "UnconfirmedTerminationReconciler.recover_from_registry",
                                }
                                self._persist_registry_locked()
                            logger.error(
                                "Reconciler: limite de tentativas (%d) atingido para pid=%s; "
                                "escalando para registro persistente e preservando handles sem loop infinito",
                                self._max_reconcile_attempts,
                                pid,
                            )

                try:
                    if not api.get_unconfirmed_terminations():
                        with self._lock:
                            self._apis.pop(api_id, None)
                        logger.info(
                            "Reconciler: todas as pendências da instância Win32Api=%s foram encerradas",
                            api_id,
                        )
                except Exception:
                    pass

            with self._lock:
                if not self._apis:
                    self._operational_failure = False
        return {"reconciled_pids": reconciled_pids, "failed_pids": failed_pids}

    def _has_un_escalated_pending_locked(self) -> bool:
        for api_id, api in self._apis.items():
            try:
                pending = api.get_unconfirmed_terminations()
            except Exception:
                continue
            for pid in pending.keys():
                if (api_id, pid) not in self._escalated:
                    return True
        return False

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            if self._stop_event.wait(self._retry_interval_seconds):
                break
            try:
                self.reconcile_once()
            except Exception as exc:
                logger.error("Reconciler: erro inesperado no loop de reconciliação: %s", exc)
            with self._lock:
                if not self._has_un_escalated_pending_locked():
                    if self._shutdown_called or self._escalated:
                        logger.info(
                            "Reconciler: sem pendências não-escaladas; encerrando thread de reconciliação"
                        )
                        break

    def get_pending_pids(self) -> List[int]:
        with self._lock:
            apis = list(self._apis.values())
        pids: List[int] = []
        for api in apis:
            try:
                pids.extend(list(api.get_unconfirmed_terminations().keys()))
            except Exception:
                pass
        return pids

    def get_operational_state(self) -> Dict[str, Any]:
        """Retorna o estado operacional explícito do reconciliador."""
        with self._lock:
            return {
                "operational_failure": self._operational_failure,
                "shutdown_called": self._shutdown_called,
                "pending_pids": self.get_pending_pids(),
                "preserved_ownership": list(self._preserved_ownership.values()),
                "last_shutdown_result": self._last_shutdown_result,
            }

    def _persist_registry_locked(self) -> None:
        """Persiste `_preserved_ownership` atomicamente em disco."""
        if self._registry_path is None:
            return
        records = list(self._preserved_ownership.values())
        if not records:
            try:
                if self._registry_path.exists():
                    self._registry_path.unlink()
            except Exception as exc:
                self._operational_failure = True
                logger.error("Reconciler: falha operacional ao remover registro vazio %s: %s", self._registry_path, exc)
                raise OSError(f"Falha ao remover registro vazio {self._registry_path}: {exc}") from exc
            return
        try:
            self._registry_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = self._registry_path.with_suffix(f".tmp.{os.getpid()}.{threading.get_ident()}")
            payload = json.dumps(
                {
                    "schema_version": self.SCHEMA_VERSION,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                    "preserved_ownership": records,
                },
                indent=2,
                sort_keys=True,
            )
            with open(tmp_path, "w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, self._registry_path)
        except Exception as exc:
            self._operational_failure = True
            logger.error("Reconciler: falha operacional ao persistir registro em %s: %s", self._registry_path, exc)
            raise OSError(f"Falha ao persistir registro em {self._registry_path}: {exc}") from exc

    @staticmethod
    def _query_win32_process_creation_time(h_proc: int) -> Optional[int]:
        """Consulta o horário real de criação do processo via GetProcessTimes (FILETIME 64-bit)."""
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetProcessTimes.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
        ]
        kernel32.GetProcessTimes.restype = wintypes.BOOL
        ct = wintypes.FILETIME()
        et = wintypes.FILETIME()
        kt = wintypes.FILETIME()
        ut = wintypes.FILETIME()
        if not kernel32.GetProcessTimes(h_proc, ctypes.byref(ct), ctypes.byref(et), ctypes.byref(kt), ctypes.byref(ut)):
            return None
        return (int(ct.dwHighDateTime) << 32) | int(ct.dwLowDateTime)

    def recover_from_registry(self) -> Dict[str, Any]:
        """
        Recuperação pós-queda/encerramento forçado do processo hospedeiro.
        Lê pendências persistidas em `registry_path`, valida criação/identidade canônica
        antes de qualquer terminação e nunca classifica erro de acesso como encerrado.
        """
        if self._registry_path is None or not self._registry_path.exists():
            return {
                "status": "recovery_completed",
                "operational_ready": True,
                "recovered": [],
                "still_alive": [],
                "already_exited": [],
                "access_denied": [],
                "identity_mismatch": [],
                "invalid_parameter": [],
                "invalid_handle": [],
                "wait_timeout": [],
                "wait_failed": [],
            }
        try:
            data = json.loads(self._registry_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not isinstance(data.get("preserved_ownership", []), list):
                raise ValueError("Estrutura de registro inválida")
            records = data.get("preserved_ownership", [])
        except Exception as exc:
            self._operational_failure = True
            logger.error("Reconciler: registro inválido ou corrompido em %s: %s", self._registry_path, exc)
            return {
                "status": "invalid_registry",
                "operational_ready": False,
                "recovered": [],
                "still_alive": [],
                "already_exited": [],
                "access_denied": [],
                "identity_mismatch": [],
                "invalid_parameter": [],
                "invalid_handle": [],
                "wait_timeout": [],
                "wait_failed": [],
                "error": str(exc),
            }

        recovered: List[int] = []
        still_alive: List[int] = []
        already_exited: List[int] = []
        access_denied: List[int] = []
        identity_mismatch: List[int] = []
        invalid_parameter: List[int] = []
        invalid_handle: List[int] = []
        wait_timeout: List[int] = []
        wait_failed: List[int] = []
        remaining_records: List[Dict[str, Any]] = []

        ERROR_ACCESS_DENIED = 5
        ERROR_INVALID_HANDLE = 6
        ERROR_INVALID_PARAMETER = 87
        WAIT_TIMEOUT = 0x00000102
        WAIT_FAILED = 0xFFFFFFFF

        for rec in records:
            if not isinstance(rec, dict):
                continue
            pid = int(rec.get("pid", 0) or 0)
            if pid <= 0:
                continue

            expected_ctime = rec.get("process_creation_time")
            expected_identity = rec.get("canonical_identity")

            if os.name == "nt":
                import ctypes
                from ctypes import wintypes

                PROCESS_TERMINATE = 0x0001
                PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
                SYNCHRONIZE = 0x00100000
                kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
                kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
                kernel32.OpenProcess.restype = wintypes.HANDLE
                kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
                kernel32.TerminateProcess.restype = wintypes.BOOL
                kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
                kernel32.WaitForSingleObject.restype = wintypes.DWORD
                kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
                kernel32.GetExitCodeProcess.restype = wintypes.BOOL
                kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
                kernel32.CloseHandle.restype = wintypes.BOOL

                ctypes.set_last_error(0)
                h_query = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, False, pid)
                if not h_query:
                    err = ctypes.get_last_error()
                    if err == ERROR_ACCESS_DENIED:
                        access_denied.append(pid)
                        remaining_records.append(rec)
                        logger.error("Reconciler: ERROR_ACCESS_DENIED ao consultar PID=%s; não classificado como encerrado", pid)
                    elif err == ERROR_INVALID_HANDLE:
                        invalid_handle.append(pid)
                        remaining_records.append(rec)
                        logger.error("Reconciler: ERROR_INVALID_HANDLE ao consultar PID=%s", pid)
                    elif err == ERROR_INVALID_PARAMETER:
                        # ERROR_INVALID_PARAMETER pode indicar PID inexistente no Windows, mas não confirmamos genericamente sem registro
                        already_exited.append(pid)
                        recovered.append(pid)
                    else:
                        still_alive.append(pid)
                        remaining_records.append(rec)
                    continue

                try:
                    exit_code = wintypes.DWORD(0)
                    if kernel32.GetExitCodeProcess(h_query, ctypes.byref(exit_code)) and exit_code.value != STILL_ACTIVE:
                        already_exited.append(pid)
                        recovered.append(pid)
                        continue

                    actual_ctime = self._query_win32_process_creation_time(h_query)
                    if expected_ctime is None or actual_ctime is None or int(actual_ctime) != int(expected_ctime):
                        identity_mismatch.append(pid)
                        rec_copy = dict(rec)
                        rec_copy["termination_state"] = "IDENTITY_MISMATCH"
                        rec_copy["reason"] = "IDENTITY_MISMATCH"
                        rec_copy["updated_at"] = datetime.now(timezone.utc).isoformat()
                        remaining_records.append(rec_copy)
                        logger.critical(
                            "Reconciler: IDENTITY_MISMATCH para PID=%s (esperado=%s, atual=%s, job=%s, attempt=%s). Processo NÃO encerrado.",
                            pid,
                            expected_ctime,
                            actual_ctime,
                            rec.get("job_id"),
                            rec.get("attempt_id"),
                        )
                        continue
                finally:
                    kernel32.CloseHandle(h_query)

                # Identidade validada integralmente: abrir com PROCESS_TERMINATE | SYNCHRONIZE
                ctypes.set_last_error(0)
                h_term = kernel32.OpenProcess(PROCESS_TERMINATE | SYNCHRONIZE, False, pid)
                if not h_term:
                    err = ctypes.get_last_error()
                    if err == ERROR_ACCESS_DENIED:
                        access_denied.append(pid)
                    elif err == ERROR_INVALID_HANDLE:
                        invalid_handle.append(pid)
                    elif err == ERROR_INVALID_PARAMETER:
                        invalid_parameter.append(pid)
                    else:
                        still_alive.append(pid)
                    remaining_records.append(rec)
                    continue

                try:
                    if kernel32.TerminateProcess(h_term, 1):
                        wait_res = kernel32.WaitForSingleObject(h_term, self._reconcile_timeout_ms)
                        if wait_res == WAIT_OBJECT_0:
                            recovered.append(pid)
                        elif wait_res == WAIT_TIMEOUT:
                            wait_timeout.append(pid)
                            still_alive.append(pid)
                            remaining_records.append(rec)
                        elif wait_res == WAIT_FAILED:
                            wait_failed.append(pid)
                            still_alive.append(pid)
                            remaining_records.append(rec)
                        else:
                            still_alive.append(pid)
                            remaining_records.append(rec)
                    else:
                        still_alive.append(pid)
                        remaining_records.append(rec)
                finally:
                    kernel32.CloseHandle(h_term)
            else:
                try:
                    os.kill(pid, 0)
                    still_alive.append(pid)
                    remaining_records.append(rec)
                except OSError:
                    already_exited.append(pid)
                    recovered.append(pid)

        with self._lock:
            self._preserved_ownership = {
                (int(r.get("api_id", 0)), int(r.get("pid", 0))): r for r in remaining_records
            }
            self._persist_registry_locked()

        if identity_mismatch:
            status = "identity_mismatch"
        elif access_denied:
            status = "access_denied"
        elif wait_failed or invalid_handle or invalid_parameter:
            status = "recovery_failed"
        elif still_alive or wait_timeout:
            status = "still_alive"
        elif already_exited and not recovered:
            status = "already_exited"
        else:
            status = "recovery_completed"

        operational_ready = not (
            still_alive or access_denied or identity_mismatch or invalid_handle or invalid_parameter or wait_timeout or wait_failed
        )
        if not operational_ready:
            self._operational_failure = True

        return {
            "status": status,
            "operational_ready": operational_ready,
            "recovered": recovered,
            "still_alive": still_alive,
            "already_exited": already_exited,
            "access_denied": access_denied,
            "identity_mismatch": identity_mismatch,
            "invalid_parameter": invalid_parameter,
            "invalid_handle": invalid_handle,
            "wait_timeout": wait_timeout,
            "wait_failed": wait_failed,
        }

    def shutdown(
        self,
        timeout: float = 5.0,
        max_attempts: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Encerra o reconciliador no desligamento definitivo do worker e registra pendências."""
        with self._lock:
            self._shutdown_called = True
            self._stop_event.set()
            thread = self._thread
        thread_alive = False
        if thread is not None and thread.is_alive():
            thread.join(timeout=max(0.0, float(timeout)))
            thread_alive = thread.is_alive()

        containment_attempts = 0
        attempts_limit = max(
            1,
            int(max_attempts if max_attempts is not None else self._max_shutdown_attempts),
        )

        if thread_alive:
            logger.error(
                "Reconciler: thread não-daemon de reconciliação não encerrou após timeout=%.2fs; "
                "preservando thread e handles sem iniciar segunda reconciliação concorrente",
                float(timeout),
            )
        else:
            for _ in range(attempts_limit):
                with self._lock:
                    has_apis = bool(self._apis)
                if not has_apis:
                    break
                containment_attempts += 1
                try:
                    self.reconcile_once()
                except Exception as exc:
                    logger.error(
                        "Reconciler: erro na tentativa #%d de shutdown: %s",
                        containment_attempts,
                        exc,
                    )

        remaining_pids: List[int] = []
        handles_only_pids: List[int] = []
        inconclusive_containment_pids: List[int] = []

        with self._lock:
            apis = list(self._apis.values())
        for api in apis:
            try:
                pending = api.get_unconfirmed_terminations()
            except Exception:
                continue
            for pid, entry in pending.items():
                remaining_pids.append(pid)
                if bool(entry.get("process_terminated", False)):
                    handles_only_pids.append(pid)
                else:
                    inconclusive_containment_pids.append(pid)

        clean = (len(remaining_pids) == 0) and (not thread_alive)
        operational_failure = not clean
        handles_preserved = len(remaining_pids) > 0

        if inconclusive_containment_pids:
            logger.error(
                "Reconciler: CONTENÇÃO INCONCLUSIVA no encerramento definitivo do worker "
                "(processos possivelmente vivos, handles preservados para contenção): pids=%s",
                inconclusive_containment_pids,
            )
        if handles_only_pids:
            logger.error(
                "Reconciler: encerramento definitivo com handles pendentes de processos já terminados: pids=%s",
                handles_only_pids,
            )
        preserved_records: List[Dict[str, Any]] = []
        if remaining_pids:
            with self._lock:
                for api in apis:
                    api_id = id(api)
                    try:
                        pending = api.get_unconfirmed_terminations()
                    except Exception:
                        continue
                    for pid, entry in pending.items():
                        reason = (
                            "HANDLE_CLOSE_PENDING"
                            if bool(entry.get("process_terminated", False))
                            else "PROCESS_TERMINATION_UNCONFIRMED"
                        )
                        record = {
                            "schema_version": self.SCHEMA_VERSION,
                            "api_id": api_id,
                            "pid": pid,
                            "process_creation_time": entry.get("process_creation_time"),
                            "canonical_identity": entry.get("canonical_identity"),
                            "job_id": entry.get("job_id"),
                            "attempt_id": entry.get("attempt_id"),
                            "termination_state": (
                                "HANDLE_CLOSE_PENDING"
                                if bool(entry.get("process_terminated", False))
                                else "TERMINATION_INCONCLUSIVE"
                            ),
                            "reason": reason,
                            "updated_at": datetime.now(timezone.utc).isoformat(),
                            "handle_state": {
                                "hProcess_open": bool(entry.get("hProcess")),
                                "hThread_open": bool(entry.get("hThread")),
                            },
                            "host_pid": os.getpid(),
                            "next_reconciler": "UnconfirmedTerminationReconciler.reconcile_once",
                        }
                        self._preserved_ownership[(api_id, pid)] = record
                        preserved_records.append(record)
                self._persist_registry_locked()
            logger.error(
                "Reconciler: ownership preservado em registro após shutdown inconclusivo "
                "(handles mantidos abertos sem double-close; próximo responsável=UnconfirmedTerminationReconciler.reconcile_once): %s",
                preserved_records,
            )
            if not thread_alive:
                with self._lock:
                    if self._apis and (self._thread is None or not self._thread.is_alive()):
                        self._stop_event.clear()
                        self._thread = threading.Thread(
                            target=self._run_loop,
                            name="UnconfirmedTerminationReconciler",
                            daemon=False,
                        )
                        self._thread.start()
                        thread_alive = True
                        logger.warning(
                            "Reconciler: mantendo thread de contenção ativa após shutdown inconclusivo (pids=%s)",
                            remaining_pids,
                        )
        if clean:
            logger.info("Reconciler: encerramento definitivo do worker concluído sem pendências")

        containment_status = (
            "CLEAN"
            if clean
            else (
                "RECONCILER_THREAD_TIMEOUT"
                if thread_alive and not remaining_pids
                else (
                    "PROCESS_TREE_TERMINATION_INCONCLUSIVE"
                    if inconclusive_containment_pids
                    else "HANDLE_CLOSE_PENDING"
                )
            )
        )

        result = {
            "clean": clean,
            "success": clean,
            "operational_failure": operational_failure,
            "thread_alive": thread_alive,
            "containment_attempts": containment_attempts,
            "handles_preserved": handles_preserved,
            "remaining_count": len(remaining_pids),
            "remaining_pids": remaining_pids,
            "handles_only_pids": handles_only_pids,
            "inconclusive_containment_pids": inconclusive_containment_pids,
            "preserved_ownership": preserved_records,
            "containment_status": containment_status,
        }
        with self._lock:
            self._operational_failure = operational_failure
            self._last_shutdown_result = result
        return result


_GLOBAL_RECONCILER_LOCK = threading.Lock()
_GLOBAL_RECONCILER: Optional[UnconfirmedTerminationReconciler] = None


def get_unconfirmed_termination_reconciler() -> UnconfirmedTerminationReconciler:
    global _GLOBAL_RECONCILER
    with _GLOBAL_RECONCILER_LOCK:
        if _GLOBAL_RECONCILER is None:
            _GLOBAL_RECONCILER = UnconfirmedTerminationReconciler()
        return _GLOBAL_RECONCILER
