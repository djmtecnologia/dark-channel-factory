"""Testes obrigatórios do Sprint Audiovisual P1 (Scene Intelligence, Asset Matching, Quality Gate)."""
from __future__ import annotations

from pathlib import Path
from PIL import Image

from agents.video_director.asset_matcher import (
    LocalVisualComposer,
    SemanticAssetMatcher,
    select_best_asset_for_scene,
)
from agents.video_director.quality_gate import AudiovisualQualityGate
from agents.video_director.scene_intelligence import SceneIntelligenceEngine
from agents.video_editor.subtitle_generator import generate_hormozi_subtitles
from agents.video_editor.video_assembler import SUBTITLE_FONT_SIZE


def test_compatible_asset_accepted(tmp_path: Path) -> None:
    engine = SceneIntelligenceEngine()
    _, scenes = engine.build_scenes_for_topic("Como a inteligência artificial está transformando o trabalho nas empresas")
    scene = scenes[0]
    asset = tmp_path / "ai_network_workflow_modern_office.png"
    Image.new("RGB", (1920, 1080), (20, 40, 80)).save(asset)

    matcher = SemanticAssetMatcher(min_score=70.0)
    res = matcher.evaluate_asset(asset, scene)
    assert res.accepted is True
    assert res.score >= 85.0


def test_incompatible_asset_rejected(tmp_path: Path) -> None:
    engine = SceneIntelligenceEngine()
    _, scenes = engine.build_scenes_for_topic("Como a inteligência artificial está transformando o trabalho nas empresas")
    scene = scenes[0]
    bad_asset = tmp_path / "formula_1_monaco_telemetry.png"
    Image.new("RGB", (1920, 1080), (200, 20, 20)).save(bad_asset)

    matcher = SemanticAssetMatcher(min_score=70.0)
    res = matcher.evaluate_asset(bad_asset, scene)
    assert res.accepted is False
    assert res.score == 0.0


def test_low_score_asset_rejected(tmp_path: Path) -> None:
    engine = SceneIntelligenceEngine()
    _, scenes = engine.build_scenes_for_topic("Como a inteligência artificial está transformando o trabalho nas empresas")
    scene = scenes[0]
    weak_asset = tmp_path / "random_landscape.png"
    Image.new("RGB", (640, 480), (50, 50, 50)).save(weak_asset)

    matcher = SemanticAssetMatcher(min_score=70.0)
    res = matcher.evaluate_asset(weak_asset, scene)
    assert res.accepted is False
    assert res.score < 70.0


def test_local_visual_fallback_when_no_asset_matches(tmp_path: Path) -> None:
    engine = SceneIntelligenceEngine()
    identity, scenes = engine.build_scenes_for_topic("Como a inteligência artificial está transformando o trabalho nas empresas")
    bad_asset = tmp_path / "quiz_pt_test.jpg"
    Image.new("RGB", (1280, 720), (10, 10, 10)).save(bad_asset)

    res = select_best_asset_for_scene(
        scene=scenes[0],
        identity=identity,
        candidate_paths=[bad_asset],
        fallback_dir=tmp_path / "composed",
    )
    assert res.used_fallback is True
    assert res.accepted is True
    assert Path(res.asset_path).exists()
    with Image.open(res.asset_path) as img:
        assert img.size == (1920, 1080)


def test_visual_identity_continuity() -> None:
    engine = SceneIntelligenceEngine()
    identity, scenes = engine.build_scenes_for_topic("Como a inteligência artificial está transformando o trabalho nas empresas")
    assert all(s.visual_style == identity.image_style for s in scenes)
    assert len({s.camera_motion for s in scenes}) >= 3


def test_oversized_subtitle_blocked_by_quality_gate(tmp_path: Path) -> None:
    engine = SceneIntelligenceEngine()
    identity, scenes = engine.build_scenes_for_topic("Inteligência Artificial")
    composer = LocalVisualComposer()
    for s in scenes:
        p = tmp_path / f"{s.scene_id}.png"
        composer.compose_scene_image(s, identity, p)
        s.asset_path = str(p)
        s.asset_match_score = 88.0

    ffprobe_ok = {
        "valid": True, "video_codec": "h264", "pix_fmt": "yuv420p",
        "audio_codec": "aac", "has_audio": True, "width": 1920, "height": 1080,
        "duration_s": sum(s.duration_seconds for s in scenes),
    }
    qgate = AudiovisualQualityGate(min_score=80.0, max_subtitle_font_size=52)
    report = qgate.evaluate(scenes, identity, ffprobe_ok, subtitle_font_size=75)
    assert report.approved is False
    assert any("Texto excessivamente grande" in b for b in report.blocking_issues)


def test_cutoff_subtitle_blocked_by_quality_gate(tmp_path: Path) -> None:
    engine = SceneIntelligenceEngine()
    identity, scenes = engine.build_scenes_for_topic("Inteligência Artificial")
    composer = LocalVisualComposer()
    for s in scenes:
        p = tmp_path / f"{s.scene_id}.png"
        composer.compose_scene_image(s, identity, p)
        s.asset_path = str(p)
        s.asset_match_score = 88.0

    srt = tmp_path / "bad.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:03,000\n" + ("A" * 75) + "\n", encoding="utf-8")

    ffprobe_ok = {
        "valid": True, "video_codec": "h264", "pix_fmt": "yuv420p",
        "audio_codec": "aac", "has_audio": True, "width": 1920, "height": 1080,
        "duration_s": sum(s.duration_seconds for s in scenes),
    }
    qgate = AudiovisualQualityGate(min_score=80.0)
    report = qgate.evaluate(scenes, identity, ffprobe_ok, subtitle_path=str(srt))
    assert report.approved is False
    assert any("Texto cortado" in b for b in report.blocking_issues)


def test_empty_scene_blocked_by_quality_gate(tmp_path: Path) -> None:
    engine = SceneIntelligenceEngine()
    identity, scenes = engine.build_scenes_for_topic("Inteligência Artificial")
    empty_img = tmp_path / "empty.png"
    Image.new("RGB", (1920, 1080), (0, 0, 0)).save(empty_img)
    for s in scenes:
        s.asset_path = str(empty_img)
        s.asset_match_score = 88.0

    ffprobe_ok = {
        "valid": True, "video_codec": "h264", "pix_fmt": "yuv420p",
        "audio_codec": "aac", "has_audio": True, "width": 1920, "height": 1080,
        "duration_s": sum(s.duration_seconds for s in scenes),
    }
    qgate = AudiovisualQualityGate(min_score=80.0)
    report = qgate.evaluate(scenes, identity, ffprobe_ok)
    assert report.approved is False
    assert any("vazia" in b for b in report.blocking_issues)


def test_dynamic_scene_duration_and_subtitle_sync(tmp_path: Path) -> None:
    scenes = [
        {"text": "Primeira cena com narração dinâmica em português."},
        {"text": "Segunda cena com duração diferente."},
    ]
    durations = [6.4, 9.2]
    srt_path = tmp_path / "sync.srt"
    generate_hormozi_subtitles(scenes, durations, str(srt_path))
    content = srt_path.read_text(encoding="utf-8")
    assert "português" in content or "narração" in content


def test_yuv420p_and_ffprobe_validation_in_quality_gate(tmp_path: Path) -> None:
    engine = SceneIntelligenceEngine()
    identity, scenes = engine.build_scenes_for_topic("Inteligência Artificial")
    composer = LocalVisualComposer()
    for s in scenes:
        p = tmp_path / f"{s.scene_id}.png"
        composer.compose_scene_image(s, identity, p)
        s.asset_path = str(p)
        s.asset_match_score = 88.0

    ffprobe_bad_pix = {
        "valid": True, "video_codec": "h264", "pix_fmt": "yuv444p",
        "audio_codec": "aac", "has_audio": True, "width": 1920, "height": 1080,
        "duration_s": sum(s.duration_seconds for s in scenes),
    }
    qgate = AudiovisualQualityGate(min_score=80.0)
    report_bad = qgate.evaluate(scenes, identity, ffprobe_bad_pix, subtitle_font_size=SUBTITLE_FONT_SIZE)
    assert report_bad.approved is False
    assert any("yuv420p" in b for b in report_bad.blocking_issues)

    ffprobe_good = dict(ffprobe_bad_pix, pix_fmt="yuv420p")
    report_good = qgate.evaluate(scenes, identity, ffprobe_good, subtitle_font_size=SUBTITLE_FONT_SIZE)
    assert report_good.approved is True
    assert report_good.overall_score >= 80.0
