"""
Testes de regressão para Sprint Audiovisual P1.1 — Legendas, Composição e Quality Gate.
"""
from __future__ import annotations

from pathlib import Path
from PIL import Image

from agents.video_director.asset_matcher import LocalVisualComposer
from agents.video_director.quality_gate import AudiovisualQualityGate
from agents.video_director.scene_intelligence import SceneContract, VisualIdentity
from agents.video_editor.subtitle_generator import generate_hormozi_subtitles
from agents.video_editor.video_assembler import (
    SUBTITLE_BORDER_STYLE,
    SUBTITLE_FONT_SIZE,
    SUBTITLE_MARGIN_V,
    _apply_hormozi_style,
)


def _sample_identity() -> VisualIdentity:
    return VisualIdentity(
        project_theme="Como a inteligência artificial está transformando o trabalho nas empresas",
        visual_category="ai_workplace",
        image_style="modern_editorial_dark",
        typography="sans_clean",
        contrast="high",
        lighting="studio_dark",
        composition="editorial_grid",
        palette={
            "bg_primary": "#0D1117",
            "bg_secondary": "#161B22",
            "accent": "#2F81F7",
            "accent_secondary": "#3FB950",
            "text_primary": "#F0F6FC",
            "text_muted": "#8B949E",
        },
        camera_motions=["slow_zoom_in"],
        transitions=["crossfade"],
        subtitle_style="clean_bottom",
        recurring_elements=["grid"],
    )


def _sample_scene(scene_id: str = "scene_1", desc: str = "Descrição editorial completa sem truncamento") -> SceneContract:
    return SceneContract(
        scene_id=scene_id,
        narration_text="A inteligência artificial está transformando o trabalho nas empresas modernas.",
        narration_start=0.0,
        narration_end=10.0,
        visual_description=desc,
        visual_prompt="ai workplace collaboration",
        visual_category="ai_workplace",
        required_visual_elements=["collaboration", "decision"],
        forbidden_visual_elements=["formula_1"],
        asset_match_score=90.0,
        duration_seconds=10.0,
    )


def test_subtitle_style_no_opaque_box_and_proportional_font(tmp_path: Path) -> None:
    assert SUBTITLE_FONT_SIZE == 52
    assert 65 <= SUBTITLE_MARGIN_V <= 85
    assert SUBTITLE_BORDER_STYLE == 1

    ass_file = tmp_path / "test.ass"
    ass_file.write_text("[V4+ Styles]\nStyle: Default,Arial,20,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,2,2,10,10,10,1\n", encoding="utf-8")
    _apply_hormozi_style(str(ass_file))
    content = ass_file.read_text(encoding="utf-8")
    assert f",{SUBTITLE_FONT_SIZE}," in content
    assert f",1,{SUBTITLE_BORDER_STYLE}," in content or f",0,0,{SUBTITLE_BORDER_STYLE}," in content


def test_subtitle_generation_ptbr_accents_and_max_two_lines(tmp_path: Path) -> None:
    srt_path = tmp_path / "subs.srt"
    scenes = [
        {"text": "A inteligência artificial não substitui pessoas, ela amplia decisões estratégicas com precisão."},
    ]
    generate_hormozi_subtitles(scenes, [10.0], str(srt_path))
    content = srt_path.read_text(encoding="utf-8")
    assert "inteligência" in content
    assert "não" in content
    assert "decisões" in content
    for block in content.strip().split("\n\n"):
        lines = block.splitlines()[2:]
        assert len(lines) <= 2


def test_local_visual_composer_regions_and_no_truncation(tmp_path: Path) -> None:
    composer = LocalVisualComposer()
    identity = _sample_identity()
    long_desc = "Colaboração entre equipes humanas e inteligência artificial gerando eficiência operacional real nas empresas"
    scene = _sample_scene(desc=long_desc)
    out = tmp_path / "scene_1.png"
    composer.compose_scene_image(scene, identity, out)

    assert out.exists()
    with Image.open(out) as img:
        assert img.size == (1920, 1080)
    assert scene.reserved_regions.get("subtitle") == scene.subtitle_region
    assert scene.subtitle_region[1] >= scene.text_region[3]
    assert scene.text_region[1] >= scene.primary_visual_region[3]


def test_quality_gate_blocks_overlap_and_out_of_bounds(tmp_path: Path) -> None:
    composer = LocalVisualComposer()
    identity = _sample_identity()
    scene_ok = _sample_scene("scene_1")
    img_ok = tmp_path / "ok.png"
    composer.compose_scene_image(scene_ok, identity, img_ok)
    scene_ok.asset_path = str(img_ok)

    scene_overlap = _sample_scene("scene_2")
    scene_overlap.asset_path = str(img_ok)
    scene_overlap.subtitle_region = (100, 500, 1800, 700)  # overlaps primary_visual_region

    gate = AudiovisualQualityGate()
    ffprobe_ok = {
        "valid": True,
        "video_codec": "h264",
        "pix_fmt": "yuv420p",
        "audio_codec": "aac",
        "has_audio": True,
        "width": 1920,
        "height": 1080,
        "duration_s": 20.0,
    }
    report = gate.evaluate([scene_ok, scene_overlap], identity, ffprobe_ok, subtitle_font_size=38)
    assert not report.approved
    assert any("legenda sobreposta" in b.lower() for b in report.blocking_issues)

    # Out of bounds
    scene_oob = _sample_scene("scene_3")
    scene_oob.asset_path = str(img_ok)
    scene_oob.primary_visual_region = (-10, 100, 1950, 700)
    report_oob = gate.evaluate([scene_ok, scene_oob], identity, ffprobe_ok, subtitle_font_size=38)
    assert not report_oob.approved
    assert any("fora da tela" in b.lower() for b in report_oob.blocking_issues)


def test_quality_gate_passes_valid_scenes(tmp_path: Path) -> None:
    composer = LocalVisualComposer()
    identity = _sample_identity()
    scene = _sample_scene("scene_1")
    img = tmp_path / "valid.png"
    composer.compose_scene_image(scene, identity, img)
    scene.asset_path = str(img)

    gate = AudiovisualQualityGate()
    ffprobe_ok = {
        "valid": True,
        "video_codec": "h264",
        "pix_fmt": "yuv420p",
        "audio_codec": "aac",
        "has_audio": True,
        "width": 1920,
        "height": 1080,
        "duration_s": 10.0,
    }
    report = gate.evaluate([scene], identity, ffprobe_ok, subtitle_font_size=38, require_cta=False)
    assert report.approved
    assert report.overall_score >= 80.0
