import asyncio
import ctypes
from ctypes import wintypes
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from desktop_worker.render_job_guard import (
    UnconfirmedTerminationReconciler,
    default_registry_path,
    get_unconfirmed_termination_reconciler,
)
from desktop_worker import main as worker_main


def _get_real_process_creation_time(pid: int) -> int:
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    assert h, f"OpenProcess failed for pid={pid}"
    try:
        ctime = UnconfirmedTerminationReconciler._query_win32_process_creation_time(h)
        assert ctime is not None
        return ctime
    finally:
        kernel32.CloseHandle(h)


def _make_record(pid: int, ctime: int = 123456, job_id: str = "job-1", attempt_id: str = "att-1"):
    return {
        "schema_version": 2,
        "api_id": 1,
        "pid": pid,
        "process_creation_time": ctime,
        "canonical_identity": {"job_id": job_id, "attempt_id": attempt_id},
        "job_id": job_id,
        "attempt_id": attempt_id,
        "termination_state": "TERMINATION_INCONCLUSIVE",
        "reason": "PROCESS_TERMINATION_UNCONFIRMED",
        "updated_at": "2026-11-27T00:00:00+00:00",
        "handle_state": {"hProcess_open": True, "hThread_open": True},
    }


def test_default_registry_path_is_configured_by_default():
    rec = UnconfirmedTerminationReconciler()
    assert rec._registry_path is not None
    assert rec._registry_path == default_registry_path()
    global_rec = get_unconfirmed_termination_reconciler()
    assert global_rec._registry_path is not None


def test_1_normal_recovery_after_worker_shutdown(tmp_path):
    reg = tmp_path / "reg.json"
    rec = UnconfirmedTerminationReconciler(registry_path=reg)
    res = rec.recover_from_registry()
    assert res["status"] == "recovery_completed"
    assert res["operational_ready"] is True


def test_2_already_exited_process(tmp_path):
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait(timeout=5)
    reg = tmp_path / "reg.json"
    reg.write_text(json.dumps({"schema_version": 2, "preserved_ownership": [_make_record(proc.pid)]}), encoding="utf-8")
    rec = UnconfirmedTerminationReconciler(registry_path=reg)
    res = rec.recover_from_registry()
    assert proc.pid in res["already_exited"]
    assert res["operational_ready"] is True
    assert not reg.exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows real process test")
def test_3_active_process_with_matching_identity_is_terminated(tmp_path):
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        ctime = _get_real_process_creation_time(proc.pid)
        reg = tmp_path / "reg.json"
        reg.write_text(
            json.dumps({"schema_version": 2, "preserved_ownership": [_make_record(proc.pid, ctime=ctime)]}),
            encoding="utf-8",
        )
        rec = UnconfirmedTerminationReconciler(registry_path=reg, reconcile_timeout_ms=3000)
        res = rec.recover_from_registry()
        assert proc.pid in res["recovered"]
        assert res["operational_ready"] is True
        assert proc.wait(timeout=5) is not None
    finally:
        if proc.poll() is None:
            proc.kill()


@pytest.mark.skipif(os.name != "nt", reason="Windows real process test")
def test_4_pid_reused_identity_mismatch_does_not_terminate(tmp_path):
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        real_ctime = _get_real_process_creation_time(proc.pid)
        wrong_ctime = real_ctime + 999999
        reg = tmp_path / "reg.json"
        reg.write_text(
            json.dumps({"schema_version": 2, "preserved_ownership": [_make_record(proc.pid, ctime=wrong_ctime)]}),
            encoding="utf-8",
        )
        rec = UnconfirmedTerminationReconciler(registry_path=reg)
        res = rec.recover_from_registry()
        assert proc.pid in res["identity_mismatch"]
        assert res["status"] == "identity_mismatch"
        assert res["operational_ready"] is False
        assert proc.poll() is None  # Process must NOT be terminated
        assert reg.exists()
    finally:
        proc.kill()
        proc.wait(timeout=5)


@pytest.mark.skipif(os.name != "nt", reason="Windows API error test")
def test_5_error_access_denied_not_classified_as_exited(tmp_path):
    reg = tmp_path / "reg.json"
    reg.write_text(json.dumps({"schema_version": 2, "preserved_ownership": [_make_record(999991)]}), encoding="utf-8")
    rec = UnconfirmedTerminationReconciler(registry_path=reg)
    fake_k32 = MagicMock()
    fake_k32.OpenProcess.return_value = 0
    with patch("ctypes.WinDLL", return_value=fake_k32), patch("ctypes.get_last_error", return_value=5):
        res = rec.recover_from_registry()
    assert 999991 in res["access_denied"]
    assert 999991 not in res["already_exited"]
    assert res["status"] == "access_denied"
    assert res["operational_ready"] is False


@pytest.mark.skipif(os.name != "nt", reason="Windows API error test")
def test_6_error_invalid_parameter_on_terminate_open(tmp_path):
    reg = tmp_path / "reg.json"
    reg.write_text(json.dumps({"schema_version": 2, "preserved_ownership": [_make_record(999992, ctime=111)]}), encoding="utf-8")
    rec = UnconfirmedTerminationReconciler(registry_path=reg)
    fake_k32 = MagicMock()
    # First OpenProcess (query) succeeds, second OpenProcess (terminate) fails with 87
    fake_k32.OpenProcess.side_effect = [101, 0]
    fake_k32.GetExitCodeProcess.return_value = False
    with (
        patch("ctypes.WinDLL", return_value=fake_k32),
        patch.object(UnconfirmedTerminationReconciler, "_query_win32_process_creation_time", return_value=111),
        patch("ctypes.get_last_error", return_value=87),
    ):
        res = rec.recover_from_registry()
    assert 999992 in res["invalid_parameter"]
    assert res["operational_ready"] is False


@pytest.mark.skipif(os.name != "nt", reason="Windows API error test")
def test_7_and_8_wait_timeout_and_wait_failed(tmp_path):
    for wait_code, key in [(0x00000102, "wait_timeout"), (0xFFFFFFFF, "wait_failed")]:
        reg = tmp_path / f"reg_{key}.json"
        reg.write_text(json.dumps({"schema_version": 2, "preserved_ownership": [_make_record(999993, ctime=111)]}), encoding="utf-8")
        rec = UnconfirmedTerminationReconciler(registry_path=reg)
        fake_k32 = MagicMock()
        fake_k32.OpenProcess.side_effect = [101, 102]
        fake_k32.GetExitCodeProcess.return_value = False
        fake_k32.TerminateProcess.return_value = True
        fake_k32.WaitForSingleObject.return_value = wait_code
        with (
            patch("ctypes.WinDLL", return_value=fake_k32),
            patch.object(UnconfirmedTerminationReconciler, "_query_win32_process_creation_time", return_value=111),
        ):
            res = rec.recover_from_registry()
        assert 999993 in res[key]
        assert res["operational_ready"] is False


def test_9_corrupted_json_registry(tmp_path):
    reg = tmp_path / "reg.json"
    reg.write_text("{corrupt json", encoding="utf-8")
    rec = UnconfirmedTerminationReconciler(registry_path=reg)
    res = rec.recover_from_registry()
    assert res["status"] == "invalid_registry"
    assert res["operational_ready"] is False


def test_10_atomic_write_failure_is_explicit(tmp_path):
    reg = tmp_path / "reg.json"
    rec = UnconfirmedTerminationReconciler(registry_path=reg)
    rec._preserved_ownership[(1, 123)] = _make_record(123)
    with patch("os.replace", side_effect=OSError("disk full")):
        with pytest.raises(OSError):
            rec._persist_registry_locked()
    assert rec._operational_failure is True


def test_11_directory_permission_failure(tmp_path):
    reg = tmp_path / "locked_dir" / "reg.json"
    rec = UnconfirmedTerminationReconciler(registry_path=reg)
    rec._preserved_ownership[(1, 123)] = _make_record(123)
    with patch.object(Path, "mkdir", side_effect=PermissionError("access denied")):
        with pytest.raises(OSError):
            rec._persist_registry_locked()
    assert rec._operational_failure is True


def test_12_multiple_pending_records_recovery(tmp_path):
    p1 = subprocess.Popen([sys.executable, "-c", "pass"])
    p1.wait(timeout=5)
    p2 = subprocess.Popen([sys.executable, "-c", "pass"])
    p2.wait(timeout=5)
    reg = tmp_path / "reg.json"
    reg.write_text(
        json.dumps({"schema_version": 2, "preserved_ownership": [_make_record(p1.pid), _make_record(p2.pid)]}),
        encoding="utf-8",
    )
    rec = UnconfirmedTerminationReconciler(registry_path=reg)
    res = rec.recover_from_registry()
    assert p1.pid in res["already_exited"]
    assert p2.pid in res["already_exited"]
    assert res["operational_ready"] is True


def test_13_worker_startup_blocks_on_unsafe_recovery(tmp_path):
    reg = tmp_path / "reg.json"
    reg.write_text("{corrupt", encoding="utf-8")
    rec = UnconfirmedTerminationReconciler(registry_path=reg)
    with (
        patch.object(worker_main, "get_unconfirmed_termination_reconciler", return_value=rec),
        patch.object(worker_main, "fetch_next_job") as mock_fetch,
    ):
        asyncio.run(worker_main.process_loop())
        mock_fetch.assert_not_called()
        assert worker_main.WORKER_OPERATIONAL_STATE["operational_ready"] is False


def test_14_and_15_no_double_close_and_no_improper_resume_thread():
    from desktop_worker.render_job_guard import MonitoredJobProcess

    api = MagicMock()
    api.wait_for_single_object.return_value = 0
    api.get_exit_code_process.return_value = (True, 0)
    proc = MonitoredJobProcess(api=api, pid=1234, process_handle=99, identity=MagicMock())
    proc.close()
    proc.close()
    api.close_handle.assert_called_once_with(99)
    api.resume_thread.assert_not_called()
