"""Testes unitários da Sprint P1 — Personal Mode."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from personal_mode.cli import main as cli_main
from personal_mode.config import PersonalModeConfig, get_dcf_mode, is_personal_mode
from personal_mode.cost_tracker import (
    CostBudgetExceededError,
    CostTracker,
    PaidOperationNotAuthorizedError,
)
from personal_mode.store import (
    AutoPublishBlockedError,
    DuplicateExecutionError,
    PersonalProjectStore,
    ProjectStatus,
)


def test_dcf_mode_detection(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DCF_MODE", raising=False)
    assert get_dcf_mode() == "standard"
    assert not is_personal_mode()

    monkeypatch.setenv("DCF_MODE", "personal")
    assert get_dcf_mode() == "personal"
    assert is_personal_mode()


def test_project_creation_persistence_and_restart_recovery(tmp_path: Path) -> None:
    db_path = tmp_path / "projects.db"
    store1 = PersonalProjectStore(db_path)
    proj = store1.create_project(
        topic="História da Computação",
        language="pt-BR",
        duration=240,
        video_type="documentary",
        visual_style="cinematic",
        target_audience="tech enthusiasts",
        max_cost_usd=0.75,
    )
    assert proj.project_id.startswith("proj_")
    assert proj.job_id.startswith("job_")
    assert proj.status == ProjectStatus.CREATED.value

    # Simula reinicialização abrindo novo store no mesmo arquivo SQLite
    store2 = PersonalProjectStore(db_path)
    reloaded = store2.get_project(proj.project_id)
    assert reloaded is not None
    assert reloaded.topic == "História da Computação"
    assert reloaded.duration == 240
    assert reloaded.max_cost_usd == pytest.approx(0.75)


def test_duplicate_execution_lock_and_ownership(tmp_path: Path) -> None:
    store = PersonalProjectStore(tmp_path / "projects.db")
    proj = store.create_project(topic="Lock test")

    token = store.acquire_lock(proj.project_id, owner_token="worker-1")
    assert token == "worker-1"

    with pytest.raises(DuplicateExecutionError):
        store.acquire_lock(proj.project_id, owner_token="worker-2")

    # Outro token não pode liberar o lock
    store.release_lock(proj.project_id, owner_token="worker-2")
    with pytest.raises(DuplicateExecutionError):
        store.acquire_lock(proj.project_id, owner_token="worker-2")

    # Dono original libera normalmente
    store.release_lock(proj.project_id, owner_token="worker-1")
    assert store.acquire_lock(proj.project_id, owner_token="worker-2") == "worker-2"


def test_cost_tracker_and_budget_guard(tmp_path: Path) -> None:
    store = PersonalProjectStore(tmp_path / "projects.db")
    proj = store.create_project(topic="Cost test", max_cost_usd=0.20)

    tracker_blocked = CostTracker(store, allow_paid_calls=False)
    with pytest.raises(PaidOperationNotAuthorizedError):
        tracker_blocked.check_before_paid_operation(
            proj.project_id, provider="openai", operation="tts", estimated_cost_usd=0.05
        )

    tracker_ok = CostTracker(store, allow_paid_calls=True)
    tracker_ok.check_before_paid_operation(
        proj.project_id, provider="openai", operation="tts", estimated_cost_usd=0.10
    )
    tracker_ok.record_usage(
        proj.project_id,
        provider="ollama",
        service="copywriter",
        model="llama3",
        calls=1,
        tokens=1200,
        estimated_cost_usd=0.0,
        actual_cost_usd=0.0,
    )
    tracker_ok.record_usage(
        proj.project_id,
        provider="openai",
        service="tts",
        model="gpt-4o-mini-tts",
        calls=1,
        estimated_cost_usd=0.15,
        actual_cost_usd=0.15,
    )

    with pytest.raises(CostBudgetExceededError):
        tracker_ok.check_before_paid_operation(
            proj.project_id, provider="openai", operation="tts", estimated_cost_usd=0.10
        )

    updated = store.get_project(proj.project_id)
    assert updated is not None
    assert updated.actual_cost == pytest.approx(0.15)
    assert len(tracker_ok.list_costs(proj.project_id)) == 2


def test_human_approval_and_auto_publish_block(tmp_path: Path) -> None:
    store = PersonalProjectStore(tmp_path / "projects.db")
    proj = store.create_project(topic="Approval test")

    with pytest.raises(AutoPublishBlockedError):
        store.assert_auto_publish_blocked()

    for st, stage in [
        (ProjectStatus.SCRIPT_READY, "SCRIPT_READY"),
        (ProjectStatus.PLAN_READY, "PLAN_READY"),
        (ProjectStatus.NARRATION_READY, "NARRATION_READY"),
        (ProjectStatus.MEDIA_READY, "MEDIA_READY"),
        (ProjectStatus.SUBTITLE_READY, "SUBTITLE_READY"),
        (ProjectStatus.RENDERED, "RENDERED"),
    ]:
        store.update_stage(proj.project_id, status=st, current_stage=stage)

    store.update_stage(
        proj.project_id,
        status=ProjectStatus.AWAITING_APPROVAL,
        current_stage="AWAITING_APPROVAL",
        final_video_path=str(tmp_path / "final.mp4"),
    )
    approved = store.approve_project(proj.project_id)
    assert approved.status == ProjectStatus.APPROVED.value


def test_cli_new_list_show(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    data_dir = str(tmp_path / "personal_data")
    rc = cli_main(["--data-dir", data_dir, "new", "--topic", "CLI Video", "--duration", "120"])
    assert rc == 0
    created = json.loads(capsys.readouterr().out)
    project_id = created["project_id"]

    rc_list = cli_main(["--data-dir", data_dir, "list"])
    assert rc_list == 0
    listed = json.loads(capsys.readouterr().out)
    assert len(listed) == 1
    assert listed[0]["project_id"] == project_id

    rc_show = cli_main(["--data-dir", data_dir, "show", project_id])
    assert rc_show == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["topic"] == "CLI Video"
    assert shown["costs"] == []
    assert shown["failures"] == []
