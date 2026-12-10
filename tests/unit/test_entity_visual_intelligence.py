"""
Testes automatizados para Entity-Based Visual Intelligence (16 cenários obrigatórios).
"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

from agents.video_director.ai_scene_generator import AISceneGenerator
from agents.video_director.asset_matcher import (
    FramingAnalysis,
    SemanticAssetMatcher,
    adapt_image_to_16_9_subject_aware,
    analyze_person_framing,
)
from agents.video_director.public_media_scout import AssetLicenseRecord, PublicMediaScout
from agents.video_director.quality_gate import evaluate_entity_and_framing_gates
from agents.video_director.scene_intelligence import (
    SceneContract,
    check_script_factual_consistency,
    extract_named_entities_from_script,
)


_SAMPLE_SCRIPT = (
    "Alexandr Wang foi aceito no MIT. Aos 19 anos decide sair do MIT para fundar uma startup. "
    "Em 2016 nasce a Scale AI em San Francisco, focada em infraestrutura de dados para IA. "
    "Em junho de 2025, a Meta fez um investimento estratégico na Scale AI."
)


def test_01_identify_real_person() -> None:
    plans = extract_named_entities_from_script(_SAMPLE_SCRIPT)
    people = [p for p in plans if p.entity_type == "person"]
    assert any(p.name == "Alexandr Wang" for p in people)


def test_02_identify_company() -> None:
    plans = extract_named_entities_from_script(_SAMPLE_SCRIPT)
    companies = [p for p in plans if p.entity_type == "company"]
    names = {c.name for c in companies}
    assert "Scale AI" in names
    assert "Meta" in names


def test_03_identify_university() -> None:
    plans = extract_named_entities_from_script(_SAMPLE_SCRIPT)
    unis = [p for p in plans if p.entity_type == "university"]
    assert any(u.name == "MIT" for u in unis)


def test_04_identify_location() -> None:
    plans = extract_named_entities_from_script(_SAMPLE_SCRIPT)
    locs = [p for p in plans if p.entity_type == "location"]
    assert any(l.name == "San Francisco" for l in locs)


def test_05_search_specific_image_by_entity(tmp_path: Path) -> None:
    scout = PublicMediaScout(tmp_path)
    img_path = tmp_path / "scene_1_wikimedia_123.jpg"
    Image.new("RGB", (1280, 720), (30, 60, 90)).save(img_path)

    rec = AssetLicenseRecord(
        scene_id="scene_1",
        filename=img_path.name,
        media_type="image",
        source_bank="wikimedia_commons",
        source_url="https://commons.wikimedia.org/wiki/File:MIT.jpg",
        author="MIT Photographer",
        license_type="CC-BY-SA-4.0",
        usage_conditions="Attribution required",
        query_used="MIT campus",
        entity_name="MIT",
        is_official_or_reliable=True,
    )
    with patch.object(scout, "_search_wikimedia_commons", return_value=(img_path, rec)):
        res = scout.acquire_for_entity("scene_1", "MIT", "university", ["MIT campus"])
    assert res is not None
    assert res[1].entity_name == "MIT"
    assert res[1].source_bank == "wikimedia_commons"


def test_06_search_specific_video_by_entity(tmp_path: Path) -> None:
    scout = PublicMediaScout(tmp_path)
    vid_path = tmp_path / "scene_2_pexels_vid_99.mp4"
    vid_path.write_bytes(b"fake_mp4_bytes")
    rec = AssetLicenseRecord(
        scene_id="scene_2",
        filename=vid_path.name,
        media_type="video",
        source_bank="pexels",
        source_url="https://www.pexels.com/video/99",
        author="Videographer",
        license_type="Pexels License",
        usage_conditions="Free for commercial use",
        query_used="San Francisco skyline",
    )
    with patch.object(scout, "_search_pexels_video", return_value=(vid_path, rec)):
        res = scout.acquire_for_scene("scene_2", ["San Francisco skyline"])
    assert res is not None
    assert res[1].media_type == "video"


def test_07_reject_silent_generic_substitution(tmp_path: Path) -> None:
    generic_img = tmp_path / "generic_office_desk.jpg"
    Image.new("RGB", (1920, 1080), (50, 50, 50)).save(generic_img)
    scene = SceneContract(
        scene_id="scene_1",
        narration_text="Nasce a Scale AI",
        narration_start=0.0,
        narration_end=5.0,
        visual_description="Scale AI office",
        visual_prompt="Scale AI",
        visual_category="technology",
        required_visual_elements=["Scale AI"],
        forbidden_visual_elements=[],
        asset_path=str(generic_img),
        asset_source="local_template",
        entities=["Scale AI"],
        is_conceptual_fallback=False,
    )
    gate = evaluate_entity_and_framing_gates([scene])
    assert gate["approved"] is False
    assert gate["generic_substitution_count"] == 1


def test_08_detect_cut_head(tmp_path: Path) -> None:
    img_path = tmp_path / "cut_head.jpg"
    Image.new("RGB", (800, 600), (120, 120, 120)).save(img_path)
    # Simula rosto muito próximo do topo (fy=10, fh=200 -> est_head_top = -60 < 0)
    with patch("agents.video_director.asset_matcher._detect_faces_gray", return_value=[(300, 10, 200, 200)]):
        framing = analyze_person_framing(img_path)
    assert framing.face_detected is True
    assert framing.head_fully_visible is False
    assert framing.subject_crop_valid is False


def test_09_detect_face_outside_safe_margin(tmp_path: Path) -> None:
    img_path = tmp_path / "unsafe_margin.jpg"
    Image.new("RGB", (1000, 1000), (120, 120, 120)).save(img_path)
    # fy=40, fh=100 -> est_head_top=5px (< 4% de 1000 = 40px)
    with patch("agents.video_director.asset_matcher._detect_faces_gray", return_value=[(400, 40, 100, 100)]):
        framing = analyze_person_framing(img_path)
    assert framing.face_detected is True
    assert framing.head_fully_visible is True
    assert framing.face_safe_margin is False
    assert framing.subject_crop_valid is False


def test_10_vertical_image_adapted_to_16_9_without_cutting_person(tmp_path: Path) -> None:
    portrait = tmp_path / "portrait_vertical.jpg"
    out_16_9 = tmp_path / "portrait_16_9.jpg"
    Image.new("RGB", (600, 1000), (40, 80, 120)).save(portrait)
    with patch("agents.video_director.asset_matcher._detect_faces_gray", return_value=[]):
        adapted, framing = adapt_image_to_16_9_subject_aware(portrait, out_16_9)
    assert adapted.exists()
    with Image.open(adapted) as im:
        assert im.size == (1920, 1080)


def test_11_camera_motion_disabled_when_face_near_edge(tmp_path: Path) -> None:
    img_path = tmp_path / "near_edge.jpg"
    Image.new("RGB", (1000, 1000), (120, 120, 120)).save(img_path)
    # est_head_top = 80 - 35 = 45px (>= 40px safe margin, < 100px 10% edge)
    with patch("agents.video_director.asset_matcher._detect_faces_gray", return_value=[(400, 80, 100, 100)]):
        framing = analyze_person_framing(img_path)
    assert framing.subject_crop_valid is True
    assert framing.recommended_camera_motion == "static"


def test_12_no_adequate_public_media_returns_none(tmp_path: Path) -> None:
    scout = PublicMediaScout(tmp_path)
    with patch.object(scout, "_search_wikimedia_commons", return_value=None):
        res = scout.acquire_for_entity("scene_x", "UnknownEntityXYZ", "person", ["UnknownEntityXYZ"])
    assert res is None


def test_13_fallback_to_ai_conceptual_scene(tmp_path: Path) -> None:
    scene = SceneContract(
        scene_id="scene_concept",
        narration_text="Lições de empreendedorismo e construção de empresas de tecnologia.",
        narration_start=0.0,
        narration_end=6.0,
        visual_description="Conceito abstrato de arquitetura de dados e empreendedorismo",
        visual_prompt="Abstract futuristic data architecture, 16:9, no text",
        visual_category="technology",
        required_visual_elements=["tecnologia"],
        forbidden_visual_elements=[],
        is_conceptual_fallback=True,
    )
    def _fake_local(prompt: str, dest: Path) -> bool:
        Image.new("RGB", (1280, 720), (15, 25, 45)).save(dest)
        from PIL import ImageDraw
        with Image.open(dest) as im:
            d = ImageDraw.Draw(im)
            d.rectangle([100, 100, 600, 500], fill=(80, 140, 220))
            im.save(dest)
        return True

    gen = AISceneGenerator(output_dir=tmp_path, allow_paid_api=False, local_backend=_fake_local)
    rec = gen.generate_for_scene(scene)
    assert rec.output_path is not None
    assert rec.validation_passed is True
    assert rec.cost_usd == 0.0


def test_14_origin_and_license_recorded(tmp_path: Path) -> None:
    rec = AssetLicenseRecord(
        scene_id="scene_1",
        filename="mit.jpg",
        media_type="image",
        source_bank="wikimedia_commons",
        source_url="https://commons.wikimedia.org/wiki/File:MIT.jpg",
        author="Author Name",
        license_type="CC-BY-4.0",
        usage_conditions="Attribution required",
        query_used="MIT campus",
        entity_name="MIT",
        is_official_or_reliable=True,
    )
    d = rec.to_dict()
    assert d["source_url"].startswith("https://")
    assert d["license_type"] == "CC-BY-4.0"
    assert d["author"] == "Author Name"


def test_15_coverage_of_all_important_entities() -> None:
    plans = extract_named_entities_from_script(_SAMPLE_SCRIPT)
    for p in plans:
        p.found_sources.append({"url": "https://example.com", "license": "CC-BY"})
        p.asset_quality = "high"
    gate = evaluate_entity_and_framing_gates([], entity_plans=plans)
    assert gate["named_entities_detected"] >= 4
    assert gate["named_entities_visual_coverage"] == 1.0


def test_16_compatibility_with_scripts_without_named_entities() -> None:
    generic_script = "A produtividade no trabalho moderno depende de foco, organização e boas ferramentas."
    plans = extract_named_entities_from_script(generic_script)
    assert plans == []
    gate = evaluate_entity_and_framing_gates([], entity_plans=plans)
    assert gate["approved"] is True
    assert gate["named_entities_visual_coverage"] == 1.0


def test_factual_inconsistency_alerts() -> None:
    bad_script = "A Scale AI foi avaliada em US$ 170 bilhões e faz integração de pagamentos."
    alerts = check_script_factual_consistency(bad_script)
    assert len(alerts) == 2
    assert all(a.requires_human_approval for a in alerts)
