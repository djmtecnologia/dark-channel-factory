"""Windows integration tests for Job Object Process Manager.

Uses only a harmless Python sleep process. Skipped automatically on non-Windows.
"""

from __future__ import annotations

import sys

import pytest

from desktop_worker.watchdog.job_object import (
    JobObjectProcessManager,
    LauncherState,
    TerminationStatus,
)

pytestmark = pytest.mark.skipif(
    sys.platform != "win32",
    reason="Windows-only integration test (requires Win32 Job Objects).",
)


def test_windows_job_object_lifecycle_integration():
    mgr = JobObjectProcessManager()
    cmd = f'"{sys.executable}" -c "import time; time.sleep(30)"'

    res = mgr.launch(cmd)
    assert res.ok is True, f"Launch failed: {res.error}"
    assert res.process is not None

    proc = res.process
    try:
        assert proc.state == LauncherState.RUNNING
        assert proc.pid > 0
        assert proc.verify_identity() is True

        acct, acct_err = proc.query_basic_accounting()
        assert acct_err is None
        assert acct is not None
        assert acct.active_processes >= 1

        pid_list = proc.query_process_id_list()
        assert pid_list.ok is True
        assert pid_list.truncated is False
        assert proc.pid in pid_list.pids

        term = proc.terminate_job(timeout_ms=5000, poll_interval_ms=50)
        assert term.status == TerminationStatus.TREE_TERMINATED, term.reason
        assert term.active_processes == 0
        assert term.pids == []
        assert proc.state == LauncherState.TERMINATED
    finally:
        proc.close()
        assert proc.is_closed is True


def test_windows_real_suspended_process_inconclusive_termination_and_auto_recovery_integration():
    """Real Windows suspended process: simulate TerminateProcess failure + WAIT_TIMEOUT,
    verify handle preservation, restore API, and prove automatic recovery without manual reconcile_once().
    """
    import time
    from desktop_worker.render_job_guard import UnconfirmedTerminationReconciler
    from desktop_worker.watchdog.job_object import JobObjectProcessManager, WAIT_TIMEOUT, Win32Api

    api = Win32Api()
    real_create = api.create_process_suspended
    real_terminate = api.terminate_process
    real_wait = api.wait_for_single_object
    real_close = api.close_handle
    real_resume = api.resume_thread

    captured = {}
    closed_handles = []
    resume_calls = []

    def spy_create(*args, **kwargs):
        info = real_create(*args, **kwargs)
        if info is not None:
            captured["hProcess"] = int(info.hProcess)
            captured["hThread"] = int(info.hThread)
            captured["pid"] = int(info.dwProcessId)
        return info

    def spy_close(handle):
        closed_handles.append(int(handle))
        return real_close(handle)

    def spy_resume(handle):
        resume_calls.append(int(handle))
        return real_resume(handle)

    api.create_process_suspended = spy_create
    api.close_handle = spy_close
    api.resume_thread = spy_resume
    api.assign_process_to_job_object = lambda _j, _p: False
    api.terminate_process = lambda _h, _code=1: False
    api.wait_for_single_object = lambda _h, _ms=0: WAIT_TIMEOUT

    reconciler = UnconfirmedTerminationReconciler(
        retry_interval_seconds=0.1,
        reconcile_timeout_ms=500,
    )
    try:
        mgr = JobObjectProcessManager(api=api)
        cmd = f'"{sys.executable}" -c "import time; time.sleep(30)"'
        res = mgr.launch(cmd)
        assert res.ok is False, "Launch should fail when AssignProcessToJobObject fails"

        h_process = captured["hProcess"]
        h_thread = captured["hThread"]
        pid = captured["pid"]
        assert h_process > 0
        assert h_thread > 0
        assert pid > 0

        assert h_process not in closed_handles, "hProcess must be preserved on inconclusive termination"
        assert h_thread not in closed_handles, "hThread must be preserved on inconclusive termination"
        assert pid in api.get_unconfirmed_terminations()

        # Transfer ownership to reconciler and restore real Win32 APIs
        assert reconciler.adopt(api) is True
        api.terminate_process = real_terminate
        api.wait_for_single_object = real_wait

        # Wait for automatic background recovery without calling reconcile_once() manually
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if not api.get_unconfirmed_terminations() and not reconciler.get_pending_pids():
                break
            time.sleep(0.05)

        assert api.get_unconfirmed_terminations() == {}
        assert reconciler.get_pending_pids() == []
        assert closed_handles.count(h_process) == 1
        assert closed_handles.count(h_thread) == 1
        assert resume_calls == []
    finally:
        reconciler.shutdown(timeout=2.0)


def test_windows_job_object_process_tree_termination_integration(tmp_path):
    """Verify TerminateJobObject terminates both parent and child processes."""
    import ctypes
    from ctypes import wintypes
    import time

    from desktop_worker.watchdog.job_object import WAIT_OBJECT_0

    SYNCHRONIZE = 0x00100000
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    child_pid_file = tmp_path / "child_pid.txt"
    parent_script = (
        "import subprocess, sys, time; "
        f"p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']); "
        f"open(r'{child_pid_file}', 'w').write(str(p.pid)); "
        "time.sleep(30)"
    )
    cmd = f'"{sys.executable}" -c "{parent_script}"'

    mgr = JobObjectProcessManager()
    res = mgr.launch(cmd)
    assert res.ok is True, f"Launch failed: {res.error}"
    assert res.process is not None

    proc = res.process
    try:
        # Wait for child process to spawn and register in the Job Object
        deadline = time.monotonic() + 5.0
        child_pid = None
        while time.monotonic() < deadline:
            if child_pid_file.exists():
                content = child_pid_file.read_text().strip()
                if content.isdigit():
                    child_pid = int(content)
                    acct, _ = proc.query_basic_accounting()
                    if acct and acct.active_processes >= 2:
                        break
            time.sleep(0.05)

        assert child_pid is not None, "Child process did not start in time."
        pid_list = proc.query_process_id_list()
        assert pid_list.ok is True
        assert proc.pid in pid_list.pids
        assert child_pid in pid_list.pids

        # Obtain a SYNCHRONIZE handle for the child process before termination
        # so we can wait on it reliably even after TerminateJobObject.
        child_handle = kernel32.OpenProcess(SYNCHRONIZE, False, child_pid)
        assert child_handle, f"OpenProcess failed for child PID {child_pid}: {ctypes.get_last_error()}"

        try:
            term = proc.terminate_job(timeout_ms=5000, poll_interval_ms=50)
            assert term.status == TerminationStatus.TREE_TERMINATED, term.reason
            assert term.active_processes == 0
            assert term.pids == []

            # Confirm parent termination via its existing process_handle
            parent_handle = proc.identity.process_handle
            assert parent_handle is not None
            parent_wait = kernel32.WaitForSingleObject(wintypes.HANDLE(parent_handle), 5000)
            assert parent_wait == WAIT_OBJECT_0, f"Parent process did not signal termination (wait={parent_wait})"

            # Confirm child termination via its SYNCHRONIZE handle
            child_wait = kernel32.WaitForSingleObject(child_handle, 5000)
            assert child_wait == WAIT_OBJECT_0, f"Child process did not signal termination (wait={child_wait})"
        finally:
            closed = kernel32.CloseHandle(child_handle)
            assert closed, (
                f"CloseHandle failed for child PID {child_pid}: "
                f"{ctypes.get_last_error()}"
            )
    finally:
        proc.close()
        assert proc.is_closed is True

