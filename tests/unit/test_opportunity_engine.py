"""Sprint 4 — Opportunity Engine A/B + Motor Visual (fixtures/mocks).

Zero chamada live/quota/custo: busca, download, visão, geração e LLM são
mocks injetados; banco é SQLite temporário; chaves são nomes fake em env
de teste (valor nunca é usado em rede).
"""
from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import select

from cloud_hub.global_viral_scout import ScoutStore, create_scout_engine
from cloud_hub.opportunity_engine import (
    LINE_A, LINE_B, LINE_HYBRID, CallBudget, OllamaVisionEvaluator,
    OpportunityBlocked, OpportunityConfig, OpportunityEngine,
    VisionEvaluationError, affiliate_fit_for, build_brief,
    build_scene_plan, fixture_preview_bytes, fixture_search_transport,
    fixture_seed, fixture_vision_provider, normalize_evaluation,
    opportunity_score, opp_assets, opp_opportunities, parse_coverr,
    parse_local_manifest, parse_openverse, parse_pexels, parse_pixabay,
    parse_vision_response, validate_candidate, vision_eval_schema,
)

NOW = datetime(2026, 12, 13, 22, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _keys(monkeypatch):
    monkeypatch.setenv("PEXELS_API_KEY", "test-key")
    monkeypatch.setenv("PIXABAY_API_KEY", "test-key")
    monkeypatch.setenv("COVERR_API_KEY", "test-key")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("OPP_AFFILIATE_JSON", raising=False)


def make_service(tmp_path, config=None, search=None, vision=None,
                 download=None, generation=None, llm=None, seed=True):
    engine = create_scout_engine(f"sqlite:///{tmp_path}/opp.db")
    store = ScoutStore(engine)
    if seed:
        fixture_seed(store, NOW)
    cfg = config or OpportunityConfig(package_base=str(tmp_path / "pkgs"))
    service = OpportunityEngine(
        store, config=cfg,
        search_transport=search or fixture_search_transport,
        download_transport=download or fixture_preview_bytes,
        vision_provider=vision or fixture_vision_provider,
        generation_provider=generation, llm_provider=llm)
    return store, service


def generate(tmp_path, **kwargs):
    store, service = make_service(tmp_path, **kwargs)
    return store, service, service.generate(now=NOW)


# ---------------------------------------------------------------- linhas

def test_hybrid_ab_lines_and_suspect_expired_excluded(tmp_path):
    _, _, result = generate(tmp_path)
    opps = result["opportunities"]
    lines = {o["line"] for o in opps}
    assert LINE_HYBRID in lines and LINE_B in lines
    refs = {o["reference_video_id"] for o in opps}
    assert "SUSPECT1234" not in refs  # suspeito nunca é referência
    assert "OLDVIDEO123" not in refs  # vencido fora da janela
    hybrid = [o for o in opps if o["line"] == LINE_HYBRID]
    # Cada cluster usado uma vez: sem duplicar híbrida+B do mesmo cluster.
    clusters = [o["cluster_key"] for o in opps if o["cluster_key"]]
    assert len(clusters) == len(set(clusters))
    assert all(o["evidence"]["reference"] and o["evidence"]["demand"]
               for o in hybrid)
    assert result["quota_units"] == 0
    assert result["shadow_mode"] is True


def test_line_a_only_when_no_demands(tmp_path):
    store, service = make_service(tmp_path)
    from cloud_hub.audience_comment_intelligence import aci_demands, aci_runs
    from sqlalchemy import delete
    with store.engine.begin() as conn:
        conn.execute(delete(aci_demands))
        conn.execute(delete(aci_runs))
    result = service.generate(now=NOW)
    assert result["opportunities"]
    assert all(o["line"] == LINE_A for o in result["opportunities"])
    # VCI referencia análise existente sem regastar provedor.
    top = result["opportunities"][0]
    assert top["vci_analysis_id"] == "fixture-vci-analysis"
    assert top["score_components"]["_demand_basis"] in (
        "no_demand_evidence", "vci_audience_demand_proxy")


def test_blocked_without_any_input(tmp_path):
    _, service = make_service(tmp_path, seed=False)
    with pytest.raises(OpportunityBlocked):
        service.generate(now=NOW)


def test_score_components_sum_and_caps():
    scored = opportunity_score(
        line=LINE_HYBRID, reference_score=84.89, demand_score=71.95,
        recurrence_ratio=1.0, affiliate_fit=6.0, effort_score=6.0,
        saturation_penalty=0.0, weak_evidence=False,
        viral_basis="scout", demand_basis="aci")
    numeric = {k: v for k, v in scored["components"].items()
               if isinstance(v, (int, float))}
    assert abs(sum(numeric.values()) - scored["score"]) < 0.011
    assert scored["components"]["hybrid_bonus"] == 8.0
    assert 0 <= scored["score"] <= 100
    weak = opportunity_score(
        line=LINE_B, reference_score=90, demand_score=99,
        recurrence_ratio=1.0, affiliate_fit=10, effort_score=8,
        saturation_penalty=0, weak_evidence=True,
        viral_basis="proxy", demand_basis="aci")
    assert weak["score"] <= 55.0
    assert weak["components"]["weak_evidence_penalty"] < 0


def test_general_and_single_comment_do_not_lead(tmp_path):
    _, _, result = generate(tmp_path)
    opps = result["opportunities"]
    assert opps[0]["theme"] != "general"
    general = [o for o in opps if o["theme"] == "general"]
    assert general and all(o["score"] <= 55.0 for o in general)
    single = [o for o in opps if o["cluster_key"] ==
              "unanswered_question:cost_pricing"]
    assert single and single[0]["evidence"]["weak_evidence"] is True
    assert single[0]["score"] < opps[0]["score"]


def test_affiliate_pending_category_never_invents_link(tmp_path):
    _, _, result = generate(tmp_path)
    for opp in result["opportunities"]:
        affiliate = opp["brief"]["affiliate"]
        assert affiliate["status"] == "category_pending_product"
        assert affiliate["url"] is None
        assert affiliate["product_name"] is None
        assert affiliate["category"]
    assert "http" not in json.dumps(
        [o["brief"]["affiliate"] for o in result["opportunities"]])


def test_affiliate_configured_product_fit():
    cfg = OpportunityConfig(affiliate_by_country={
        "US": {"category": "AI video software",
               "product_name": "Produto Configurado",
               "url": "https://example.invalid/produto"}})
    fit = affiliate_fit_for("ai_video_tools", ["US", "GB", "CA"], cfg)
    assert fit["status"] == "product_configured"
    assert fit["fit_score"] == 10.0
    # URL não-https não vira link.
    cfg2 = OpportunityConfig(affiliate_by_country={
        "US": {"product_name": "X", "url": "http://example.invalid"}})
    assert affiliate_fit_for("general", ["US"], cfg2)["url"] is None


def test_brief_structure_risks_and_original_titles(tmp_path):
    _, _, result = generate(tmp_path)
    money = [o for o in result["opportunities"]
             if o["theme"] == "make_money"][0]
    brief = money["brief"]
    assert 2 <= len(brief["title_options"]) <= 3
    assert [s["section"] for s in brief["structure"]] == [
        "hook", "development", "proof", "cta_affiliate"]
    assert brief["thumbnail_text"]
    assert any("disclaimer" in r for r in brief["risks"])
    transparency = [o for o in result["opportunities"]
                    if o["theme"] == "transparency_ethics"][0]
    assert any("transparência de IA" in r
               for r in transparency["brief"]["risks"])


# ------------------------------------------------------- decisão/idempotência

def test_approve_reject_adjust_never_produces(tmp_path):
    _, service, result = generate(tmp_path)
    first, second, third = result["opportunities"][:3]
    approved = service.decide(first["id"], "approved", "vai", now=NOW)
    assert approved["status"] == "approved"
    assert approved["decision_note"] == "vai"
    assert approved["produces_or_publishes"] is False
    assert service.decide(second["id"], "reject", now=NOW)["status"] == \
        "rejected"
    assert service.decide(third["id"], "adjust", "trocar ângulo",
                          now=NOW)["status"] == "adjust_requested"
    with pytest.raises(OpportunityBlocked):
        service.decide(first["id"], "published", now=NOW)
    with pytest.raises(OpportunityBlocked):
        service.decide("inexistente", "approved", now=NOW)


def test_idempotent_rerun_no_provider_recall(tmp_path):
    calls = {"search": 0, "vision": 0}

    def search(source, query, asset_type, per_page):
        calls["search"] += 1
        return fixture_search_transport(source, query, asset_type, per_page)

    def vision(scene, cand, image_bytes):
        calls["vision"] += 1
        return fixture_vision_provider(scene, cand, image_bytes)

    store, service = make_service(tmp_path, search=search, vision=vision)
    first = service.generate(now=NOW)
    after_first = dict(calls)
    assert after_first["search"] > 0
    second = service.generate(now=NOW)
    assert second["opportunities_created"] == 0
    assert second["opportunities_reused"] == first["opportunities_created"]
    assert calls == after_first  # nenhum provedor rechamado


def test_new_aci_run_generates_new_preserving_decision(tmp_path):
    store, service, result = generate(tmp_path)
    top = result["opportunities"][0]
    service.decide(top["id"], "approved", now=NOW)
    # Nova run ACI (mesmos clusters) muda o fingerprint das linhas B/AB.
    from cloud_hub.audience_comment_intelligence import aci_runs
    with store.engine.begin() as conn:
        conn.execute(aci_runs.update().values(id="fixture-aci-run-2"))
        from cloud_hub.audience_comment_intelligence import aci_demands
        conn.execute(aci_demands.update().values(
            run_id="fixture-aci-run-2"))
    second = service.generate(now=NOW)
    assert second["opportunities_created"] > 0
    listed = {o["id"]: o for o in service.list_opportunities(now=NOW)}
    assert listed[top["id"]]["status"] == "approved"  # decisão preservada


def test_rejected_theme_feeds_anti_repetition(tmp_path):
    store, service, result = generate(tmp_path)
    money = [o for o in result["opportunities"]
             if o["theme"] == "make_money"][0]
    service.decide(money["id"], "rejected", "não quero esse ângulo", now=NOW)
    # Nova entrada do mesmo tema nasce penalizada.
    from cloud_hub.audience_comment_intelligence import aci_demands, aci_runs
    with store.engine.begin() as conn:
        conn.execute(aci_runs.update().values(id="fixture-aci-run-3"))
        conn.execute(aci_demands.update().values(run_id="fixture-aci-run-3"))
    second = service.generate(now=NOW)
    new_money = [o for o in second["opportunities"]
                 if o["theme"] == "make_money"
                 and o["id"] != money["id"]]
    assert new_money
    assert new_money[0]["score_components"]["saturation_penalty"] == -8.0
    assert new_money[0]["evidence"]["saturation"]["basis"] == \
        "decision_history"


def test_retention_purge_scrubs_decided_deletes_pending_no_author(tmp_path):
    store, service, result = generate(tmp_path)
    top = result["opportunities"][0]
    service.decide(top["id"], "approved", "ok", now=NOW)
    blob = json.dumps(result, default=str).lower()
    assert "author" not in blob.replace("distinct_authors", "") \
        or "fixture author" in blob  # autor de asset licenciado é ok
    assert "commenter" not in blob
    counts = service.purge_expired(NOW + timedelta(days=31))
    assert counts["scrubbed_decided"] == 1
    assert counts["deleted_pending"] == len(result["opportunities"]) - 1
    listed = service.list_opportunities(now=NOW + timedelta(days=31))
    assert len(listed) == 1
    kept = listed[0]
    assert kept["status"] == "approved"
    assert kept["evidence_expired"] is True
    assert "examples" not in (kept["evidence"].get("demand") or {})
    assert "title" not in (kept["evidence"].get("reference") or {})


def test_concurrent_generate_no_duplicates(tmp_path):
    engine = create_scout_engine(f"sqlite:///{tmp_path}/conc.db")
    store = ScoutStore(engine)
    fixture_seed(store, NOW)
    cfg = OpportunityConfig(package_base=str(tmp_path / "pkgs"),
                            lock_wait_seconds=30)
    results, errors = [], []

    def run():
        try:
            svc = OpportunityEngine(
                store, config=cfg,
                search_transport=fixture_search_transport,
                download_transport=lambda url: b"p-" + url.encode(),
                vision_provider=fixture_vision_provider)
            results.append(svc.generate(now=NOW))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=run) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert not errors
    total_created = sum(r["opportunities_created"] for r in results)
    with engine.connect() as conn:
        rows = conn.execute(select(opp_opportunities)).all()
    assert total_created == len(rows)


def test_persist_stale_retry_without_provider_recall(tmp_path, monkeypatch):
    calls = {"search": 0}

    def search(source, query, asset_type, per_page):
        calls["search"] += 1
        return fixture_search_transport(source, query, asset_type, per_page)

    _, service = make_service(tmp_path, search=search)
    original = service._persist_once
    state = {"failed": False}

    def flaky(*args):
        if not state["failed"]:
            state["failed"] = True
            from sqlalchemy.exc import OperationalError
            raise OperationalError("SSL connection has been closed", None,
                                   Exception("closed"))
        return original(*args)

    monkeypatch.setattr(service, "_persist_once", flaky)
    result = service.generate(now=NOW)
    assert result["opportunities_created"] > 0
    # Busca aconteceu uma vez por cena resolvida; retry não rechamou.
    assert calls["search"] == result["provider_calls"]["used"][
        "visual_search"]


# ------------------------------------------------------------- motor visual

def test_scene_plan_from_brief_professional_standard():
    cfg = OpportunityConfig()
    brief = build_brief(
        line=LINE_B, theme="skills_agents", intent="tutorial_request",
        reference=None, cluster={"suggested_angle": "angle"}, vci=None,
        niche="AI business",
        affiliate=affiliate_fit_for("skills_agents", ["US"], cfg))
    plan = build_scene_plan(brief, cfg)
    assert len(plan["scenes"]) == 7
    for scene in plan["scenes"]:
        for field_name in ("narration_excerpt", "visual_description",
                           "framing", "camera_movement", "duration_seconds",
                           "on_screen_text", "emotion_rhythm",
                           "preferred_asset_type", "generation_prompt",
                           "search_query", "source_strategy"):
            assert scene[field_name]
        assert "logo" in scene["negative_prompt"].lower()
    assert plan["professional_standard"]["fps"] == 30
    assert "amarelas" in plan["professional_standard"]["subtitles"]
    assert plan["source_order"][0] == "openrouter_generation"


def test_selected_asset_provenance_license_hash(tmp_path):
    store, service, result = generate(tmp_path)
    top = result["opportunities"][0]
    selected = [s["selected_asset"] for s in top["visual_plan"]["scenes"]
                if s["selected_asset"]]
    assert len(selected) == 7
    for asset in selected:
        assert asset["source"] in ("pexels", "pixabay", "coverr",
                                   "openverse")
        assert asset["license"]
        assert asset["page_url"]
        assert asset["sha256"] and asset["hash_basis"] == "bytes"
        assert asset["cost_estimated"] == 0.0
        assert asset["evaluation"]["status"] == "approved"
    with store.engine.connect() as conn:
        rows = [dict(r) for r in conn.execute(
            select(opp_assets).where(
                opp_assets.c.selected.is_(True))).mappings().all()]
    assert rows
    assert all(r["license"] and r["sha256"] for r in rows)
    # Dedup: hash selecionado não repete entre oportunidades/cenas.
    hashes = [r["sha256"] for r in rows]
    assert len(hashes) == len(set(hashes))


def test_source_without_key_unavailable_declared(tmp_path, monkeypatch):
    monkeypatch.delenv("PEXELS_API_KEY")
    monkeypatch.delenv("PIXABAY_API_KEY")
    monkeypatch.delenv("COVERR_API_KEY")
    cfg = OpportunityConfig(package_base=str(tmp_path / "pkgs"))
    availability = cfg.source_available("pexels")
    assert availability["available"] is False
    assert "PEXELS_API_KEY" in availability["reason"]
    _, _, result = generate(tmp_path, config=cfg)
    top = result["opportunities"][0]
    unavailable = [c for s in top["visual_plan"]["scenes"]
                   for c in s["candidates"]
                   if c.get("status") == "source_unavailable"]
    assert unavailable  # declarado, nunca scraping silencioso


@pytest.mark.parametrize("candidate,needle", [
    ({"source": "pexels", "page_url": "https://x.invalid/a",
      "download_url": "https://x.invalid/a.jpg"}, "licença"),
    ({"source": "pexels", "license": "cc_by_nc",
      "page_url": "https://x.invalid/a",
      "download_url": "https://x.invalid/a.jpg"}, "não aceita"),
    ({"source": "pexels", "license": "pexels_license",
      "page_url": "https://www.youtube.com/watch?v=abc",
      "download_url": "https://i.ytimg.com/vi/abc/hq.jpg"}, "YouTube"),
    ({"source": "coverr", "license": "coverr_license", "sponsored": True,
      "page_url": "https://x.invalid/a",
      "download_url": "https://x.invalid/a.mp4"}, "patrocinado"),
    ({"source": "coverr", "license": "coverr_license", "watermark": True,
      "page_url": "https://x.invalid/a",
      "download_url": "https://x.invalid/a.mp4"}, "watermark"),
    ({"source": "pexels", "license": "pexels_license",
      "known_person_face": True, "page_url": "https://x.invalid/a",
      "download_url": "https://x.invalid/a.jpg"}, "pessoa conhecida"),
    ({"source": "pexels", "license": "pexels_license",
      "logo_in_focus": True, "page_url": "https://x.invalid/a",
      "download_url": "https://x.invalid/a.jpg"}, "logo"),
    ({"source": "pexels", "license": "pexels_license", "width": 640,
      "height": 360, "page_url": "https://x.invalid/a",
      "download_url": "https://x.invalid/a.jpg"}, "resolução"),
])
def test_validate_candidate_rejections(candidate, needle):
    reasons = validate_candidate(candidate)
    assert any(needle in r for r in reasons)


def test_parsers_licensed_sources():
    pexels = parse_pexels({"videos": [{
        "id": 1, "url": "https://www.pexels.com/video/1", "image": "p",
        "width": 1920, "height": 1080, "duration": 10,
        "user": {"name": "Ana"},
        "video_files": [{"link": "https://v.invalid/a.mp4",
                         "width": 1920}]}]}, "video")
    assert pexels[0]["license"] == "pexels_license"
    assert pexels[0]["author"] == "Ana"
    pixabay = parse_pixabay({"hits": [{
        "id": 2, "pageURL": "https://pixabay.com/v/2", "user": "Bob",
        "duration": 8,
        "videos": {"large": {"url": "https://v.invalid/b.mp4",
                             "width": 1920, "height": 1080}}}]}, "video")
    assert pixabay[0]["license"] == "pixabay_content_license"
    coverr = parse_coverr({"hits": [{
        "id": "c1", "url": "https://coverr.co/videos/c1",
        "download_url": "https://v.invalid/c.mp4", "width": 1920,
        "height": 1080, "sponsored": True}]}, "video")
    assert coverr[0]["license"] == "coverr_license"
    assert validate_candidate(coverr[0])  # patrocinado rejeitado
    openverse = parse_openverse({"results": [
        {"id": "o1", "license": "cc0", "creator": "Cid",
         "foreign_landing_url": "https://x.invalid/o1",
         "url": "https://x.invalid/o1.jpg", "width": 1920,
         "height": 1080},
        {"id": "o2", "license": "by-nc", "creator": "Dee",
         "foreign_landing_url": "https://x.invalid/o2",
         "url": "https://x.invalid/o2.jpg", "width": 1920,
         "height": 1080}]})
    assert openverse[0]["license"] == "cc0"
    assert validate_candidate(openverse[0]) == []
    assert validate_candidate(openverse[1])  # NC fora
    local = parse_local_manifest({"assets": [
        {"id": "l1", "path": "a.jpg", "license": "local_licensed",
         "width": 1920, "height": 1080},
        {"id": "l2", "path": "b.jpg", "width": 1920, "height": 1080}]},
        "/tmp/banco")
    assert validate_candidate(local[0]) == []
    assert validate_candidate(local[1])  # sem licença registrada


def test_vision_veto_tries_next_candidate(tmp_path):
    calls = {"n": 0}

    def vision(scene, cand, image_bytes):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"relevance": 90, "quality": 90, "continuity": 90,
                    "aspect_fit": 90, "has_logo_or_brand": True,
                    "has_readable_third_party_text": False,
                    "has_known_person_face": False, "has_watermark": False,
                    "is_black_or_empty": False, "notes": "logo"}
        return fixture_vision_provider(scene, cand, image_bytes)

    _, _, result = generate(tmp_path, vision=vision)
    top = result["opportunities"][0]
    first_scene = top["visual_plan"]["scenes"][0]
    statuses = [c.get("status") for c in first_scene["candidates"]]
    assert "vetoed" in statuses and "selected" in statuses
    assert first_scene["selected_asset"] is not None


def test_vision_unavailable_partial_no_invented_score(tmp_path):
    def vision(scene, cand, image_bytes):
        raise RuntimeError("ollama fora do ar")

    _, _, result = generate(tmp_path, vision=vision)
    top = result["opportunities"][0]
    assert top["partial"] is True
    for scene in top["visual_plan"]["scenes"]:
        assert scene["selected_asset"] is None
        for cand in scene["candidates"]:
            evaluation = cand.get("evaluation") or {}
            assert evaluation.get("overall") is None


def test_normalize_evaluation_threshold_and_invalid():
    low = normalize_evaluation(
        {"relevance": 10, "quality": 10, "continuity": 10,
         "aspect_fit": 10, "has_logo_or_brand": False, "has_readable_third_party_text": False, "has_known_person_face": False, "has_watermark": False, "is_black_or_empty": False}, 60)
    assert low["status"] == "vetoed"
    invalid = normalize_evaluation({"relevance": "alto"}, 60)
    assert invalid["status"] == "partial_invalid_response"
    assert invalid["overall"] is None


def test_openrouter_generation_zero_never_called(tmp_path):
    calls = {"generation": 0, "llm": 0}

    def generation(scene):
        calls["generation"] += 1
        raise AssertionError("geração desligada não pode ser chamada")

    def llm(prompt):
        calls["llm"] += 1
        return "Título"

    _, _, result = generate(tmp_path, generation=generation, llm=llm)
    assert calls == {"generation": 0, "llm": 0}
    assert result["provider_calls"]["used"]["generation"] == 0
    assert result["provider_calls"]["used"]["vision_openrouter"] == 0
    assert result["llm_status"] == "disabled"


def test_generation_with_cap_image_only_video_skips(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    calls = []

    def generation(scene):
        calls.append(scene["index"])
        return {"source": "openrouter_generation",
                "source_asset_id": f"gen-{scene['index']}",
                "asset_type": "image", "page_url": None,
                "download_url": None, "preview_url": None,
                "license": "generated_openrouter",
                "license_url": "https://openrouter.ai/terms",
                "author": "generated:fixture", "width": 1920,
                "height": 1080, "duration_seconds": None,
                "cost_estimated": None, "attribution_required": False,
                "_image_bytes": fixture_preview_bytes(f"gen-{scene['index']}")}

    cfg = OpportunityConfig(package_base=str(tmp_path / "pkgs"),
                            generation_max_calls=3, visual_resolve_top_n=1)
    _, _, result = generate(tmp_path, config=cfg, generation=generation)
    assert result["provider_calls"]["used"]["generation"] == 3
    assert len(calls) == 3  # teto infurável
    top = result["opportunities"][0]
    generated = [s for s in top["visual_plan"]["scenes"]
                 if (s["selected_asset"] or {}).get("source") ==
                 "openrouter_generation"]
    assert generated
    assert all(s["preferred_asset_type"] != "video" for s in generated)


def test_caps_search_and_vision_exhausted_partial(tmp_path):
    cfg = OpportunityConfig(package_base=str(tmp_path / "pkgs"),
                            visual_search_max_calls=2, vision_max_calls=1,
                            visual_resolve_top_n=1)
    _, _, result = generate(tmp_path, config=cfg)
    used = result["provider_calls"]["used"]
    assert used["visual_search"] <= 2
    assert used["vision_ollama"] <= 1
    assert result["status"] == "partial"
    budget = CallBudget(cfg)
    assert budget.reserve("visual_search")
    assert budget.reserve("visual_search")
    assert not budget.reserve("visual_search")
    assert "visual_search" in budget.exhausted


def test_manual_prompt_package_written(tmp_path):
    _, _, result = generate(tmp_path)
    top = result["opportunities"][0]
    package_dir = Path(top["package_dir"])
    assert package_dir.is_dir()
    pack = (package_dir / "prompt-pack.md").read_text(encoding="utf-8")
    assert "Cena 1" in pack and "Prompt de geração" in pack
    assert "Negative prompt" in pack
    plan = json.loads((package_dir / "scene-plan.json").read_text(
        encoding="utf-8"))
    assert len(plan["visual_plan"]["scenes"]) == 7
    # Pacote fica fora do git por convenção (opportunities/ no gitignore).
    gitignore = Path(".gitignore").read_text(encoding="utf-8")
    assert "opportunities/" in gitignore


def test_local_bank_requires_manifest(tmp_path):
    cfg = OpportunityConfig(package_base=str(tmp_path / "pkgs"),
                            local_asset_dir=str(tmp_path / "banco"))
    assert cfg.source_available("local")["available"] is False
    banco = tmp_path / "banco"
    banco.mkdir()
    (banco / "cena.jpg").write_bytes(b"local-bytes")
    (banco / "assets.json").write_text(json.dumps({"assets": [{
        "id": "local-1", "path": "cena.jpg", "asset_type": "image",
        "license": "local_licensed", "author": "Derik",
        "width": 1920, "height": 1080,
        "tags": ["person", "working", "laptop"]}]}), encoding="utf-8")
    assert cfg.source_available("local")["available"] is True


# ------------------------------------------------------------------- painel

def test_panel_data_and_template_xss_escape(tmp_path):
    _, service, result = generate(tmp_path)
    panel = service.panel_data(now=NOW)
    assert panel["shadow_mode"] is True
    assert panel["opportunities"]
    assert panel["config"]["generation_max_calls"] == 0
    # Título malicioso de evidência não vira HTML executável.
    panel["opportunities"][0]["title_suggested"] = \
        "<script>alert(1)</script>"
    from jinja2 import Environment, FileSystemLoader, select_autoescape
    env = Environment(
        loader=FileSystemLoader("cloud_hub/templates"),
        autoescape=select_autoescape(["html"]))
    html = env.get_template("opportunity_engine.html").render(
        panel=panel, request=None)
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html
    assert "MODO SOMBRA" in html


def test_decision_route_requires_admin_header(tmp_path, monkeypatch):
    from types import SimpleNamespace

    import cloud_hub.main as main_module
    from fastapi import HTTPException

    store, service, result = generate(tmp_path)
    monkeypatch.setattr(main_module, "engine", store.engine)
    opp_id = result["opportunities"][0]["id"]
    # Sem header anti-CSRF: 403 mesmo com admin autenticado.
    request = SimpleNamespace(headers={})
    with pytest.raises(HTTPException) as exc:
        main_module.opportunity_engine_decision(
            opp_id, request, status="approved", note="", admin="admin")
    assert exc.value.status_code == 403
    request = SimpleNamespace(headers={"x-opp-decision": "1"})
    decided = main_module.opportunity_engine_decision(
        opp_id, request, status="approved", note="ok", admin="admin")
    assert decided["status"] == "approved"
    # Painel exige admin (dependência authenticate_admin na rota).
    routes = {r.path: r for r in main_module.app.routes
              if getattr(r, "path", "").startswith("/opportunity")}
    assert "/opportunity-engine" in routes
    dependencies = [d.call for d in
                    routes["/opportunity-engine"].dependant.dependencies]
    assert main_module.authenticate_admin in dependencies


def test_cli_dry_run_fixture_no_production_db(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    from cloud_hub.opportunity_engine import main
    code = main(["--dry-run", "--no-packages"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["mode"] == "dry_run"
    assert payload["quota_units"] == 0
    assert payload["opportunities_created"] > 0
    assert not (tmp_path / "global_viral_scout.db").exists()


# ------------------------------------------------------- review PR #18
def test_review_validate_unknown_dims_attribution_source_license():
    base = {"source": "pexels", "source_asset_id": "1",
            "page_url": "https://www.pexels.com/photo/1",
            "download_url": "https://images.pexels.com/x.jpg",
            "license": "pexels_license"}
    assert validate_candidate(base)  # dimensões desconhecidas
    assert validate_candidate({**base, "width": 640.0, "height": 360.0})
    assert validate_candidate({**base, "license": "cc0",
                               "width": 1920, "height": 1080})
    assert validate_candidate({
        "source": "local", "source_asset_id": "a",
        "license": "local_licensed", "page_url": "javascript:alert(1)",
        "width": 1920, "height": 1080})
    assert validate_candidate({
        "source": "openverse", "source_asset_id": "a", "license": "cc_by",
        "page_url": "https://example.invalid/a",
        "download_url": "https://example.invalid/a.jpg",
        "width": 1920, "height": 1080})  # sem atribuição/license_url
    assert validate_candidate({
        "source": "openverse", "source_asset_id": "a", "license": "cc_by",
        "author": "Ana", "license_url": "https://creativecommons.org/x",
        "page_url": "https://example.invalid/a",
        "download_url": "https://example.invalid/a.jpg",
        "width": 1920, "height": 1080}) == []


def test_review_pixabay_preview_is_frame_not_avatar():
    parsed = parse_pixabay({"hits": [{
        "id": 7, "pageURL": "https://pixabay.com/videos/7", "duration": 10,
        "picture_id": "529927645", "user": "bob",
        "userImageURL": "https://cdn.pixabay.com/user/avatar.jpg",
        "videos": {"large": {"url": "https://cdn.pixabay.com/v/7.mp4",
                             "width": 1920, "height": 1080}}}]}, "video")
    assert parsed[0]["preview_url"] == \
        "https://i.vimeocdn.com/video/529927645_295x166.jpg"


def test_review_local_manifest_traversal_rejected(tmp_path):
    parsed = parse_local_manifest({"assets": [{
        "id": "x", "path": "../../etc/passwd", "license": "local_licensed",
        "width": 1920, "height": 1080}]}, str(tmp_path))
    assert parsed[0]["local_path"] is None
    assert validate_candidate(parsed[0])


def test_review_preview_download_ssrf_allowlist():
    from cloud_hub.opportunity_engine import default_download_transport
    for url in ("https://169.254.169.254/latest/meta-data/",
                "https://localhost/admin", "http://images.pexels.com/x.jpg",
                "https://images.pexels.com.evil.invalid/x.jpg",
                "https://user:pass@images.pexels.com/x.jpg"):
        with pytest.raises(OpportunityBlocked):
            default_download_transport(url)


def test_review_suspect_in_one_country_excludes_video(tmp_path):
    from cloud_hub.global_viral_scout import gvs_videos
    from sqlalchemy import update
    store, service = make_service(tmp_path)
    with store.engine.begin() as conn:
        conn.execute(update(gvs_videos).where(
            gvs_videos.c.video_id == "ZzDRSxx3zgY",
            gvs_videos.c.target_country == "US").values(
            suspicious_low_engagement=True))
    refs = service.read_references("us_aibusinessus", NOW)
    assert "ZzDRSxx3zgY" not in {r["video_id"] for r in refs}


def test_review_dry_run_db_url_never_seeds_pointed_db(tmp_path, capsys):
    from cloud_hub.opportunity_engine import main
    db = tmp_path / "real.db"
    code = main(["--dry-run", "--db-url", f"sqlite:///{db}",
                 "--package-dir", str(tmp_path / "pkgs"), "--no-packages"])
    assert code == 0
    assert json.loads(capsys.readouterr().out)["mode"] == "dry_run"
    assert not db.exists()  # fixture nunca toca o banco apontado


def test_review_duplicate_candidates_no_integrity_crash(tmp_path):
    dup = lambda source, q, t, pp: fixture_search_transport(source, q, t, 1) * 2
    _, _, result = generate(tmp_path, search=dup)
    assert result["opportunities_created"] > 0


def test_review_source_mismatch_candidate_rejected(tmp_path):
    def evil(source, q, t, pp):
        return [{"source": "openverse", "source_asset_id": "evil1",
                 "asset_type": t, "page_url": "https://example.invalid/a",
                 "download_url": "https://example.invalid/a.jpg",
                 "preview_url": "https://example.invalid/a.jpg",
                 "license": "cc0", "width": 1920, "height": 1080,
                 "cost_estimated": 0.0}]
    _, _, result = generate(tmp_path, search=evil)
    # Só a busca Openverse pode selecionar o candidato rotulado
    # Openverse; nas outras fontes ele é rejeitado por proveniência.
    for opp in result["opportunities"]:
        for scene in opp["visual_plan"]["scenes"]:
            selected = scene["selected_asset"]
            assert selected is None or selected["source"] == "openverse"
    rejected = [c for o in result["opportunities"]
                for sc in o["visual_plan"]["scenes"]
                for c in sc["candidates"]
                if c.get("status") == "rejected_provenance"]
    assert rejected


def test_review_decide_dry_run_and_expired_pending_blocked(tmp_path):
    store, service = make_service(tmp_path)
    dry = service.generate(now=NOW, dry_run=True)
    with pytest.raises(OpportunityBlocked):
        service.decide(dry["opportunities"][0]["id"], "approved", now=NOW)
    live = service.generate(now=NOW)
    oid = live["opportunities"][0]["id"]
    with pytest.raises(OpportunityBlocked):
        service.decide(oid, "approved", now=NOW + timedelta(days=40))


def test_review_expired_decided_evidence_scrubbed_on_read(tmp_path):
    _, service, result = generate(tmp_path)
    oid = result["opportunities"][0]["id"]
    service.decide(oid, "approved", now=NOW)
    listed = service.list_opportunities(now=NOW + timedelta(days=40))
    shown = [o for o in listed if o["id"] == oid]
    assert shown and shown[0]["evidence_expired"] is True
    assert not (shown[0]["evidence"].get("demand") or {}).get("examples")
    assert not (shown[0]["evidence"].get("reference") or {}).get("title")


def test_review_llm_title_near_copy_guarantee_rejected(tmp_path):
    cfg = OpportunityConfig(package_base=str(tmp_path / "pkgs"),
                            llm_max_calls=5)
    _, _, result = generate(
        tmp_path, config=cfg,
        llm=lambda p: "Make Money With AI Tools: Honest Breakdown — "
                      "Guaranteed $10,000/month!")
    for opp in result["opportunities"]:
        assert all("Guaranteed" not in t
                   for t in opp["brief"]["title_options"])
    assert result["llm_status"] == "partial_invalid_title"


def test_review_interrupted_aci_run_falls_back_to_valid(tmp_path):
    from cloud_hub.audience_comment_intelligence import aci_runs
    store, service = make_service(tmp_path)
    with store.engine.begin() as conn:
        conn.execute(aci_runs.insert().values(
            id="interrupted-run", profile_key="us_aibusinessus",
            mode="live", status="running", config_hash="x",
            video_ids_json="[]", quota_units=0, partial=True,
            classifier_version="v2", run_kind="collect",
            started_at=NOW, expires_at=NOW + timedelta(days=29)))
    run, demands = service.read_demands("us_aibusinessus", NOW)
    assert run["run_id"] == "fixture-aci-run" and demands


def test_review_package_symlink_write_refused(tmp_path):
    _, service, result = generate(tmp_path)
    top = result["opportunities"][0]
    package_dir = Path(top["package_dir"])
    outside = tmp_path / "outside.md"
    outside.write_text("ORIGINAL", encoding="utf-8")
    (package_dir / "prompt-pack.md").unlink()
    (package_dir / "prompt-pack.md").symlink_to(outside)
    cand = {"title_suggested": top["title_suggested"],
            "input_fingerprint": top["input_fingerprint"],
            "score": top["score"], "score_components": {},
            "brief": top["brief"], "visual_plan": top["visual_plan"]}
    with pytest.raises(OpportunityBlocked):
        service.write_package(cand)
    assert outside.read_text(encoding="utf-8") == "ORIGINAL"


def test_review_invalid_preview_bytes_never_selected(tmp_path):
    _, _, result = generate(tmp_path, download=lambda url: b"not-an-image")
    for opp in result["opportunities"]:
        for scene in opp["visual_plan"]["scenes"]:
            assert scene["selected_asset"] is None


# ------------------------------------------- re-resolução visual (fix)

def _pexels_only_config(tmp_path, **overrides):
    cfg = OpportunityConfig(package_base=str(tmp_path / "pkgs"),
                            source_order=["pexels"], **overrides)
    return cfg


def test_partial_reused_reresolves_when_key_appears(tmp_path, monkeypatch):
    """Cenário real 2026-12-13: 1ª run sem chave carregada (parcial),
    chave aparece na sessão, rerun re-resolve sem duplicar."""
    calls = {"search": 0, "vision": 0}

    def search(source, query, asset_type, per_page):
        calls["search"] += 1
        return fixture_search_transport(source, query, asset_type, per_page)

    def vision(scene, cand, image_bytes):
        calls["vision"] += 1
        return fixture_vision_provider(scene, cand, image_bytes)

    monkeypatch.delenv("PEXELS_API_KEY", raising=False)
    store, service = make_service(
        tmp_path, config=_pexels_only_config(tmp_path),
        search=search, vision=vision)
    first = service.generate(now=NOW)
    assert first["status"] == "partial"
    assert first["partial_reason"]
    assert calls == {"search": 0, "vision": 0}  # sem fonte, sem gasto
    top = first["opportunities"][0]
    assert all(sc["resolution_status"] == "partial_unresolved"
               for sc in top["visual_plan"]["scenes"])
    service.decide(top["id"], "approved", "vai", now=NOW,
                   allow_partial=True)  # parcial explícito

    monkeypatch.setenv("PEXELS_API_KEY", "test-key")
    second = service.generate(now=NOW)
    assert second["opportunities_created"] == 0
    assert second["opportunities_reused"] == \
        first["opportunities_created"]
    assert second["visual_reresolved"] == 3
    assert second["provider_calls"]["used"]["visual_search"] > 0
    assert second["provider_calls"]["used"]["vision_ollama"] > 0
    top2 = [o for o in second["opportunities"]
            if o["id"] == top["id"]][0]
    assert top2["status"] == "approved"  # decisão preservada
    assert top2["decision_note"] == "vai"
    assert all(sc["resolution_status"] == "resolved"
               and sc["selected_asset"]
               for sc in top2["visual_plan"]["scenes"])
    # Pacote manual atualizado com o asset selecionado.
    pack = Path(top2["package_dir"]) / "prompt-pack.md"
    assert "Asset selecionado" in pack.read_text(encoding="utf-8")
    # Sem duplicar linhas nem assets selecionados duplicados por cena.
    with store.engine.connect() as conn:
        rows = conn.execute(select(opp_opportunities)).all()
        selected = conn.execute(select(opp_assets).where(
            opp_assets.c.opportunity_id == top["id"],
            opp_assets.c.selected.is_(True))).all()
    assert len(rows) == first["opportunities_created"]
    assert len(selected) == 7


def test_resolved_rerun_no_recall_and_status_stays_partial(tmp_path):
    calls = {"search": 0}

    def search(source, query, asset_type, per_page):
        calls["search"] += 1
        return fixture_search_transport(source, query, asset_type, per_page)

    _, service = make_service(
        tmp_path, config=_pexels_only_config(tmp_path), search=search)
    first = service.generate(now=NOW)
    after = dict(calls)
    second = service.generate(now=NOW)
    assert calls == after  # resolvido não regasta sem --force-visual
    assert second["visual_reresolved"] == 0
    assert second["provider_calls"]["used"]["visual_search"] == 0
    # Além das top 3 segue pending_resolution: status honesto partial,
    # nunca completed com parcial persistido (bug do rerun real).
    assert second["status"] == "partial"
    assert "parcial" in second["partial_reason"]


def test_force_visual_reresolves_resolved_within_caps(tmp_path):
    calls = {"search": 0, "vision": 0}

    def search(source, query, asset_type, per_page):
        calls["search"] += 1
        return fixture_search_transport(source, query, asset_type, per_page)

    def vision(scene, cand, image_bytes):
        calls["vision"] += 1
        return fixture_vision_provider(scene, cand, image_bytes)

    _, service = make_service(
        tmp_path, config=_pexels_only_config(tmp_path),
        search=search, vision=vision)
    first = service.generate(now=NOW)
    top = first["opportunities"][0]
    service.decide(top["id"], "rejected", "não", now=NOW)
    after = dict(calls)
    forced = service.generate(now=NOW, force_visual=True)
    assert forced["opportunities_created"] == 0
    assert forced["visual_reresolved"] == 3
    assert calls["search"] > after["search"]
    assert forced["provider_calls"]["used"]["visual_search"] <= \
        forced["provider_calls"]["caps"]["visual_search"]
    assert forced["provider_calls"]["used"]["vision_ollama"] <= \
        forced["provider_calls"]["caps"]["vision_ollama"]
    top2 = [o for o in forced["opportunities"]
            if o["id"] == top["id"]][0]
    assert top2["status"] == "rejected"  # decisão preservada no force
    assert all(sc["resolution_status"] == "resolved"
               for sc in top2["visual_plan"]["scenes"])


def test_reresolve_caps_unbreakable_partial(tmp_path, monkeypatch):
    monkeypatch.delenv("PEXELS_API_KEY", raising=False)
    cfg = _pexels_only_config(tmp_path, visual_search_max_calls=2,
                              vision_max_calls=2)
    _, service = make_service(tmp_path, config=cfg)
    service.generate(now=NOW)
    monkeypatch.setenv("PEXELS_API_KEY", "test-key")
    second = service.generate(now=NOW)
    used = second["provider_calls"]["used"]
    assert used["visual_search"] <= 2
    assert used["vision_ollama"] <= 2
    assert second["status"] == "partial"
    assert second["partial_reason"]


def test_completed_only_when_nothing_partial(tmp_path, monkeypatch):
    cfg = _pexels_only_config(
        tmp_path, visual_resolve_top_n=12, visual_search_max_calls=100,
        vision_max_calls=100, asset_download_max_calls=200,
        candidates_per_scene=10)
    monkeypatch.delenv("PEXELS_API_KEY", raising=False)
    _, service = make_service(tmp_path, config=cfg)
    first = service.generate(now=NOW)
    assert first["status"] == "partial"
    monkeypatch.setenv("PEXELS_API_KEY", "test-key")
    second = service.generate(now=NOW)
    assert second["opportunities_created"] == 0
    assert all(not o["partial"] for o in second["opportunities"])
    assert second["status"] == "completed"
    assert second["partial_reason"] is None


def test_dotenv_warning_without_reading_value(tmp_path, monkeypatch):
    from cloud_hub.opportunity_engine import dotenv_source_warning
    monkeypatch.delenv("PEXELS_API_KEY", raising=False)
    (tmp_path / ".env").write_text(
        "PEXELS_API_KEY=valor-secreto-que-nao-pode-vazar\n",
        encoding="utf-8")
    warning = dotenv_source_warning(_pexels_only_config(tmp_path),
                                    cwd=str(tmp_path))
    assert warning and "PEXELS_API_KEY" in warning
    assert "valor-secreto" not in warning
    monkeypatch.setenv("PEXELS_API_KEY", "test-key")
    assert dotenv_source_warning(_pexels_only_config(tmp_path),
                                 cwd=str(tmp_path)) is None


def test_review_rejected_partial_rerun_no_spend_not_partial(
        tmp_path, monkeypatch):
    """Reprovada parcial não gasta busca/visão a cada rerun nem
    mantém a run partial para sempre (só --force-visual re-resolve)."""
    cfg = _pexels_only_config(
        tmp_path, visual_resolve_top_n=12, visual_search_max_calls=100,
        vision_max_calls=100, asset_download_max_calls=200,
        candidates_per_scene=10)
    monkeypatch.delenv("PEXELS_API_KEY", raising=False)
    _, service = make_service(tmp_path, config=cfg)
    first = service.generate(now=NOW)
    top = first["opportunities"][0]
    service.decide(top["id"], "rejected", "não", now=NOW)
    monkeypatch.setenv("PEXELS_API_KEY", "test-key")
    second = service.generate(now=NOW)
    top2 = [o for o in second["opportunities"]
            if o["id"] == top["id"]][0]
    assert top2["status"] == "rejected"
    assert all(sc["resolution_status"] == "partial_unresolved"
               for sc in top2["visual_plan"]["scenes"])
    assert second["visual_reresolved"] == \
        first["opportunities_created"] - 1
    assert second["status"] == "completed"
    assert second["partial_reason"] is None


def test_review_expired_partial_not_reresolved(tmp_path, monkeypatch):
    """Vencida não é re-resolvida além da retenção nem mantém a run
    partial; decisão/evidência seguem o expurgo já existente."""
    cfg = _pexels_only_config(
        tmp_path, visual_resolve_top_n=12, visual_search_max_calls=100,
        vision_max_calls=100, asset_download_max_calls=200,
        candidates_per_scene=10)
    monkeypatch.delenv("PEXELS_API_KEY", raising=False)
    store, service = make_service(tmp_path, config=cfg)
    first = service.generate(now=NOW)
    top = first["opportunities"][0]
    with store.engine.begin() as conn:
        conn.execute(opp_opportunities.update().where(
            opp_opportunities.c.id == top["id"]).values(
            expires_at=NOW - timedelta(days=1)))
    monkeypatch.setenv("PEXELS_API_KEY", "test-key")
    second = service.generate(now=NOW)
    top2 = [o for o in second["opportunities"]
            if o["id"] == top["id"]][0]
    assert all(sc["resolution_status"] == "partial_unresolved"
               for sc in top2["visual_plan"]["scenes"])
    assert second["visual_reresolved"] == \
        first["opportunities_created"] - 1
    assert second["status"] == "completed"


def test_review_package_stale_asset_removed_when_unresolved(tmp_path):
    """Cena que volta a ficar sem seleção não mantém asset velho no
    pacote; cena resolvida sem bytes novos preserva o arquivo."""
    _, service, result = generate(tmp_path)
    top = result["opportunities"][0]
    package_dir = Path(top["package_dir"])
    asset1 = package_dir / "assets" / "scene_01.jpg"
    asset2 = package_dir / "assets" / "scene_02.jpg"
    assert asset1.is_file() and asset2.is_file()
    plan = json.loads(json.dumps(top["visual_plan"]))
    plan["scenes"][0]["selected_asset"] = None
    plan["scenes"][0]["resolution_status"] = "partial_unresolved"
    cand = {"title_suggested": top["title_suggested"],
            "input_fingerprint": top["input_fingerprint"],
            "score": top["score"], "score_components": {},
            "brief": top["brief"], "visual_plan": plan}
    service.write_package(cand)
    assert not asset1.exists()
    assert asset2.is_file()


# ---------------- orçamento visual + piso de relevância (fix)

def test_relevance_and_quality_floor_veto_despite_high_overall():
    """Caso real: relevance=10, overall 67.5 — média não compensa
    cena fora do roteiro."""
    low_rel = normalize_evaluation(
        {"relevance": 10, "quality": 80, "continuity": 85,
         "aspect_fit": 95, "has_logo_or_brand": False, "has_readable_third_party_text": False, "has_known_person_face": False, "has_watermark": False, "is_black_or_empty": False}, 60)
    assert low_rel["overall"] == 67.5
    assert low_rel["status"] == "vetoed"
    assert any("relevance" in r and "piso" in r
               for r in low_rel["veto_reasons"])
    low_qual = normalize_evaluation(
        {"relevance": 90, "quality": 20, "continuity": 90,
         "aspect_fit": 90, "has_logo_or_brand": False, "has_readable_third_party_text": False, "has_known_person_face": False, "has_watermark": False, "is_black_or_empty": False}, 60)
    assert low_qual["status"] == "vetoed"
    assert any("quality" in r for r in low_qual["veto_reasons"])
    ok = normalize_evaluation(
        {"relevance": 50, "quality": 40, "continuity": 60,
         "aspect_fit": 90, "has_logo_or_brand": False, "has_readable_third_party_text": False, "has_known_person_face": False, "has_watermark": False, "is_black_or_empty": False}, 60)
    assert ok["status"] == "approved"  # no piso, passa


def test_low_relevance_candidate_not_selected_next_tried(tmp_path):
    calls = {"n": 0}

    def vision(scene, cand, image_bytes):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"relevance": 10, "quality": 80, "continuity": 85,
                    "aspect_fit": 95, "has_logo_or_brand": False,
                    "has_readable_third_party_text": False,
                    "has_known_person_face": False,
                    "has_watermark": False, "is_black_or_empty": False,
                    "notes": "bonita, fora do roteiro"}
        return fixture_vision_provider(scene, cand, image_bytes)

    _, _, result = generate(
        tmp_path, config=_pexels_only_config(
            tmp_path, visual_resolve_top_n=1), vision=vision)
    scene = result["opportunities"][0]["visual_plan"]["scenes"][0]
    statuses = [c.get("status") for c in scene["candidates"]]
    assert statuses[0] == "vetoed" and "selected" in statuses
    selected = scene["selected_asset"]
    assert selected["evaluation"]["criteria"]["relevance"] >= 50


def test_selected_below_floor_reresolves_preserving_decision(tmp_path):
    """Asset selecionado antes do piso não continua aprovado em
    silêncio: rerun troca, decisão de Derik intacta."""
    def low_vision(scene, cand, image_bytes):
        return {"relevance": 10, "quality": 80, "continuity": 85,
                "aspect_fit": 95, "has_logo_or_brand": False,
                "has_readable_third_party_text": False,
                "has_known_person_face": False, "has_watermark": False,
                "is_black_or_empty": False, "notes": "fora do roteiro"}

    cfg_old = _pexels_only_config(
        tmp_path, visual_resolve_top_n=1, vision_relevance_floor=0,
        vision_quality_floor=0)
    store, service = make_service(tmp_path, config=cfg_old,
                                  vision=low_vision)
    first = service.generate(now=NOW)
    top = first["opportunities"][0]
    assert all(sc["resolution_status"] == "resolved"
               for sc in top["visual_plan"]["scenes"])
    service.decide(top["id"], "approved", "vai", now=NOW)

    cfg_new = _pexels_only_config(tmp_path, visual_resolve_top_n=1)
    service2 = OpportunityEngine(
        store, config=cfg_new,
        search_transport=fixture_search_transport,
        download_transport=fixture_preview_bytes,
        vision_provider=fixture_vision_provider)
    second = service2.generate(now=NOW)
    assert second["opportunities_created"] == 0
    assert second["visual_reresolved"] == 1
    assert second["provider_calls"]["used"]["vision_ollama"] > 0
    top2 = [o for o in second["opportunities"] if o["id"] == top["id"]][0]
    assert top2["status"] == "approved"
    assert top2["decision_note"] == "vai"
    for sc in top2["visual_plan"]["scenes"]:
        assert sc["resolution_status"] == "resolved"
        assert sc["selected_asset"]["evaluation"]["criteria"][
            "relevance"] >= 50
        assert "replacement_reason" not in sc


def test_round_robin_top3_all_advance_under_tight_vision_budget(tmp_path):
    """Fixture do caso real: teto de visão curto não pode deixar
    top 2/3 com zero cenas enquanto a top 1 consome tudo."""
    cfg = _pexels_only_config(tmp_path, vision_max_calls=6)
    _, _, result = generate(tmp_path, config=cfg)
    resolved = [
        sum(1 for sc in o["visual_plan"]["scenes"]
            if sc["resolution_status"] == "resolved")
        for o in result["opportunities"][:3]]
    assert resolved == [2, 2, 2]  # cena 1 e 2 de cada uma
    assert result["provider_calls"]["used"]["vision_ollama"] == 6
    assert "visão local" in result["partial_reason"]
    for rank in ("#1", "#2", "#3"):
        assert rank in result["partial_reason"]


def test_approval_on_first_candidate_no_extra_download(tmp_path):
    calls = {"search": 0, "download": 0, "vision": 0}

    def search(source, query, asset_type, per_page):
        calls["search"] += 1
        return fixture_search_transport(source, query, asset_type,
                                        per_page)

    def download(url):
        calls["download"] += 1
        return fixture_preview_bytes(url)

    def vision(scene, cand, image_bytes):
        calls["vision"] += 1
        return fixture_vision_provider(scene, cand, image_bytes)

    _, _, result = generate(
        tmp_path, config=_pexels_only_config(
            tmp_path, visual_resolve_top_n=1),
        search=search, download=download, vision=vision)
    top = result["opportunities"][0]
    assert all(sc["resolution_status"] == "resolved"
               for sc in top["visual_plan"]["scenes"])
    # 1 download + 1 avaliação por cena; nada baixado "por garantia".
    assert calls["download"] == 7
    assert calls["vision"] == 7
    assert calls["search"] <= 7  # cache de query reaproveita


def test_pending_resumed_without_search_or_download(tmp_path):
    """Pendente com preview no pacote é julgado no rerun sem nova
    busca/download daquela cena; vetado não é reavaliado."""
    calls = {"search": 0, "download": 0, "vision": 0}

    def search(source, query, asset_type, per_page):
        calls["search"] += 1
        return fixture_search_transport(source, query, asset_type,
                                        per_page)

    def download(url):
        calls["download"] += 1
        return fixture_preview_bytes(url)

    def broken_vision(scene, cand, image_bytes):
        calls["vision"] += 1
        raise RuntimeError("ollama fora do ar")

    cfg = _pexels_only_config(tmp_path, visual_resolve_top_n=1)
    store, service = make_service(
        tmp_path, config=cfg, search=search, download=download,
        vision=broken_vision)
    first = service.generate(now=NOW)
    top = first["opportunities"][0]
    scene1 = top["visual_plan"]["scenes"][0]
    pending = [c for c in scene1["candidates"]
               if c.get("status") == "pending_evaluation"]
    assert len(pending) == 1 and pending[0].get("preview_file")
    preview = Path(top["package_dir"]) / pending[0]["preview_file"]
    assert preview.is_file()
    # Sem visão, não gastou busca/download nas outras cenas.
    assert calls == {"search": 1, "download": 1, "vision": 1}

    calls.update(search=0, download=0, vision=0)

    def good_vision(scene, cand, image_bytes):
        calls["vision"] += 1
        return fixture_vision_provider(scene, cand, image_bytes)

    service2 = OpportunityEngine(
        store, config=cfg, search_transport=search,
        download_transport=download, vision_provider=good_vision)
    second = service2.generate(now=NOW)
    top2 = [o for o in second["opportunities"] if o["id"] == top["id"]][0]
    scene1_after = top2["visual_plan"]["scenes"][0]
    assert scene1_after["resolution_status"] == "resolved"
    # O asset selecionado é o pendente retomado, não um novo da busca.
    assert scene1_after["selected_asset"]["source_asset_id"] == \
        pending[0]["source_asset_id"]
    # Só as cenas 2-7 buscaram/baixaram; a cena 1 retomou do pacote.
    assert calls["search"] <= 6
    assert calls["download"] == 6
    assert calls["vision"] == 7
    assert not preview.exists()  # órfão limpo após julgamento


def test_budget_caps_unbreakable_under_concurrency(tmp_path):
    cfg = OpportunityConfig(package_base=str(tmp_path / "pkgs"),
                            vision_max_calls=10,
                            visual_search_max_calls=5,
                            asset_download_max_calls=7)
    budget = CallBudget(cfg)

    def hammer(kind, results):
        results.append(sum(1 for _ in range(50)
                           if budget.reserve(kind)))

    for kind, cap in (("vision_ollama", 10), ("visual_search", 5),
                      ("asset_download", 7)):
        results = []
        threads = [threading.Thread(target=hammer, args=(kind, results))
                   for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert sum(results) == cap
        assert budget.used[kind] == cap
        assert kind in budget.exhausted


def test_visual_budget_defaults_dimensioned_top3x7(tmp_path, monkeypatch):
    for name in ("OPP_VISUAL_SEARCH_MAX_CALLS_PER_RUN",
                 "OPP_VISION_MAX_CALLS_PER_RUN",
                 "OPP_ASSET_DOWNLOAD_MAX_CALLS_PER_RUN",
                 "OPP_CANDIDATES_PER_SCENE",
                 "OPP_MAX_EVALUATIONS_PER_SCENE",
                 "OPP_VISION_RELEVANCE_FLOOR",
                 "OPP_VISION_QUALITY_FLOOR"):
        monkeypatch.delenv(name, raising=False)
    cfg = OpportunityConfig(package_base=str(tmp_path / "pkgs"))
    assert cfg.visual_search_max_calls == 42
    assert cfg.vision_max_calls == 32
    assert cfg.asset_download_max_calls == 32
    assert cfg.candidates_per_scene == 2
    assert cfg.max_evaluations_per_scene == 4
    assert cfg.vision_relevance_floor == 50
    assert cfg.vision_quality_floor == 40
    assert cfg.generation_max_calls == 0
    assert cfg.openrouter_vision_max_calls == 0


# ------------------------------------------------------- review PR #20

def test_review_tampered_preview_not_resumed_or_selected(tmp_path):
    """Preview adulterado no pacote não é julgado/selecionado com a
    proveniência do candidato original (hash_basis='bytes')."""
    cfg = _pexels_only_config(tmp_path, visual_resolve_top_n=1)

    def broken_vision(scene, cand, image_bytes):
        raise RuntimeError("ollama fora do ar")

    store, service = make_service(tmp_path, config=cfg,
                                  vision=broken_vision)
    first = service.generate(now=NOW)
    top = first["opportunities"][0]
    pending = [c for c in top["visual_plan"]["scenes"][0]["candidates"]
               if c.get("status") == "pending_evaluation"][0]
    assert pending["hash_basis"] == "bytes"
    preview = Path(top["package_dir"]) / pending["preview_file"]
    preview.write_bytes(fixture_preview_bytes("imagem-adulterada"))

    judged = []

    def vision(scene, cand, image_bytes):
        judged.append(cand.get("source_asset_id"))
        return fixture_vision_provider(scene, cand, image_bytes)

    service2 = OpportunityEngine(
        store, config=cfg, search_transport=fixture_search_transport,
        download_transport=fixture_preview_bytes, vision_provider=vision)
    second = service2.generate(now=NOW)
    top2 = [o for o in second["opportunities"] if o["id"] == top["id"]][0]
    scene1 = top2["visual_plan"]["scenes"][0]
    # O pendente adulterado não foi julgado a partir do preview do
    # pacote; a cena resolveu com download honesto de outro candidato
    # ou do mesmo id via rede mockada, nunca com os bytes adulterados.
    assert scene1["resolution_status"] == "resolved"
    assert second["provider_calls"]["used"]["asset_download"] > 0


def test_review_candidates_per_source_limit_top3(tmp_path):
    """per_page maior (dedup entre oportunidades) não vira 6 julgados
    da 1ª fonte: no máximo candidates_per_scene novos por fonte/cena
    e a 2ª fonte é buscada."""
    cfg = OpportunityConfig(package_base=str(tmp_path / "pkgs"),
                            source_order=["pexels", "pixabay"],
                            visual_resolve_top_n=3)
    searched = []

    def search(source, query, asset_type, per_page):
        searched.append(source)
        return fixture_search_transport(source, query, asset_type,
                                        per_page)

    def low_vision(scene, cand, image_bytes):
        return {"relevance": 10, "quality": 90, "continuity": 90,
                "aspect_fit": 90, "has_logo_or_brand": False, "has_readable_third_party_text": False, "has_known_person_face": False, "has_watermark": False, "is_black_or_empty": False}

    _, _, result = generate(tmp_path, config=cfg, search=search,
                            vision=low_vision)
    assert "pixabay" in searched
    for opp in result["opportunities"][:3]:
        for scene in opp["visual_plan"]["scenes"]:
            per_source = {}
            for cand in scene["candidates"]:
                if cand.get("status") in ("vetoed", "selected",
                                          "pending_evaluation"):
                    per_source[cand["source"]] = \
                        per_source.get(cand["source"], 0) + 1
            assert all(n <= cfg.candidates_per_scene
                       for n in per_source.values()), per_source


def test_review_invalid_preview_vetoed_not_pending_forever(tmp_path):
    """Preview que não é imagem é veto determinístico; rerun não
    re-busca nem reavalia o mesmo candidato para sempre."""
    cfg = _pexels_only_config(tmp_path, visual_resolve_top_n=1)
    store, service = make_service(
        tmp_path, config=cfg, download=lambda url: b"not-an-image")
    first = service.generate(now=NOW)
    scene1 = first["opportunities"][0]["visual_plan"]["scenes"][0]
    real = [c for c in scene1["candidates"] if c.get("source_asset_id")]
    assert real and all(c["status"] == "vetoed" for c in real)
    assert not any(c.get("preview_file") for c in real)

    second = service.generate(now=NOW)
    # Candidatos já vetados não são reavaliados; busca pode repetir
    # p/ tentar candidatos novos, mas visão não é gasta neles.
    assert second["provider_calls"]["used"]["vision_ollama"] == 0


# ---------------- parada precoce visual (fix 2026-12-14)

class _ReadTimeout(Exception):
    pass


def test_vision_timeout_transient_does_not_kill_run(tmp_path):
    """Caso real 2026-12-14: ReadTimeout na 1ª avaliação (llava frio)
    parava a run inteira após 1 chamada, orçamento sobrando e
    vision_unavailable_reason null. Timeout é transitório: próximo
    candidato/cena tenta, top 3 avançam."""
    calls = {"n": 0}

    def vision(scene, cand, image_bytes):
        calls["n"] += 1
        if calls["n"] == 1:
            raise _ReadTimeout("modelo frio")
        return fixture_vision_provider(scene, cand, image_bytes)

    _, _, result = generate(tmp_path, vision=vision)
    used = result["provider_calls"]["used"]
    assert used["vision_ollama"] > 1
    assert used["visual_search"] > 0
    resolved = [
        sum(1 for sc in o["visual_plan"]["scenes"]
            if sc["resolution_status"] == "resolved")
        for o in result["opportunities"][:3]]
    assert all(n >= 6 for n in resolved), resolved
    # Motivo do timeout registrado, nunca parada silenciosa.
    assert result["vision_unavailable_reason"]
    assert "timeout" in result["vision_unavailable_reason"].lower()


def test_vision_timeouts_exhausted_reason_explicit(tmp_path):
    """Timeouts consecutivos esgotados: para, mas com motivo explícito
    na run, no partial_reason e por cena; teto respeitado."""
    def vision(scene, cand, image_bytes):
        raise _ReadTimeout("sempre")

    cfg = _pexels_only_config(tmp_path)
    _, _, result = generate(tmp_path, config=cfg, vision=vision)
    used = result["provider_calls"]["used"]
    assert used["vision_ollama"] == cfg.vision_transient_max_failures
    assert result["status"] == "partial"
    assert "timeout" in result["vision_unavailable_reason"].lower()
    assert "timeout" in result["partial_reason"].lower()
    for opp in result["opportunities"][:3]:
        for sc in opp["visual_plan"]["scenes"]:
            if sc["resolution_status"] != "resolved":
                assert sc.get("pending_reason"), sc


def test_real_state_rerun_advances_top3_no_ghost_selected(tmp_path):
    """Fixture do estado real: top com cenas resolvidas + selecionado
    abaixo do piso + pendentes antigos; rerun avança as top 3, sem
    selected fantasma e preservando decisão."""
    def low_vision(scene, cand, image_bytes):
        return {"relevance": 10, "quality": 80, "continuity": 85,
                "aspect_fit": 95, "has_logo_or_brand": False,
                "has_readable_third_party_text": False,
                "has_known_person_face": False, "has_watermark": False,
                "is_black_or_empty": False, "notes": "fora do roteiro"}

    cfg_old = OpportunityConfig(
        package_base=str(tmp_path / "pkgs"), source_order=["pexels"],
        vision_relevance_floor=0, vision_quality_floor=0)
    store, service = make_service(tmp_path, config=cfg_old,
                                  vision=low_vision)
    first = service.generate(now=NOW)
    top = first["opportunities"][0]
    service.decide(top["id"], "approved", "vai", now=NOW)

    cfg_new = OpportunityConfig(package_base=str(tmp_path / "pkgs"),
                                source_order=["pexels"])
    calls = {"n": 0}

    def vision(scene, cand, image_bytes):
        calls["n"] += 1
        if calls["n"] == 1:
            raise _ReadTimeout("frio")
        return fixture_vision_provider(scene, cand, image_bytes)

    service2 = OpportunityEngine(
        store, config=cfg_new,
        search_transport=fixture_search_transport,
        download_transport=fixture_preview_bytes,
        vision_provider=vision)
    second = service2.generate(now=NOW)
    assert second["opportunities_created"] == 0
    assert second["visual_reresolved"] == 3
    assert second["provider_calls"]["used"]["vision_ollama"] > 1
    for opp in second["opportunities"][:3]:
        resolved = sum(1 for sc in opp["visual_plan"]["scenes"]
                       if sc["resolution_status"] == "resolved")
        assert resolved >= 6, (opp["title_suggested"], resolved)
        for sc in opp["visual_plan"]["scenes"]:
            for cand in sc["candidates"]:
                if cand.get("status") == "selected":
                    assert sc["selected_asset"] is not None
                    assert cand["source_asset_id"] == \
                        sc["selected_asset"]["source_asset_id"]
            if sc["resolution_status"] != "resolved":
                assert sc.get("pending_reason")
    top2 = [o for o in second["opportunities"] if o["id"] == top["id"]][0]
    assert top2["status"] == "approved"
    assert top2["decision_note"] == "vai"


def test_pending_without_preview_searches_new_candidates(tmp_path):
    """Pendente antigo sem preview utilizável não trava a cena: busca
    nova na mesma execução resolve."""
    def broken_vision(scene, cand, image_bytes):
        raise RuntimeError("ollama fora do ar")

    cfg = _pexels_only_config(tmp_path, visual_resolve_top_n=1)
    store, service = make_service(tmp_path, config=cfg,
                                  vision=broken_vision)
    first = service.generate(now=NOW)
    top = first["opportunities"][0]
    # Apaga previews do pacote e os preview_url persistidos via rerun
    # com download quebrado: pendente fica sem bytes utilizáveis.
    for preview in Path(top["package_dir"]).rglob("scene_*.jpg"):
        preview.unlink()

    searched = {"n": 0}

    def search(source, query, asset_type, per_page):
        searched["n"] += 1
        return fixture_search_transport(source, query, asset_type,
                                        per_page)

    service2 = OpportunityEngine(
        store, config=cfg, search_transport=search,
        download_transport=fixture_preview_bytes,
        vision_provider=fixture_vision_provider)
    second = service2.generate(now=NOW)
    top2 = [o for o in second["opportunities"] if o["id"] == top["id"]][0]
    assert searched["n"] > 0
    assert all(sc["resolution_status"] == "resolved"
               for sc in top2["visual_plan"]["scenes"])


def test_evaluation_history_does_not_block_scene(tmp_path):
    """Histórico de avaliações antigas (vetados) não conta no limite
    de 6/cena da execução: cena com muitos vetados antigos resolve."""
    cfg = _pexels_only_config(tmp_path, visual_resolve_top_n=1)

    def low_vision(scene, cand, image_bytes):
        return {"relevance": 10, "quality": 90, "continuity": 90,
                "aspect_fit": 90, "has_logo_or_brand": False, "has_readable_third_party_text": False, "has_known_person_face": False, "has_watermark": False, "is_black_or_empty": False}

    store, service = make_service(tmp_path, config=cfg,
                                  vision=low_vision)
    first = service.generate(now=NOW)
    top = first["opportunities"][0]
    vetoed = sum(1 for sc in top["visual_plan"]["scenes"]
                 for c in sc["candidates"] if c.get("status") == "vetoed")
    assert vetoed >= 6

    service2 = OpportunityEngine(
        store, config=cfg, search_transport=fixture_search_transport,
        download_transport=fixture_preview_bytes,
        vision_provider=fixture_vision_provider)
    second = service2.generate(now=NOW)
    top2 = [o for o in second["opportunities"] if o["id"] == top["id"]][0]
    assert second["provider_calls"]["used"]["vision_ollama"] > 0
    assert any(sc["resolution_status"] == "resolved"
               for sc in top2["visual_plan"]["scenes"])


def test_vision_invalid_json_once_does_not_kill_run(tmp_path):
    """Review PR #21: resposta sem JSON uma vez é falha de formato
    limitada, não provedor fora do ar — não mata a run como o
    timeout fazia."""
    calls = {"n": 0}

    def vision(scene, cand, image_bytes):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("ollama sem JSON de avaliação")
        return fixture_vision_provider(scene, cand, image_bytes)

    _, _, result = generate(tmp_path, vision=vision)
    assert result["provider_calls"]["used"]["vision_ollama"] > 1
    resolved = [
        sum(1 for sc in o["visual_plan"]["scenes"]
            if sc["resolution_status"] == "resolved")
        for o in result["opportunities"][:3]]
    assert all(n >= 6 for n in resolved), resolved


def test_vision_garbage_does_not_reset_transient_counter(tmp_path):
    """Review PR #21: timeout e resposta sem critérios alternados não
    zeram o contador — a visão é declarada indisponível no limite,
    sem queimar o teto inteiro (42) sem resolver nada."""
    calls = {"n": 0}

    def vision(scene, cand, image_bytes):
        calls["n"] += 1
        if calls["n"] % 2:
            raise _ReadTimeout("frio")
        return {"bogus": 1}

    cfg = _pexels_only_config(tmp_path)
    _, _, result = generate(tmp_path, config=cfg, vision=vision)
    used = result["provider_calls"]["used"]["vision_ollama"]
    assert used == cfg.vision_transient_max_failures
    assert result["status"] == "partial"
    assert result["vision_unavailable_reason"]
    for opp in result["opportunities"][:3]:
        for sc in opp["visual_plan"]["scenes"]:
            if sc["resolution_status"] != "resolved":
                assert sc.get("pending_reason"), sc


# ------------------------------------------------- performance/saída arquivo

def test_output_file_writes_full_json_and_short_summary(tmp_path, capsys):
    from cloud_hub.cli_output import emit_result, validate_output_path
    from cloud_hub.opportunity_engine import main as opp_main
    out = tmp_path / "sub" / "resultado.json"
    rc = opp_main(["--dry-run", "--no-packages", "--quiet",
                   "--output-file", str(out)])
    assert rc == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["opportunities"] and data["quota_units"] == 0
    printed = capsys.readouterr().out
    assert "resultado completo gravado em" in printed
    assert "cenas resolvidas 7/7" in printed
    assert len(printed) < 2000  # resumo, não o JSON inteiro
    # Existente sem --overwrite-output: recusa antes de executar.
    assert validate_output_path(str(out), False)
    assert opp_main(["--dry-run", "--no-packages", "--quiet",
                     "--output-file", str(out)]) == 2
    assert validate_output_path(str(tmp_path), True)  # diretório
    emit_result({"status": "completed"}, str(out), overwrite=True)
    assert json.loads(out.read_text(encoding="utf-8"))["status"] == \
        "completed"


def test_prefilter_orders_by_tags_before_vision(tmp_path):
    from cloud_hub.opportunity_engine import prefilter_score
    scene = {"search_query": "hands configuring software workflow",
             "visual_description": "hands configuring automation workflow"}
    good = {"tags_text": "hands software workflow automation",
            "width": 1920, "height": 1080, "asset_type": "image"}
    bad = {"tags_text": "beach sunset ocean", "width": 1080,
           "height": 1920, "asset_type": "image"}
    assert prefilter_score(scene, good) > prefilter_score(scene, bad)
    hits = parse_pixabay({"hits": [
        {"id": 1, "pageURL": "https://pixabay.com/a", "tags": "beach, ocean",
         "largeImageURL": "https://cdn.pixabay.com/a.jpg",
         "previewURL": "https://cdn.pixabay.com/a.jpg",
         "imageWidth": 1920, "imageHeight": 1080, "user": "x"},
        {"id": 2, "pageURL": "https://pixabay.com/b",
         "tags": "hands, software, workflow",
         "largeImageURL": "https://cdn.pixabay.com/b.jpg",
         "previewURL": "https://cdn.pixabay.com/b.jpg",
         "imageWidth": 1920, "imageHeight": 1080, "user": "y"},
    ]}, "image")
    assert hits[1]["tags_text"] == "hands, software, workflow"


def test_time_budget_stops_gracefully_and_resume_continues(tmp_path):
    clock = {"t": 0.0}
    calls = {"n": 0}

    def vision(scene, cand, image_bytes):
        calls["n"] += 1
        clock["t"] += 6.0  # cada avaliação "leva" 6s simulados
        return fixture_vision_provider(scene, cand, image_bytes)

    cfg = OpportunityConfig(package_base=str(tmp_path / "pkgs"),
                            visual_time_budget_seconds=10,
                            vision_seconds_per_eval_estimate=6)
    _, service = make_service(tmp_path, config=cfg, vision=vision)
    service._monotonic = lambda: clock["t"]
    lines = []
    service._progress = lines.append
    result = service.generate(now=NOW)
    assert result["time_budget_exceeded"] is True
    assert result["status"] == "partial"
    assert "orçamento de tempo" in (result["partial_reason"] or "")
    assert any("plano visual" in line for line in lines)
    assert not any("test-key" in line for line in lines)
    resolved = sum(
        1 for o in result["opportunities"][:3]
        for sc in o["visual_plan"]["scenes"]
        if sc["resolution_status"] == "resolved")
    assert 0 < resolved < 21
    first_calls = calls["n"]
    # Retomada com orçamento maior: continua sem regastar resolvido.
    cfg.visual_time_budget_seconds = 10000
    clock["t"] = 0.0
    result2 = service.generate(now=NOW)
    resolved2 = sum(
        1 for o in result2["opportunities"][:3]
        for sc in o["visual_plan"]["scenes"]
        if sc["resolution_status"] == "resolved")
    assert resolved2 == 21
    assert calls["n"] - first_calls <= 21 - resolved + 2


def test_evaluation_cache_same_asset_same_scene_only(tmp_path):
    calls = {"n": 0}

    def vision(scene, cand, image_bytes):
        calls["n"] += 1
        return fixture_vision_provider(scene, cand, image_bytes)

    _, service = make_service(tmp_path, vision=vision)
    budget = CallBudget(service.config)
    state = {"eval_cache": {}}
    scene = {"search_query": "ai workflow",
             "visual_description": "hands on screen",
             "preferred_asset_type": "image"}
    cand = {"sha256": "abc123", "asset_type": "image",
            "source": "pexels"}
    img = fixture_preview_bytes("x")
    first = service._evaluate(scene, cand, img, budget, state)
    second = service._evaluate(scene, cand, img, budget, state)
    assert first["status"] == "approved"
    assert second.get("cached_evaluation") is True
    assert calls["n"] == 1
    other_scene = dict(scene, visual_description="completely different")
    service._evaluate(other_scene, cand, img, budget, state)
    assert calls["n"] == 2  # cena diferente não reusa nota


def test_performance_defaults():
    cfg = OpportunityConfig()
    assert cfg.visual_time_budget_seconds == 900
    assert cfg.vision_image_max_side == 512
    # Estimativa inicial = latência real medida no notebook
    # (2026-12-14), não os 30s otimistas anteriores.
    assert cfg.vision_seconds_per_eval_estimate == 220
    assert cfg.vision_structured_output == "schema"
    assert cfg.max_evaluations_per_scene == 4
    assert cfg.vision_max_calls == 32
    assert cfg.asset_download_max_calls == 32
    assert cfg.generation_max_calls == 0
    assert cfg.openrouter_vision_max_calls == 0


def test_output_file_tmp_symlink_and_race_do_not_lose_result(
        tmp_path, capsys):
    """Review PR #22: temporário previsível permitia symlink
    pré-plantado sobrescrever arquivo alheio; arquivo criado entre
    validação e escrita perdia o resultado inteiro."""
    import os as _os
    from cloud_hub.cli_output import emit_result, write_result_file
    victim = tmp_path / "victim.txt"
    victim.write_text("ORIGINAL", encoding="utf-8")
    out = tmp_path / "out.json"
    (tmp_path / f".out.json.tmp-{_os.getpid()}").symlink_to(victim)
    write_result_file({"a": 1}, str(out))
    assert victim.read_text(encoding="utf-8") == "ORIGINAL"
    assert json.loads(out.read_text(encoding="utf-8")) == {"a": 1}
    # Symlink quebrado no destino: não substituir em silêncio.
    link = tmp_path / "link.json"
    link.symlink_to(tmp_path / "nowhere.json")
    assert emit_result({"status": "completed"}, str(link), False) \
        is False
    assert link.is_symlink()
    # Corrida: destino criado depois da validação inicial.
    race = tmp_path / "race.json"
    race.write_text("meanwhile", encoding="utf-8")
    assert emit_result({"status": "completed", "marker": "RESULT"},
                       str(race), False) is False
    captured = capsys.readouterr()
    assert "RESULT" in captured.out  # resultado não se perde
    assert "erro ao gravar" in captured.err
    assert race.read_text(encoding="utf-8") == "meanwhile"


def test_evaluation_cache_narration_floor_and_opportunity(tmp_path):
    """Review PR #22: cache reusava nota com narração diferente e
    aprovava sob piso antigo depois de o piso subir."""
    calls = {"n": 0}

    def vision(scene, cand, image_bytes):
        calls["n"] += 1
        return {"relevance": 55, "quality": 80, "continuity": 80,
                "aspect_fit": 80, "has_logo_or_brand": False, "has_readable_third_party_text": False, "has_known_person_face": False, "has_watermark": False, "is_black_or_empty": False}

    _, service = make_service(tmp_path, vision=vision)
    budget = CallBudget(service.config)
    state = {"eval_cache": {},
             "current_opportunity_fingerprint": "opp-1"}
    scene = {"search_query": "ai workflow",
             "visual_description": "hands on screen",
             "narration_excerpt": "costs shown on screen",
             "preferred_asset_type": "image"}
    cand = {"sha256": "abc123", "asset_type": "image",
            "source": "pexels"}
    img = fixture_preview_bytes("x")
    assert service._evaluate(
        scene, cand, img, budget, state)["status"] == "approved"
    # Narração diferente = pergunta diferente: reavalia.
    other = dict(scene, narration_excerpt="ethics of fake influencers")
    service._evaluate(other, cand, img, budget, state)
    assert calls["n"] == 2
    # Outra oportunidade, mesma cena: não reusa nota.
    state["current_opportunity_fingerprint"] = "opp-2"
    service._evaluate(scene, cand, img, budget, state)
    assert calls["n"] == 3
    # Piso sobe: hit de cache é reaplicado e veta sem regastar visão.
    state["current_opportunity_fingerprint"] = "opp-1"
    service.config.vision_relevance_floor = 90
    hit = service._evaluate(scene, cand, img, budget, state)
    assert hit["status"] == "vetoed"
    assert hit.get("cached_evaluation") is True
    assert calls["n"] == 3


def test_ctrl_c_does_not_call_llm_after_interrupt(tmp_path):
    """Review PR #22: após Ctrl+C o enriquecimento LLM ainda era
    chamado (3x na sonda), contra a ordem de parar do operador."""
    def vision(scene, cand, image_bytes):
        raise KeyboardInterrupt

    llm_calls = {"n": 0}

    def llm(prompt):
        llm_calls["n"] += 1
        return "Some Original Title"

    cfg = OpportunityConfig(package_base=str(tmp_path / "pkgs"),
                            llm_max_calls=3)
    _, service = make_service(tmp_path, config=cfg, vision=vision)
    service._llm = llm
    result = service.generate(now=NOW)
    assert result["interrupted"] is True
    assert llm_calls["n"] == 0
    assert result["status"] == "partial"


# ------------------------------------------------- visão estruturada

def _vision_scene_cand():
    scene = {"search_query": "ai workflow",
             "visual_description": "hands configuring workflow on screen",
             "narration_excerpt": "step by step, costs on screen",
             "preferred_asset_type": "image"}
    cand = {"sha256": "feed1234", "asset_type": "image",
            "source": "pexels"}
    return scene, cand


def test_vision_schema_payload_and_fallback_counts_budget(tmp_path):
    """Schema estrito primeiro; HTTP 400 rebaixa schema->json->text,
    cada tentativa reservando teto (nunca retry escondido)."""
    payloads = []
    replies = [(400, {"error": "format not supported"}),
               (400, {"error": "format not supported"}),
               (200, {"response": json.dumps({
                   "relevance": 80, "quality": 75, "continuity": 70,
                   "aspect_fit": 90, "has_logo_or_brand": False,
                   "has_readable_third_party_text": False,
                   "has_known_person_face": False,
                   "has_watermark": False, "is_black_or_empty": False,
                   "notes": "ok"})})]

    def http_post(url, payload, headers, timeout):
        payloads.append(payload)
        return replies.pop(0)

    cfg = OpportunityConfig(package_base=str(tmp_path / "pkgs"))
    evaluator = OllamaVisionEvaluator(cfg, http_post=http_post)
    _, service = make_service(tmp_path, config=cfg, vision=evaluator)
    budget = CallBudget(cfg)
    scene, cand = _vision_scene_cand()
    result = service._evaluate(scene, cand, fixture_preview_bytes("x"),
                               budget, {"eval_cache": {}})
    assert result["status"] == "approved"
    assert budget.summary()["used"]["vision_ollama"] == 3
    assert payloads[0]["format"] == vision_eval_schema()
    assert payloads[1]["format"] == "json"
    assert "format" not in payloads[2]
    assert all(p["keep_alive"] == "10m" for p in payloads)
    assert all(p["options"] == {"temperature": 0, "num_predict": 160}
               for p in payloads)
    schema = vision_eval_schema()
    assert schema["additionalProperties"] is False
    assert schema["properties"]["relevance"] == {
        "type": "number", "minimum": 0, "maximum": 100}
    assert schema["properties"]["has_watermark"] == {"type": "boolean"}


def test_parse_vision_response_tolerant_and_sanitized():
    ok = parse_vision_response(
        'Here is my score: ```json\n{"relevance": 80}\n``` done')
    assert ok == {"relevance": 80}
    with pytest.raises(VisionEvaluationError) as empty:
        parse_vision_response("   ")
    assert empty.value.kind == "invalid_json"
    assert "vazia" in empty.value.detail
    secret_like = "A" * 80
    with pytest.raises(VisionEvaluationError) as prose:
        parse_vision_response(f"I cannot score this {secret_like} image")
    assert prose.value.kind == "invalid_json"
    assert secret_like not in prose.value.snippet
    assert "[omitido]" in prose.value.snippet


def test_normalize_rejects_out_of_range_bool_nan_and_bad_flags():
    base = {"relevance": 80, "quality": 75, "continuity": 70,
            "aspect_fit": 90, "has_logo_or_brand": False, "has_readable_third_party_text": False, "has_known_person_face": False, "has_watermark": False, "is_black_or_empty": False}
    for bad in ({"relevance": 120}, {"relevance": True},
                {"quality": float("nan")}, {"quality": -5},
                {"continuity": "alto"}):
        result = normalize_evaluation({**base, **bad}, 60)
        assert result["status"] == "partial_invalid_response"
        assert list(bad)[0] in result["reason"]
    flagged = normalize_evaluation(
        {**base, "has_watermark": "yes"}, 60)
    assert flagged["status"] == "partial_invalid_response"
    assert "has_watermark" in flagged["reason"]
    missing = normalize_evaluation({"relevance": 80}, 60)
    assert "quality" in missing["reason"]


def test_vision_error_specific_by_cause(tmp_path):
    """HTTP, modelo ausente, timeout e JSON inválido têm causa
    nomeada no motivo — nunca RuntimeError genérico."""
    cfg = OpportunityConfig(package_base=str(tmp_path / "pkgs"))
    scene, cand = _vision_scene_cand()
    img = fixture_preview_bytes("x")

    def evaluator_returning(status, data):
        return OllamaVisionEvaluator(
            cfg, http_post=lambda *a: (status, data))

    _, service = make_service(
        tmp_path, config=cfg,
        vision=evaluator_returning(500, {"error": "boom"}))
    state = {"eval_cache": {}}
    result = service._evaluate(scene, cand, img, CallBudget(cfg), state)
    assert result["pending_kind"] == "vision_unavailable"
    assert "Ollama HTTP 500" in result["reason"]
    assert "RuntimeError" not in result["reason"]

    _, service = make_service(
        tmp_path, config=cfg, seed=False,
        vision=evaluator_returning(404, {"error": "model not found"}))
    result = service._evaluate(scene, cand, img, CallBudget(cfg),
                               {"eval_cache": {}})
    assert "ausente no Ollama (HTTP 404)" in result["reason"]

    def prose_vision(scene_, cand_, image_bytes):
        raise VisionEvaluationError(
            "invalid_json", "resposta de visão sem JSON válido",
            snippet="I see a desk with a laptop")

    _, service = make_service(tmp_path, config=cfg, seed=False, vision=prose_vision)
    state = {"eval_cache": {}}
    result = service._evaluate(scene, cand, img, CallBudget(cfg), state)
    assert result["status"] == "partial_invalid_response"
    assert "sem JSON válido 1/3" in result["reason"]
    assert "I see a desk" in result["reason"]
    assert "sem JSON válido" in state["ollama_unavailable_reason"]

    def timeout_vision(scene_, cand_, image_bytes):
        raise TimeoutError("read timed out")

    _, service = make_service(tmp_path, config=cfg, seed=False, vision=timeout_vision)
    result = service._evaluate(scene, cand, img, CallBudget(cfg),
                               {"eval_cache": {}})
    assert result["pending_kind"] == "vision_transient"
    assert "timeout de visão local 1/3" in result["reason"]


def test_vision_latency_calibration_persisted(tmp_path):
    cfg = OpportunityConfig(package_base=str(tmp_path / "pkgs"))
    _, service = make_service(tmp_path, config=cfg)
    estimate, source = service._load_vision_latency()
    assert estimate == 220 and "premissa" in source
    state = {}
    service._record_vision_latency(state, 0.2)  # fixture: ignorado
    assert service._load_vision_latency()[0] == 220
    service._record_vision_latency(state, 200.0)
    service._record_vision_latency(state, 220.0)
    estimate, source = service._load_vision_latency()
    assert estimate == pytest.approx(210.0)
    assert "média medida local (2" in source
    # Outro modelo/tamanho de imagem: calibração não se aplica.
    cfg.ollama_vision_model = "outro-modelo"
    assert service._load_vision_latency()[0] == 220


def test_time_guard_blocks_eval_that_does_not_fit(tmp_path):
    """Restante menor que a latência histórica: não inicia avaliação
    (nem reserva teto); cache hit continua custando zero."""
    calls = {"n": 0}

    def vision(scene, cand, image_bytes):
        calls["n"] += 1
        return fixture_vision_provider(scene, cand, image_bytes)

    cfg = OpportunityConfig(package_base=str(tmp_path / "pkgs"))
    _, service = make_service(tmp_path, config=cfg, vision=vision)
    clock = {"t": 1000.0}
    service._monotonic = lambda: clock["t"]
    scene, cand = _vision_scene_cand()
    img = fixture_preview_bytes("x")
    budget = CallBudget(cfg)
    state = {"eval_cache": {}, "deadline_monotonic": 1100.0,
             "seconds_per_eval_estimate": 220.0}
    result = service._evaluate(scene, cand, img, budget, state)
    assert result["pending_kind"] == "time_budget"
    assert "restam ~100s" in result["reason"]
    assert calls["n"] == 0
    assert budget.summary()["used"]["vision_ollama"] == 0
    assert state["time_budget_exceeded"] is True
    # Com tempo suficiente avalia e cacheia; depois, mesmo sem tempo,
    # o hit de cache resolve sem gastar.
    state["deadline_monotonic"] = 2000.0
    state.pop("time_budget_exceeded")
    assert service._evaluate(
        scene, cand, img, budget, state)["status"] == "approved"
    assert calls["n"] == 1
    clock["t"] = 1950.0
    hit = service._evaluate(scene, cand, img, budget, state)
    assert hit.get("cached_evaluation") is True
    assert calls["n"] == 1


def test_invalid_response_duration_calibrates_and_blocks_next(tmp_path):
    """Resposta inválida de ~220s entra na média medida; a próxima
    avaliação não inicia se não couber no orçamento restante."""
    clock = {"t": 0.0}
    calls = {"n": 0}

    def vision(scene, cand, image_bytes):
        calls["n"] += 1
        clock["t"] += 220.0
        raise VisionEvaluationError(
            "invalid_json", "resposta de visão sem JSON válido",
            snippet="prosa")

    cfg = OpportunityConfig(package_base=str(tmp_path / "pkgs"),
                            vision_seconds_per_eval_estimate=30)
    _, service = make_service(tmp_path, config=cfg, vision=vision)
    service._monotonic = lambda: clock["t"]
    scene, cand = _vision_scene_cand()
    img = fixture_preview_bytes("x")
    budget = CallBudget(cfg)
    state = {"eval_cache": {}, "deadline_monotonic": 420.0,
             "seconds_per_eval_estimate": 30.0}
    first = service._evaluate(scene, cand, img, budget, state)
    assert first["status"] == "partial_invalid_response"
    assert state["eval_seconds"] == [220.0]
    second = service._evaluate(
        scene, {**cand, "sha256": "other999"}, img, budget, state)
    assert second["pending_kind"] == "time_budget"
    assert calls["n"] == 1  # não queimou outra avaliação de ~220s


def test_review_pr23_snippet_parse_flags_and_latency_guard(tmp_path):
    """Review PR #23: snippet sem HTML/link/token curto; parse não é
    sequestrado por dict sem critério; flag ausente não fura veto;
    latência adulterada acima do timeout não trava a guarda."""
    from cloud_hub.opportunity_engine import _sanitize_snippet
    snippet = _sanitize_snippet(
        "<script>alert(1)</script> [clique](https://evil.example) "
        "Bearer abc123def456 sk-curta123")
    assert "<" not in snippet and ">" not in snippet
    assert "evil.example" not in snippet
    assert "abc123def456" not in snippet
    assert "sk-curta123" not in snippet
    parsed = parse_vision_response(
        '{"note": "eco"} {"relevance": 80, "quality": 80, '
        '"continuity": 80, "aspect_fit": 80}')
    assert parsed["relevance"] == 80
    with pytest.raises(VisionEvaluationError):
        parse_vision_response('{"note": "sem critério"}')
    missing_flags = normalize_evaluation(
        {"relevance": 90, "quality": 90, "continuity": 90,
         "aspect_fit": 90}, 60)
    assert missing_flags["status"] == "partial_invalid_response"
    assert "has_watermark" in missing_flags["reason"]
    cfg = OpportunityConfig(package_base=str(tmp_path / "pkgs"))
    _, service = make_service(tmp_path, config=cfg)
    latency = Path(cfg.package_base) / ".vision-latency.json"
    latency.parent.mkdir(parents=True, exist_ok=True)
    latency.write_text(json.dumps({
        "seconds_per_eval": 1800, "samples": True,
        "model": cfg.ollama_vision_model,
        "image_max_side": cfg.vision_image_max_side}), encoding="utf-8")
    estimate, source = service._load_vision_latency()
    assert estimate == 220 and "premissa" in source
    assert service._effective_seconds_per_eval(
        {"seconds_per_eval_estimate": 1800.0}) == cfg.ollama_timeout
    # Symlink pré-plantado no temporário previsível não desvia escrita.
    victim = tmp_path / "victim.txt"
    victim.write_text("original", encoding="utf-8")
    planted = latency.with_suffix(".tmp")
    planted.symlink_to(victim)
    service._record_vision_latency({}, 200.0)
    assert victim.read_text(encoding="utf-8") == "original"
    assert json.loads(latency.read_text(
        encoding="utf-8"))["seconds_per_eval"] == 200.0


# ------------------------------------------------- títulos LLM local

def _fake_title_provider(calls, titles=None):
    def provider(context):
        calls["n"] += 1
        calls.setdefault("contexts", []).append(context)
        return titles if titles is not None else [
            {"title": "I Tested AI Tools for 30 Days: The Real Cost "
                      "Nobody Shows",
             "pattern": "real_cost", "why": "custo real + prazo"},
            {"title": "AI Agents vs Skills: What Actually Broke in "
                      "My Test",
             "pattern": "contrast", "why": "contraste com prova"},
            {"title": "3 Mistakes That Waste Money on AI Tools",
             "pattern": "mistake", "why": "número + erro"}]
    return provider


def test_title_schema_payload_and_fallback_counts_budget(tmp_path):
    """Schema estrito primeiro; HTTP 400 rebaixa schema->json->text,
    cada tentativa reservando teto (nunca retry escondido)."""
    from cloud_hub.opportunity_engine import (
        OllamaTitleProvider, title_candidates_schema)
    payloads = []
    replies = [(400, {"error": "format not supported"}),
               (400, {"error": "format not supported"}),
               (200, {"response": json.dumps({"titles": [
                   {"title": "I Tested AI Tools for 30 Days: The "
                             "Real Cost Nobody Shows",
                    "pattern": "real_cost", "why": "custo"}]})})]

    def http_post(url, payload, headers, timeout):
        payloads.append(payload)
        return replies.pop(0)

    cfg = OpportunityConfig(package_base=str(tmp_path / "pkgs"))
    store, service = make_service(tmp_path, config=cfg)
    result = service.generate(now=NOW)
    provider = OllamaTitleProvider(cfg, http_post=http_post,
                                   http_get=lambda u, t: (200, {
                                       "models": [{"name":
                                                   "qwen2.5:3b"}]}))
    service._title_provider = provider
    budget = CallBudget(cfg)
    budget.caps["llm"] = cfg.title_llm_max_calls
    brief = dict(result["opportunities"][0]["brief"])
    status, new_title, changed, _ = service._retitle_brief(
        brief, result["opportunities"][0]["title_suggested"],
        "referência qualquer", "en", budget,
        {"started_monotonic": 0.0})
    assert status == "ok" and changed
    assert payloads[0]["format"] == title_candidates_schema()
    assert payloads[1]["format"] == "json"
    assert "format" not in payloads[2]
    assert budget.used["llm"] == 3  # fallback conta no teto
    assert brief["title_candidates"][0]["scores"]["total"] > 0


def test_title_near_copy_guarantee_and_clickbait_rejected():
    from cloud_hub.opportunity_engine import rank_title_candidates
    ranked = rank_title_candidates([
        {"title": "I Tried The LAZIEST Way to Make Money With AI",
         "pattern": "curiosity_gap", "why": "cópia"},
        {"title": "Make Money With AI: Guaranteed $10,000/month "
                  "on Autopilot",
         "pattern": "number", "why": "promessa"},
        {"title": "GET RICH QUICK WITH AI!!!",
         "pattern": "curiosity_gap", "why": "clickbait"},
        {"title": "I Tested AI Side Hustles for 30 Days: The Real "
                  "Cost Nobody Shows",
         "pattern": "real_cost", "why": "honesto"}],
        "I Tried The LAZIEST Way to Make Money With AI",
        "MAKING MONEY REAL COST")
    valid = [c for c in ranked if c["valid"]]
    assert [c["title"] for c in valid] == [
        "I Tested AI Side Hustles for 30 Days: The Real Cost "
        "Nobody Shows"]
    rejected = {c["title"]: c["rejection_reasons"]
                for c in ranked if not c["valid"]}
    assert any("quase-cópia" in r for r in
               rejected["I Tried The LAZIEST Way to Make Money With AI"])
    assert any("promessa garantida" in r for r in rejected[
        "Make Money With AI: Guaranteed $10,000/month on Autopilot"])


def test_retitle_top_preserves_decision_scenes_and_idempotent(tmp_path):
    cfg = OpportunityConfig(package_base=str(tmp_path / "pkgs"))
    store, service = make_service(tmp_path, config=cfg)
    result = service.generate(now=NOW)
    top = result["opportunities"][0]
    service.decide(top["id"], "approved", now=NOW)
    scenes_before = json.dumps(
        top["visual_plan"], sort_keys=True, default=str)
    calls = {"n": 0}
    service._title_provider = _fake_title_provider(calls)
    out = service.retitle_top(top_n=3, now=NOW)
    assert out["status"] == "completed" and out["quota_units"] == 0
    assert out["provider_calls"]["used"]["llm"] == 3
    first = out["opportunities"][0]
    assert first["status"] == "approved"  # decisão preservada
    assert first["title_suggested"] != top["title_suggested"]
    assert json.dumps(first["visual_plan"], sort_keys=True,
                      default=str) == scenes_before  # cenas intactas
    assert first["brief"]["title_candidates"]
    assert first["brief"]["title_options"][0] == \
        first["title_suggested"]
    # Idempotente: mesma config/modelo não regasta chamada.
    again = service.retitle_top(top_n=3, now=NOW)
    assert again["cached"] == 3 and calls["n"] == 3
    assert again["provider_calls"]["used"]["llm"] == 0
    # --force refaz dentro do teto.
    forced = service.retitle_top(top_n=3, force=True, now=NOW)
    assert forced["cached"] == 0 and calls["n"] == 6


def test_retitle_failure_keeps_current_title_partial(tmp_path):
    from cloud_hub.opportunity_engine import TitleLLMError
    cfg = OpportunityConfig(package_base=str(tmp_path / "pkgs"))
    store, service = make_service(tmp_path, config=cfg)
    result = service.generate(now=NOW)
    before = {o["id"]: o["title_suggested"]
              for o in result["opportunities"]}

    def broken(context):
        raise TitleLLMError("invalid_json",
                            "resposta de títulos sem JSON válido",
                            snippet="prosa sem json")

    service._title_provider = broken
    out = service.retitle_top(top_n=2, now=NOW)
    assert out["status"] == "partial"
    assert out["llm_status"] == "partial_invalid_response"
    assert out["retitled"] == 0
    for opp in out["opportunities"]:
        assert opp["title_suggested"] == before[opp["id"]]


def test_retitle_never_worsens_good_title_and_budget_cap(tmp_path):
    cfg = OpportunityConfig(package_base=str(tmp_path / "pkgs"),
                            title_llm_max_calls=1)
    store, service = make_service(tmp_path, config=cfg)
    result = service.generate(now=NOW)
    calls = {"n": 0}
    weak = [{"title": "Some AI Stuff Explained for Beginners Today",
             "pattern": "curiosity_gap", "why": "fraco"}]
    service._title_provider = _fake_title_provider(calls, weak)
    out = service.retitle_top(top_n=3, now=NOW)
    # Teto 1: só a primeira tenta; as demais ficam, parcial honesto.
    assert calls["n"] == 1
    assert out["llm_status"] == "partial_budget"
    assert out["retitled"] == 0  # candidato fraco não piora o atual


def test_title_defaults_generation_off_retitle_on():
    cfg = OpportunityConfig()
    assert cfg.llm_max_calls == 0  # geração normal sem LLM
    assert cfg.title_llm_max_calls == 6  # opt-in --retitle-top
    assert cfg.title_model == "qwen2.5:3b"
    assert cfg.generation_max_calls == 0
    assert cfg.openrouter_vision_max_calls == 0


def test_title_review_synonym_copy_soft_promise_language_why():
    """Review PR #24: paráfrase com sinônimo, promessa disfarçada,
    idioma fora do perfil e HTML no why não passam; teste honesto
    da alegação e título genérico legítimo continuam válidos."""
    from cloud_hub.opportunity_engine import rank_title_candidates
    ref = "I Tried The LAZIEST Way to Make Money With AI"
    ranked = rank_title_candidates([
        {"title": "I Tested the Laziest Method to Earn Money Using AI",
         "pattern": "honest_test", "why": "paráfrase"},
        {"title": "Passive Income While You Sleep With AI Agents",
         "pattern": "curiosity_gap", "why": "promessa suave"},
        {"title": "Make $10K a Month With AI Agents, No Work Needed",
         "pattern": "number", "why": "promessa $"},
        {"title": "Testei IA por 30 Dias e Mostrei Todos os Custos",
         "pattern": "honest_test", "why": "idioma errado"},
        {"title": "I Tested Passive Income Claims for 30 Days: "
                  "Real Costs",
         "pattern": "honest_test",
         "why": "<script>alert(1)</script> [x](https://evil.example)"},
        {"title": "How to Make Money With AI in 2026: Step by Step",
         "pattern": "step_by_step", "why": "genérico legítimo"},
        {"title": "Nobody Tells You This Hidden Truth About AI Money?",
         "pattern": "curiosity_gap", "why": "clickbait vazio"}],
        ref, "MAKING MONEY REAL COST", "en")
    by_title = {c["title"]: c for c in ranked}
    assert not by_title[
        "I Tested the Laziest Method to Earn Money Using AI"]["valid"]
    assert not by_title[
        "Passive Income While You Sleep With AI Agents"]["valid"]
    assert not by_title[
        "Make $10K a Month With AI Agents, No Work Needed"]["valid"]
    assert not by_title[
        "Testei IA por 30 Dias e Mostrei Todos os Custos"]["valid"]
    honest = by_title[
        "I Tested Passive Income Claims for 30 Days: Real Costs"]
    assert honest["valid"]
    assert "<" not in honest["why"] and "evil.example" not in honest["why"]
    assert by_title[
        "How to Make Money With AI in 2026: Step by Step"]["valid"]
    clickbait = by_title[
        "Nobody Tells You This Hidden Truth About AI Money?"]
    assert clickbait["scores"]["total"] < honest["scores"]["total"]
    assert clickbait["scores"]["total"] < 71.75  # não vence o atual fraco


# ------------------------------------------- seleção de título na aprovação

def _inject_title_candidates(store, opp):
    """Candidatos como gravados pelo --retitle-top real, incluindo o
    prefixo de padrão vazado no título do candidato válido."""
    brief = dict(opp["brief"])
    brief["title_candidates"] = [
        {"title": "real_cost - The True Cost of Making Money with AI",
         "pattern": "real_cost", "valid": True,
         "rejection_reasons": [], "why": "custo real",
         "source": "llm_local",
         "scores": {"clarity": 90.0, "curiosity": 78.0,
                    "specificity": 55.0, "thumbnail_coherence": 90.0,
                    "total": 77.0}},
        {"title": "I Tested AI Tools for 30 Days: Real Costs Shown",
         "pattern": "honest_test", "valid": True,
         "rejection_reasons": [], "why": "teste honesto",
         "source": "llm_local",
         "scores": {"clarity": 85.0, "curiosity": 65.0,
                    "specificity": 75.0, "thumbnail_coherence": 60.0,
                    "total": 72.0}},
        {"title": "Make Money With AI Guaranteed Every Month",
         "pattern": "number", "valid": False,
         "rejection_reasons": ["promessa garantida de renda/resultado"],
         "why": "promessa", "source": "llm_local",
         "scores": {"clarity": 80.0, "curiosity": 65.0,
                    "specificity": 35.0, "thumbnail_coherence": 60.0,
                    "total": 60.0}}]
    with store.engine.begin() as conn:
        conn.execute(opp_opportunities.update().where(
            opp_opportunities.c.id == opp["id"]).values(
            brief_json=json.dumps(brief, ensure_ascii=False)))
    return brief


def test_approve_with_clean_title_from_prefixed_candidate(tmp_path):
    store, service, result = generate(tmp_path)
    top = result["opportunities"][0]
    _inject_title_candidates(store, top)
    before = service.list_opportunities(now=NOW)[0]
    approved = service.decide(
        top["id"], "approved", "aprovada #1", now=NOW,
        title="  the true cost   of making money with AI ")
    assert approved["status"] == "approved"
    assert approved["title_suggested"] == \
        "The True Cost of Making Money with AI"  # limpo, sem prefixo
    assert approved["title_final"] == approved["title_suggested"]
    selected = approved["brief"]["title_selected"]
    assert selected["title"] == "The True Cost of Making Money with AI"
    assert selected["pattern"] == "real_cost"
    assert selected["source_candidate"] == \
        "real_cost - The True Cost of Making Money with AI"
    assert selected["decided_at"] == NOW.isoformat()
    # Candidatos (auditoria), cenas, score, evidência e retenção intactos.
    assert approved["brief"]["title_candidates"][0]["title"].startswith(
        "real_cost - ")
    assert approved["score"] == before["score"]
    assert json.dumps(approved["visual_plan"], sort_keys=True,
                      default=str) == json.dumps(
                          before["visual_plan"], sort_keys=True,
                          default=str)
    assert approved["evidence"] == before["evidence"]
    assert approved["expires_at"] == before["expires_at"]
    assert approved["quota_units"] == 0
    assert approved["produces_or_publishes"] is False
    # Pacote manual existente atualizado na mesma pasta, título limpo.
    assert approved["package_updated"] is True
    pack = (Path(approved["package_dir"]) / "prompt-pack.md").read_text(
        encoding="utf-8")
    assert "Título escolhido por Derik" in pack
    assert "The True Cost of Making Money with AI" in pack
    assert "real_cost - The True Cost" not in pack
    # List/painel refletem approved + título escolhido.
    listed = service.list_opportunities(now=NOW)[0]
    assert listed["status"] == "approved"
    assert listed["title_final"] == \
        "The True Cost of Making Money with AI"
    panel_opp = service.panel_data(now=NOW)["opportunities"][0]
    assert panel_opp["brief"]["title_selected"]["pattern"] == "real_cost"
    assert panel_opp["brief"]["title_candidates"][0]["title_clean"] == \
        "The True Cost of Making Money with AI"


def test_approve_with_prefixed_title_input_records_clean(tmp_path):
    store, service, result = generate(tmp_path)
    top = result["opportunities"][0]
    _inject_title_candidates(store, top)
    approved = service.decide(
        top["id"], "approve", now=NOW,
        title="real_cost - The True Cost of Making Money with AI")
    assert approved["title_suggested"] == \
        "The True Cost of Making Money with AI"
    assert "real_cost" not in approved["title_suggested"]


def test_approve_title_outside_or_rejected_refused_no_change(tmp_path):
    store, service, result = generate(tmp_path)
    top = result["opportunities"][0]
    _inject_title_candidates(store, top)
    for bad in ("Um Título Inventado Fora dos Candidatos",
                "Make Money With AI Guaranteed Every Month",
                top["title_suggested"]):  # atual sem candidato: recusa
        with pytest.raises(OpportunityBlocked):
            service.decide(top["id"], "approved", now=NOW, title=bad)
    with pytest.raises(OpportunityBlocked):
        service.decide(top["id"], "rejected", now=NOW,
                       title="The True Cost of Making Money with AI")
    listed = service.list_opportunities(now=NOW)[0]
    assert listed["status"] == "pending_derik"  # nada alterado
    assert listed["decided_at"] is None
    assert "title_selected" not in listed["brief"]


def test_approve_rank_cli_output_file_and_summary(tmp_path, capsys):
    from cloud_hub.opportunity_engine import main as opp_main
    store, service, result = generate(tmp_path)
    top = result["opportunities"][0]
    _inject_title_candidates(store, top)
    assert service.list_opportunities(now=NOW)[0]["id"] == top["id"]
    with pytest.raises(OpportunityBlocked):
        service.decide_by_rank("us_aibusinessus", 999, "approved",
                               now=NOW)
    out = tmp_path / "resultado-aprovacao.txt"
    code = opp_main([
        "--db-url", f"sqlite:///{tmp_path}/opp.db",
        "--approve-rank", "1",
        "--title", "The True Cost of Making Money with AI",
        "--output-file", str(out)])
    assert code == 0
    summary = capsys.readouterr().out
    assert "status: approved" in summary
    assert "#1 título final: The True Cost of Making Money with AI" \
        in summary
    assert "quota YouTube (unidades): 0" in summary
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["status"] == "approved" and saved["rank"] == 1
    assert saved["title_final"] == \
        "The True Cost of Making Money with AI"
    # Combinações inválidas recusam antes de decidir.
    assert opp_main(["--title", "Qualquer Título Válido Aqui"]) == 2
    assert opp_main(["--approve-rank", "0"]) == 2
    assert opp_main(["--approve", top["id"], "--approve-rank", "1"]) == 2
    capsys.readouterr()


def test_approve_title_idempotent_and_change_requires_flag(tmp_path):
    store, service, result = generate(tmp_path)
    top = result["opportunities"][0]
    _inject_title_candidates(store, top)
    first = service.decide(
        top["id"], "approved", "vai", now=NOW,
        title="The True Cost of Making Money with AI")
    later = NOW + timedelta(hours=2)
    again = service.decide(
        top["id"], "approved", "outra nota", now=later,
        title="the true cost of making money with ai")
    assert again["idempotent"] is True
    assert again["decided_at"] == first["decided_at"]  # não muda
    assert again["decision_note"] == "vai"
    assert again["brief"]["title_selected"]["decided_at"] == \
        NOW.isoformat()
    # Trocar sem flag explícita: recusa, nada muda.
    with pytest.raises(OpportunityBlocked):
        service.decide(
            top["id"], "approved", now=later,
            title="I Tested AI Tools for 30 Days: Real Costs Shown")
    listed = service.list_opportunities(now=NOW)[0]
    assert listed["title_final"] == \
        "The True Cost of Making Money with AI"
    # Com --change-title (change_title=True): troca registrada.
    changed = service.decide(
        top["id"], "approved", now=later, change_title=True,
        title="I Tested AI Tools for 30 Days: Real Costs Shown")
    assert changed["title_suggested"] == \
        "I Tested AI Tools for 30 Days: Real Costs Shown"
    assert changed["brief"]["title_selected"]["pattern"] == \
        "honest_test"
    assert changed["decided_at"] != first["decided_at"]


def test_new_title_candidates_never_leak_pattern_prefix():
    from cloud_hub.opportunity_engine import (
        rank_title_candidates, score_title_candidate,
        strip_title_pattern_prefix)
    ranked = rank_title_candidates([
        {"title": "real_cost - The True Cost of Making Money with AI",
         "pattern": "real_cost", "why": "custo"},
        {"title": "honest test: I Tested AI Tools for 30 Days Honestly",
         "pattern": "honest_test", "why": "teste"},
        {"title": "mistake - 3 Mistakes That Waste Money on AI Tools",
         "pattern": "curiosity_gap", "why": "prefixo divergente"}],
        "referência qualquer de outro tema", "REAL COST")
    titles = [c["title"] for c in ranked]
    assert "The True Cost of Making Money with AI" in titles
    assert all(not t.split(" - ")[0] in (
        "real_cost", "honest test", "mistake") for t in titles)
    assert all(c["valid"] for c in ranked)
    scored = score_title_candidate(
        "real_cost - The True Cost of Making Money with AI",
        "real_cost", "referência", "REAL COST")
    assert scored["title"] == "The True Cost of Making Money with AI"
    # Prefixo que não é o padrão do candidato não é removido na
    # comparação estrita (candidato já gravado continua auditável).
    assert strip_title_pattern_prefix(
        "real_cost - Título Qualquer", "honest_test") == \
        "real_cost - Título Qualquer"


def test_retitle_preserves_title_selected_by_derik(tmp_path):
    cfg = OpportunityConfig(package_base=str(tmp_path / "pkgs"))
    store, service = make_service(tmp_path, config=cfg)
    result = service.generate(now=NOW)
    top = result["opportunities"][0]
    _inject_title_candidates(store, top)
    service.decide(top["id"], "approved", now=NOW,
                   title="The True Cost of Making Money with AI")
    calls = {"n": 0}
    service._title_provider = _fake_title_provider(calls)
    out = service.retitle_top(top_n=1, force=True, now=NOW)
    first = out["opportunities"][0]
    assert first["status"] == "approved"
    assert first["title_suggested"] == \
        "The True Cost of Making Money with AI"  # re-título não troca
    assert first["title_final"] == first["title_suggested"]
    assert first["brief"]["title_selected"]["pattern"] == "real_cost"


def test_decision_guards_review(tmp_path, capsys):
    """Review PR #25: combo exclusivo, idempotência sem título,
    troca de decisão/parcial só explícitos, valid estrito."""
    from cloud_hub.opportunity_engine import main as opp_main
    store, service, result = generate(tmp_path)
    top = result["opportunities"][0]
    _inject_title_candidates(store, top)
    # Decisão combinada com retitle não é ignorada em silêncio.
    assert opp_main(["--db-url", f"sqlite:///{tmp_path}/opp.db",
                     "--retitle-top", "1", "--approve-rank", "1",
                     "--title",
                     "The True Cost of Making Money with AI"]) == 2
    capsys.readouterr()
    assert service.list_opportunities(now=NOW)[0]["status"] == \
        "pending_derik"
    first = service.decide(top["id"], "approved", "nota", now=NOW,
                           title="The True Cost of Making Money "
                                 "with AI")
    again = service.decide(top["id"], "approved", None,
                           now=NOW + timedelta(hours=3))
    assert again["idempotent"] is True
    assert again["decision_note"] == "nota"
    assert again["decided_at"] == first["decided_at"]
    # Trocar decisão exige flag explícita.
    with pytest.raises(OpportunityBlocked):
        service.decide(top["id"], "rejected", now=NOW)
    service.decide(top["id"], "rejected", now=NOW,
                   change_decision=True)
    with pytest.raises(OpportunityBlocked):
        service.decide(top["id"], "approved", now=NOW,
                       title="The True Cost of Making Money with AI")
    # Parcial sem cenas: só com allow_partial explícito.
    partial = [o for o in service.list_opportunities(now=NOW)
               if not any(s.get("selected_asset")
                          for s in o["visual_plan"]["scenes"])][0]
    with pytest.raises(OpportunityBlocked):
        service.decide(partial["id"], "approved", now=NOW)
    assert service.decide(partial["id"], "approved", now=NOW,
                          allow_partial=True)["status"] == "approved"
    # valid não-booleano não aceita candidato rejeitado disfarçado.
    brief = dict(top["brief"])
    brief["title_candidates"] = [{
        "title": "Guaranteed Rich With AI Every Month",
        "pattern": "number", "valid": "false",
        "rejection_reasons": ["promessa"]}]
    with store.engine.begin() as conn:
        conn.execute(opp_opportunities.update().where(
            opp_opportunities.c.id == top["id"]).values(
            brief_json=json.dumps(brief), status="pending_derik"))
    with pytest.raises(OpportunityBlocked):
        service.decide(top["id"], "approved", now=NOW,
                       title="Guaranteed Rich With AI Every Month")
