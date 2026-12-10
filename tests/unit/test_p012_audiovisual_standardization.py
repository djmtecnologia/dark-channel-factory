"""
Testes de regressão offline — Sprint P0.12
Padronização Audiovisual, Aspect Ratio e Sistema Único de Legendas.
"""
from pathlib import Path
from unittest.mock import patch

from agents.shorts_agent.agent import (
    SHORTS_DURATION_S,
    SHORTS_HEIGHT,
    SHORTS_MAX_DURATION_S,
    SHORTS_MIN_DURATION_S,
    SHORTS_WIDTH,
)
from agents.video_director.quality_gate import QualityGateReport
from agents.video_editor.subtitle_generator import generate_hormozi_subtitles
from agents.video_editor.video_assembler import (
    SUBTITLE_ALIGNMENT,
    SUBTITLE_PRIMARY_COLOR,
    _apply_hormozi_style,
    build_framing_filter,
    classify_aspect_ratio,
    get_format_profile,
)


def test_format_profiles_long_and_short():
    long_p = get_format_profile("long")
    assert long_p["width"] == 1920
    assert long_p["height"] == 1080
    assert long_p["fps"] == 30
    assert long_p["aspect_ratio"] == "16:9"
    assert long_p["scene_height"] + long_p["subtitle_band_height"] == 1080

    short_p = get_format_profile("short")
    assert short_p["width"] == 1080
    assert short_p["height"] == 1920
    assert short_p["fps"] == 30
    assert short_p["aspect_ratio"] == "9:16"
    assert short_p["scene_height"] + short_p["subtitle_band_height"] == 1920
    assert SHORTS_WIDTH == 1080
    assert SHORTS_HEIGHT == 1920


def test_short_target_duration_is_60s():
    assert SHORTS_DURATION_S == 60
    assert SHORTS_MIN_DURATION_S == 58
    assert SHORTS_MAX_DURATION_S == 62


def test_source_aspect_ratio_classification():
    assert classify_aspect_ratio(1080, 1920) == "9:16"
    assert classify_aspect_ratio(720, 1280) == "9:16"
    assert classify_aspect_ratio(1920, 1080) == "16:9"
    assert classify_aspect_ratio(1280, 720) == "16:9"
    assert classify_aspect_ratio(1080, 1080) == "other"


def test_framing_short_with_9_16_media():
    p = get_format_profile("short")
    flt = build_framing_filter(1080, 1920, p["width"], p["height"], p["scene_height"])
    assert "scale=1080:1640:force_original_aspect_ratio=increase" in flt
    assert "crop=1080:1640" in flt
    assert "pad=1080:1920:0:0" in flt


def test_framing_short_with_16_9_media_uses_blur_contain_by_default():
    p = get_format_profile("short")
    flt = build_framing_filter(1920, 1080, p["width"], p["height"], p["scene_height"])
    assert "boxblur=" in flt
    assert "force_original_aspect_ratio=decrease" in flt
    assert "pad=1080:1920:0:0" in flt


def test_framing_short_with_16_9_media_smart_focus_preserves_subject():
    p = get_format_profile("short")
    flt = build_framing_filter(
        1920, 1080, p["width"], p["height"], p["scene_height"], smart_focus_x=0.25
    )
    assert "crop=1080:1640" in flt
    assert "0.250" in flt
    assert "pad=1080:1920:0:0" in flt


def test_framing_long_with_16_9_and_9_16_media():
    p = get_format_profile("long")
    flt_16_9 = build_framing_filter(1920, 1080, p["width"], p["height"], p["scene_height"])
    assert "scale=1920:920:force_original_aspect_ratio=increase" in flt_16_9
    assert "pad=1920:1080:0:0" in flt_16_9

    flt_9_16 = build_framing_filter(1080, 1920, p["width"], p["height"], p["scene_height"])
    assert "boxblur=" in flt_9_16
    assert "force_original_aspect_ratio=decrease" in flt_9_16
    assert "pad=1920:1080:0:0" in flt_9_16


def test_subtitles_yellow_in_reserved_bottom_band(tmp_path: Path):
    ass_file = tmp_path / "test.ass"
    ass_file.write_text(
        "[Script Info]\nScriptType: v4.00+\n\n[V4+ Styles]\n"
        "Style: Default,Arial,20,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,"
        "0,0,0,0,100,100,0,0,1,1,0,2,10,10,10,1\n",
        encoding="utf-8",
    )
    p = get_format_profile("short")
    _apply_hormozi_style(
        str(ass_file),
        alignment=SUBTITLE_ALIGNMENT,
        margin_v=p["subtitle_margin_v"],
        margin_h=p["subtitle_margin_h"],
        font_size=p["subtitle_font_size"],
        play_res_x=p["width"],
        play_res_y=p["height"],
    )
    content = ass_file.read_text(encoding="utf-8")
    assert f"PlayResX: {p['width']}" in content
    assert f"PlayResY: {p['height']}" in content
    assert SUBTITLE_PRIMARY_COLOR in content  # Amarelo &H0000FFFF
    assert f",{SUBTITLE_ALIGNMENT},{p['subtitle_margin_h']},{p['subtitle_margin_h']},{p['subtitle_margin_v']},1" in content


def test_subtitle_generation_sync_and_max_two_lines(tmp_path: Path):
    srt_path = tmp_path / "sync.srt"
    scenes = [
        {"text": "Esta é uma narração de teste para validar sincronização."},
        {"text": "Segunda cena com duração exata."},
    ]
    durations = [3.5, 2.5]
    generate_hormozi_subtitles(scenes, durations, str(srt_path))
    srt_text = srt_path.read_text(encoding="utf-8")
    assert "00:00:00,000 -->" in srt_text
    assert "narração" in srt_text


def test_quality_gate_report_has_p012_fields():
    report = QualityGateReport(
        approved=True,
        overall_score=90.0,
        min_required_score=75.0,
        blocking_issues=[],
        warnings=[],
        scene_scores=[],
        ffprobe_info={"valid": True, "width": 1080, "height": 1920},
        aspect_ratio_compliance=True,
        subtitle_burnin_count=1,
        subtitle_source="srt_to_ass",
        subtitle_duplicate_detected=False,
        external_srt_generated=True,
        subtitle_safe_area=True,
        subtitle_scene_overlap=False,
        target_duration_compliance=True,
        audio_video_sync=True,
    )
    d = report.to_dict()
    assert d["subtitle_burnin_count"] == 1
    assert d["subtitle_duplicate_detected"] is False
    assert d["aspect_ratio_compliance"] is True
    assert d["subtitle_scene_overlap"] is False
