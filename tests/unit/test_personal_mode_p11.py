"""Testes de hardening da Sprint P1.1 do Personal Mode."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import pytest

from personal_mode.cli import main as cli_main
from personal_mode.config import PersonalModeConfig
from personal_mode.cost_tracker import (
    CostBudgetExceededError,
    CostTracker,
    DuplicateReservationError,
    PaidOperationNotAuthorizedError,
    ReservationStatus,
    UnknownCostEstimateError,
)
from personal_mode.store import (
    ConcurrentStateUpdateError,
    DuplicateExecutionError,
    InvalidStateTransitionError,
    PersonalProjectStore,
    ProjectStatus,
)


def _advance_to_awaiting_approval(store: PersonalProjectStore, project_id: str) -> None:
    steps = [
        (ProjectStatus.SCRIPT_READY, "SCRIPT_READY"),
        (ProjectStatus.PLAN_READY, "PLAN_READY"),
        (ProjectStatus.NARRATION_READY, "NARRATION_READY"),
        (ProjectStatus.MEDIA_READY, "MEDIA_READY"),
        (ProjectStatus.SUBTITLE_READY, "SUBTITLE_READY"),
        (ProjectStatus.RENDERED, "RENDERED"),
        (ProjectStatus.AWAITING_APPROVAL, "AWAITING_APPROVAL"),
    ]
    for st, stage in steps:
        store.update_stage(project_id, status=st, current_stage=stage)


# ============================================================================
# 1. RECUPERAÇÃO DE LOCKS ABANDONADOS
# ============================================================================


def test_lock_acquired_and_released_normally(tmp_path: Path) -> None:
    store = PersonalProjectStore(tmp_path / "projects.db")
    proj = store.create_project(topic="Lock normal")
    token = store.acquire_lock(proj.project_id)
    info = store.get_lock_info(proj.project_id)
    assert info is not None
    assert info["owner_token"] == token
    assert info["owner_pid"] == os.getpid()
    assert store.heartbeat_lock(proj.project_id, token) is True
    assert store.release_lock(proj.project_id, token) is True
    assert store.get_lock_info(proj.project_id) is None


def test_lock_double_release_and_invalid_token(tmp_path: Path) -> None:
    store = PersonalProjectStore(tmp_path / "projects.db")
    proj = store.create_project(topic="Double release")
    token = store.acquire_lock(proj.project_id)

    assert store.release_lock(proj.project_id, "wrong_token") is False
    assert store.get_lock_info(proj.project_id) is not None

    assert store.release_lock(proj.project_id, token) is True
    assert store.release_lock(proj.project_id, token) is False


def test_lock_blocks_active_second_process(tmp_path: Path) -> None:
    db_path = tmp_path / "projects.db"
    store = PersonalProjectStore(db_path)
    proj = store.create_project(topic="Segundo processo")

    proc = subprocess.Popen(
        [
            sys.executable,
            "-c",
            (
                "import time; from personal_mode.store import PersonalProjectStore; "
                f"s = PersonalProjectStore(r'{db_path}'); "
                f"s.acquire_lock('{proj.project_id}', owner_token='sub_tok'); "
                "print('LOCK_ACQUIRED', flush=True); "
                "time.sleep(5)"
            ),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        ready_line = proc.stdout.readline().strip() if proc.stdout else ""
        assert ready_line == "LOCK_ACQUIRED", f"Filho não adquiriu lock (returncode={proc.poll()}, stderr={proc.stderr.read() if proc.stderr else ''})"
        assert proc.poll() is None

        lock_info = store.get_lock_info(proj.project_id)
        assert lock_info is not None
        assert lock_info["owner_pid"] == proc.pid
        assert lock_info["process_creation_time"] is not None
        assert bool(lock_info["hostname"])

        with pytest.raises(DuplicateExecutionError):
            store.acquire_lock(proj.project_id, owner_token="parent_tok")
    finally:
        proc.terminate()
        proc.wait(timeout=5)


def test_lock_recovers_after_normal_and_abrupt_process_exit(tmp_path: Path) -> None:
    db_path = tmp_path / "projects.db"
    store = PersonalProjectStore(db_path)
    proj = store.create_project(topic="Processo morto")

    # Processo encerrado normalmente sem liberar lock
    p1 = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "from personal_mode.store import PersonalProjectStore; "
                f"s = PersonalProjectStore(r'{db_path}'); "
                f"s.acquire_lock('{proj.project_id}', owner_token='dead_tok')"
            ),
        ],
        check=True,
    )
    assert p1.returncode == 0
    recovered_tok = store.acquire_lock(proj.project_id, owner_token="new_tok")
    assert recovered_tok == "new_tok"
    store.release_lock(proj.project_id, recovered_tok)

    # Processo encerrado abruptamente (kill)
    p2 = subprocess.Popen(
        [
            sys.executable,
            "-c",
            (
                "import time; from personal_mode.store import PersonalProjectStore; "
                f"s = PersonalProjectStore(r'{db_path}'); "
                f"s.acquire_lock('{proj.project_id}', owner_token='killed_tok'); "
                "time.sleep(30)"
            ),
        ]
    )
    deadline = time.time() + 4.0
    while time.time() < deadline:
        if store.get_lock_info(proj.project_id) is not None:
            break
        time.sleep(0.05)
    p2.kill()
    p2.wait(timeout=5)

    recovered_tok2 = store.acquire_lock(proj.project_id, owner_token="after_kill_tok")
    assert recovered_tok2 == "after_kill_tok"


def test_lock_detects_pid_reuse(tmp_path: Path) -> None:
    db_path = tmp_path / "projects.db"
    store = PersonalProjectStore(db_path)
    proj = store.create_project(topic="PID reutilizado")

    # Simula lock pertencente ao PID atual, mas com creation_time diferente (PID reutilizado)
    with store._connect() as conn:
        conn.execute("BEGIN;")
        conn.execute(
            """
            INSERT INTO project_locks (
                project_id, owner_token, pid, owner_pid,
                process_creation_time, hostname, acquired_at, heartbeat_at, lock_status
            ) VALUES (?, 'old_tok', ?, ?, ?, ?, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z', 'ACTIVE')
            """,
            (proj.project_id, os.getpid(), os.getpid(), 12345.0, store.acquire_lock.__globals__["_get_hostname"]()),
        )
        conn.execute("COMMIT;")

    tok = store.acquire_lock(proj.project_id, owner_token="reused_recovery")
    assert tok == "reused_recovery"


def test_lock_blocks_inaccessible_process_and_different_hostname(tmp_path: Path) -> None:
    store = PersonalProjectStore(tmp_path / "projects.db")
    proj = store.create_project(topic="Inacessivel e Hostname")

    with store._connect() as conn:
        conn.execute("BEGIN;")
        conn.execute(
            """
            INSERT INTO project_locks (
                project_id, owner_token, pid, owner_pid,
                process_creation_time, hostname, acquired_at, heartbeat_at, lock_status
            ) VALUES (?, 'other_host_tok', 99999, 99999, NULL, 'remote-machine-xyz', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z', 'ACTIVE')
            """,
            (proj.project_id,),
        )
        conn.execute("COMMIT;")

    with pytest.raises(DuplicateExecutionError):
        store.acquire_lock(proj.project_id, owner_token="local_tok")

    assert store.force_release_lock(proj.project_id, reason="admin_test") is True

    store.acquire_lock(proj.project_id, owner_token="owner_tok")
    with patch("personal_mode.store._check_process_status", return_value="INACCESSIBLE"):
        with pytest.raises(DuplicateExecutionError):
            store.acquire_lock(proj.project_id, owner_token="intruder_tok")


def test_lock_concurrent_recovery_only_one_wins(tmp_path: Path) -> None:
    db_path = tmp_path / "projects.db"
    store = PersonalProjectStore(db_path)
    proj = store.create_project(topic="Concorrencia")

    with store._connect() as conn:
        conn.execute("BEGIN;")
        conn.execute(
            """
            INSERT INTO project_locks (
                project_id, owner_token, pid, owner_pid,
                process_creation_time, hostname, acquired_at, heartbeat_at, lock_status
            ) VALUES (?, 'dead_tok', 99999999, 99999999, 1.0, ?, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z', 'ACTIVE')
            """,
            (proj.project_id, store.acquire_lock.__globals__["_get_hostname"]()),
        )
        conn.execute("COMMIT;")

    def worker(idx: int) -> str:
        s = PersonalProjectStore(db_path)
        return s.acquire_lock(proj.project_id, owner_token=f"worker_{idx}")

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(worker, 1)
        f2 = pool.submit(worker, 2)
        results = []
        errors = []
        for f in (f1, f2):
            try:
                results.append(f.result())
            except DuplicateExecutionError as exc:
                errors.append(exc)

    assert len(results) == 1
    assert len(errors) == 1


# ============================================================================
# 2. COST TRACKER E RESERVA DE ORÇAMENTO
# ============================================================================


def test_cost_tracker_authorization_and_unknown_cost_policy(tmp_path: Path) -> None:
    store = PersonalProjectStore(tmp_path / "projects.db")
    proj = store.create_project(topic="Orçamento", max_cost_usd=0.50)

    blocked = CostTracker(store, allow_paid_calls=False)
    with pytest.raises(PaidOperationNotAuthorizedError):
        blocked.reserve_budget(proj.project_id, provider="openai", operation="tts", estimated_cost_usd=0.10)

    allowed = CostTracker(store, allow_paid_calls=True)
    with pytest.raises(UnknownCostEstimateError):
        allowed.check_before_paid_operation(proj.project_id, provider="openai", operation="tts", estimated_cost_usd=None)
    with pytest.raises(UnknownCostEstimateError):
        allowed.reserve_budget(proj.project_id, provider="openai", operation="tts", estimated_cost_usd=None)

    res_id = allowed.reserve_budget(
        proj.project_id,
        provider="openai",
        operation="tts",
        estimated_cost_usd=None,
        allow_unknown_cost=True,
        reason="manual_override",
    )
    res = allowed.get_reservation(res_id)
    assert res is not None
    assert res["allow_unknown_cost"] == 1
    assert res["reason"] == "manual_override"


def test_cost_tracker_reserve_commit_release_and_over_budget(tmp_path: Path) -> None:
    store = PersonalProjectStore(tmp_path / "projects.db")
    proj = store.create_project(topic="Reservas", max_cost_usd=0.50)
    tracker = CostTracker(store, allow_paid_calls=True)

    with pytest.raises(CostBudgetExceededError):
        tracker.reserve_budget(proj.project_id, provider="openai", operation="script", estimated_cost_usd=0.60)

    r1 = tracker.reserve_budget(proj.project_id, provider="openai", operation="script", estimated_cost_usd=0.30)
    with pytest.raises(DuplicateReservationError):
        tracker.reserve_budget(
            proj.project_id, provider="openai", operation="script", estimated_cost_usd=0.10, reservation_id=r1
        )

    # Segunda reserva simultânea excede 0.50 (0.30 + 0.25 > 0.50)
    with pytest.raises(CostBudgetExceededError):
        tracker.reserve_budget(proj.project_id, provider="elevenlabs", operation="tts", estimated_cost_usd=0.25)

    # Liberação após falha devolve orçamento
    r2 = tracker.reserve_budget(proj.project_id, provider="elevenlabs", operation="tts", estimated_cost_usd=0.20)
    assert tracker.release_reservation(r2, status=ReservationStatus.FAILED, reason="api_timeout") is True

    # Commit com custo real maior que estimado
    tracker.commit_reservation(r1, actual_cost_usd=0.35, model="gpt-4o-mini")
    with pytest.raises(DuplicateReservationError):
        tracker.commit_reservation(r1, actual_cost_usd=0.35)

    updated = store.get_project(proj.project_id)
    assert updated is not None
    assert abs(updated.actual_cost - 0.35) < 1e-6


def test_cost_tracker_concurrent_reservations_and_recovery(tmp_path: Path) -> None:
    db_path = tmp_path / "projects.db"
    store = PersonalProjectStore(db_path)
    proj = store.create_project(topic="Concorrencia custo", max_cost_usd=0.50)

    def reserve_worker(_: int) -> str:
        t = CostTracker(PersonalProjectStore(db_path), allow_paid_calls=True)
        return t.reserve_budget(proj.project_id, provider="openai", operation="script", estimated_cost_usd=0.30)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(reserve_worker, i) for i in range(2)]
        ok = []
        exceeded = []
        for f in futures:
            try:
                ok.append(f.result())
            except CostBudgetExceededError as exc:
                exceeded.append(exc)

    assert len(ok) == 1
    assert len(exceeded) == 1

    tracker = CostTracker(store, allow_paid_calls=True)
    # Política P1.2: reserva de processo ativo permanece RESERVED
    recovered = tracker.recover_abandoned_reservations(proj.project_id)
    assert recovered == []
    res = tracker.get_reservation(ok[0])
    assert res is not None
    assert res["status"] == ReservationStatus.RESERVED.value

    # Reserva realmente abandonada (processo morto) deve ser recuperada para FAILED
    dead_proc = subprocess.run([sys.executable, "-c", "pass"], check=True)
    assert dead_proc.returncode == 0
    dead_res_id = tracker.reserve_budget(
        proj.project_id,
        provider="openai",
        operation="tts",
        estimated_cost_usd=0.10,
        owner_pid=dead_proc.pid if hasattr(dead_proc, "pid") else 999999,
    )
    recovered_dead = tracker.recover_abandoned_reservations(proj.project_id)
    assert recovered_dead == [dead_res_id]
    dead_res = tracker.get_reservation(dead_res_id)
    assert dead_res is not None
    assert dead_res["status"] == ReservationStatus.FAILED.value


# ============================================================================
# 3. DEFAULTS DA CLI
# ============================================================================


def test_cli_defaults_env_override_and_config_cmd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    monkeypatch.setenv("DCF_PERSONAL_DIR", str(tmp_path / "env_dir"))
    monkeypatch.setenv("DCF_PERSONAL_MAX_COST_USD", "1.25")
    monkeypatch.setenv("DCF_PERSONAL_LANGUAGE", "en-US")
    monkeypatch.setenv("DCF_PERSONAL_DURATION_S", "240")
    monkeypatch.setenv("DCF_PERSONAL_FPS", "60")
    monkeypatch.setenv("DCF_PERSONAL_RESOLUTION", "3840x2160")
    monkeypatch.setenv("DCF_PERSONAL_CODEC", "h265")

    assert cli_main(["config"]) == 0
    cfg_out = json.loads(capsys.readouterr().out)
    assert cfg_out["max_cost_per_video_usd"] == 1.25
    assert cfg_out["default_language"] == "en-US"
    assert cfg_out["video_fps"] == 60

    assert cli_main(["new", "--topic", "Env defaults"]) == 0
    proj_env = json.loads(capsys.readouterr().out)
    assert proj_env["max_cost_usd"] == 1.25
    assert proj_env["language"] == "en-US"
    assert proj_env["duration"] == 240

    # CLI sobrescreve env
    assert cli_main(["new", "--topic", "CLI override", "--max-cost", "0.75", "--language", "es-ES"]) == 0
    proj_cli = json.loads(capsys.readouterr().out)
    assert proj_cli["max_cost_usd"] == 0.75
    assert proj_cli["language"] == "es-ES"


def test_cli_invalid_env_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DCF_PERSONAL_MAX_COST_USD", "-5.0")
    with pytest.raises(ValueError):
        PersonalModeConfig.from_env(tmp_path)


# ============================================================================
# 4. STATE MACHINE DO PERSONAL MODE
# ============================================================================


def test_state_machine_valid_invalid_and_final_states(tmp_path: Path) -> None:
    store = PersonalProjectStore(tmp_path / "projects.db")
    proj = store.create_project(topic="State machine")

    # Aprovação/rejeição antes da revisão deve falhar
    with pytest.raises(ValueError):
        store.approve_project(proj.project_id)
    with pytest.raises(ValueError):
        store.reject_project(proj.project_id, reason="cedo")
    with pytest.raises(InvalidStateTransitionError):
        store.update_stage(proj.project_id, status=ProjectStatus.APPROVED, current_stage="APPROVED")

    _advance_to_awaiting_approval(store, proj.project_id)
    approved = store.approve_project(proj.project_id)
    assert approved.status == ProjectStatus.APPROVED.value

    # Estado final não pode ser reaberto
    with pytest.raises(InvalidStateTransitionError):
        store.update_stage(proj.project_id, status=ProjectStatus.RENDERING, current_stage="RENDERING")

    history = store.get_state_history(proj.project_id)
    assert len(history) >= 8
    assert history[0]["new_status"] == ProjectStatus.CREATED.value
    assert history[-1]["new_status"] == ProjectStatus.APPROVED.value


def test_state_machine_concurrent_update_and_failure(tmp_path: Path) -> None:
    store = PersonalProjectStore(tmp_path / "projects.db")
    proj = store.create_project(topic="Concorrencia estado")

    store.update_stage(
        proj.project_id,
        status=ProjectStatus.SCRIPT_READY,
        current_stage="SCRIPT_READY",
        expected_status=ProjectStatus.CREATED,
    )
    with pytest.raises(ConcurrentStateUpdateError):
        store.update_stage(
            proj.project_id,
            status=ProjectStatus.PLAN_READY,
            current_stage="PLAN_READY",
            expected_status=ProjectStatus.CREATED,
        )

    failed = store.update_stage(
        proj.project_id,
        status=ProjectStatus.FAILED,
        current_stage="PLAN_GENERATING",
        error_message="Erro simulado",
    )
    assert failed.status == ProjectStatus.FAILED.value
    assert len(store.get_failures(proj.project_id)) == 1
