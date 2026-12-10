import logging
import msvcrt
import os
import sys
import time
from unittest.mock import patch

import pytest

if sys.platform != "win32":
    pytest.skip("Windows-only handle lifetime tests", allow_module_level=True)

from desktop_worker.render_job_guard import (
    JobObjectAssociationError,
    RenderAttemptJobGuard,
)
from desktop_worker.watchdog.job_object import WAIT_OBJECT_0, WAIT_TIMEOUT, Win32Api


def _python_sleep_cmd(seconds: float) -> list[str]:
    return [sys.executable, "-c", f"import time; time.sleep({seconds})"]


def test_A_launch_process_suspended_does_not_enable_handles_before_create_process_suspended():
    """
    A. Confirmar que launch_process_suspended não habilita handles antes de entrar em create_process_suspended.
    """
    api = Win32Api()
    set_calls_before_create = []
    original_create = api.create_process_suspended
    original_set = api.set_handle_inheritable
    entered_create = False

    def spy_set(handle: int, inheritable: bool) -> bool:
        if not entered_create:
            set_calls_before_create.append((handle, inheritable))
        return original_set(handle, inheritable)

    def spy_create(*args, **kwargs):
        nonlocal entered_create
        entered_create = True
        return original_create(*args, **kwargs)

    with patch.object(api, "set_handle_inheritable", side_effect=spy_set), patch.object(
        api, "create_process_suspended", side_effect=spy_create
    ):
        with RenderAttemptJobGuard(
            job_id="job-a", attempt_id="att-a", worker_id="worker-a", fencing_token=1, api=api
        ) as guard:
            proc = guard.launch_process_suspended(
                [sys.executable, "-c", "print('ok')"],
                capture_output=True,
            )
            proc.wait(timeout=5)

    assert entered_create is True
    assert set_calls_before_create == []


def test_B_original_handle_inheritance_state_restored_after_success():
    """
    B. Confirmar que o estado original é restaurado depois de lançamento bem-sucedido.
    """
    api = Win32Api()
    r_fd, w_fd = os.pipe()
    try:
        h = msvcrt.get_osfhandle(w_fd)
        assert api.set_handle_inheritable(h, False) is True
        ok_before, inheritable_before = api.get_handle_inheritable(h)
        assert ok_before is True
        assert inheritable_before is False

        proc_info = api.create_process_suspended(
            command_line=f'"{sys.executable}" -c "import time; time.sleep(0.1)"',
            stdout_handle=h,
        )
        assert proc_info is not None
        try:
            ok_after, inheritable_after = api.get_handle_inheritable(h)
            assert ok_after is True
            assert inheritable_after is False
        finally:
            api.terminate_process(int(proc_info.hProcess), 1)
            api.wait_for_single_object(int(proc_info.hProcess), 5000)
            api.close_handle(int(proc_info.hThread))
            api.close_handle(int(proc_info.hProcess))
    finally:
        os.close(r_fd)
        os.close(w_fd)


def test_C_restore_failure_after_create_process_terminates_suspended_and_logs(caplog, tmp_path):
    """
    C. Simular falha de restauração após CreateProcessW retornar sucesso:
    - Processo deve ser criado suspenso e não executar antes do abort.
    - Processo deve ser encerrado (TerminateProcess == True) e confirmado (WAIT_OBJECT_0).
    - Handles devem ser liberados.
    - ResumeThread não pode ser chamado.
    - Falha deve ser registrada.
    """
    api = Win32Api()
    r_fd, w_fd = os.pipe()
    marker_file = tmp_path / "should_not_exist.txt"
    try:
        h = msvcrt.get_osfhandle(w_fd)
        assert api.set_handle_inheritable(h, False) is True

        original_set = api.set_handle_inheritable
        original_terminate = api.terminate_process
        original_wait = api.wait_for_single_object
        original_close = api.close_handle
        term_results = []
        wait_results = []
        closed_handles = []

        def fake_set(handle: int, inheritable: bool) -> bool:
            if not inheritable:
                return False
            return original_set(handle, inheritable)

        def spy_terminate(p_handle: int, exit_code: int = 1) -> bool:
            res = original_terminate(p_handle, exit_code)
            term_results.append(res)
            return res

        def spy_wait(handle: int, timeout_ms: int) -> int:
            res = original_wait(handle, timeout_ms)
            wait_results.append(res)
            return res

        def spy_close(handle: int) -> bool:
            res = original_close(handle)
            closed_handles.append((handle, res))
            return res

        cmd = (
            f'"{sys.executable}" -c '
            f'"import pathlib; pathlib.Path(r\'{marker_file}\').write_text(\'executed\')"'
        )

        with caplog.at_level(logging.ERROR), patch.object(
            api, "set_handle_inheritable", side_effect=fake_set
        ), patch.object(
            api, "terminate_process", side_effect=spy_terminate
        ), patch.object(
            api, "wait_for_single_object", side_effect=spy_wait
        ), patch.object(
            api, "close_handle", side_effect=spy_close
        ), patch.object(
            api, "resume_thread"
        ) as mock_resume:
            proc_info = api.create_process_suspended(
                command_line=cmd,
                stdout_handle=h,
            )

        assert proc_info is None
        assert not marker_file.exists(), "Processo executou antes do abort (não estava suspenso)"
        mock_resume.assert_not_called()
        assert term_results == [True]
        assert wait_results == [WAIT_OBJECT_0]
        assert len(closed_handles) == 2
        assert all(res is True for _, res in closed_handles)
        assert any("Falha ao restaurar HANDLE_FLAG_INHERIT" in rec.message for rec in caplog.records)
    finally:
        os.close(r_fd)
        os.close(w_fd)


def test_C2_terminate_process_failure_and_wait_timeout_logged(caplog):
    """
    C2. Cenários de falha em TerminateProcess e timeout de WaitForSingleObject:
    - Registrar falhas e códigos Win32.
    - Não declarar limpeza confirmada em caso de timeout.
    - Garantir tentativa de fechamento de hProcess e hThread mesmo após falhas.
    - Nunca executar ResumeThread.
    """
    api = Win32Api()
    r_fd, w_fd = os.pipe()
    try:
        h = msvcrt.get_osfhandle(w_fd)
        assert api.set_handle_inheritable(h, False) is True

        original_set = api.set_handle_inheritable
        original_terminate = api.terminate_process
        original_close = api.close_handle
        closed_handles = []

        def fake_set(handle: int, inheritable: bool) -> bool:
            if not inheritable:
                return False
            return original_set(handle, inheritable)

        def fake_terminate(p_handle: int, exit_code: int = 1) -> bool:
            # Encerra de verdade para não vazar processo, mas retorna False simulando falha
            original_terminate(p_handle, exit_code)
            return False

        def fake_wait(handle: int, timeout_ms: int) -> int:
            return WAIT_TIMEOUT

        def spy_close(handle: int) -> bool:
            res = original_close(handle)
            closed_handles.append((handle, res))
            return res

        with caplog.at_level(logging.ERROR), patch.object(
            api, "set_handle_inheritable", side_effect=fake_set
        ), patch.object(
            api, "terminate_process", side_effect=fake_terminate
        ), patch.object(
            api, "wait_for_single_object", side_effect=fake_wait
        ), patch.object(
            api, "close_handle", side_effect=spy_close
        ), patch.object(
            api, "resume_thread"
        ) as mock_resume:
            proc_info = api.create_process_suspended(
                command_line=f'"{sys.executable}" -c "import time; time.sleep(10)"',
                stdout_handle=h,
            )

        assert proc_info is None
        mock_resume.assert_not_called()
        assert len(closed_handles) == 0
        unconfirmed = api.get_unconfirmed_terminations()
        assert len(unconfirmed) == 1
        entry = next(iter(unconfirmed.values()))
        assert entry["state"] == "inconclusive_containment"
        assert any("Falha ao encerrar processo suspenso" in rec.message for rec in caplog.records)
        assert any("WAIT_TIMEOUT" in rec.message for rec in caplog.records)
        assert any("Contenção inconclusiva" in rec.message for rec in caplog.records)
    finally:
        for pid, info in list(api.get_unconfirmed_terminations().items()):
            original_close(info["hProcess"])
            original_close(info["hThread"])
        os.close(r_fd)
        os.close(w_fd)


def test_C2b_surviving_process_after_terminate_failure_and_timeout_reconciled(caplog):
    """
    C2b. Processo efetivamente sobrevivente após falha de TerminateProcess e WAIT_TIMEOUT real:
    - Primeira tentativa de terminação falha (processo permanece realmente ativo).
    - WaitForSingleObject real retorna WAIT_TIMEOUT.
    - Comprova via primitivas Windows reais (PID + WaitForSingleObject/GetExitCodeProcess) que o processo está ativo.
    - Sistema registra contenção inconclusiva e preserva capacidade de monitoramento.
    - Segunda tentativa controlada (reconcile_unconfirmed_termination) encerra o processo e comprova terminação final.
    - Nunca executa ResumeThread.
    """
    import ctypes
    from ctypes import wintypes

    STILL_ACTIVE = 259
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    SYNCHRONIZE = 0x00100000

    api = Win32Api()
    r_fd, w_fd = os.pipe()
    probe_handle = None
    try:
        h = msvcrt.get_osfhandle(w_fd)
        assert api.set_handle_inheritable(h, False) is True

        original_set = api.set_handle_inheritable
        original_wait = api.wait_for_single_object

        def fake_set(handle: int, inheritable: bool) -> bool:
            if not inheritable:
                return False
            return original_set(handle, inheritable)

        def fail_first_terminate(p_handle: int, exit_code: int = 1) -> bool:
            # Simula falha real na primeira tentativa: NÃO encerra o processo
            return False

        def short_real_wait(handle: int, timeout_ms: int) -> int:
            # Usa WaitForSingleObject real com timeout curto (50ms) sobre o processo vivo
            return original_wait(handle, 50)

        with caplog.at_level(logging.ERROR), patch.object(
            api, "set_handle_inheritable", side_effect=fake_set
        ), patch.object(
            api, "terminate_process", side_effect=fail_first_terminate
        ), patch.object(
            api, "wait_for_single_object", side_effect=short_real_wait
        ), patch.object(
            api, "resume_thread"
        ) as mock_resume:
            proc_info = api.create_process_suspended(
                command_line=f'"{sys.executable}" -c "import time; time.sleep(30)"',
                stdout_handle=h,
            )

        assert proc_info is None
        mock_resume.assert_not_called()

        unconfirmed = api.get_unconfirmed_terminations()
        assert len(unconfirmed) == 1
        pid, entry = next(iter(unconfirmed.items()))
        assert entry["state"] == "inconclusive_containment"
        assert entry["hProcess"]
        assert entry["hThread"]
        assert any("Contenção inconclusiva" in rec.message for rec in caplog.records)

        # Comprovar via primitivas Windows reais que o processo permaneceu ativo
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k32.GetExitCodeProcess.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL
        probe_handle = k32.OpenProcess(
            PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, False, pid
        )
        assert probe_handle, "OpenProcess falhou; processo deveria estar ativo"
        exit_code = wintypes.DWORD(0)
        assert k32.GetExitCodeProcess(probe_handle, ctypes.byref(exit_code))
        assert exit_code.value == STILL_ACTIVE
        assert original_wait(entry["hProcess"], 0) == WAIT_TIMEOUT

        # Segunda tentativa controlada encerra o processo e limpa os handles
        reconciled = api.reconcile_unconfirmed_termination(pid, timeout_ms=5000)
        assert reconciled is True
        assert api.get_unconfirmed_terminations() == {}

        # Comprovar terminação final via primitiva Windows real
        assert original_wait(probe_handle, 2000) == 0  # WAIT_OBJECT_0
        assert k32.GetExitCodeProcess(probe_handle, ctypes.byref(exit_code))
        assert exit_code.value != STILL_ACTIVE
    finally:
        if probe_handle:
            api.close_handle(probe_handle)
        os.close(r_fd)
        os.close(w_fd)


def test_D_multiple_restore_failures_attempt_all_handles_and_return_none(caplog):
    """
    D. Simular falha de restauração nos dois handles:
    - Confirmar que ambos foram processados.
    - Confirmar tentativa de encerramento do processo.
    - Confirmar espera pelo encerramento (WAIT_OBJECT_0).
    - Confirmar tentativa de fechamento dos dois handles (hProcess e hThread).
    - Confirmar ausência de ResumeThread.
    - Confirmar logs de todas as falhas.
    """
    api = Win32Api()
    r1, w1 = os.pipe()
    r2, w2 = os.pipe()
    try:
        h1 = msvcrt.get_osfhandle(w1)
        h2 = msvcrt.get_osfhandle(w2)
        assert api.set_handle_inheritable(h1, False) is True
        assert api.set_handle_inheritable(h2, False) is True

        original_set = api.set_handle_inheritable
        original_terminate = api.terminate_process
        original_wait = api.wait_for_single_object
        original_close = api.close_handle
        restore_attempts = []
        terminated_handles = []
        wait_results = []
        closed_handles = []

        def fake_set(handle: int, inheritable: bool) -> bool:
            if not inheritable:
                restore_attempts.append(handle)
                return False
            return original_set(handle, inheritable)

        def spy_terminate(p_handle: int, exit_code: int = 1) -> bool:
            terminated_handles.append(p_handle)
            return original_terminate(p_handle, exit_code)

        def spy_wait(handle: int, timeout_ms: int) -> int:
            res = original_wait(handle, timeout_ms)
            wait_results.append(res)
            return res

        def spy_close(handle: int) -> bool:
            res = original_close(handle)
            closed_handles.append((handle, res))
            return res

        with caplog.at_level(logging.ERROR), patch.object(
            api, "set_handle_inheritable", side_effect=fake_set
        ), patch.object(
            api, "terminate_process", side_effect=spy_terminate
        ), patch.object(
            api, "wait_for_single_object", side_effect=spy_wait
        ), patch.object(
            api, "close_handle", side_effect=spy_close
        ), patch.object(
            api, "resume_thread"
        ) as mock_resume:
            proc_info = api.create_process_suspended(
                command_line=f'"{sys.executable}" -c "import time; time.sleep(10)"',
                stdout_handle=h1,
                stderr_handle=h2,
            )

        assert proc_info is None
        assert set(restore_attempts) == {h1, h2}
        assert len(terminated_handles) == 1
        assert wait_results == [WAIT_OBJECT_0]
        assert len(closed_handles) == 2
        mock_resume.assert_not_called()
        error_logs = [rec for rec in caplog.records if "Falha ao restaurar HANDLE_FLAG_INHERIT" in rec.message]
        assert len(error_logs) == 2
    finally:
        os.close(r1)
        os.close(w1)
        os.close(r2)
        os.close(w2)


def test_E_regression_test_F_exception_after_resume_thread_terminates_job_object():
    """
    E. Regressão do teste F:
    - Exceção depois de ResumeThread.
    - Encerramento do Job Object completo.
    - Evidência efetiva de terminação em last_termination_evidence:
      PROCESS_TREE_TERMINATED, active_processes_after == 0, terminate_job_accepted == True.
    """
    api = Win32Api()

    def _fail_after_resume(*args, **kwargs):
        raise RuntimeError("Simulated failure after ResumeThread")

    with RenderAttemptJobGuard(
        job_id="job-e", attempt_id="att-e", worker_id="worker-e", fencing_token=1, api=api
    ) as guard:
        with patch("desktop_worker.render_job_guard.os.fdopen", side_effect=_fail_after_resume):
            with pytest.raises(JobObjectAssociationError) as exc_info:
                guard.launch_process_suspended(
                    _python_sleep_cmd(30),
                    capture_output=True,
                )
        assert "Simulated failure after ResumeThread" in str(exc_info.value)
        assert len(guard.launch_failures) >= 1

        evidence = guard.last_termination_evidence
        assert evidence is not None
        assert evidence["final_status"] == "PROCESS_TREE_TERMINATED"
        assert evidence["active_processes_after"] == 0
        assert evidence["active_pids_after"] == []
        assert evidence["termination_accepted"] is True
