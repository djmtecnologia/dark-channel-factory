"""
JobHeartbeatManager — Heartbeat real em thread dedicada para o worker operacional
(desktop_node.py), com encerramento seguro integrado ao Watchdog (Tasks 1–6)
em caso de perda de lease ou conflito de fencing token.
"""
from __future__ import annotations

import logging
import os
import subprocess
import threading
import time
from typing import Any, Callable, Dict, List, Optional

import requests

logger = logging.getLogger(__name__)

TERMINATION_REQUESTED = "TERMINATION_REQUESTED"
TERMINATION_ACCEPTED = "TERMINATION_ACCEPTED"
PROCESS_TREE_TERMINATED = "PROCESS_TREE_TERMINATED"
PROCESS_TREE_TERMINATION_INCONCLUSIVE = "PROCESS_TREE_TERMINATION_INCONCLUSIVE"


def get_worker_heartbeat_interval_seconds(default: float = 30.0) -> float:
    raw = (os.getenv("JOB_HEARTBEAT_INTERVAL_SECONDS") or "").strip()
    if raw:
        try:
            val = float(raw)
            if val > 0:
                return val
        except ValueError:
            pass
    return default


class JobHeartbeatManager:
    """
    Gerencia heartbeats periódicos em background para uma tentativa ativa
    (job_id, attempt_id, fencing_token) durante operações longas (ex.: render_video).

    Comportamento de segurança:
    - Envia heartbeat periodicamente em thread dedicada sem depender de chamadas entre etapas.
    - Em HTTP 409 (fencing conflict / lease expirado), 401, 403 ou 404:
      sinaliza ownership_lost_event imediatamente, interrompe processos/Watchdog com segurança
      e encerra o loop de heartbeat.
    - Em falhas consecutivas de rede/5xx acima de max_consecutive_failures:
      sinaliza ownership_lost_event e interrompe a execução local com segurança.
    """

    def __init__(
        self,
        *,
        cloud_hub_url: str,
        job_id: str,
        attempt_id: str,
        fencing_token: int,
        headers: Optional[Dict[str, str]] = None,
        interval_seconds: Optional[float] = None,
        request_timeout: float = 10.0,
        max_consecutive_failures: int = 3,
        http_post: Optional[Callable[..., Any]] = None,
        watchdog_job_object: Optional[Any] = None,
        on_ownership_lost: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.cloud_hub_url = cloud_hub_url.rstrip("/")
        self.job_id = str(job_id)
        self.attempt_id = str(attempt_id)
        self.fencing_token = int(fencing_token)
        self.headers = dict(headers or {})
        self.interval_seconds = (
            float(interval_seconds)
            if interval_seconds is not None and interval_seconds > 0
            else get_worker_heartbeat_interval_seconds()
        )
        self.request_timeout = float(request_timeout)
        self.max_consecutive_failures = max(1, int(max_consecutive_failures))
        self._http_post = http_post or requests.post
        self._watchdog_job_object = watchdog_job_object
        self._on_ownership_lost = on_ownership_lost

        self.stop_event = threading.Event()
        self.ownership_lost_event = threading.Event()

        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._tracked_processes: List[subprocess.Popen] = []
        self._loss_reason: Optional[str] = None
        self._loss_status_code: Optional[int] = None
        self._heartbeat_count: int = 0
        self._consecutive_failures: int = 0
        self._last_lease_expires_at: Optional[str] = None
        self._watchdog_terminated: bool = False
        self._watchdog_termination_status: Optional[str] = None
        self._watchdog_termination_evidence: Optional[Dict[str, Any]] = None
        self._containment_failure: bool = False
        self._containment_failure_reason: Optional[str] = None

    @property
    def ownership_lost(self) -> bool:
        return self.ownership_lost_event.is_set()

    @property
    def loss_reason(self) -> Optional[str]:
        with self._lock:
            return self._loss_reason

    @property
    def loss_status_code(self) -> Optional[int]:
        with self._lock:
            return self._loss_status_code

    @property
    def heartbeat_count(self) -> int:
        with self._lock:
            return self._heartbeat_count

    @property
    def last_lease_expires_at(self) -> Optional[str]:
        with self._lock:
            return self._last_lease_expires_at

    @property
    def watchdog_terminated(self) -> bool:
        with self._lock:
            return self._watchdog_terminated

    @property
    def watchdog_termination_status(self) -> Optional[str]:
        with self._lock:
            return self._watchdog_termination_status

    @property
    def watchdog_termination_evidence(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            return dict(self._watchdog_termination_evidence) if self._watchdog_termination_evidence else None

    @property
    def containment_failure(self) -> bool:
        with self._lock:
            return self._containment_failure

    @property
    def containment_failure_reason(self) -> Optional[str]:
        with self._lock:
            return self._containment_failure_reason

    def register_process(self, proc: subprocess.Popen) -> None:
        """Registra subprocesso filho (ex.: ffmpeg) para encerramento seguro em caso de perda de lease."""
        with self._lock:
            self._tracked_processes.append(proc)
        if self.ownership_lost_event.is_set():
            self._terminate_local_execution("ownership_already_lost")

    def attach_watchdog_job_object(self, job_object: Any) -> None:
        """Vincula um WindowsJobObject (Watchdog Task 2/5) para terminação atômica da árvore de processos."""
        with self._lock:
            self._watchdog_job_object = job_object
        if self.ownership_lost_event.is_set():
            self._terminate_local_execution("ownership_already_lost")

    def start(self) -> None:
        """Inicia a thread dedicada de heartbeat."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self.stop_event.clear()
            self._thread = threading.Thread(
                target=self._run_loop,
                name=f"heartbeat-{self.job_id[:8]}",
                daemon=True,
            )
            self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        """Para a thread de heartbeat de forma limpa."""
        self.stop_event.set()
        t = self._thread
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=timeout)

    def send_once(self) -> bool:
        """Envia um único heartbeat ao Cloud Hub e avalia conflito de fencing/lease."""
        if self.ownership_lost_event.is_set() or self.stop_event.is_set():
            return False

        url = f"{self.cloud_hub_url}/worker/heartbeat/{self.job_id}"
        payload = {
            "job_id": self.job_id,
            "attempt_id": self.attempt_id,
            "fencing_token": self.fencing_token,
        }
        try:
            res = self._http_post(
                url,
                json=payload,
                headers=self.headers,
                timeout=self.request_timeout,
            )
        except Exception as exc:
            with self._lock:
                self._consecutive_failures += 1
                fails = self._consecutive_failures
            if fails >= self.max_consecutive_failures:
                self._trigger_ownership_loss(
                    reason=f"Heartbeat falhou {fails}x consecutivas: {exc}",
                    status_code=None,
                )
            return False

        status_code = getattr(res, "status_code", 500)
        if status_code == 200:
            lease_exp = None
            try:
                data = res.json()
                if isinstance(data, dict):
                    lease_exp = data.get("lease_expires_at")
            except Exception:
                pass
            with self._lock:
                self._heartbeat_count += 1
                self._consecutive_failures = 0
                if lease_exp:
                    self._last_lease_expires_at = str(lease_exp)
            return True

        if status_code in {401, 403, 404, 409}:
            detail = ""
            try:
                body = res.json()
                detail = body.get("detail", str(body)) if isinstance(body, dict) else str(body)
            except Exception:
                detail = getattr(res, "text", "") or ""
            self._trigger_ownership_loss(
                reason=f"Heartbeat rejeitado (HTTP {status_code}): {detail}",
                status_code=status_code,
            )
            return False

        # Erros transitórios 5xx
        with self._lock:
            self._consecutive_failures += 1
            fails = self._consecutive_failures
        if fails >= self.max_consecutive_failures:
            self._trigger_ownership_loss(
                reason=f"Heartbeat retornou HTTP {status_code} por {fails}x consecutivas",
                status_code=status_code,
            )
        return False

    def _reconcile_unconfirmed_terminations(self) -> None:
        """Reconcilia pendências de contenção inconclusiva no Win32Api associado."""
        with self._lock:
            job_obj = self._watchdog_job_object
        if job_obj is None:
            return
        targets = [job_obj, getattr(job_obj, "_api", None)]
        for target in targets:
            if target is None:
                continue
            if hasattr(target, "get_unconfirmed_terminations") and hasattr(
                target, "reconcile_unconfirmed_termination"
            ):
                try:
                    pending = target.get_unconfirmed_terminations()
                    for pid in list(pending.keys()):
                        target.reconcile_unconfirmed_termination(pid, timeout_ms=200)
                except Exception:
                    pass

    def _run_loop(self) -> None:
        while not self.stop_event.is_set() and not self.ownership_lost_event.is_set():
            # Espera pelo intervalo, acordando imediatamente se stop_event for sinalizado
            if self.stop_event.wait(timeout=self.interval_seconds):
                break
            if self.stop_event.is_set() or self.ownership_lost_event.is_set():
                break
            self.send_once()
            self._reconcile_unconfirmed_terminations()

    def _trigger_ownership_loss(self, *, reason: str, status_code: Optional[int]) -> None:
        already_lost = self.ownership_lost_event.is_set()
        with self._lock:
            if self._loss_reason is None:
                self._loss_reason = reason
                self._loss_status_code = status_code
        self.ownership_lost_event.set()
        self.stop_event.set()
        if not already_lost:
            self._terminate_local_execution(reason)

    def _terminate_local_execution(self, reason: str) -> None:
        """
        Encerra com segurança a execução local quando a propriedade do job é perdida:
        1. Se houver WindowsJobObject (Watchdog Tasks 1–6) anexado, termina a árvore inteira.
        2. Encerra quaisquer subprocessos filhos rastreados.
        3. Invoca callback on_ownership_lost, se fornecido.
        """
        with self._lock:
            job_obj = self._watchdog_job_object
            procs = list(self._tracked_processes)

        if job_obj is not None:
            termination_confirmed = False
            termination_status = TERMINATION_REQUESTED
            evidence: Optional[Dict[str, Any]] = None
            failure_reason: Optional[str] = None
            try:
                term_ret = None
                if hasattr(job_obj, "terminate"):
                    term_ret = job_obj.terminate(exit_code=1)

                last_ev = getattr(job_obj, "last_termination_evidence", None)
                if isinstance(last_ev, dict):
                    evidence = dict(last_ev)
                    final_status = str(last_ev.get("final_status") or "")
                    if term_ret is True and final_status == PROCESS_TREE_TERMINATED:
                        termination_confirmed = True
                        termination_status = PROCESS_TREE_TERMINATED
                    else:
                        termination_confirmed = False
                        termination_status = final_status or PROCESS_TREE_TERMINATION_INCONCLUSIVE
                        failure_reason = str(
                            last_ev.get("reason")
                            or f"Evidência de terminação inconclusiva ou recusada (status={termination_status}, retorno={term_ret})."
                        )
                else:
                    termination_confirmed = False
                    termination_status = PROCESS_TREE_TERMINATION_INCONCLUSIVE
                    failure_reason = (
                        f"Terminação sem evidência comprobatória (retorno={term_ret}, "
                        f"last_termination_evidence indisponível)."
                    )
                    evidence = {
                        "termination_requested": True,
                        "termination_accepted": bool(term_ret is True),
                        "phases": [
                            TERMINATION_REQUESTED,
                            *(
                                [TERMINATION_ACCEPTED]
                                if term_ret is True
                                else []
                            ),
                            PROCESS_TREE_TERMINATION_INCONCLUSIVE,
                        ],
                        "final_status": PROCESS_TREE_TERMINATION_INCONCLUSIVE,
                        "reason": failure_reason,
                    }
            except Exception as exc:
                termination_confirmed = False
                termination_status = PROCESS_TREE_TERMINATION_INCONCLUSIVE
                failure_reason = f"Exceção na API Win32/Watchdog durante terminação: {exc}"
                evidence = {
                    "termination_requested": True,
                    "termination_accepted": False,
                    "phases": [
                        TERMINATION_REQUESTED,
                        PROCESS_TREE_TERMINATION_INCONCLUSIVE,
                    ],
                    "final_status": PROCESS_TREE_TERMINATION_INCONCLUSIVE,
                    "reason": failure_reason,
                }
            finally:
                if hasattr(job_obj, "close"):
                    try:
                        job_obj.close()
                    except Exception:
                        pass

            with self._lock:
                self._watchdog_terminated = termination_confirmed
                self._watchdog_termination_status = termination_status
                self._watchdog_termination_evidence = evidence
                if not termination_confirmed:
                    self._containment_failure = True
                    self._containment_failure_reason = failure_reason

            if not termination_confirmed:
                logger.error(
                    "[CONTAINMENT FAILURE] job_id=%s attempt_id=%s status=%s reason=%s",
                    self.job_id,
                    self.attempt_id,
                    termination_status,
                    failure_reason,
                )

        for proc in procs:
            try:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=2.0)
                    except Exception:
                        proc.kill()
            except Exception:
                pass

        if self._on_ownership_lost is not None:
            try:
                self._on_ownership_lost(reason)
            except Exception:
                pass
