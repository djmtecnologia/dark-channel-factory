from pathlib import Path
from PIL import Image

from agents.video_director.quality_gate import QualityGateReport
from agents.video_director.visual_dedup import MediaHistoryStore, compute_dhash
from shared.fact_validator import validate_script_facts


def test_fact_validator_blocks_scale_ai_contradiction():
    bad_script = (
        "Alexandr Wang abandonou o MIT para criar a Scale AI, "
        "uma empresa de infraestrutura de pagamentos avaliada em US$ 170 bilhões."
    )
    report = validate_script_facts(bad_script, topic="Scale AI", entities=[])
    assert report.blocked is True
    assert report.passed is False
    assert len(report.contradictions) >= 2


def test_visual_dedup_detects_url_and_dhash(tmp_path: Path):
    img1 = tmp_path / "a.png"
    img2 = tmp_path / "b.png"
    Image.new("RGB", (64, 64), (20, 40, 80)).save(img1)
    Image.new("RGB", (64, 64), (20, 40, 80)).save(img2)

    store = MediaHistoryStore(tmp_path / "media_history.json")
    h1 = store.record_media(
        video_id="vid_1",
        scene_id="s1",
        source_url="https://example.com/a.png",
        media_path=img1,
    )
    assert h1 is not None

    dup_url, _ = store.is_duplicate(source_url="https://example.com/a.png")
    assert dup_url is True

    dup_hash, _ = store.is_duplicate(source_url="https://example.com/b.png", media_path=img2)
    assert dup_hash is True


def test_quality_gate_report_has_explicit_audit_metrics():
    rep = QualityGateReport(
        approved=False,
        overall_score=0.0,
        min_required_score=75.0,
        blocking_issues=[],
        warnings=[],
        scene_scores=[],
        ffprobe_info={},
    )
    d = rep.to_dict()
    for key in [
        "topic_novelty_score",
        "topic_history_check",
        "script_fact_validation",
        "entity_detection_coverage",
        "entity_visual_coverage",
        "person_identity_match",
        "company_visual_match",
        "location_visual_match",
        "visual_repetition_rate",
        "asset_license_verified",
        "face_crop_integrity",
        "scene_semantic_relevance",
    ]:
        assert key in d
