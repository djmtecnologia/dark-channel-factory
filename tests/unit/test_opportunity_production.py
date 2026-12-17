"""Produção piloto de oportunidade aprovada (fixtures/mocks).

Zero chamada live/quota/custo: download, roteiro LLM e render são
mocks injetados; banco SQLite temporário; nenhum upload é possível
neste caminho (assertado por comportamento e por inspeção da CLI).
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import select

from cloud_hub.global_viral_scout import ScoutStore, create_scout_engine
from cloud_hub.opportunity_engine import (
    OpportunityBlocked, OpportunityConfig, OpportunityEngine,
    build_brief, build_scene_plan, main as opp_main, opp_opportunities,
)
from cloud_hub.opportunity_production import (
    OpportunityProduction, ProductionConfig, build_template_script,
    validate_script,
)

NOW = datetime(2026, 12, 14, 19, 40, tzinfo=timezone.utc)
TITLE = "The True Cost of Making Money with AI"
MANUAL_TITLE = ("7 Ways to Make Money With AI Without Burning "
                "Money on Tools")


def evidenced_vision(beat, pool):
    """Provider fixture com evidencia individual P0.22."""
    return {"approved_ids": [
                f"{c.get('source')}:{c.get('source_asset_id')}"
                for c in pool],
            "evidence": [{
                "candidate_id": f"{c.get('source')}:"
                                f"{c.get('source_asset_id')}",
                "beat": beat, "intent": "fixture intent",
                "model": "llava-fixture", "decision": "APPROVE",
                "description": "fixture scene matching beat",
                "correspondence": "matches narration",
                "relevance_score": 90,
                "image_sha256_sent": hashlib.sha256(
                    f"sheet-{beat}".encode()).hexdigest(),
                "preview_sha256": c.get("sha256")}
                for c in pool]}


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    monkeypatch.delenv("OPP_AFFILIATE_JSON", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)


def _asset(index, *, download=True, sha=None, license_name="pexels_license"):
    return {
        "source": "pexels", "source_asset_id": f"fixture-{index}",
        "asset_type": "image",
        "page_url": f"https://www.pexels.com/photo/fixture-{index}/",
        "download_url": (f"https://images.pexels.com/photos/{index}/"
                         "fixture.jpeg" if download else None),
        "license": license_name,
        "license_url": "https://www.pexels.com/license/",
        "author": "Fixture Author", "attribution_required": False,
        "width": 1920, "height": 1080,
        "sha256": sha or hashlib.sha256(
            f"preview-{index}".encode()).hexdigest(),
        "hash_basis": "bytes", "status": "selected",
        "evaluation_status": "approved"}


def seed_opportunity(tmp_path, *, status="approved", resolved=7,
                     score=77.93, download=True, package_assets=False,
                     duplicate_sha=False, license_name="pexels_license",
                     opp_id="opp-pilot-1"):
    tmp_path = Path(tmp_path)
    tmp_path.mkdir(parents=True, exist_ok=True)
    engine = create_scout_engine(f"sqlite:///{tmp_path}/opp.db")
    store = ScoutStore(engine)
    cfg = OpportunityConfig(package_base=str(tmp_path / "pkgs"))
    OpportunityEngine(store, config=cfg)  # cria tabelas opp_*/vci/aci
    brief = build_brief(
        line="AB_hybrid", theme="make_money", intent="complaint",
        reference={"title": "Reference Title"},
        cluster={"suggested_angle":
                 "making money with AI explained slowly and clearly, "
                 "no hype"},
        vci=None, niche="AI business",
        affiliate={"status": "category_pending_product",
                   "category": "AI business software / courses",
                   "product_name": None, "url": None})
    brief["title_selected"] = {"title": TITLE, "pattern": "real_cost",
                               "source": "llm_local"}
    brief["title_options"] = [TITLE]
    plan = build_scene_plan(brief, cfg)
    package_dir = tmp_path / "pkgs" / "pacote-piloto"
    (package_dir / "assets").mkdir(parents=True)
    for scene in plan["scenes"]:
        if scene["index"] <= resolved:
            sha = None
            if package_assets:
                data = f"jpeg-bytes-{scene['index']}".encode()
                (package_dir / "assets" /
                 f"scene_{scene['index']:02d}.jpg").write_bytes(data)
                sha = hashlib.sha256(data).hexdigest()
            if duplicate_sha and scene["index"] == 2:
                sha = plan["scenes"][0]["selected_asset"]["sha256"]
            scene["selected_asset"] = _asset(
                scene["index"], download=download, sha=sha,
                license_name=license_name)
            scene["resolution_status"] = "resolved"
            scene["evaluation_status"] = "approved"
    with engine.begin() as conn:
        conn.execute(opp_opportunities.insert().values(
            id=opp_id, profile_key="us_aibusinessus", mode="live",
            line="AB_hybrid", theme="make_money", intent="complaint",
            reference_video_id="RefVideo123",
            cluster_key="complaint:make_money",
            input_fingerprint="f" * 64, title_suggested=TITLE,
            score=score, score_components_json="{}",
            brief_json=json.dumps(brief),
            evidence_json=json.dumps({"demand": {
                "cluster_key": "complaint:make_money",
                "intent": "complaint", "theme": "make_money"}}),
            visual_plan_json=json.dumps(plan),
            package_dir=str(package_dir), status=status,
            partial=resolved < 7, created_at=NOW, updated_at=NOW,
            expires_at=NOW + timedelta(days=30),
            decided_at=NOW if status == "approved" else None))
    return store, cfg, package_dir


def make_producer(store, cfg, *, render_outcome=True, script_cap=0,
                  affiliate=None, script_provider=None, downloads=None,
                  qr_writer=None, monotonic=None, budget=None):
    if affiliate is not None:
        cfg = OpportunityConfig(
            package_base=cfg.package_base,
            affiliate_by_country=affiliate)
    calls = {"render": [], "download": []}

    def download(url):
        calls["download"].append(url)
        if downloads is not None:
            return downloads(url)
        return f"asset-bytes:{url}".encode()

    def render(job_data):
        calls["render"].append(job_data)
        outcome = render_outcome(job_data) if callable(render_outcome) \
            else render_outcome
        if outcome is True:
            job_data["_pilot_result"].update({
                "final_video_path": "/tmp/video_longo_piloto.mp4",
                "metadata_path": "/tmp/metadata_piloto.txt",
                "qc_gate": "ok (0/5 amostras pretas)"})
        return outcome

    def search(source, query, asset_type, per_page):
        calls.setdefault("search", []).append((source, query))
        base = abs(hash((source, query))) % 100000
        return [{
            "source": source,
            "source_asset_id": f"{source}-{base}-{i}",
            "asset_type": "video",
            "page_url": f"https://www.pexels.com/video/{base}-{i}/",
            "download_url": (f"https://videos.pexels.com/video-files/"
                             f"{base}-{i}/clip.mp4"),
            "license": "pexels_license",
            "tags_text": query,
            "license_url": "https://www.pexels.com/license/",
            "author": "Fixture", "attribution_required": False,
            "width": 1920, "height": 1080,
            "sha256": hashlib.sha256(
                f"dyn-{source}-{query}-{i}".encode()).hexdigest(),
            "hash_basis": "bytes"} for i in range(per_page)]

    producer = OpportunityProduction(
        store, config=cfg, search_transport=search,
        production_config=ProductionConfig(
            script_llm_max_calls=script_cap,
            dynamic_vision_max_calls=12,
            time_budget_seconds=budget),
        vision_provider=evidenced_vision,
        script_provider=script_provider, download_transport=download,
        render_fn=render, qr_writer=qr_writer,
        monotonic=monotonic or __import__("time").monotonic)
    return producer, calls


def jobs(store):
    from cloud_hub.models import VideoJob
    from sqlmodel import Session, select as sm_select
    from sqlalchemy import inspect as sa_inspect
    if not sa_inspect(store.engine).has_table("video_jobs"):
        return []
    with Session(store.engine) as session:
        return list(session.exec(sm_select(VideoJob)).all())


# ------------------------------------------------------------- recusas
@pytest.mark.parametrize("status", ["pending_derik", "rejected",
                                    "adjust_requested"])
def test_non_approved_refused_without_job(tmp_path, status):
    store, cfg, _ = seed_opportunity(tmp_path, status=status)
    producer, calls = make_producer(store, cfg)
    with pytest.raises(OpportunityBlocked, match="só 'approved'"):
        producer.produce(rank=1, now=NOW)
    assert jobs(store) == []
    assert calls["render"] == [] and calls["download"] == []


def test_partial_refused_without_flag_and_allowed_with_flag(tmp_path):
    store, cfg, _ = seed_opportunity(tmp_path, resolved=5)
    producer, calls = make_producer(store, cfg)
    with pytest.raises(OpportunityBlocked,
                       match="allow-partial-production"):
        producer.produce(rank=1, now=NOW)
    assert jobs(store) == []
    result = producer.produce(rank=1, now=NOW, allow_partial=True,
                              job_only=True)
    assert result["status"] == "job_created"
    assert result["partial_scenes"] is True
    assert len(result["scenes"]) >= 80
    assert calls["render"] == []


def test_duplicate_sha_and_bad_license_refused(tmp_path):
    store, cfg, _ = seed_opportunity(tmp_path, duplicate_sha=True)
    producer, _ = make_producer(store, cfg)
    with pytest.raises(OpportunityBlocked, match="SHA256 duplicado"):
        producer.produce(rank=1, now=NOW)
    store2, cfg2, _ = seed_opportunity(
        tmp_path / "b", license_name="cc_by_nc")
    producer2, _ = make_producer(store2, cfg2)
    with pytest.raises(OpportunityBlocked, match="inválido"):
        producer2.produce(rank=1, now=NOW)


# ------------------------------------------------------------- dry-run
def test_dry_run_plan_has_no_effect(tmp_path):
    store, cfg, package_dir = seed_opportunity(tmp_path)
    producer, calls = make_producer(store, cfg)
    plan = producer.produce(rank=1, now=NOW, dry_run=True)
    assert plan["status"] == "dry_run_plan"
    assert plan["title_final"] == MANUAL_TITLE
    assert plan["scenes_resolved"] == 7 and plan["scenes_total"] == 7
    assert plan["would_create_video_job"] is True
    assert plan["affiliate"]["status"] == "affiliate_pending"
    assert plan["affiliate_url_present"] is False
    assert plan["thumbnail"]["status"] == "pending_derik"
    assert plan["upload_enabled"] is False and plan["publishes"] is False
    assert plan["quota_units"] == 0
    assert plan["render"]["resolution"] == "1920x1080"
    assert plan["render"]["estimated_range_minutes"][0] >= 5
    assert jobs(store) == []
    assert calls["render"] == [] and calls["download"] == []
    assert not (package_dir / "production").exists()


# ------------------------------------------------------------- sucesso
def test_produce_success_job_scenes_license_affiliate_pending(tmp_path):
    store, cfg, package_dir = seed_opportunity(tmp_path)
    producer, calls = make_producer(store, cfg)
    result = producer.produce(rank=1, now=NOW)
    assert result["status"] == "awaiting_derik_review"
    assert result["db_status"] == "AWAITING_APPROVAL"
    assert result["review_status"] == "pending_derik_review"
    assert result["title_final"] == MANUAL_TITLE
    assert result["affiliate_pending"] is True
    assert result["affiliate_url_present"] is False
    assert "http" not in result["description"]
    assert result["pinned_comment"] is None
    assert result["upload_enabled"] is False
    assert result["thumbnail"]["status"] == "pending_derik"
    assert len(result["thumbnail"]["variants"]) == 3
    for variant in result["thumbnail"]["variants"]:
        assert Path(variant["path"]).is_file()
    assert 80 <= len(result["scenes"]) <= 100
    for scene in result["scenes"]:
        asset = scene["selected_asset"]
        assert asset["license"] in ("pexels_license", "local")
        if asset["license"] == "pexels_license":
            assert asset["page_url"].startswith(
                "https://www.pexels.com/")
        assert len(asset["sha256"]) == 64
        assert Path(scene["local_asset_path"]).is_file()
    [job] = jobs(store)
    assert job.topic == MANUAL_TITLE
    assert job.status == "AWAITING_APPROVAL"
    assert job.idempotency_key == "opp-pilot:opp-pilot-1"
    assert job.injected_affiliate_url is None
    assert job.script_data["title"] == MANUAL_TITLE
    assert job.script_data["editorial_format"] == "manual_7_ways_v1"
    assert job.script_data["dynamic"]["rhythm_gate"]["ok"] is True
    assert {s["section"] for s in job.script_data["scenes"]} >= {
        "hook", "way_1", "way_7", "checklist", "cta_affiliate"}
    assert "guaranteed" not in job.script_data["script_full"].lower()
    [job_data] = calls["render"]
    assert job_data["opportunity_pilot"] is True
    assert job_data["upload_enabled"] is False
    assert job_data["render_width"] == 1920
    assert job_data["render_height"] == 1080
    assert job_data["skip_shorts"] is True
    assert job_data["skip_background_music"] is True
    assert all(s["local_asset_path"]
               for s in job_data["script_data"]["scenes"])
    report = json.loads(Path(result["qc_report_path"]).read_text(
        encoding="utf-8"))
    assert report["status"] == "awaiting_derik_review"
    metadata = Path(result["production_metadata_path"]).read_text(
        encoding="utf-8")
    assert MANUAL_TITLE in metadata and "UPLOAD: disabled" in metadata
    assert "pexels_license" in metadata


def test_idempotent_no_duplicate_no_rerender_and_force_render(tmp_path):
    store, cfg, _ = seed_opportunity(tmp_path)
    producer, calls = make_producer(store, cfg)
    first = producer.produce(rank=1, now=NOW)
    second = producer.produce(rank=1, now=NOW)
    assert second["idempotent"] is True
    assert second["video_job_id"] == first["video_job_id"]
    assert len(jobs(store)) == 1
    assert len(calls["render"]) == 1
    assert len(calls["download"]) >= 70  # planos licenciados
    third = producer.produce(rank=1, now=NOW, force_render=True)
    assert third["video_job_id"] == first["video_job_id"]
    assert len(jobs(store)) == 1
    assert len(calls["render"]) == 2
    assert len(calls["download"]) >= 70  # planos licenciados


def test_job_only_then_resume_render_reuses_script_and_assets(tmp_path):
    store, cfg, _ = seed_opportunity(tmp_path)
    producer, calls = make_producer(store, cfg)
    created = producer.produce(rank=1, now=NOW, job_only=True)
    assert created["status"] == "job_created"
    assert created["db_status"] == "QUEUED"
    assert calls["render"] == []
    resumed = producer.produce(rank=1, now=NOW)
    assert resumed["status"] == "awaiting_derik_review"
    assert resumed["video_job_id"] == created["video_job_id"]
    assert resumed["script"]["cached"] is True
    assert len(calls["download"]) >= 70  # planos licenciados
    assert len(jobs(store)) == 1


# ------------------------------------------------------------- afiliado
def test_affiliate_configured_injects_link_qr_and_disclosure(tmp_path):
    store, cfg, _ = seed_opportunity(tmp_path)
    qr_calls = []

    def qr_writer(url, path):
        qr_calls.append(url)
        Path(path).write_bytes(b"png")
        return True

    producer, calls = make_producer(
        store, cfg, qr_writer=qr_writer,
        affiliate={"US": {"category": "AI software",
                          "product_name": "Produto Configurado",
                          "url": "https://example.invalid/produto"}})
    result = producer.produce(rank=1, now=NOW)
    assert result["affiliate_pending"] is False
    assert result["affiliate_url_present"] is True
    assert "https://example.invalid/produto" in result["description"]
    assert "Affiliate disclosure" in result["description"]
    assert "affiliate link" in result["pinned_comment"]
    assert "commission" in result["pinned_comment"]
    assert "https://example.invalid/produto" in \
        result["pinned_comment"]
    assert result["qr"]["status"] == "generated"
    assert qr_calls == ["https://example.invalid/produto"]
    [job] = jobs(store)
    assert job.injected_affiliate_url == \
        "https://example.invalid/produto"
    # URL não vaza no plano/resumo: só presença.
    plan = producer.produce(rank=1, now=NOW, dry_run=True)
    assert "example.invalid" not in json.dumps(plan)


# ------------------------------------------------------------- QC/roteiro
def test_failed_qc_then_resume_without_respending(tmp_path):
    store, cfg, _ = seed_opportunity(tmp_path)
    outcomes = iter(["FAILED_QC", True])
    producer, calls = make_producer(
        store, cfg, render_outcome=lambda job_data: next(outcomes))
    failed = producer.produce(rank=1, now=NOW)
    assert failed["status"] == "failed_qc"
    assert failed["db_status"] == "FAILED_QC"
    [job] = jobs(store)
    assert job.status == "FAILED_QC"
    resumed = producer.produce(rank=1, now=NOW)
    assert resumed["status"] == "awaiting_derik_review"
    assert resumed["video_job_id"] == failed["video_job_id"]
    assert len(jobs(store)) == 1
    assert len(calls["download"]) >= 70  # planos licenciados
    assert resumed["script"]["cached"] is True


def test_script_llm_valid_used_and_invalid_falls_back(tmp_path):
    store, cfg, _ = seed_opportunity(tmp_path)
    brief = build_brief(
        line="AB_hybrid", theme="make_money", intent="complaint",
        reference={"title": "Reference"}, cluster={
            "suggested_angle": "honest costs"}, vci=None,
        niche="AI business",
        affiliate={"status": "category_pending_product"})
    scenes = build_scene_plan(brief, cfg)["scenes"]
    from cloud_hub.manual_dynamic import build_manual_script
    good = build_manual_script(
        title=MANUAL_TITLE, brief=brief,
        affiliate_configured=False)
    good["source"] = "llm_local"
    provider_calls = []

    def provider(context):
        provider_calls.append(context)
        return json.loads(json.dumps(good))

    producer, _ = make_producer(store, cfg, script_cap=2,
                                script_provider=provider)
    result = producer.produce(rank=1, now=NOW, job_only=True)
    assert result["script"]["source"] == "llm_local"
    assert result["script"]["llm_calls_used"] == 1

    store2, cfg2, _ = seed_opportunity(tmp_path / "b")

    def bad_provider(context):
        return {"scenes": [{"index": s["index"],
                            "section": s["section"],
                            "narration": "Guaranteed income, earn "
                                         "$5000/month fast!"}
                           for s in context["scenes"]]}

    producer2, _ = make_producer(store2, cfg2, script_cap=1,
                                 script_provider=bad_provider)
    result2 = producer2.produce(rank=1, now=NOW, job_only=True)
    assert result2["script"]["source"] == "template_manual7"
    assert result2["script"]["llm_errors"]
    [job2] = jobs(store2)
    from cloud_hub.manual_dynamic import validate_manual_script
    assert validate_manual_script(
        job2.script_data["script"],
        affiliate_configured=False) == []


def test_time_budget_blocks_before_spending_more_and_resumes(tmp_path):
    store, cfg, _ = seed_opportunity(tmp_path)
    counter = {"t": 0.0}

    def ticking():
        counter["t"] += 1000.0
        return counter["t"]

    producer, calls = make_producer(
        store, cfg, budget=10, monotonic=ticking)
    with pytest.raises(OpportunityBlocked, match="orçamento de tempo"):
        producer.produce(rank=1, now=NOW)
    assert len(jobs(store)) == 1  # job retomável, sem duplicar
    producer2, _ = make_producer(store, cfg)
    result = producer2.produce(rank=1, now=NOW)
    assert result["status"] == "awaiting_derik_review"
    assert len(jobs(store)) == 1


def test_thumbnail_approved_variant_used(tmp_path):
    store, cfg, package_dir = seed_opportunity(tmp_path)
    from cloud_hub.viral_content_intelligence import vci_analyses
    vci_package = tmp_path / "vci-pacote"
    (vci_package / "geradas").mkdir(parents=True)
    (vci_package / "geradas" / "variante_B.jpg").write_bytes(
        b"approved-thumb")
    with store.engine.begin() as conn:
        conn.execute(vci_analyses.insert().values(
            id="vci-1", profile_key="us_aibusinessus",
            video_id="RefVideo123", mode="live",
            approval_status="approved_by_derik", approved_variant="B",
            package_dir=str(vci_package), created_at=NOW,
            updated_at=NOW, expires_at=NOW + timedelta(days=30)))
    producer, _ = make_producer(store, cfg)
    result = producer.produce(rank=1, now=NOW, job_only=True)
    assert result["thumbnail"]["status"] == "approved"
    assert result["thumbnail"]["approved_variant"] == "B"
    assert Path(result["thumbnail"]["selected_path"]).read_bytes() == \
        b"approved-thumb"


# ------------------------------------------------------------- upload/CLI
def test_upload_impossible_in_this_path(tmp_path, capsys):
    store, cfg, _ = seed_opportunity(tmp_path)
    producer, calls = make_producer(store, cfg)
    result = producer.produce(rank=1, now=NOW)
    assert result["upload_enabled"] is False
    assert result["publishes"] is False
    assert calls["render"][0]["upload_enabled"] is False
    source = Path("cloud_hub/opportunity_production.py").read_text(
        encoding="utf-8")
    for forbidden in ("publish_video", "upload_queue.put",
                      "videos().insert", "APPROVED_FOR_PUBLISH"):
        assert forbidden not in source
    with pytest.raises(SystemExit):
        opp_main(["--help"])
    help_text = capsys.readouterr().out
    assert "--produce-approved-rank" in help_text
    assert "--upload" not in help_text
    assert "--publish" not in help_text
    desktop = Path("desktop_node.py").read_text(encoding="utf-8")
    assert "is_pilot" in desktop
    assert '"render_width"' in desktop or "render_width" in desktop
    assert "skip_shorts" in desktop
    assert "UPLOAD_QUEUE_DISABLED_UNTIL_PROMPT_4 = True" in desktop


def test_cli_dry_run_and_job_only_with_output_file(tmp_path, monkeypatch):
    monkeypatch.setenv("PEXELS_API_KEY", "fixture")
    def fake_transport(config):
        def search(source, query, asset_type, per_page):
            base = abs(hash((source, query))) % 100000
            return [{
                "source": source,
                "source_asset_id": f"{source}-{base}-{i}",
                "asset_type": "video",
                "page_url": f"https://www.pexels.com/video/{base}-{i}/",
                "download_url": (f"https://videos.pexels.com/"
                                 f"video-files/{base}-{i}/clip.mp4"),
                "license": "pexels_license", "tags_text": query,
                "license_url": "https://www.pexels.com/license/",
                "author": "Fixture", "attribution_required": False,
                "width": 1920, "height": 1080,
                "sha256": hashlib.sha256(
                    f"cli-{query}-{i}".encode()).hexdigest(),
                "hash_basis": "bytes"} for i in range(per_page)]
        return search
    monkeypatch.setattr(
        "cloud_hub.opportunity_production.default_search_transport",
        fake_transport)
    class FakeResp:
        status_code = 200
        headers = {"Content-Type": "video/mp4"}
        def __init__(self, url):
            self._url = url
        def raise_for_status(self):
            pass
        def close(self):
            pass
        def iter_content(self, size):
            yield f"clip:{self._url}".encode()
    monkeypatch.setattr("requests.get",
                        lambda url, **kw: FakeResp(url))
    # P0.22 fail-closed: job longo exige vetagem ok com evidencia;
    # fixture injeta provider evidenciado (sem Ollama real).
    monkeypatch.setattr(
        "cloud_hub.opportunity_production.OpportunityProduction"
        "._ollama_contact_sheet_vetting",
        lambda self, beat, pool: evidenced_vision(beat, pool))
    store, cfg, package_dir = seed_opportunity(
        tmp_path, download=False, package_assets=True)
    db_url = f"sqlite:///{tmp_path}/opp.db"
    plan_file = tmp_path / "resultado-piloto-plano.txt"
    assert opp_main(["--db-url", db_url, "--profile",
                     "us_aibusinessus", "--produce-approved-rank", "1",
                     "--dry-run", "--output-file", str(plan_file),
                     "--quiet"]) == 0
    plan = json.loads(plan_file.read_text(encoding="utf-8"))
    assert plan["status"] == "dry_run_plan"
    assert jobs(store) == []
    job_file = tmp_path / "resultado-piloto.txt"
    assert opp_main(["--db-url", db_url, "--profile",
                     "us_aibusinessus", "--produce-approved-rank", "1",
                     "--job-only", "--script-llm-max-calls", "0",
                     "--output-file", str(job_file), "--quiet"]) == 0
    result = json.loads(job_file.read_text(encoding="utf-8"))
    assert result["status"] == "job_created"
    assert result["affiliate_pending"] is True
    assert len(jobs(store)) == 1
    # Combinações inválidas recusam antes de gastar.
    assert opp_main(["--produce-approved-rank", "1", "--list"]) == 2
    assert opp_main(["--job-only"]) == 2
    assert opp_main(["--produce-approved-rank", "0"]) == 2


# ------------------------------------------------- review adversarial
def test_download_redirect_ssrf_and_bad_url_refused(tmp_path,
                                                      monkeypatch):
    store, cfg, _ = seed_opportunity(tmp_path)
    producer, calls = make_producer(store, cfg)
    for bad in ("https://images.pexels.com:8443/x.jpg",
                "https://user:pass@images.pexels.com/x.jpg",
                "https://169.254.169.254/latest/meta-data"):
        with pytest.raises(OpportunityBlocked, match="allowlist"):
            producer._download_asset(bad, "image")
    assert calls["download"] == []  # recusado antes de qualquer rede
    # Redirect de host permitido p/ host interno: recusado no salto,
    # sem segunda requisição (requests seguiria sozinho).
    real = OpportunityProduction(
        store, config=cfg,
        production_config=ProductionConfig(script_llm_max_calls=0))
    requested = []

    class Resp:
        status_code = 302
        headers = {"Location": "https://169.254.169.254/latest/"}

        def close(self):
            pass

    def fake_get(url, **kwargs):
        requested.append(url)
        assert kwargs.get("allow_redirects") is False
        return Resp()

    monkeypatch.setattr("requests.get", fake_get)
    with pytest.raises(OpportunityBlocked, match="redirect|allowlist"):
        real._download_asset(
            "https://images.pexels.com/photos/1/fixture.jpeg", "image")
    assert len(requested) == 1


def test_dynamic_without_licensed_sources_refused_honestly(tmp_path):
    store, cfg, _ = seed_opportunity(tmp_path)
    producer, calls = make_producer(store, cfg)
    producer._search_transport = lambda *a: []
    with pytest.raises(OpportunityBlocked,
                       match="cenas dinâmicas insuficientes"):
        producer.produce(rank=1, now=NOW, job_only=True)
    assert calls["render"] == []


def test_dynamic_cache_resume_without_redownloading(tmp_path):
    store, cfg, package_dir = seed_opportunity(tmp_path)
    producer, calls = make_producer(store, cfg)
    first = producer.produce(rank=1, now=NOW, job_only=True)
    downloads = len(calls["download"])
    assert downloads >= 70
    second = producer.produce(rank=1, now=NOW, job_only=True)
    assert len(calls["download"]) == downloads  # cache dinâmico
    assert second["dynamic"]["rhythm_gate"]["ok"] is True
    assert Path(second["scenes"][0]["local_asset_path"]).parent.name \
        == "dynamic"


def test_idempotent_rerun_preserves_report_and_claim_busy(tmp_path):
    store, cfg, package_dir = seed_opportunity(tmp_path)
    producer, calls = make_producer(store, cfg)
    first = producer.produce(rank=1, now=NOW)
    report = Path(first["qc_report_path"])
    before = report.read_bytes()
    second = producer.produce(rank=1, now=NOW)
    assert second["idempotent"] is True
    assert report.read_bytes() == before  # não sobrescreve com vazio
    assert len(json.loads(before)["scenes"]) >= 80
    # Corrida: job PROCESSING recente recusa sem duplicar render.
    [job] = jobs(store)
    producer._update_job(job.id, status="PROCESSING")
    with pytest.raises(OpportunityBlocked, match="já está em produção"):
        producer.produce(rank=1, now=NOW, force_render=True)
    assert len(calls["render"]) == 1
    # PROCESSING travado (>4h) retoma.
    from sqlalchemy import text
    with store.engine.begin() as conn:
        conn.execute(text(
            "UPDATE video_jobs SET updated_at = :t"),
            {"t": (NOW - timedelta(hours=5)).replace(tzinfo=None)})
    resumed = producer.produce(rank=1, now=NOW)
    assert resumed["status"] == "awaiting_derik_review"
    assert len(jobs(store)) == 1


def test_script_index_link_and_disguised_guarantee_rejected(tmp_path):
    store, cfg, _ = seed_opportunity(tmp_path)
    brief = build_brief(
        line="AB_hybrid", theme="make_money", intent="complaint",
        reference={"title": "Reference"}, cluster={
            "suggested_angle": "honest costs"}, vci=None,
        niche="AI business",
        affiliate={"status": "category_pending_product"})
    scenes = build_scene_plan(brief, cfg)["scenes"]
    script = build_template_script(
        title=TITLE, brief=brief, scenes=scenes,
        affiliate_configured=False)
    assert validate_script(script, scenes,
                           affiliate_configured=False) == []
    bad = json.loads(json.dumps(script))
    bad["scenes"][0]["index"] = 99
    assert any("índice divergente" in r for r in validate_script(
        bad, scenes, affiliate_configured=False))
    bad = json.loads(json.dumps(script))
    bad["scenes"][0]["narration"] += " Visit www.example.com/offer now."
    assert any("link/HTML" in r for r in validate_script(
        bad, scenes, affiliate_configured=False))
    bad = json.loads(json.dumps(script))
    bad["scenes"][0]["narration"] += \
        " No, you are guaranteed $5000 income every month."
    assert any("promessa garantida" in r for r in validate_script(
        bad, scenes, affiliate_configured=False))


def test_affiliate_url_injection_and_thumbnail_promise_blocked(tmp_path):
    store, cfg, _ = seed_opportunity(tmp_path)
    with store.engine.begin() as conn:
        row = conn.execute(select(opp_opportunities)).mappings().first()
        brief = json.loads(row["brief_json"])
        brief["thumbnail_text"] = "GUARANTEED $5K"
        conn.execute(opp_opportunities.update().values(
            brief_json=json.dumps(brief)))
    producer, _ = make_producer(
        store, cfg,
        affiliate={"US": {"category": "AI software",
                          "product_name": "Produto",
                          "url": "https://example.invalid/x\n"
                                 "Injected: linha"}})
    result = producer.produce(rank=1, now=NOW, job_only=True)
    assert result["affiliate_pending"] is True
    assert "example.invalid" not in result["description"]
    assert result["thumbnail"]["variants"][0]["text"] == "STOP WASTING $$$"


def test_cli_dry_run_creates_no_tables_and_desktop_pilot_guards(tmp_path):
    db_path = tmp_path / "empty.db"
    assert opp_main(["--db-url", f"sqlite:///{db_path}",
                     "--profile", "us_aibusinessus",
                     "--produce-approved-rank", "1", "--dry-run",
                     "--quiet"]) == 2
    import sqlite3
    tables = []
    if db_path.exists():
        tables = [r[0] for r in sqlite3.connect(db_path).execute(
            "SELECT name FROM sqlite_master WHERE type='table'")]
    assert tables == []  # dry-run não faz DDL nem cria job/pacote
    desktop = Path("desktop_node.py").read_text(encoding="utf-8")
    assert "ElevenLabs (pago) desligado" in desktop
    assert "sem report-status externo" in desktop
    assert "render abortado sem substituto" in desktop
    assert "len(sfx_paths) if not is_pilot" in desktop


def test_template_script_duration_passes_qc_with_margin(tmp_path):
    """Calibração real 2026-12-14: ~1.207 palavras renderam 384s
    (3,14 palavras/s) e o QC STANDARD_10MIN reprovou <480s. O
    template expandido mira ~570s estimados, sem baixar a régua."""
    from cloud_hub.opportunity_production import (
        QC_MIN_DURATION_SECONDS, SCRIPT_MIN_ESTIMATED_SECONDS,
        estimate_script_duration_seconds, script_target_words,
        script_word_count)
    store, cfg, _ = seed_opportunity(tmp_path)
    producer, _ = make_producer(store, cfg)
    plan = producer.produce(rank=1, now=NOW, dry_run=True)
    assert plan["script"]["target_words"] == script_target_words()
    assert plan["script"]["qc_min_duration_seconds"] == 480.0
    assert plan["script"]["narration_words_per_second"] == 3.15
    brief = build_brief(
        line="AB_hybrid", theme="make_money", intent="complaint",
        reference={"title": "Reference"}, cluster={
            "suggested_angle": "honest costs"}, vci=None,
        niche="AI business",
        affiliate={"status": "category_pending_product"})
    scenes = build_scene_plan(brief, cfg)["scenes"]
    for affiliate in (True, False):
        script = build_template_script(
            title=TITLE, brief=brief, scenes=scenes,
            affiliate_configured=affiliate)
        estimated = estimate_script_duration_seconds(script)
        assert estimated >= SCRIPT_MIN_ESTIMATED_SECONDS
        assert estimated > QC_MIN_DURATION_SECONDS * 1.15
        assert script_word_count(script) >= script_target_words()
        assert validate_script(
            script, scenes, affiliate_configured=affiliate) == []
        text = " ".join(s["narration"] for s in script["scenes"])
        for marker in ("itemize", "hypothetical", "common mistakes",
                       "checklist", "part two"):
            assert marker in text.lower()


def test_short_script_blocked_before_render(tmp_path):
    """Roteiro curto (o que reprovou no QC real) é rejeitado na
    validação pré-render, com duração estimada no motivo."""
    store, cfg, _ = seed_opportunity(tmp_path)
    brief = build_brief(
        line="AB_hybrid", theme="make_money", intent="complaint",
        reference={"title": "Reference"}, cluster={
            "suggested_angle": "honest costs"}, vci=None,
        niche="AI business",
        affiliate={"status": "category_pending_product"})
    scenes = build_scene_plan(brief, cfg)["scenes"]
    # ~175 palavras/cena x 7 = ~1.225 palavras ≈ 389s: o caso real.
    short = {"scenes": [{
        "index": s["index"], "section": s["section"],
        "narration": ("AI cost subscription bill review honestly "
                      * 29).strip()} for s in scenes]}
    reasons = validate_script(short, scenes, affiliate_configured=False)
    assert any("curto demais" in r and "480s" in r for r in reasons)


def test_failed_qc_resume_regenerates_short_cached_script(tmp_path):
    """Retomada do FAILED_QC real: roteiro curto em cache não é
    reusado; o expandido entra sem regastar cenas/thumbnail."""
    store, cfg, _ = seed_opportunity(tmp_path)
    outcomes = iter(["FAILED_QC", True])
    producer, calls = make_producer(
        store, cfg, render_outcome=lambda job_data: next(outcomes))
    failed = producer.produce(rank=1, now=NOW)
    assert failed["status"] == "failed_qc"
    # Simula o cache real pré-correção: roteiro curto no job.
    from cloud_hub.models import VideoJob
    from sqlmodel import Session, select as sm_select
    with Session(store.engine) as session:
        job = session.exec(sm_select(VideoJob)).one()
        data = dict(job.script_data)
        data["script"] = {"source": "template_honest", "scenes": [{
            "index": s["index"], "section": s["section"],
            "narration": ("AI cost subscription bill review "
                          "honestly " * 29).strip()}
            for s in data["scenes"][:7]]}
        job.script_data = data
        session.add(job)
        session.commit()
    resumed = producer.produce(rank=1, now=NOW)
    assert resumed["status"] == "awaiting_derik_review"
    assert resumed["script"]["cached"] is False
    assert resumed["script"]["estimated_duration_seconds"] >= 540
    assert len(calls["download"]) >= 70  # planos licenciados
    [job] = jobs(store)
    durations = [s["duration_seconds"]
                 for s in job.script_data["scenes"]]
    assert sum(durations) >= 540  # cenas redistribuídas na nova duração


def test_borderline_script_below_safety_margin_rejected(tmp_path):
    """Review PR #29: roteiro de ~520s estimados passaria no QC
    nominal de 480s, mas com margem fina demais p/ variação de
    TTS/voz/idioma; o mínimo estimado é 540s (QC + 12,5%)."""
    from cloud_hub.opportunity_production import (
        SCRIPT_MIN_ESTIMATED_SECONDS)
    assert SCRIPT_MIN_ESTIMATED_SECONDS == 540.0
    store, cfg, _ = seed_opportunity(tmp_path)
    brief = build_brief(
        line="AB_hybrid", theme="make_money", intent="complaint",
        reference={"title": "Reference"}, cluster={
            "suggested_angle": "honest costs"}, vci=None,
        niche="AI business",
        affiliate={"status": "category_pending_product"})
    scenes = build_scene_plan(brief, cfg)["scenes"]
    # ~234 palavras/cena x 7 = ~1.638 palavras ≈ 520s estimados.
    borderline = {"scenes": [{
        "index": s["index"], "section": s["section"],
        "narration": ("AI cost subscription bill review honestly "
                      * 39).strip()} for s in scenes]}
    reasons = validate_script(
        borderline, scenes, affiliate_configured=False)
    assert any("curto demais" in r and "540s" in r for r in reasons)


def test_dry_run_discloses_short_cached_script(tmp_path):
    """Dry-run honesto: cache curto do FAILED_QC aparece no plano
    como regeneração, sem criar/gastar nada."""
    store, cfg, _ = seed_opportunity(tmp_path)
    producer, _ = make_producer(store, cfg)
    producer.produce(rank=1, now=NOW)
    from cloud_hub.models import VideoJob
    from sqlmodel import Session, select as sm_select
    with Session(store.engine) as session:
        job = session.exec(sm_select(VideoJob)).one()
        data = dict(job.script_data)
        data["script"] = {"source": "template_honest", "scenes": [{
            "index": s["index"], "section": s["section"],
            "narration": ("AI cost subscription bill review "
                          "honestly " * 29).strip()}
            for s in data["scenes"][:7]]}
        job.script_data = data
        job.status = "FAILED_QC"
        session.add(job)
        session.commit()
    plan = producer.produce(rank=1, now=NOW, dry_run=True)
    assert plan["script"]["cached_will_regenerate"] is True
    assert plan["script"]["cached_estimated_seconds"] < 540
    assert plan["script"]["min_estimated_seconds"] == 540.0
