"""Automated tests for Sprint P0.19.3 (Asset Validator, Open Loops, SFX Sync, Quality Gate)."""
from __future__ import annotations

from pathlib import Path
from agents.video_director.asset_validator_p0193 import validate_asset_for_scene
from agents.video_director.quality_gate_p019 import evaluate_p019_quality_gate
from agents.video_director.storytelling_director import build_storytelling_direction_brief


def test_rejects_tesla_in_1930s_scene(tmp_path: Path) -> None:
    p = tmp_path / "tesla.jpg"
    p.write_bytes(b"fake_image_bytes")
    ok, info = validate_asset_for_scene(
        scene_id="pilot_s05",
        asset_path=p,
        asset_description="Tesla Model S electric car",
        narration_excerpt="Engenheiros fundaram a Technocracy Inc. nos anos 1930.",
        historical_period="Anos 1930",
        seen_hashes=set(),
    )
    assert ok is False
    assert "anachronism_modern_vehicle" in info["reason"]


def test_rejects_duplicate_asset_hash(tmp_path: Path) -> None:
    p1 = tmp_path / "img1.jpg"
    p2 = tmp_path / "img2.jpg"
    p1.write_bytes(b"same_content")
    p2.write_bytes(b"same_content")
    seen: set[str] = set()
    ok1, _ = validate_asset_for_scene(
        scene_id="s1", asset_path=p1, asset_description="ballot", narration_excerpt="voto", historical_period="Contemporâneo", seen_hashes=seen
    )
    ok2, info2 = validate_asset_for_scene(
        scene_id="s2", asset_path=p2, asset_description="ballot", narration_excerpt="voto", historical_period="Contemporâneo", seen_hashes=seen
    )
    assert ok1 is True
    assert ok2 is False
    assert info2["reason"] == "duplicate_asset_hash"


def test_open_loops_never_resolved_same_sentence() -> None:
    script = "Primeira frase. Quem controla as regras? Contexto histórico. Resposta final clara."
    brief = build_storytelling_direction_brief(script, topic="Tecnocracia")
    for loop in brief.open_loops:
        assert loop["opened_at_sentence"] < loop["planned_resolution_sentence"]


def test_quality_gate_blocks_sfx_error_and_duplicates() -> None:
    res = evaluate_p019_quality_gate(
        render_integrity=True,
        subtitle_integrity=True,
        final_audio_mix_quality=92.0,
        true_peak_dbtp=-1.2,
        hook_strength=93.0,
        hook_visual_impact=92.0,
        hook_audio_impact=91.0,
        hook_clarity=95.0,
        narrative_promise_clarity=94.0,
        curiosity_gap_quality=91.0,
        open_loop_resolution_rate=100.0,
        scene_narration_alignment=95.0,
        visual_semantic_relevance=95.0,
        historical_accuracy=98.0,
        visual_diversity=94.0,
        editorial_pacing=92.0,
        music_composition_quality=93.0,
        music_script_relevance=94.0,
        transition_sfx_audibility="VERIFIED",
        transition_sfx_alignment="VERIFIED",
        ffprobe_info={"actual_video_resolution": "1920x1080", "actual_video_fps": 30.0, "actual_video_bitrate_kbps": 9000.0, "has_audio_stream": True},
        storyboard_panel_count=0,
        documentary_asset_count=8,
        duplicate_visual_asset_count=1,
        sfx_transition_timestamp_error_ms=250.0,
    )
    assert res["approved"] is False
