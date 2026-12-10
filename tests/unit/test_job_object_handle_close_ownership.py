"""Tests for handle-close ownership preservation in WindowsWin32Api.create_process_suspended()."""

from __future__ import annotations

import time
from typing import Dict, List
from unittest.mock import MagicMock

from desktop_worker.watchdog.job_object import (
    WAIT_OBJECT_0,
    Win32Api,
)


class _TestableWin32Api(Win32Api):
    """WindowsWin32Api with mocked kernel32 for deterministic handle-close fault injection."""

    def __init__(self) -> None:
        self._kernel32 = MagicMock()
        self._configure_signatures()
        import threading
        import time
        self._unconfirmed_lock = threading.Lock()
        self._unconfirmed_terminations = {}
        self.calls: List[str] = []
        self.close_results: Dict[int, List[bool]] = {}
        self.close_attempts: List[int] = []

        self._kernel32.CreateProcessW.return_value = 1
        init_calls = {"n": 0}
        def _init_attr_list(*args):
            init_calls["n"] += 1
            if init_calls["n"] == 1:
                args[3].value = 64
                return 0
            return 1
        self._kernel32.InitializeProcThreadAttributeList.side_effect = _init_attr_list
        self._kernel32.UpdateProcThreadAttribute.return_value = 1
        # Trigger restore_failed: SetHandleInformation succeeds on set, fails on restore
        self._kernel32.GetHandleInformation.return_value = 1
        self._kernel32.SetHandleInformation.side_effect = [1, 0]

    def terminate_process(self, process_handle: int, exit_code: int = 1) -> bool:
        self.calls.append(f"terminate_process:{process_handle}")
        return True

    def wait_for_single_object(self, handle: int, timeout_ms: int) -> int:
        self.calls.append(f"wait_for_single_object:{handle}")
        return WAIT_OBJECT_0

    def close_handle(self, handle: int) -> bool:
        self.calls.append(f"close_handle:{handle}")
        self.close_attempts.append(handle)
        queue = self.close_results.get(handle)
        if queue:
            return queue.pop(0)
        return True

    def get_last_error(self) -> int:
        return 122  # ERROR_INSUFFICIENT_BUFFER


def _run_create_process_with_restore_failure(api: _TestableWin32Api, monkeypatch) -> None:
    from types import SimpleNamespace
    import ctypes
    monkeypatch.setattr(
        "desktop_worker.watchdog.job_object.PROCESS_INFORMATION",
        lambda: SimpleNamespace(dwProcessId=4242, hProcess=1001, hThread=1002),
    )
    monkeypatch.setattr(ctypes, "byref", lambda obj: obj)
    res = api.create_process_suspended("python.exe -c pass", working_dir="C:\\temp", stdout_handle=555)
    assert res is None


def test_process_terminated_close_process_handle_fails(monkeypatch):
    api = _TestableWin32Api()
    api.close_results[1001] = [False]
    api.close_results[1002] = [True]

    _run_create_process_with_restore_failure(api, monkeypatch)

    pending = api.get_unconfirmed_terminations()
    assert 4242 in pending
    entry = pending[4242]
    assert entry["process_terminated"] is True
    assert entry["hProcess"] == 1001
    assert entry["hThread"] == 0
    assert entry["state"] == "handle_close_pending"
    assert api.close_attempts.count(1002) == 1


def test_process_terminated_close_thread_handle_fails(monkeypatch):
    api = _TestableWin32Api()
    api.close_results[1001] = [True]
    api.close_results[1002] = [False]

    _run_create_process_with_restore_failure(api, monkeypatch)

    pending = api.get_unconfirmed_terminations()
    assert 4242 in pending
    entry = pending[4242]
    assert entry["process_terminated"] is True
    assert entry["hProcess"] == 0
    assert entry["hThread"] == 1002
    assert entry["state"] == "handle_close_pending"
    assert api.close_attempts.count(1001) == 1


def test_process_terminated_both_handles_fail(monkeypatch):
    api = _TestableWin32Api()
    api.close_results[1001] = [False]
    api.close_results[1002] = [False]

    _run_create_process_with_restore_failure(api, monkeypatch)

    pending = api.get_unconfirmed_terminations()
    assert 4242 in pending
    entry = pending[4242]
    assert entry["process_terminated"] is True
    assert entry["hProcess"] == 1001
    assert entry["hThread"] == 1002
    assert entry["state"] == "handle_close_pending"


def test_reconciliation_closes_remaining_handles_without_terminate_or_double_close(monkeypatch):
    api = _TestableWin32Api()
    api.close_results[1001] = [False, True]
    api.close_results[1002] = [True]

    _run_create_process_with_restore_failure(api, monkeypatch)

    calls_before = len(api.calls)
    assert api.reconcile_unconfirmed_termination(4242) is True

    reconcile_calls = api.calls[calls_before:]
    assert not any(c.startswith("terminate_process") for c in reconcile_calls)
    assert not any(c.startswith("wait_for_single_object") for c in reconcile_calls)
    assert api.close_attempts.count(1002) == 1
    assert api.close_attempts.count(1001) == 2
    assert api.get_unconfirmed_terminations() == {}


def test_entry_removed_only_after_full_confirmation(monkeypatch):
    api = _TestableWin32Api()
    api.close_results[1001] = [False, True]
    api.close_results[1002] = [False, False, True]

    _run_create_process_with_restore_failure(api, monkeypatch)

    assert api.reconcile_unconfirmed_termination(4242) is False
    pending = api.get_unconfirmed_terminations()
    assert 4242 in pending
    assert pending[4242]["hProcess"] == 0
    assert pending[4242]["hThread"] == 1002
    assert pending[4242]["process_terminated"] is True

    assert api.reconcile_unconfirmed_termination(4242) is True
    assert api.get_unconfirmed_terminations() == {}
    assert api.close_attempts.count(1001) == 2
    assert api.close_attempts.count(1002) == 3


def test_concurrent_reconciliation_same_pid_single_ownership(monkeypatch):
    import threading
    import time

    api = _TestableWin32Api()
    api.close_results[1001] = [False, True]
    api.close_results[1002] = [False, True]

    _run_create_process_with_restore_failure(api, monkeypatch)

    entered_close = threading.Event()
    allow_finish = threading.Event()
    orig_close = api.close_handle

    def blocking_close(handle: int) -> bool:
        if handle == 1001 and not entered_close.is_set():
            entered_close.set()
            assert allow_finish.wait(timeout=5.0)
        return orig_close(handle)

    api.close_handle = blocking_close

    results: List[bool] = []
    results_lock = threading.Lock()

    def worker() -> None:
        res = api.reconcile_unconfirmed_termination(4242)
        with results_lock:
            results.append(res)

    t1 = threading.Thread(target=worker)
    t2 = threading.Thread(target=worker)
    t1.start()
    assert entered_close.wait(timeout=5.0)

    # While t1 is inside close_handle, entry must show reconciling=True
    mid_pending = api.get_unconfirmed_terminations()
    assert 4242 in mid_pending
    assert mid_pending[4242]["reconciling"] is True

    # t2 attempts reconciliation for the same PID while t1 holds ownership
    t2.start()
    t2.join(timeout=5.0)
    assert not t2.is_alive()

    # Release t1
    allow_finish.set()
    t1.join(timeout=5.0)
    assert not t1.is_alive()

    # Only one thread acquired ownership and succeeded; the other returned False
    assert sorted(results) == [False, True]
    # No duplicate CloseHandle calls (1 initial fail + 1 reconcile success each)
    assert api.close_attempts.count(1001) == 2
    assert api.close_attempts.count(1002) == 2
    assert api.get_unconfirmed_terminations() == {}

    # Subsequent reconciliation does not cause double-close
    assert api.reconcile_unconfirmed_termination(4242) is True
    assert api.close_attempts.count(1001) == 2
    assert api.close_attempts.count(1002) == 2


def test_reconciliation_exception_releases_reconciling_state(monkeypatch):
    api = _TestableWin32Api()
    api.close_results[1001] = [False, True]
    api.close_results[1002] = [False, True]

    _run_create_process_with_restore_failure(api, monkeypatch)

    orig_close = api.close_handle
    raised = {"done": False}

    def flaky_close(handle: int) -> bool:
        if not raised["done"]:
            raised["done"] = True
            raise RuntimeError("simulated win32 close failure")
        return orig_close(handle)

    api.close_handle = flaky_close

    assert api.reconcile_unconfirmed_termination(4242) is False

    pending = api.get_unconfirmed_terminations()
    assert 4242 in pending
    assert pending[4242]["reconciling"] is False

    # Retry must succeed cleanly
    assert api.reconcile_unconfirmed_termination(4242) is True
    assert api.get_unconfirmed_terminations() == {}


def _make_guard_with_fake_api(monkeypatch, *, close_results=None, wait_results=None):
    from desktop_worker.render_job_guard import (
        RenderAttemptJobGuard,
        UnconfirmedTerminationReconciler,
    )

    api = Win32Api()
    closed_handles = []
    terminated_handles = []
    close_iter = iter(close_results or [])
    wait_iter = iter(wait_results or [])

    monkeypatch.setattr(api, "create_job_object", lambda name=None: 99901)
    monkeypatch.setattr(api, "set_information_job_object", lambda h, info_class, info: True)
    monkeypatch.setattr(
        api,
        "terminate_process",
        lambda h, code=1: (terminated_handles.append(h), True)[1],
    )
    monkeypatch.setattr(
        api,
        "wait_for_single_object",
        lambda h, ms=0: next(wait_iter, WAIT_OBJECT_0),
    )

    def fake_close(handle: int) -> bool:
        closed_handles.append(handle)
        return next(close_iter, True)

    monkeypatch.setattr(api, "close_handle", fake_close)

    reconciler = UnconfirmedTerminationReconciler(
        retry_interval_seconds=0.05,
        reconcile_timeout_ms=50,
    )
    guard = RenderAttemptJobGuard(
        job_id="job-1",
        attempt_id="att-1",
        fencing_token=1,
        worker_id="w-1",
        api=api,
        reconciler=reconciler,
    )
    return guard, api, reconciler, closed_handles, terminated_handles


def test_guard_close_transfers_inconclusive_pending_to_reconciler(monkeypatch):
    guard, api, reconciler, closed_handles, _ = _make_guard_with_fake_api(
        monkeypatch,
        wait_results=[1],  # WAIT_TIMEOUT -> inconclusive on guard.close()
    )
    with api._unconfirmed_lock:
        api._unconfirmed_terminations[5151] = {
            "pid": 5151,
            "hProcess": 1001,
            "hThread": 1002,
            "process_terminated": False,
            "reconciling": False,
        }

    try:
        guard.close()
        assert 99901 in closed_handles
        assert 5151 in api.get_unconfirmed_terminations()
        assert 5151 in reconciler.get_pending_pids()
    finally:
        reconciler.shutdown(timeout=0.2)


def test_reconciler_subsequent_reconciliation_succeeds(monkeypatch):
    guard, api, reconciler, closed_handles, _ = _make_guard_with_fake_api(
        monkeypatch,
        wait_results=[1, WAIT_OBJECT_0],  # 1st in guard.close() fails, 2nd in reconciler succeeds
    )
    with api._unconfirmed_lock:
        api._unconfirmed_terminations[5252] = {
            "pid": 5252,
            "hProcess": 2001,
            "hThread": 2002,
            "process_terminated": False,
            "reconciling": False,
        }

    try:
        guard.close()
        assert 5252 in reconciler.get_pending_pids()

        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and reconciler.get_pending_pids():
            time.sleep(0.03)

        assert reconciler.get_pending_pids() == []
        assert api.get_unconfirmed_terminations() == {}
        assert 2001 in closed_handles
        assert 2002 in closed_handles
    finally:
        summary = reconciler.shutdown(timeout=0.2)
        assert summary["clean"] is True


def test_reconciler_repeated_failure_preserves_handles(monkeypatch):
    guard, api, reconciler, _, _ = _make_guard_with_fake_api(
        monkeypatch,
        wait_results=[1, 1, 1, 1],
    )
    with api._unconfirmed_lock:
        api._unconfirmed_terminations[5353] = {
            "pid": 5353,
            "hProcess": 3001,
            "hThread": 3002,
            "process_terminated": False,
            "reconciling": False,
        }

    try:
        guard.close()
        res1 = reconciler.reconcile_once()
        res2 = reconciler.reconcile_once()
        assert 5353 in res1["failed_pids"]
        assert 5353 in res2["failed_pids"]
        pending = api.get_unconfirmed_terminations()
        assert 5353 in pending
        assert pending[5353]["hProcess"] == 3001
        assert pending[5353]["hThread"] == 3002
    finally:
        reconciler.shutdown(timeout=0.2)


def test_reconciler_no_double_close_across_retries(monkeypatch):
    # guard.close(): p_handle(4001) closes True, t_handle(4002) closes False
    # job handle(99901) closes True
    # reconciler.reconcile_once(): t_handle(4002) closes True
    guard, api, reconciler, closed_handles, terminated_handles = _make_guard_with_fake_api(
        monkeypatch,
        close_results=[True, False, True, True],
    )
    with api._unconfirmed_lock:
        api._unconfirmed_terminations[5454] = {
            "pid": 5454,
            "hProcess": 4001,
            "hThread": 4002,
            "process_terminated": True,
            "reconciling": False,
        }

    try:
        guard.close()
        pending = api.get_unconfirmed_terminations()
        assert 5454 in pending
        assert pending[5454]["hProcess"] == 0
        assert pending[5454]["hThread"] == 4002

        res = reconciler.reconcile_once()
        assert 5454 in res["reconciled_pids"]
        assert api.get_unconfirmed_terminations() == {}
        assert closed_handles.count(4001) == 1
        assert closed_handles.count(4002) == 2
        assert terminated_handles == []
    finally:
        reconciler.shutdown(timeout=0.2)


def test_reconciler_worker_shutdown_with_remaining_pending_logged(monkeypatch, caplog):
    guard, api, reconciler, _, _ = _make_guard_with_fake_api(
        monkeypatch,
        wait_results=[1, 1, 1, 1, 1],
    )
    with api._unconfirmed_lock:
        api._unconfirmed_terminations[5555] = {
            "pid": 5555,
            "hProcess": 5001,
            "hThread": 5002,
            "process_terminated": False,
            "reconciling": False,
        }

    guard.close()
    with caplog.at_level("ERROR"):
        summary = reconciler.shutdown(timeout=0.1)

    assert summary["clean"] is False
    assert summary["remaining_count"] == 1
    assert summary["remaining_pids"] == [5555]
    assert "5555" in caplog.text


def test_shutdown_clean_without_pendings():
    from desktop_worker.render_job_guard import UnconfirmedTerminationReconciler

    reconciler = UnconfirmedTerminationReconciler(retry_interval_seconds=0.05)
    summary = reconciler.shutdown(timeout=0.2)
    assert summary["clean"] is True
    assert summary["success"] is True
    assert summary["thread_alive"] is False
    assert summary["remaining_count"] == 0
    assert summary["containment_status"] == "CLEAN"


def test_shutdown_with_process_terminated_handles_pending(monkeypatch):
    guard, api, reconciler, closed_handles, terminated_handles = _make_guard_with_fake_api(
        monkeypatch,
        close_results=[False, False, True, False, False, False, False, False, False],
    )
    with api._unconfirmed_lock:
        api._unconfirmed_terminations[6161] = {
            "pid": 6161,
            "hProcess": 6001,
            "hThread": 6002,
            "process_terminated": True,
            "reconciling": False,
        }

    guard.close()
    summary = reconciler.shutdown(timeout=0.1)
    assert summary["clean"] is False
    assert summary["success"] is False
    assert summary["handles_only_pids"] == [6161]
    assert summary["inconclusive_containment_pids"] == []
    assert summary["containment_status"] == "HANDLE_CLOSE_PENDING"
    assert terminated_handles == []


def test_shutdown_with_process_still_alive(monkeypatch):
    guard, api, reconciler, closed_handles, _ = _make_guard_with_fake_api(
        monkeypatch,
        wait_results=[1, 1, 1, 1],
    )
    with api._unconfirmed_lock:
        api._unconfirmed_terminations[6262] = {
            "pid": 6262,
            "hProcess": 6101,
            "hThread": 6102,
            "process_terminated": False,
            "reconciling": False,
        }

    guard.close()
    summary = reconciler.shutdown(timeout=0.1)
    assert summary["clean"] is False
    assert summary["success"] is False
    assert summary["inconclusive_containment_pids"] == [6262]
    assert summary["containment_status"] == "PROCESS_TREE_TERMINATION_INCONCLUSIVE"
    assert 6101 not in closed_handles
    assert 6102 not in closed_handles


def test_shutdown_reconciliation_thread_timeout_no_concurrent_reconcile(monkeypatch):
    import threading

    guard, api, reconciler, _, _ = _make_guard_with_fake_api(monkeypatch)
    entered = threading.Event()
    release = threading.Event()
    calls = {"count": 0}

    def slow_reconcile(pid: int, timeout_ms: int = 1000) -> bool:
        calls["count"] += 1
        if calls["count"] == 1:
            return False  # guard.close()
        entered.set()
        release.wait(timeout=1.0)
        return True

    monkeypatch.setattr(api, "reconcile_unconfirmed_termination", slow_reconcile)
    with api._unconfirmed_lock:
        api._unconfirmed_terminations[6363] = {
            "pid": 6363,
            "hProcess": 6201,
            "hThread": 6202,
            "process_terminated": False,
            "reconciling": False,
        }

    guard.close()
    assert entered.wait(timeout=1.0)
    summary = reconciler.shutdown(timeout=0.05)
    assert summary["thread_alive"] is True
    assert summary["clean"] is False
    assert calls["count"] == 2  # No concurrent 3rd call during shutdown
    release.set()
    if reconciler._thread is not None:
        reconciler._thread.join(timeout=1.0)


def test_shutdown_terminate_process_failure_and_wait_timeout(monkeypatch):
    guard, api, reconciler, closed_handles, _ = _make_guard_with_fake_api(
        monkeypatch,
        wait_results=[1, 1, 1, 1, 1, 1],
    )
    monkeypatch.setattr(api, "terminate_process", lambda h, code=1: False)
    with api._unconfirmed_lock:
        api._unconfirmed_terminations[6464] = {
            "pid": 6464,
            "hProcess": 6301,
            "hThread": 6302,
            "process_terminated": False,
            "reconciling": False,
        }

    guard.close()
    summary = reconciler.shutdown(timeout=0.1)
    assert summary["clean"] is False
    assert summary["inconclusive_containment_pids"] == [6464]
    assert 6301 not in closed_handles
    assert 6302 not in closed_handles


def test_shutdown_no_double_close_and_no_concurrent_reconciliation(monkeypatch):
    # guard.close(): p_handle(6401) closes True, t_handle(6402) closes False, job(99901) True
    # shutdown(): t_handle(6402) closes True
    guard, api, reconciler, closed_handles, terminated_handles = _make_guard_with_fake_api(
        monkeypatch,
        close_results=[True, False, True, True],
    )
    with api._unconfirmed_lock:
        api._unconfirmed_terminations[6565] = {
            "pid": 6565,
            "hProcess": 6401,
            "hThread": 6402,
            "process_terminated": True,
            "reconciling": False,
        }

    guard.close()
    summary = reconciler.shutdown(timeout=0.2)
    assert summary["clean"] is True
    assert closed_handles.count(6401) == 1
    assert closed_handles.count(6402) == 2
    assert terminated_handles == []


def test_shutdown_inconclusive_auto_recovers_without_manual_reconcile(monkeypatch):
    import time

    guard, api, reconciler, closed_handles, _ = _make_guard_with_fake_api(
        monkeypatch,
        wait_results=[1, 1, 1, 1, 1],
    )
    reconciler._retry_interval_seconds = 0.02

    with api._unconfirmed_lock:
        api._unconfirmed_terminations[6666] = {
            "pid": 6666,
            "hProcess": 6501,
            "hThread": 6502,
            "process_terminated": False,
            "reconciling": False,
        }

    guard.close()
    summary = reconciler.shutdown(timeout=0.1)
    assert summary["clean"] is False
    assert summary["operational_failure"] is True
    assert summary["thread_alive"] is True
    assert summary["inconclusive_containment_pids"] == [6666]

    # Sem chamada manual a reconcile_once(): a thread de contenção deve recuperar automaticamente
    thread = reconciler._thread
    assert thread is not None
    thread.join(timeout=2.0)
    assert not thread.is_alive()
    assert reconciler.get_pending_pids() == []
    assert reconciler.get_operational_state()["operational_failure"] is False
    assert reconciler.adopt(api) is False
    assert closed_handles.count(6501) == 1
    assert closed_handles.count(6502) == 1
