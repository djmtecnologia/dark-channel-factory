import ctypes
import subprocess
import sys
import unittest
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from desktop_worker.render_job_guard import (
    UnconfirmedTerminationReconciler,
    Win32Api,
)

CREATE_SUSPENDED = 0x00000004
WAIT_TIMEOUT = 0x00000102

STILL_ACTIVE = 259


@pytest.mark.skipif(sys.platform != "win32", reason="Requer Windows Win32 API real")
class TestReconcilerShutdownWindowsIntegration(unittest.TestCase):
    def test_shutdown_inconclusive_containment_and_recovery_real_process(self) -> None:
        api = Win32Api()
        reconciler = UnconfirmedTerminationReconciler(
            retry_interval_seconds=0.05,
            reconcile_timeout_ms=50,
            max_shutdown_attempts=2,
        )

        # 1. Cria um processo filho real suspenso
        proc = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            creationflags=CREATE_SUSPENDED,
        )
        pid = proc.pid
        h_process = proc._handle.Detach()
        self.assertTrue(bool(h_process))
        h_thread = None

        orig_terminate = api.terminate_process
        orig_wait = api.wait_for_single_object
        orig_close_handle = api.close_handle
        orig_resume_thread = api.resume_thread

        close_calls = []
        resume_calls = []

        def tracked_close(handle: int) -> bool:
            close_calls.append(handle)
            return orig_close_handle(handle)

        def tracked_resume(handle: int) -> int:
            resume_calls.append(handle)
            return orig_resume_thread(handle)

        api.close_handle = tracked_close  # type: ignore[method-assign]
        api.resume_thread = tracked_resume  # type: ignore[method-assign]

        try:
            # 2 e 3. Simula falha de TerminateProcess e WaitForSingleObject -> WAIT_TIMEOUT
            api.terminate_process = lambda _h, _code=1: False  # type: ignore[method-assign]
            api.wait_for_single_object = lambda _h, _ms=0: WAIT_TIMEOUT  # type: ignore[method-assign]

            api._unconfirmed_terminations[pid] = {
                "hProcess": h_process,
                "hThread": 0,
                "hJob": 0,
                "process_terminated": False,
            }
            adopted = reconciler.adopt(api)
            self.assertTrue(adopted)

            # 4. Executa o shutdown do reconciliador
            shutdown_res = reconciler.shutdown(timeout=1.0, max_attempts=2)

            # 5. Verifica se o processo continua vivo via GetExitCodeProcess real
            exit_code = ctypes.c_ulong(0)
            ok_exit = ctypes.windll.kernel32.GetExitCodeProcess(
                ctypes.c_void_p(h_process), ctypes.byref(exit_code)
            )
            self.assertTrue(bool(ok_exit))
            self.assertEqual(exit_code.value, STILL_ACTIVE)

            # 6. Verifica se os handles necessários foram preservados
            pending = api.get_unconfirmed_terminations()
            self.assertIn(pid, pending)
            self.assertTrue(shutdown_res["handles_preserved"])
            self.assertEqual(close_calls, [])

            # 7. Verifica o estado operacional retornado
            self.assertFalse(shutdown_res["clean"])
            self.assertFalse(shutdown_res["success"])
            self.assertTrue(shutdown_res["operational_failure"])
            self.assertEqual(
                shutdown_res["containment_status"],
                "PROCESS_TREE_TERMINATION_INCONCLUSIVE",
            )
            self.assertIn(pid, shutdown_res["inconclusive_containment_pids"])
            self.assertTrue(reconciler.get_operational_state()["operational_failure"])

            # 8. Executa a estratégia de recuperação e comprova o encerramento real
            api.terminate_process = orig_terminate  # type: ignore[method-assign]
            api.wait_for_single_object = orig_wait  # type: ignore[method-assign]

            recovery_res = reconciler.reconcile_once()
            self.assertIn(pid, recovery_res["reconciled_pids"])
            self.assertEqual(api.get_unconfirmed_terminations(), {})
            self.assertFalse(reconciler.get_operational_state()["operational_failure"])

            # 9. Confirma ausência de double-close e nenhuma chamada indevida de ResumeThread
            self.assertEqual(len(close_calls), len(set(close_calls)))
            self.assertIn(h_process, close_calls)
            self.assertEqual(resume_calls, [])
        finally:
            # Garantia defensiva de limpeza caso alguma asserção falhe antes da recuperação
            if pid in api.get_unconfirmed_terminations():
                api.terminate_process = orig_terminate  # type: ignore[method-assign]
                api.wait_for_single_object = orig_wait  # type: ignore[method-assign]
                reconciler.reconcile_once()
