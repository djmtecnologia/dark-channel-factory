"""
Testes unitários para Direção Editorial, Correspondência Semântica,
Geração de Cenas com IA e CTA Universal Obrigatório — Dark Channel Factory.
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

from agents.video_director.ai_scene_generator import AISceneGenerator
from agents.video_director.asset_matcher import SemanticAssetMatcher
from agents.video_director.cta_builder import GLOBAL_VIDEO_CTA_ENABLED, UniversalCTABuilder
from agents.video_director.quality_gate import (
    AudiovisualQualityGate,
    build_visual_match_manifest,
)
from agents.video_director.scene_intelligence import (
    SceneIntelligenceEngine,
    analyze_narration_semantics,
    build_scene_generation_prompt,
)


def _make_rich_image(path: Path, size: tuple[int, int] = (1920, 1080)) -> Path:
    img = Image.new("RGB", size, (15, 25, 45))
    draw = ImageDraw.Draw(img)
    draw.rectangle([100, 100, size[0] - 100, size[1] - 100], fill=(35, 110, 180))
    draw.ellipse([400, 250, 900, 750], fill=(0, 212, 255))
    img.save(path)
    return path


def test_semantic_analysis_understands_meaning_not_just_keywords():
    sem_cs = analyze_narration_semantics(
        "Empresas estão utilizando inteligência artificial para automatizar o atendimento ao cliente."
    )
    assert "atendimento" in sem_cs["main_concept"]
    assert "atendente" in sem_cs["visual_subject"]

    sem_robot = analyze_narration_semantics(
        "Robôs industriais estão assumindo tarefas repetitivas nas linhas de produção."
    )
    assert "industrial" in sem_robot["main_concept"] or "robô" in sem_robot["main_concept"]
    assert sem_robot["shot_type"] == "wide"


def test_semantic_matcher_accepts_strong_and_rejects_generic(tmp_path: Path):
    engine = SceneIntelligenceEngine()
    _, scenes = engine.build_scenes_for_topic("Automação com IA nas empresas")
    scene = scenes[0]

    strong_img = _make_rich_image(tmp_path / "ai_workplace_ai_network_workflow_modern_office.png")
    generic_img = _make_rich_image(tmp_path / "generic_office_random_desk.png")

    matcher = SemanticAssetMatcher(min_score=70.0, strong_score=85.0)
    res_strong = matcher.evaluate_asset(strong_img, scene)
    res_generic = matcher.evaluate_asset(generic_img, scene)

    assert res_strong.accepted is True
    assert res_strong.score >= 85.0
    assert res_generic.accepted is False
    assert res_generic.score < 70.0
    assert "genérico" in res_generic.reason.lower()


def test_ai_scene_generator_creates_specific_prompt_and_validates(tmp_path: Path):
    engine = SceneIntelligenceEngine()
    _, scenes = engine.build_scenes_for_topic("Análise de documentos com IA")
    scene = scenes[0]
    prompt = build_scene_generation_prompt(scene)
    assert "16:9" in prompt
    assert "no text" in prompt
    assert scene.visual_subject in prompt

    def fake_local_gen(p: str, out: Path) -> bool:
        _make_rich_image(out)
        return True

    gen = AISceneGenerator(output_dir=tmp_path, local_backend=fake_local_gen)
    rec = gen.generate_for_scene(scene, fallback_reason="no_public_asset_above_threshold")
    assert rec.validation_passed is True
    assert rec.cost_usd == 0.0
    assert scene.asset_source == "ai_local"
    assert scene.visual_validation == "passed"


def test_ai_scene_generator_rejects_monochromatic_output(tmp_path: Path):
    engine = SceneIntelligenceEngine()
    _, scenes = engine.build_scenes_for_topic("História da computação")
    scene = scenes[0]

    def bad_gen(p: str, out: Path) -> bool:
        Image.new("RGB", (1920, 1080), (10, 10, 10)).save(out)
        return True

    gen = AISceneGenerator(output_dir=tmp_path, local_backend=bad_gen)
    rec = gen.generate_for_scene(scene)
    assert rec.validation_passed is False
    assert scene.visual_validation == "failed"


def test_universal_cta_present_across_all_themes_and_durations():
    assert GLOBAL_VIDEO_CTA_ENABLED is True
    engine = SceneIntelligenceEngine()
    themes = [
        ("Inteligência artificial e tecnologia", 30),
        ("História das grandes civilizações", 60),
        ("Entretenimento e cinema digital", 45),
        ("Educação e desenvolvimento profissional", 120),
    ]
    for topic, dur in themes:
        _, scenes = engine.build_scenes_for_topic(topic, target_duration_s=dur)
        cta = scenes[-1]
        assert cta.is_cta is True
        text = cta.narration_text.lower()
        assert "like" in text or "curtir" in text
        assert "inscreva" in text or "inscrever" in text
        assert "coment" in text
        assert 15.0 <= cta.duration_seconds <= 25.0
        assert cta.subtitle_text.strip() != ""


def test_quality_gate_rejects_video_without_cta_and_approves_with_cta(tmp_path: Path):
    engine = SceneIntelligenceEngine()
    identity, scenes = engine.build_scenes_for_topic("Tecnologia e IA", target_duration_s=40)
    for i, s in enumerate(scenes):
        img_p = _make_rich_image(tmp_path / f"scene_{i}.png")
        s.asset_path = str(img_p)
        s.asset_source = "pexels"
        s.asset_id = f"pexels_{i}"
        s.asset_match_score = 90.0
        s.semantic_match_score = 90.0
        s.visual_validation = "passed"

    total_dur = sum(s.duration_seconds for s in scenes)
    ffprobe_ok = {
        "valid": True,
        "video_codec": "h264",
        "pix_fmt": "yuv420p",
        "audio_codec": "aac",
        "width": 1920,
        "height": 1080,
        "has_audio": True,
        "duration_s": total_dur,
    }
    gate = AudiovisualQualityGate()
    report_ok = gate.evaluate(scenes, identity, ffprobe_ok)
    assert report_ok.approved is True
    assert report_ok.cta_present is True
    assert report_ok.cta_like_request_present is True
    assert report_ok.cta_subscribe_request_present is True
    assert report_ok.cta_comment_request_present is True

    # Remover CTA deve reprovar no Quality Gate
    scenes_no_cta = [s for s in scenes if not s.is_cta]
    ffprobe_no_cta = {**ffprobe_ok, "duration_s": sum(s.duration_seconds for s in scenes_no_cta)}
    report_fail = gate.evaluate(scenes_no_cta, identity, ffprobe_no_cta)
    assert report_fail.approved is False
    assert any("CTA" in b for b in report_fail.blocking_issues)

    manifest = build_visual_match_manifest(scenes)
    assert len(manifest) == len(scenes)
    assert all("asset_source" in m and "semantic_score" in m for m in manifest)
