"""Testes do pipeline audiovisual end-to-end no Personal Mode."""
from __future__ import annotations

from pathlib import Path

from personal_mode.config import PersonalModeConfig
from personal_mode.pipeline import (
    _build_structured_ptbr_scenes,
    _collect_local_broll,
    probe_video_ffprobe,
    run_personal_pipeline,
)
from personal_mode.store import PersonalProjectStore, ProjectStatus


def test_structured_ptbr_scenes_has_5_scenes():
    scenes = _build_structured_ptbr_scenes("Inteligência Artificial", target_duration_s=40)
    assert len(scenes) == 5
    assert scenes[0]["scene_type"] == "hook"
    assert scenes[-1]["scene_type"] == "cta"
    assert all(s["narration"] for s in scenes)


def test_collect_local_broll_returns_dict_for_all_scenes():
    scenes = _build_structured_ptbr_scenes("Teste", target_duration_s=30)
    broll = _collect_local_broll(scenes)
    assert set(broll.keys()) == {1, 2, 3, 4, 5}


def test_run_personal_pipeline_and_human_approval(tmp_path, monkeypatch):
    cfg = PersonalModeConfig.from_env(str(tmp_path))
    cfg.ensure_directories()
    store = PersonalProjectStore(cfg.db_path)
    proj = store.create_project(
        topic="Automação Audiovisual",
        language="pt-BR",
        duration=35,
    )

    dummy_mp4 = tmp_path / f"{proj.project_id}_final.mp4"
    dummy_mp4.write_bytes(b"fake-mp4-content")

    monkeypatch.setattr(
        "personal_mode.pipeline._generate_narration_with_fallback",
        lambda scenes, job_uuid, language: ([str(tmp_path / "s1.mp3")] * len(scenes), False, True),
    )
    monkeypatch.setattr("personal_mode.pipeline.get_audio_duration", lambda p: 7.0)
    monkeypatch.setattr("personal_mode.pipeline.generate_hormozi_subtitles", lambda **kw: None)
    monkeypatch.setattr("personal_mode.pipeline.assemble_video", lambda **kw: str(dummy_mp4))
    monkeypatch.setattr(
        "personal_mode.pipeline.probe_video_ffprobe",
        lambda p: {
            "valid": True,
            "duration_s": 35.0,
            "size_bytes": 1024,
            "video_codec": "h264",
            "pix_fmt": "yuv420p",
            "width": 1920,
            "height": 1080,
            "fps": "30/1",
            "audio_codec": "aac",
            "has_audio": True,
        },
    )

    result = run_personal_pipeline(store=store, cfg=cfg, project_id=proj.project_id)
    assert result.status == ProjectStatus.AWAITING_APPROVAL.value
    assert Path(result.video_path).exists()

    updated = store.get_project(proj.project_id)
    assert updated is not None
    assert updated.status == ProjectStatus.AWAITING_APPROVAL
    assert updated.final_video_path == str(dummy_mp4)

    approved = store.approve_project(proj.project_id)
    assert approved.status == ProjectStatus.APPROVED
