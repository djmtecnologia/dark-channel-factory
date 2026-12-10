"""Testes reais de Windows para restauração de herança de handles e cleanup pós-ResumeThread.

Cobre os cenários obrigatórios A-F do Prompt 3 (Correção Residual):
A. Estado original não herdável -> restaurado para não herdável.
B. Estado original herdável -> restaurado para herdável.
C. Falha de CreateProcessW -> estados originais restaurados.
D. Falha de UpdateProcThreadAttribute -> estados originais restaurados.
E. Falha no segundo handle -> primeiro handle também restaurado.
F. Exceção após ResumeThread -> encerramento de toda a árvore (pai + descendente) pelo Job Object.
"""

from __future__ import annotations

import msvcrt
import os
import sys
import time
from pathlib import Path
from unittest.mock import patch

import pytest

from desktop_worker.render_job_guard import (
    JobObjectAssociationError,
    RenderAttemptJobGuard,
    TerminationEvidenceStatus,
)
from desktop_worker.watchdog.job_object import Win32Api

pytestmark = pytest.mark.skipif(
    sys.platform != "win32",
    reason="Testes de primitivas reais Win32 aplicáveis apenas no Windows.",
)


def _close_fds(*fds: int) -> None:
    for fd in fds:
        try:
            os.close(fd)
        except OSError:
            pass


def _cleanup_suspended_proc(api: Win32Api, proc_info) -> None:
    if proc_info is None:
        return
    if proc_info.hProcess:
        api.terminate_process(int(proc_info.hProcess), 1)
        api.wait_for_single_object(int(proc_info.hProcess), 2000)
        api.close_handle(int(proc_info.hProcess))
    if proc_info.hThread:
        api.close_handle(int(proc_info.hThread))


def test_handle_inheritance_restored_when_originally_non_inheritable():
    """A. Handle originalmente não herdável deve ser restaurado para não herdável após lançamento."""
    api = Win32Api()
    r_fd, w_fd = os.pipe()
    try:
        h_write = msvcrt.get_osfhandle(w_fd)
        assert api.set_handle_inheritable(h_write, False)
        ok, inheritable = api.get_handle_inheritable(h_write)
        assert ok is True
        assert inheritable is False

        proc_info = api.create_process_suspended(
            command_line=f'"{sys.executable}" -c "import time; time.sleep(0.1)"',
            stdout_handle=h_write,
        )
        assert proc_info is not None
        try:
            ok_after, inheritable_after = api.get_handle_inheritable(h_write)
            assert ok_after is True
            assert inheritable_after is False
        finally:
            _cleanup_suspended_proc(api, proc_info)
    finally:
        _close_fds(r_fd, w_fd)


def test_handle_inheritance_restored_when_originally_inheritable():
    """B. Handle originalmente herdável deve ser restaurado para herdável após lançamento."""
    api = Win32Api()
    r_fd, w_fd = os.pipe()
    try:
        h_write = msvcrt.get_osfhandle(w_fd)
        assert api.set_handle_inheritable(h_write, True)
        ok, inheritable = api.get_handle_inheritable(h_write)
        assert ok is True
        assert inheritable is True

        proc_info = api.create_process_suspended(
            command_line=f'"{sys.executable}" -c "import time; time.sleep(0.1)"',
            stdout_handle=h_write,
        )
        assert proc_info is not None
        try:
            ok_after, inheritable_after = api.get_handle_inheritable(h_write)
            assert ok_after is True
            assert inheritable_after is True
        finally:
            _cleanup_suspended_proc(api, proc_info)
    finally:
        _close_fds(r_fd, w_fd)


def test_handle_inheritance_restored_on_create_process_failure():
    """C. Falha real de CreateProcessW deve restaurar os estados originais dos handles."""
    api = Win32Api()
    r_fd, w_fd = os.pipe()
    try:
        h_write = msvcrt.get_osfhandle(w_fd)
        assert api.set_handle_inheritable(h_write, False)

        proc_info = api.create_process_suspended(
            command_line=r"C:\__nonexistent_binary_for_dcf_test__\missing.exe",
            stdout_handle=h_write,
        )
        assert proc_info is None

        ok_after, inheritable_after = api.get_handle_inheritable(h_write)
        assert ok_after is True
        assert inheritable_after is False
    finally:
        _close_fds(r_fd, w_fd)


def test_handle_inheritance_restored_on_update_proc_thread_attribute_failure():
    """D. Falha de UpdateProcThreadAttribute deve restaurar os estados originais dos handles."""
    api = Win32Api()
    r_fd, w_fd = os.pipe()
    try:
        h_write = msvcrt.get_osfhandle(w_fd)
        assert api.set_handle_inheritable(h_write, False)

        with patch.object(api._kernel32, "UpdateProcThreadAttribute", return_value=0):
            proc_info = api.create_process_suspended(
                command_line=f'"{sys.executable}" -c "pass"',
                stdout_handle=h_write,
            )
        assert proc_info is None

        ok_after, inheritable_after = api.get_handle_inheritable(h_write)
        assert ok_after is True
        assert inheritable_after is False
    finally:
        _close_fds(r_fd, w_fd)


def test_first_handle_restored_when_second_handle_fails():
    """E. Falha no segundo handle deve restaurar o estado original do primeiro handle."""
    api = Win32Api()
    r_fd, w_fd = os.pipe()
    try:
        h_first = msvcrt.get_osfhandle(w_fd)
        assert api.set_handle_inheritable(h_first, False)

        invalid_second_handle = 0xDEADBEAF
        proc_info = api.create_process_suspended(
            command_line=f'"{sys.executable}" -c "pass"',
            stdout_handle=h_first,
            stderr_handle=invalid_second_handle,
        )
        assert proc_info is None

        ok_after, inheritable_after = api.get_handle_inheritable(h_first)
        assert ok_after is True
        assert inheritable_after is False
    finally:
        _close_fds(r_fd, w_fd)


def test_post_resume_exception_terminates_entire_process_tree_via_job_object(tmp_path: Path):
    """F. Exceção após ResumeThread deve encerrar pai e descendente via Job Object e preservar evidência."""
    child_pid_file = tmp_path / "child_pid.txt"
    parent_script = (
        "import subprocess, sys, time\n"
        f"p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
        f"open(r'{str(child_pid_file)}', 'w').write(str(p.pid))\n"
        "time.sleep(30)\n"
    )

    guard = RenderAttemptJobGuard(
        attempt_id="attempt-post-resume-tree",
        job_id="job-post-resume-tree",
        tenant_id="tenant-test",
        channel_id="channel-test",
        worker_id="worker-test",
        fencing_token=42,
    )
    try:
        real_fdopen = os.fdopen

        def _fail_on_fdopen(*args, **kwargs):
            # Aguarda brevemente o processo pai já retomado criar o descendente
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and not child_pid_file.exists():
                time.sleep(0.05)
            raise RuntimeError("Falha simulada após ResumeThread")

        with patch("desktop_worker.render_job_guard.os.fdopen", side_effect=_fail_on_fdopen):
            with pytest.raises(JobObjectAssociationError) as exc_info:
                guard.launch_process_suspended(
                    [sys.executable, "-c", parent_script],
                    capture_output=True,
                )

        assert exc_info.value.stage == "unexpected_launch_exception"
        assert exc_info.value.aborted_cleanly is True

        evidence = guard.last_termination_evidence
        assert evidence is not None
        assert evidence["final_status"] == TerminationEvidenceStatus.PROCESS_TREE_TERMINATED.value
        assert evidence["active_processes_after"] == 0
        assert evidence["active_pids_after"] == []
        assert evidence["attempt_id"] == "attempt-post-resume-tree"
        assert evidence["fencing_token"] == 42

        # Confirma que os PIDs no Job Object realmente foram drenados
        acct_ok, acct_info, _ = guard._api.query_basic_accounting(guard._job_handle)
        assert acct_ok is True
        assert acct_info is not None
        assert int(acct_info.ActiveProcesses) == 0
    finally:
        guard.close()
