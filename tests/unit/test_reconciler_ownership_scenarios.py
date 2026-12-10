"""Unit tests for UnconfirmedTerminationReconciler ownership & recovery scenarios."""

from __future__ import annotations

import threading
import time
from typing import Any, Dict

from desktop_worker.render_job_guard import UnconfirmedTerminationReconciler


class _FakeApi:
    def __init__(self, pending: Dict[int, Dict[str, Any]], *, reconcile_succeeds: bool = True) -> None:
        self._pending = dict(pending)
        self._reconcile_succeeds = reconcile_succeeds
        self.reconcile_calls = 0
        self.closed_handles: list[int] = []

    def get_unconfirmed_terminations(self) -> Dict[int, Dict[str, Any]]:
        return dict(self._pending)

    def reconcile_unconfirmed_termination(self, pid: int, timeout_ms: int = 1000) -> bool:
        self.reconcile_calls += 1
        if not self._reconcile_succeeds:
            return False
        entry = self._pending.pop(pid, None)
        if entry:
            if entry.get("hProcess"):
                self.closed_handles.append(int(entry["hProcess"]))
            if entry.get("hThread"):
                self.closed_handles.append(int(entry["hThread"]))
        return True


def test_normal_worker_shutdown_clears_registry(tmp_path):
    reg = tmp_path / "unconfirmed.json"
    api = _FakeApi({101: {"pid": 101, "hProcess": 11, "hThread": 12}}, reconcile_succeeds=True)
    reconciler = UnconfirmedTerminationReconciler(
        retry_interval_seconds=0.05,
        reconcile_timeout_ms=100,
        registry_path=reg,
    )
    assert reconciler.adopt(api) is True
    res = reconciler.shutdown(timeout=2.0)
    assert res["clean"] is True
    assert res["containment_status"] == "CLEAN"
    assert res["remaining_count"] == 0
    assert not reg.exists()


def test_inconclusive_shutdown_persists_observable_registry(tmp_path):
    reg = tmp_path / "unconfirmed.json"
    api = _FakeApi({202: {"pid": 202, "hProcess": 21, "hThread": 22}}, reconcile_succeeds=False)
    reconciler = UnconfirmedTerminationReconciler(
        retry_interval_seconds=0.05,
        reconcile_timeout_ms=100,
        max_shutdown_attempts=2,
        max_reconcile_attempts=10,
        registry_path=reg,
    )
    assert reconciler.adopt(api) is True
    res = reconciler.shutdown(timeout=0.2)
    assert res["clean"] is False
    assert res["handles_preserved"] is True
    assert res["containment_status"] == "PROCESS_TREE_TERMINATION_INCONCLUSIVE"
    assert reg.exists()
    # Stop background thread cleanly for test teardown
    reconciler._stop_event.set()
    if reconciler._thread is not None:
        reconciler._thread.join(timeout=1.0)


def test_persistent_terminate_failure_is_bounded_and_escalated(tmp_path):
    reg = tmp_path / "unconfirmed.json"
    api = _FakeApi({303: {"pid": 303, "hProcess": 31, "hThread": 32}}, reconcile_succeeds=False)
    reconciler = UnconfirmedTerminationReconciler(
        retry_interval_seconds=0.02,
        reconcile_timeout_ms=50,
        max_reconcile_attempts=3,
        registry_path=reg,
    )
    assert reconciler.adopt(api) is True
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        if reconciler._thread is not None and not reconciler._thread.is_alive():
            break
        time.sleep(0.02)

    assert api.reconcile_calls == 3
    assert reconciler._thread is not None and not reconciler._thread.is_alive()
    state = reconciler.get_operational_state()
    assert state["operational_failure"] is True
    assert len(state["preserved_ownership"]) == 1
    assert state["preserved_ownership"][0]["reason"] == "PERSISTENT_TERMINATE_FAILURE"
    assert reg.exists()


def test_wait_timeout_on_reconciler_thread_avoids_concurrent_reconciliation(tmp_path):
    reg = tmp_path / "unconfirmed.json"
    started = threading.Event()
    release = threading.Event()

    class _BlockingApi(_FakeApi):
        def reconcile_unconfirmed_termination(self, pid: int, timeout_ms: int = 1000) -> bool:
            started.set()
            release.wait(timeout=2.0)
            return super().reconcile_unconfirmed_termination(pid, timeout_ms=timeout_ms)

    api = _BlockingApi({404: {"pid": 404, "hProcess": 41, "hThread": 42}}, reconcile_succeeds=True)
    reconciler = UnconfirmedTerminationReconciler(
        retry_interval_seconds=0.02,
        reconcile_timeout_ms=50,
        registry_path=reg,
    )
    assert reconciler.adopt(api) is True
    assert started.wait(timeout=1.0)
    res = reconciler.shutdown(timeout=0.05)
    assert res["thread_alive"] is True
    assert res["containment_attempts"] == 0
    release.set()
    if reconciler._thread is not None:
        reconciler._thread.join(timeout=2.0)


def test_forced_host_termination_recovery_from_registry(tmp_path):
    reg = tmp_path / "unconfirmed.json"
    # Simulate a dead PID persisted before host process was force-killed
    reg.write_text(
        '{"preserved_ownership": [{"api_id": 1, "pid": 999999, "hProcess": 55, "hThread": 56, "reason": "PROCESS_TERMINATION_UNCONFIRMED"}]}',
        encoding="utf-8",
    )
    reconciler = UnconfirmedTerminationReconciler(registry_path=reg)
    rec = reconciler.recover_from_registry()
    assert 999999 in rec["already_exited"]
    assert 999999 in rec["recovered"]
    assert not reg.exists()
