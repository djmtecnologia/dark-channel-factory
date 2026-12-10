"""Automated tests for Sprint P0.19.2 (Subtitles, 5-Hook Director, Quality Gate)."""
from __future__ import annotations

from agents.video_director.hook_director import generate_hook_candidates
from agents.video_director.quality_gate_p019 import evaluate_p019_quality_gate
from agents.video_editor.subtitle_style_p0192 import (
    P0192_SUBTITLE_STYLE,
    format_semantic_two_lines,
    validate_subtitle_style,
)


def test_subtitle_style_rejects_white_and_oversized() -> None:
    bad = {**P0192_SUBTITLE_STYLE, "color_hex": "#FFFFFF", "ass_primary_colour": "&H00FFFFFF", "target_px_1080p": 72}
    res = validate_subtitle_style(bad)
    assert res["subtitle_color_verified"] is False
    assert res["subtitle_font_size_verified"] is False
    assert res["subtitle_readability_verified"] is False


def test_subtitle_style_accepts_yellow_34px() -> None:
    res = validate_subtitle_style(P0192_SUBTITLE_STYLE)
    assert res["subtitle_color_verified"] is True
    assert res["subtitle_font_size_verified"] is True
    assert res["subtitle_position_verified"] is True
    assert res["subtitle_readability_verified"] is True


def test_semantic_two_lines() -> None:
    txt = format_semantic_two_lines("Um pedido de empréstimo negado em dois segundos por um sistema invisível.")
    assert len(txt.splitlines()) <= 2


def test_hook_director_generates_five_proposals() -> None:
    bundle = generate_hook_candidates("Tecnocracia", "Roteiro teste.")
    assert len(bundle["candidates"]) == 5
    assert "Você pode votar para escolher quem governa seu país" not in bundle["selected_hook"]["narration_text"]
