"""Contrato thumb-request Pipa web + correcoes pos-#48 (mocks)."""
from __future__ import annotations
import json
import pytest
from PIL import Image
from cloud_hub.manual_dynamic import build_manual_script, build_shot_list
from cloud_hub.opportunity_production import ProductionConfig
from test_opportunity_production import NOW, seed_opportunity
from test_opportunity_thumbnail_openrouter import (
    make_producer, mock_image_bytes)

@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for n in ("OPENROUTER_API_KEY","OPP_THUMBNAIL_PAID_API",
              "OPP_THUMBNAIL_APPROVED_FILE"):
        monkeypatch.delenv(n, raising=False)

def test_paid_api_off_by_default():
    assert ProductionConfig().thumbnail_paid_api_enabled is False

def test_thumb_request_written_and_fallback_pending_pipa(
        tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture")
    store, cfg, package_dir = seed_opportunity(tmp_path)
    result = make_producer(store, cfg).produce(
        rank=1, now=NOW, job_only=True)
    thumb = result["thumbnail"]
    assert thumb["thumb_request_status"] == "pending_pipa"
    assert thumb["source"] == "local_variants"
    assert thumb["openrouter"]["calls_made"] == 0
    req_path = package_dir / "production" / "thumb-request.json"
    req = json.loads(req_path.read_text())
    assert req["status"] == "pending_pipa"
    assert req["title"] and req["theme"] and req["hook"]
    assert req["language_code"] and req["country"] == "US"
    assert req["thumbnail_text"] == "STOP WASTING $$$"
    assert "STOP WASTING" in req["prompt"]
    assert req["expected_path"].endswith("thumb-gerada.jpg")
    assert req["video_job_id"] == result["video_job_id"]
    assert "fixture" not in req_path.read_text()
    md = (package_dir / "production" / "thumb-request.md").read_text()
    assert "thumb-gerada.jpg" in md and "Prompt" in md

def test_pipa_thumb_gerada_used_provenance(tmp_path):
    store, cfg, package_dir = seed_opportunity(tmp_path)
    prod_dir = package_dir / "production"
    prod_dir.mkdir(parents=True, exist_ok=True)
    (prod_dir / "thumb-gerada.jpg").write_bytes(mock_image_bytes())
    result = make_producer(store, cfg).produce(
        rank=1, now=NOW, job_only=True)
    thumb = result["thumbnail"]
    assert thumb["source"] == "pipa_gemini_web"
    assert thumb["provenance"] == "pipa_gemini_web"
    assert thumb["generated_by_factory"] is False
    assert thumb["generated_by_pipa"] is True
    assert thumb["thumb_request_status"] == \
        "fulfilled_pipa_gemini_web"
    assert thumb["openrouter"]["calls_made"] == 0
    req = json.loads((prod_dir / "thumb-request.json").read_text())
    assert req["status"] == "fulfilled_pipa_gemini_web"

def test_invalid_pipa_thumb_fallback_pending(tmp_path):
    store, cfg, package_dir = seed_opportunity(tmp_path)
    prod_dir = package_dir / "production"
    prod_dir.mkdir(parents=True, exist_ok=True)
    (prod_dir / "thumb-gerada.jpg").write_bytes(b"not an image")
    result = make_producer(store, cfg).produce(
        rank=1, now=NOW, job_only=True)
    assert result["thumbnail"]["thumb_request_status"] == "pending_pipa"
    assert result["thumbnail"]["thumb_request"]["invalid_reason"]

def test_way_card_at_way_start():
    script = build_manual_script(title="t", brief={},
                                 affiliate_configured=True)
    shots = build_shot_list(script)
    for way in range(1, 8):
        first = next(s for s in shots if s["beat"] == f"way_{way}")
        assert first["kind"] == "graphic", way
        assert first["on_screen_text"] == f"WAY {way}/7"

def test_local_fallback_never_hook_burned_still(tmp_path):
    store, cfg, _ = seed_opportunity(tmp_path)
    producer = make_producer(store, cfg)
    clean = tmp_path / "clean.jpg"; burned = tmp_path / "shot_hook.jpg"
    Image.new("RGB", (1280, 720), (200, 30, 30)).save(clean)
    Image.new("RGB", (1280, 720), (30, 30, 200)).save(burned)
    materialized = [
        {"kind": "licensed", "beat": "hook", "query": "person card",
         "hook_overlay_burned": True, "asset_origin": "hook_overlay",
         "local_asset_path": str(burned),
         "selected_asset": {"source": "pexels",
                            "source_asset_id": "burned"}},
        {"kind": "licensed", "beat": "way_1", "query": "person card",
         "local_asset_path": str(clean),
         "selected_asset": {"source": "pexels",
                            "source_asset_id": "clean"}}]
    variant = producer._local_thumbnail_variant(
        "A", "REAL COST", materialized, tmp_path, title="7 Ways")
    assert variant["base"] == "licensed_scene_still"
    assert variant["base_source_asset_id"] == "clean"

def test_broken_symlink_thumb_gerada_invalid_reason(tmp_path):
    store, cfg, package_dir = seed_opportunity(tmp_path)
    prod = package_dir / "production"
    prod.mkdir(parents=True, exist_ok=True)
    (prod / "thumb-gerada.jpg").symlink_to(prod / "nope.jpg")
    result = make_producer(store, cfg).produce(
        rank=1, now=NOW, job_only=True)
    assert "symlink" in result["thumbnail"]["thumb_request"][
        "invalid_reason"]

def test_portrait_small_thumb_gerada_rejected(tmp_path):
    store, cfg, package_dir = seed_opportunity(tmp_path)
    prod = package_dir / "production"
    prod.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (320, 568), (255, 0, 0)).save(
        prod / "thumb-gerada.jpg")
    result = make_producer(store, cfg).produce(
        rank=1, now=NOW, job_only=True)
    assert result["thumbnail"]["source"] != "pipa_gemini_web"
    assert "960x540" in result["thumbnail"]["thumb_request"][
        "invalid_reason"]

def test_plan_paid_api_off_would_not_call(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture")
    store, cfg, package_dir = seed_opportunity(tmp_path)
    plan = make_producer(store, cfg)._thumbnail_plan(
        {"id": "x", "profile_key": "us_aibusinessus", "brief": {}},
        production_dir=package_dir / "production", brief={})
    assert plan["openrouter"]["would_call"] is False
    assert plan["openrouter"]["max_calls_planned"] == 0
    assert "paga desligada" in plan["openrouter"]["blocker"]

def test_approved_override_closes_stale_thumb_request(
        tmp_path, monkeypatch):
    store, cfg, package_dir = seed_opportunity(tmp_path)
    prod = package_dir / "production"
    prod.mkdir(parents=True, exist_ok=True)
    (prod / "thumb-request.json").write_text(
        json.dumps({"status": "pending_pipa"}))
    approved = tmp_path / "approved.jpg"
    approved.write_bytes(mock_image_bytes())
    monkeypatch.setenv("OPP_THUMBNAIL_APPROVED_FILE", str(approved))
    result = make_producer(store, cfg).produce(
        rank=1, now=NOW, job_only=True)
    assert result["thumbnail"]["thumb_request_status"] == \
        "not_needed_manual_approved"
    req = json.loads((prod / "thumb-request.json").read_text())
    assert req["status"] == "not_needed_manual_approved"
