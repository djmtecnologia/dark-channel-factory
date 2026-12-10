"""Testes da Sprint P1.2: Win32 ctypes, recuperação segura de reservas e auditoria de locks."""
from __future__ import annotations

import ctypes
import os
import sqlite3
import subprocess
import sys
import threading
from ctypes import wintypes
from unittest.mock import MagicMock, patch

import pytest

from personal_mode.cost_tracker import (
    CostTracker,
    RecoveryState,
    ReservationStatus,
)
from personal_mode.store import (
    PersonalProjectStore,
    _check_process_status,
    _get_hostname,
    _get_process_creation_time,
    _get_win32_kernel32,
)


# ---------------------------------------------------------------------------
# Pendência 1 — Assinaturas Win32 com ctypes
# ---------------------------------------------------------------------------


@pytest.mark.skipif(os.name != "nt", reason="Teste de assinaturas Win32 requer Windows")
def test_win32_ctypes_signatures_and_types():
    kernel32 = _get_win32_kernel32()

    assert kernel32.OpenProcess.argtypes == [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    assert kernel32.OpenProcess.restype is wintypes.HANDLE

    assert kernel32.GetProcessTimes.argtypes == [
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
    ]
    assert kernel32.GetProcessTimes.restype is wintypes.BOOL

    assert kernel32.GetExitCodeProcess.argtypes == [
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.DWORD),
    ]
    assert kernel32.GetExitCodeProcess.restype is wintypes.BOOL

    assert kernel32.CloseHandle.argtypes == [wintypes.HANDLE]
    assert kernel32.CloseHandle.restype is wintypes.BOOL


@pytest.mark.skipif(os.name != "nt", reason="Teste nativo Windows")
def test_win32_native_active_and_dead_process():
    pid = os.getpid()
    ct = _get_process_creation_time(pid)
    assert ct is not None and ct > 0
    assert _check_process_status(pid, ct) == "ALIVE"

    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(0.05)"])
    child_pid = proc.pid
    child_ct = _get_process_creation_time(child_pid)
    proc.wait(timeout=5)
    assert _check_process_status(child_pid, child_ct) in {"DEAD", "REUSED"}


def test_win32_process_status_reused_inaccessible_and_handle_close():
    fake_k32 = MagicMock()
    fake_k32.OpenProcess.return_value = 0x123456789ABCDEF0  # 64-bit handle

    def _get_exit_ok(handle, ptr):
        ptr._obj.value = 259  # STILL_ACTIVE
        return 1

    fake_k32.GetExitCodeProcess.side_effect = _get_exit_ok

    with patch("personal_mode.store.os.name", "nt"), \
         patch("personal_mode.store._get_win32_kernel32", return_value=fake_k32), \
         patch("personal_mode.store._get_process_creation_time_from_handle", return_value=999999.0):
        assert _check_process_status(1234, 111111.0) == "REUSED"
        fake_k32.CloseHandle.assert_called_once_with(0x123456789ABCDEF0)

    # Acesso negado (ERROR_ACCESS_DENIED = 5)
    fake_k32_denied = MagicMock()
    fake_k32_denied.OpenProcess.return_value = 0
    with patch("personal_mode.store.os.name", "nt"), \
         patch("personal_mode.store._get_win32_kernel32", return_value=fake_k32_denied), \
         patch("personal_mode.store.ctypes.get_last_error", return_value=5, create=True):
        assert _check_process_status(1234, 111111.0) == "INACCESSIBLE"

    # Fechamento de handle garantido em caso de exceção
    fake_k32_exc = MagicMock()
    fake_k32_exc.OpenProcess.return_value = 0xABCD
    fake_k32_exc.GetExitCodeProcess.side_effect = RuntimeError("boom")
    with patch("personal_mode.store.os.name", "nt"), \
         patch("personal_mode.store._get_win32_kernel32", return_value=fake_k32_exc):
        with pytest.raises(RuntimeError, match="boom"):
            _check_process_status(1234, 111111.0)
        fake_k32_exc.CloseHandle.assert_called_once_with(0xABCD)


# ---------------------------------------------------------------------------
# Pendência 2 — Recuperação segura de reservas financeiras
# ---------------------------------------------------------------------------


def _setup_tracker(tmp_path):
    store = PersonalProjectStore(tmp_path / "test_p12.db")
    proj = store.create_project(
        topic="Projeto P1.2",
        max_cost_usd=10.0,
    )
    tracker = CostTracker(store, allow_paid_calls=True)
    return store, tracker, proj.project_id


def test_recovery_preserves_active_process_reservation(tmp_path):
    _, tracker, pid = _setup_tracker(tmp_path)
    res_id = tracker.reserve_budget(
        pid,
        provider="openai",
        operation="tts",
        estimated_cost_usd=2.0,
        owner_pid=os.getpid(),
    )
    recovered = tracker.recover_abandoned_reservations(pid, verify_fn=None)
    assert recovered == []
    assert tracker.get_reservation(res_id)["status"] == ReservationStatus.RESERVED.value


def test_recovery_releases_dead_process_reservation(tmp_path):
    _, tracker, pid = _setup_tracker(tmp_path)
    res_id = tracker.reserve_budget(
        pid,
        provider="openai",
        operation="tts",
        estimated_cost_usd=2.0,
        owner_pid=999999,
        owner_process_creation_time=123.0,
        owner_hostname=_get_hostname(),
    )
    with patch("personal_mode.cost_tracker._check_process_status", return_value="DEAD"):
        recovered = tracker.recover_abandoned_reservations(pid, verify_fn=None)
    assert recovered == [res_id]
    assert tracker.get_reservation(res_id)["status"] == ReservationStatus.FAILED.value


@pytest.mark.parametrize("proc_status", ["REUSED", "INACCESSIBLE", "UNKNOWN"])
def test_recovery_preserves_inconclusive_or_reused_pid(tmp_path, proc_status):
    _, tracker, pid = _setup_tracker(tmp_path)
    res_id = tracker.reserve_budget(
        pid,
        provider="openai",
        operation="tts",
        estimated_cost_usd=2.0,
        owner_pid=4321,
        owner_process_creation_time=123.0,
        owner_hostname=_get_hostname(),
    )
    with patch("personal_mode.cost_tracker._check_process_status", return_value=proc_status):
        recovered = tracker.recover_abandoned_reservations(pid, verify_fn=None)
    assert recovered == []
    assert tracker.get_reservation(res_id)["status"] == ReservationStatus.RESERVED.value


def test_recovery_preserves_different_hostname(tmp_path):
    _, tracker, pid = _setup_tracker(tmp_path)
    res_id = tracker.reserve_budget(
        pid,
        provider="openai",
        operation="tts",
        estimated_cost_usd=2.0,
        owner_pid=999999,
        owner_hostname="other-host-xyz",
    )
    recovered = tracker.recover_abandoned_reservations(pid, verify_fn=None)
    assert recovered == []
    assert tracker.get_reservation(res_id)["status"] == ReservationStatus.RESERVED.value


def test_recovery_concurrent_only_one_effective(tmp_path):
    _, tracker, pid = _setup_tracker(tmp_path)
    res_id = tracker.reserve_budget(
        pid,
        provider="openai",
        operation="tts",
        estimated_cost_usd=2.0,
        owner_pid=999999,
        owner_hostname=_get_hostname(),
    )
    results = []
    barrier = threading.Barrier(2)

    def _worker():
        barrier.wait()
        with patch("personal_mode.cost_tracker._check_process_status", return_value="DEAD"):
            results.append(tracker.recover_abandoned_reservations(pid))

    t1 = threading.Thread(target=_worker)
    t2 = threading.Thread(target=_worker)
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    flat = [r for sub in results for r in sub]
    assert flat == [res_id]
    assert tracker.get_reservation(res_id)["status"] == ReservationStatus.FAILED.value


def test_recovery_completed_reconciles_actual_cost(tmp_path):
    store, tracker, pid = _setup_tracker(tmp_path)
    res_id = tracker.reserve_budget(
        pid,
        provider="openai",
        operation="tts",
        estimated_cost_usd=3.0,
    )
    recovered = tracker.recover_abandoned_reservations(
        pid,
        verify_fn=lambda _r: RecoveryState.COMPLETED,
    )
    assert recovered == [res_id]
    res = tracker.get_reservation(res_id)
    assert res["status"] == ReservationStatus.COMMITTED.value
    assert store.get_project(pid).actual_cost == pytest.approx(3.0)


# ---------------------------------------------------------------------------
# Pendência 3 — Auditoria de liberação administrativa de locks
# ---------------------------------------------------------------------------


def test_force_release_lock_records_audit_history(tmp_path):
    store = PersonalProjectStore(tmp_path / "audit.db")
    proj = store.create_project(topic="Projeto Audit")
    pid = proj.project_id
    token = store.acquire_lock(pid)
    assert token

    released = store.force_release_lock(
        pid,
        reason="manual_stuck_recovery",
        admin_identity="admin_user_1",
    )
    assert released is True
    assert store.get_lock_info(pid) is None

    # Segunda chamada sem lock deve registrar FAILED
    released_again = store.force_release_lock(
        pid,
        reason="duplicate_attempt",
        admin_identity="admin_user_1",
    )
    assert released_again is False

    history = store.get_lock_audit_history(pid)
    assert len(history) == 2

    first = history[0]
    assert first["project_id"] == pid
    assert first["previous_lock_token"] == token
    assert first["previous_pid"] == os.getpid()
    assert first["previous_hostname"] == _get_hostname()
    assert first["reason"] == "manual_stuck_recovery"
    assert first["admin_identity"] == "admin_user_1"
    assert first["result"] == "SUCCESS"
    assert first["occurred_at"]

    second = history[1]
    assert second["result"] == "FAILED"
    assert second["previous_lock_token"] is None


def test_force_release_lock_audit_failure_rolls_back_lock_delete(tmp_path):
    store = PersonalProjectStore(tmp_path / "audit_rollback.db")
    proj = store.create_project(topic="Projeto Rollback")
    pid = proj.project_id
    token = store.acquire_lock(pid)
    assert token

    # Simula falha de auditoria via trigger SQLite
    with store._connect() as conn:
        conn.execute(
            """
            CREATE TRIGGER fail_audit_insert
            BEFORE INSERT ON lock_audit_log
            BEGIN
                SELECT RAISE(ABORT, 'audit_log_write_failed');
            END;
            """
        )

    with pytest.raises(sqlite3.DatabaseError, match="audit_log_write_failed"):
        store.force_release_lock(pid, reason="should_rollback")

    # Lock deve permanecer intacto após rollback
    assert store.get_lock_info(pid) is not None
