"""
Testes de regressão da Sprint P0.19.5:
- Validação semântica de ação (rejeição de cartões de crédito, entrevista, equipamento genérico, código genérico)
- Deduplicação visual
- Quality Gate P0.19.5 (duração 85-95s, consistência de áudio, True Peak <= -1.0 dBTP, cenas estáticas, legendas, renderização)
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

from agents.video_director.asset_validator_p0193 import validate_asset_for_scene
from agents.video_director.quality_gate_p019 import evaluate_p019_quality_gate


def _base_qg_kwargs(**overrides: Any) -> Dict[str, Any]:
    base: Dict[str, Any] = {
        "render_integrity": True,
        "subtitle_integrity": True,
        "final_audio_mix_quality": 92.0,
        "true_peak_dbtp": -1.5,
        "hook_strength": 92.0,
        "hook_visual_impact": 90.0,
        "hook_audio_impact": 91.0,
        "hook_clarity": 94.0,
        "narrative_promise_clarity": 93.0,
        "curiosity_gap_quality": 91.0,
        "open_loop_resolution_rate": 100.0,
        "scene_narration_alignment": 92.0,
        "visual_semantic_relevance": 92.0,
        "historical_accuracy": 96.0,
        "visual_diversity": 94.0,
        "editorial_pacing": 92.0,
        "music_composition_quality": 92.0,
        "music_script_relevance": 93.0,
        "transition_sfx_audibility": "VERIFIED",
        "transition_sfx_alignment": "VERIFIED",
        "ffprobe_info": {
            "duration_s": 89.5,
            "actual_video_resolution": "1920x1080",
            "actual_video_fps": 30.0,
            "actual_video_bitrate_kbps": 8000.0,
            "has_audio_stream": True,
        },
        "storyboard_panel_count": 0,
        "documentary_asset_count": 14,
        "generic_visual_fallback_count": 0,
        "duplicate_visual_asset_count": 0,
        "sfx_transition_timestamp_error_ms": 0.0,
        "music_human_validation_status": "NOT_HUMAN_VERIFIED",
        "subtitle_audio_alignment": True,
        "asset_visual_identity_verified": True,
        "historical_context_verified": True,
        "min_duration_s": 85.0,
        "max_duration_s": 95.0,
        "audio_mix_true_peak_dbtp": -1.5,
        "sound_design_true_peak_dbtp": -1.5,
        "max_static_scene_duration_s": 7.5,
        "actual_rendered_frame_match": True,
        "actual_asset_content_verified": True,
    }
    base.update(overrides)
    return base


def test_reject_credit_cards_for_loan_denial(tmp_path: Path) -> None:
    p = tmp_path / "cards.jpg"
    p.write_bytes(b"fake-img-1")
    ok, res = validate_asset_for_scene(
        scene_id="s01",
        asset_path=p,
        asset_description="credit card on table",
        narration_excerpt="Um pedido de empréstimo negado em dois segundos.",
        historical_period="Contemporâneo",
        seen_hashes=set(),
    )
    assert not ok
    assert "credit_card" in res["reason"]


def test_reject_job_interview_for_automated_resume_filter(tmp_path: Path) -> None:
    p = tmp_path / "interview.jpg"
    p.write_bytes(b"fake-img-2")
    ok, res = validate_asset_for_scene(
        scene_id="s02",
        asset_path=p,
        asset_description="manager interviewing for a job",
        narration_excerpt="Uma vaga de emprego filtrada antes mesmo de um humano ler seu currículo.",
        historical_period="Contemporâneo",
        seen_hashes=set(),
    )
    assert not ok
    assert "interview" in res["reason"]


def test_reject_generic_photo_gear_for_technocracy_inc(tmp_path: Path) -> None:
    p = tmp_path / "camera.jpg"
    p.write_bytes(b"fake-img-3")
    ok, res = validate_asset_for_scene(
        scene_id="s05",
        asset_path=p,
        asset_description="Camera Walsh 1940 Patent Art Blueprint",
        narration_excerpt="Engenheiros da Technocracy Inc. propuseram medir tudo em energia.",
        historical_period="Anos 1930",
        seen_hashes=set(),
    )
    assert not ok
    assert "generic_gear" in res["reason"]


def test_reject_generic_code_for_credit_scoring(tmp_path: Path) -> None:
    p = tmp_path / "code.png"
    p.write_bytes(b"fake-img-4")
    ok, res = validate_asset_for_scene(
        scene_id="s08",
        asset_path=p,
        asset_description="Software developer programming code on computer",
        narration_excerpt="Hoje, birôs de crédito classificam pessoas por modelos opacos.",
        historical_period="Contemporâneo",
        seen_hashes=set(),
    )
    assert not ok
    assert "generic_code" in res["reason"]


def test_visual_deduplication(tmp_path: Path) -> None:
    p1 = tmp_path / "a.jpg"
    p2 = tmp_path / "b.jpg"
    p1.write_bytes(b"identical-bytes")
    p2.write_bytes(b"identical-bytes")
    seen: set[str] = set()
    ok1, _ = validate_asset_for_scene(
        scene_id="s1", asset_path=p1, asset_description="factory",
        narration_excerpt="Fábricas fecharam.", historical_period="Anos 1930", seen_hashes=seen,
    )
    ok2, res2 = validate_asset_for_scene(
        scene_id="s2", asset_path=p2, asset_description="factory",
        narration_excerpt="Outra cena.", historical_period="Anos 1930", seen_hashes=seen,
    )
    assert ok1
    assert not ok2
    assert res2["reason"] == "duplicate_asset_hash"


def test_quality_gate_p0195_approves_valid_90s_pilot() -> None:
    qg = evaluate_p019_quality_gate(**_base_qg_kwargs())
    assert qg["approved"] is True
    assert qg["blocking_issues"] == []


def test_quality_gate_rejects_short_duration_like_v10() -> None:
    qg = evaluate_p019_quality_gate(**_base_qg_kwargs(
        ffprobe_info={
            "duration_s": 58.57,
            "actual_video_resolution": "1920x1080",
            "actual_video_fps": 30.0,
            "actual_video_bitrate_kbps": 8000.0,
            "has_audio_stream": True,
        }
    ))
    assert qg["approved"] is False
    assert any("actual_video_duration" in x for x in qg["blocking_issues"])


def test_quality_gate_rejects_audio_report_divergence() -> None:
    qg = evaluate_p019_quality_gate(**_base_qg_kwargs(
        audio_mix_true_peak_dbtp=-1.5,
        sound_design_true_peak_dbtp=-0.4,
    ))
    assert qg["approved"] is False
    assert any("audio_report_consistency_failed" in x for x in qg["blocking_issues"])


def test_quality_gate_rejects_excessive_static_scene() -> None:
    qg = evaluate_p019_quality_gate(**_base_qg_kwargs(max_static_scene_duration_s=14.0))
    assert qg["approved"] is False
    assert any("static_scene_duration" in x for x in qg["blocking_issues"])


def test_quality_gate_rejects_true_peak_above_limit() -> None:
    qg = evaluate_p019_quality_gate(**_base_qg_kwargs(true_peak_dbtp=-0.4))
    assert qg["approved"] is False
    assert any("true_peak_dbtp" in x for x in qg["blocking_issues"])


def test_quality_gate_rejects_frame_mismatch_and_subtitle_desync() -> None:
    qg = evaluate_p019_quality_gate(**_base_qg_kwargs(
        actual_rendered_frame_match=False,
        subtitle_audio_alignment=False,
        render_integrity=False,
    ))
    assert qg["approved"] is False
    assert len(qg["blocking_issues"]) >= 3
