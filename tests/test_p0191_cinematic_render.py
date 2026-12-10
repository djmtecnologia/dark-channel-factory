"""Automated tests for Sprint P0.19.1 (Cinematic Render & Quality Gate)."""
from __future__ import annotations

from agents.video_director.quality_gate_p019 import evaluate_p019_quality_gate
from agents.video_director.scene_narration_mapper import validate_visual_candidate


def _base_valid_kwargs() -> dict:
    return {
        "render_integrity": True,
        "subtitle_integrity": True,
        "final_audio_mix_quality": 92.0,
        "true_peak_dbtp": -1.2,
        "hook_strength": 93.0,
        "hook_visual_impact": 92.0,
        "hook_audio_impact": 91.0,
        "hook_clarity": 95.0,
        "narrative_promise_clarity": 94.0,
        "curiosity_gap_quality": 90.0,
        "open_loop_resolution_rate": 100.0,
        "scene_narration_alignment": 95.0,
        "visual_semantic_relevance": 95.0,
        "historical_accuracy": 98.0,
        "visual_diversity": 92.0,
        "editorial_pacing": 91.0,
        "music_composition_quality": 93.0,
        "music_script_relevance": 94.0,
        "transition_sfx_audibility": "VERIFIED",
        "transition_sfx_alignment": "VERIFIED",
        "ffprobe_info": {
            "actual_video_resolution": "1920x1080",
            "actual_video_fps": 30.0,
            "actual_video_bitrate_kbps": 9000.0,
            "has_audio_stream": True,
        },
        "storyboard_panel_count": 0,
        "documentary_asset_count": 8,
        "generic_visual_fallback_count": 0,
    }


def test_blocks_storyboard_panels() -> None:
    kw = _base_valid_kwargs()
    kw["storyboard_panel_count"] = 3
    res = evaluate_p019_quality_gate(**kw)
    assert res["approved"] is False
    assert any("storyboard_panel_count" in b for b in res["blocking_issues"])


def test_blocks_low_resolution_and_fps() -> None:
    kw = _base_valid_kwargs()
    kw["ffprobe_info"] = {
        "actual_video_resolution": "1280x720",
        "actual_video_fps": 25.0,
        "actual_video_bitrate_kbps": 116.0,
        "has_audio_stream": True,
    }
    res = evaluate_p019_quality_gate(**kw)
    assert res["approved"] is False
    assert len(res["blocking_issues"]) >= 3


def test_blocks_zero_documentary_assets() -> None:
    kw = _base_valid_kwargs()
    kw["documentary_asset_count"] = 0
    res = evaluate_p019_quality_gate(**kw)
    assert res["approved"] is False


def test_rejects_generic_robot_and_anachronism() -> None:
    ok_robot, _ = validate_visual_candidate("humanoid_robot.jpg", "Decisões de crédito", "Contemporâneo")
    assert ok_robot is False
    ok_anach, _ = validate_visual_candidate("modern_lab_2024.jpg", "Grande Depressão", "Anos 1930")
    assert ok_anach is False
