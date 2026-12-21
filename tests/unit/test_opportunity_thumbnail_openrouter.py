"""Thumbnail automática OpenRouter no piloto (fixtures/mocks).

Zero chamada live/custo: provider e HTTP são mocks com custo
simulado; a chave é fictícia e só prova presença/header. Teto
aprovado por Derik: US$ 1.00/vídeo (não US$ 5).
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
from datetime import timedelta
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

from cloud_hub.opportunity_engine import OpportunityConfig, main as opp_main
from cloud_hub.opportunity_production import (
    THUMBNAIL_DEFAULT_MODEL, OpenRouterThumbnailProvider,
    OpportunityProduction, ProductionConfig, ThumbnailBudget,
    ThumbnailProviderError, build_thumbnail_prompts,
    normalize_thumbnail_image, thumbnail_exact_text,
    thumbnail_legibility,
)
from test_opportunity_production import NOW, seed_opportunity

MAKE_URL = "https://www.make.com/en/register?pc=derikmoretti"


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
def _env(monkeypatch):
    monkeypatch.delenv("OPP_AFFILIATE_JSON", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    for name in ("OPP_THUMBNAIL_MAX_COST_USD", "OPP_THUMBNAIL_MODEL",
                 "OPP_THUMBNAIL_ESTIMATED_COST_USD_PER_CALL",
                 "OPP_THUMBNAIL_MAX_ATTEMPTS_PER_VARIANT"):
        monkeypatch.delenv(name, raising=False)


def mock_image_bytes(*, legible=True):
    img = Image.new("RGB", (1280, 720), (8, 8, 24))
    if legible:
        draw = ImageDraw.Draw(img)
        draw.rectangle((0, 0, 640, 720), fill=(255, 210, 0))
        draw.ellipse((760, 110, 1160, 510), fill=(245, 200, 160),
                     outline=(0, 0, 0), width=10)
        try:
            font = ImageFont.load_default(size=130)
        except TypeError:
            font = ImageFont.load_default()
        draw.multiline_text((40, 180), "REAL\nCOST", font=font,
                            fill=(0, 0, 0), stroke_width=4,
                            stroke_fill=(255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=92)
    return buf.getvalue()


def make_producer(store, cfg, *, thumbnail_provider=None,
                  production_config=None, affiliate=None):
    if affiliate is not None:
        cfg = OpportunityConfig(package_base=cfg.package_base,
                                affiliate_by_country=affiliate)
    def search(source, query, asset_type, per_page):
        base = abs(hash((source, query))) % 100000
        return [{
            "source": source,
            "source_asset_id": f"{source}-{base}-{i}",
            "asset_type": "video",
            "page_url": f"https://www.pexels.com/video/{base}-{i}/",
            "download_url": (f"https://videos.pexels.com/video-files/"
                             f"{base}-{i}/clip.mp4"),
            "license": "pexels_license", "tags_text": query,
            "license_url": "https://www.pexels.com/license/",
            "author": "Fixture", "attribution_required": False,
            "width": 1920, "height": 1080,
            "sha256": hashlib.sha256(
                f"thumb-dyn-{query}-{i}".encode()).hexdigest(),
            "hash_basis": "bytes"} for i in range(per_page)]
    pcfg = production_config or ProductionConfig(
        script_llm_max_calls=0)
    pcfg.dynamic_vision_max_calls = 12
    return OpportunityProduction(
        store, config=cfg, search_transport=search,
        production_config=pcfg,
        vision_provider=evidenced_vision,
        download_transport=lambda url: f"asset:{url}".encode(),
        render_fn=lambda job_data: True,
        thumbnail_provider=thumbnail_provider)


def ok_provider(calls, *, cost=0.04, legible=True):
    def provider(prompt, variant):
        calls.append((variant, prompt))
        return {"image_bytes": mock_image_bytes(legible=legible),
                "cost_usd": cost,
                "model": THUMBNAIL_DEFAULT_MODEL,
                "generation_id": f"gen-{variant}"}
    return provider


# ------------------------------------------------------------- config/teto
def test_config_default_cap_one_dollar_and_hard_clamp(monkeypatch):
    cfg = ProductionConfig()
    assert cfg.thumbnail_max_cost_usd == 1.00
    assert cfg.thumbnail_model == "bytedance-seed/seedream-4.5"
    assert cfg.thumbnail_estimated_cost_usd_per_call == 0.04
    assert cfg.thumbnail_max_attempts_per_variant == 2
    # Derik corrigiu US$5 -> US$1: nem env nem CLI sobem o teto.
    monkeypatch.setenv("OPP_THUMBNAIL_MAX_COST_USD", "5")
    assert ProductionConfig().thumbnail_max_cost_usd == 1.00
    assert ProductionConfig(
        thumbnail_max_cost_usd=5).thumbnail_max_cost_usd == 1.00
    assert ProductionConfig(
        thumbnail_max_cost_usd=0.25).thumbnail_max_cost_usd == 0.25
    monkeypatch.setenv("OPP_THUMBNAIL_MAX_COST_USD", "abc")
    assert ProductionConfig().thumbnail_max_cost_usd == 0.0  # fail-closed


def test_config_unknown_model_needs_estimate(monkeypatch):
    cfg = ProductionConfig(thumbnail_model="acme/image-x")
    assert cfg.thumbnail_estimated_cost_usd_per_call is None
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture-key")
    assert "custo estimado" in cfg.thumbnail_openrouter_blocker()
    monkeypatch.setenv(
        "OPP_THUMBNAIL_ESTIMATED_COST_USD_PER_CALL", "0.20")
    cfg = ProductionConfig(thumbnail_model="acme/image-x")
    assert cfg.thumbnail_estimated_cost_usd_per_call == 0.20
    assert cfg.thumbnail_openrouter_blocker() is None
    # Estimativa env abaixo do preço conhecido não reduz a reserva.
    monkeypatch.setenv(
        "OPP_THUMBNAIL_ESTIMATED_COST_USD_PER_CALL", "0.01")
    assert ProductionConfig(
    ).thumbnail_estimated_cost_usd_per_call == 0.04


def test_budget_reserve_retries_and_prior_spend():
    budget = ThumbnailBudget(cap_usd=0.10, estimate_usd=0.04)
    first = budget.reserve("A", 1)
    budget.settle(first, "error:network")  # retry/falha não devolve
    assert budget.committed_usd == 0.04
    second = budget.reserve("A", 2)
    budget.settle(second, "generated", actual_cost_usd=0.03)
    assert budget.committed_usd == 0.07
    assert budget.summary()["cost_actual_usd"] == 0.03
    assert budget.reserve("B", 1) is None  # 0.07+0.04 > 0.10
    assert budget.calls_made == 2
    prior = ThumbnailBudget(1.00, 0.04, prior_committed_usd=0.96)
    assert prior.reserve("A", 1) is not None
    assert prior.reserve("B", 1) is None
    assert prior.committed_usd == 1.00


# ------------------------------------------------------------- prompt/gate
def test_prompt_anti_copy_exact_text_and_strategy():
    prompts = build_thumbnail_prompts(
        title="The True Cost of Making Money with AI",
        brief={"theme": "make_money"}, text="REAL COST",
        strategy={"strategy_summary":
                  "alto contraste https://example.com/x foco único",
                  "dominant_colors": ["#FFD100", "lixo"]})
    assert set(prompts) == {"A", "B", "C"}
    # Texto de curiosidade por variante, não o resumo genérico.
    assert '"STOP WASTING $$$"' in prompts["A"]
    assert '"REAL COST?"' in prompts["B"]
    assert '"7 WAYS"' in prompts["C"]
    for prompt in prompts.values():
        assert "Do NOT copy" in prompt
        assert "no reference image is attached" in prompt
        assert "any real person" in prompt
        assert "no logos" in prompt
        assert "no other words" in prompt
        assert "168x94" in prompt
        assert "example.com" not in prompt
        assert "#FFD100" in prompt
    assert thumbnail_exact_text(
        {"thumbnail_text": "GUARANTEED $5K"}) == "REAL COST"
    assert thumbnail_exact_text(
        {"thumbnail_text": "one two three four five"}) == \
        "ONE TWO THREE FOUR"


def test_normalize_and_legibility_gate():
    raw = io.BytesIO()
    Image.new("RGB", (800, 800), (255, 255, 255)).save(raw, "PNG")
    normalized = normalize_thumbnail_image(raw.getvalue())
    with Image.open(io.BytesIO(normalized)) as img:
        assert img.size == (1280, 720) and img.format == "JPEG"
    assert thumbnail_legibility(mock_image_bytes())["pass"] is True
    blank = thumbnail_legibility(mock_image_bytes(legible=False))
    assert blank["pass"] is False
    assert blank["320x180"]["pass"] is False
    assert blank["168x94"]["pass"] is False
    with pytest.raises(ThumbnailProviderError):
        normalize_thumbnail_image(b"not-an-image")


# ------------------------------------------------------------- provider HTTP
def test_provider_sync_b64_payload_and_usage_cost(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture-key")
    seen = {}

    def http_post(url, payload, headers, timeout):
        seen.update(url=url, payload=payload, headers=headers)
        return 200, {
            "id": "gen-img-1", "status": "completed",
            "data": [{"b64_json": base64.b64encode(
                mock_image_bytes()).decode(),
                "media_type": "image/jpeg"}],
            "usage": {"cost": 0.04, "total_tokens": 4175}}

    provider = OpenRouterThumbnailProvider(
        ProductionConfig(), http_post=http_post)
    outcome = provider("prompt A", "A")
    assert seen["url"] == "https://openrouter.ai/api/v1/images"
    assert seen["payload"]["model"] == THUMBNAIL_DEFAULT_MODEL
    assert seen["payload"]["aspect_ratio"] == "16:9"
    assert seen["payload"]["n"] == 1
    assert "input_references" not in seen["payload"]
    assert seen["headers"]["Authorization"] == "Bearer fixture-key"
    assert outcome["cost_usd"] == 0.04
    assert outcome["generation_id"] == "gen-img-1"
    assert outcome["image_bytes"][:2] == b"\xff\xd8"


def test_provider_async_polling_and_signed_url(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture-key")
    gets = []

    def http_post(url, payload, headers, timeout):
        return 202, {"id": "gen-img-2", "status": "pending",
                     "polling_url":
                     "https://openrouter.ai/api/v1/images/jobs/"
                     "gen-img-2"}

    def http_get(url, headers, timeout):
        gets.append(url)
        if url.endswith("/jobs/gen-img-2"):
            return 200, {"id": "gen-img-2", "status": "completed",
                         "urls": ["https://openrouter.ai/api/v1/"
                                  "images/media/assinada"],
                         "usage": {"cost": 0.04}}
        return 200, {"_bytes": mock_image_bytes()}

    provider = OpenRouterThumbnailProvider(
        ProductionConfig(), http_post=http_post, http_get=http_get,
        sleep=lambda s: None, poll_interval_seconds=0)
    outcome = provider("prompt B", "B")
    assert outcome["cost_usd"] == 0.04
    assert len(gets) == 2


@pytest.mark.parametrize("status,retryable", [(401, False),
                                              (400, False),
                                              (429, True),
                                              (503, True)])
def test_provider_http_errors(monkeypatch, status, retryable):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture-key")
    provider = OpenRouterThumbnailProvider(
        ProductionConfig(),
        http_post=lambda *a: (status, {"error": "x"}))
    with pytest.raises(ThumbnailProviderError) as exc:
        provider("p", "A")
    assert exc.value.retryable is retryable


def test_provider_evil_polling_url_refused(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture-key")
    provider = OpenRouterThumbnailProvider(
        ProductionConfig(),
        http_post=lambda *a: (202, {
            "status": "pending",
            "polling_url": "https://evil.example/jobs/1"}),
        sleep=lambda s: None)
    with pytest.raises(ThumbnailProviderError, match="polling_url"):
        provider("p", "A")


# ------------------------------------------------------------- produção
def test_produce_openrouter_variants_provenance_and_cost(
        tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture-key")
    store, cfg, package_dir = seed_opportunity(tmp_path)
    calls = []
    producer = make_producer(store, cfg,
                             thumbnail_provider=ok_provider(calls))
    result = producer.produce(rank=1, now=NOW, job_only=True)
    thumb = result["thumbnail"]
    assert result["upload_enabled"] is False
    assert thumb["status"] == "pending_derik"
    assert thumb["source"] == "openrouter_variants"
    assert thumb["partial"] is False
    assert thumb["provisional"] is True
    assert [c[0] for c in calls] == ["A", "B", "C"]
    summary = thumb["openrouter"]
    assert summary["model"] == THUMBNAIL_DEFAULT_MODEL
    assert summary["cap_usd"] == 1.00
    assert summary["calls_made"] == 3
    assert summary["cost_committed_usd"] == 0.12
    assert summary["cost_actual_usd"] == 0.12
    assert result["openrouter_calls"] == 3
    assert result["openrouter_cost_actual_usd"] == 0.12
    for variant in thumb["variants"]:
        assert variant["source"] == "openrouter"
        assert variant["cost_usd"] == 0.04
        assert variant["cost_source"] == "api_usage_cost"
        assert variant["legibility"]["pass"] is True
        assert variant["legibility"]["320x180"]["pass"] is True
        assert variant["legibility"]["168x94"]["pass"] is True
        assert "Do NOT copy" in variant["prompt"]
        with Image.open(variant["path"]) as img:
            assert img.size == (1280, 720)
    manifest = json.loads((package_dir / "production" / "thumbnail"
                           / "manifest.json").read_text())
    assert manifest["openrouter"]["cost_committed_usd"] == 0.12
    assert manifest["status"] == "pending_derik"


def test_actual_cost_below_estimate_recorded(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture-key")
    store, cfg, _ = seed_opportunity(tmp_path)
    producer = make_producer(
        store, cfg, thumbnail_provider=ok_provider([], cost=0.03))
    result = producer.produce(rank=1, now=NOW, job_only=True)
    summary = result["thumbnail"]["openrouter"]
    assert summary["cost_actual_usd"] == 0.09
    assert summary["cost_committed_usd"] == 0.09


def test_no_key_fallback_local_partial_honest(tmp_path):
    store, cfg, _ = seed_opportunity(tmp_path)

    def forbidden(prompt, variant):  # pragma: no cover
        raise AssertionError("sem chave não pode chamar")

    producer = make_producer(store, cfg, thumbnail_provider=forbidden)
    result = producer.produce(rank=1, now=NOW, job_only=True)
    thumb = result["thumbnail"]
    assert thumb["source"] == "local_variants"
    assert thumb["partial"] is True
    assert thumb["openrouter"]["calls_made"] == 0
    assert thumb["openrouter"]["cost_committed_usd"] == 0.0
    assert "OPENROUTER_API_KEY" in thumb["openrouter"]["blocker"]
    assert len(thumb["variants"]) == 3
    assert all(v["source"] == "local_pillow"
               for v in thumb["variants"])


def test_cap_stops_retries_and_falls_back(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture-key")
    store, cfg, _ = seed_opportunity(tmp_path)
    calls = []

    def failing(prompt, variant):
        calls.append(variant)
        raise ThumbnailProviderError(
            "network", "rede caiu", retryable=True)

    producer = make_producer(
        store, cfg, thumbnail_provider=failing,
        production_config=ProductionConfig(
            script_llm_max_calls=0, thumbnail_max_cost_usd=0.10))
    result = producer.produce(rank=1, now=NOW, job_only=True)
    summary = result["thumbnail"]["openrouter"]
    # A tenta 2x (US$0.08); B não cabe no teto de US$0.10.
    assert calls == ["A", "A"]
    assert summary["calls_made"] == 2
    assert summary["cost_committed_usd"] == 0.08
    assert summary["cost_committed_usd"] <= summary["cap_usd"]
    assert result["thumbnail"]["source"] == "local_variants"
    assert any("teto" in e for e in summary["errors"])


def test_legibility_rejection_retries_count_in_cap(
        tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture-key")
    store, cfg, package_dir = seed_opportunity(tmp_path)
    calls = []
    producer = make_producer(
        store, cfg,
        thumbnail_provider=ok_provider(calls, legible=False),
        production_config=ProductionConfig(
            script_llm_max_calls=0, thumbnail_max_cost_usd=0.12))
    result = producer.produce(rank=1, now=NOW, job_only=True)
    summary = result["thumbnail"]["openrouter"]
    assert summary["calls_made"] == 3  # A,A,B — depois teto
    assert summary["cost_committed_usd"] == 0.12
    assert result["thumbnail"]["source"] == "local_variants"
    rejected = list((package_dir / "production" / "thumbnail"
                     / "rejected").glob("*.jpg"))
    assert len(rejected) == 3
    assert any("legibilidade" in e for e in summary["errors"])


def test_mixed_partial_when_provider_stops(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture-key")
    store, cfg, _ = seed_opportunity(tmp_path)

    def provider(prompt, variant):
        if variant == "A":
            return {"image_bytes": mock_image_bytes(),
                    "cost_usd": 0.04, "model": THUMBNAIL_DEFAULT_MODEL,
                    "generation_id": "gen-A"}
        raise ThumbnailProviderError(
            "http", "OpenRouter Images HTTP 401", retryable=False)

    producer = make_producer(store, cfg, thumbnail_provider=provider)
    result = producer.produce(rank=1, now=NOW, job_only=True)
    thumb = result["thumbnail"]
    assert thumb["source"] == "mixed_openrouter_local"
    assert thumb["partial"] is True
    assert thumb["openrouter"]["fallback_local_variants"] == ["B", "C"]
    assert thumb["openrouter"]["calls_made"] == 2


def test_cache_rerun_no_respend(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture-key")
    store, cfg, _ = seed_opportunity(tmp_path)
    producer = make_producer(store, cfg,
                             thumbnail_provider=ok_provider([]))
    first = producer.produce(rank=1, now=NOW, job_only=True)
    assert first["thumbnail"]["openrouter"]["calls_made"] == 3

    def forbidden(prompt, variant):  # pragma: no cover
        raise AssertionError("cache não pode regastar")

    producer2 = make_producer(store, cfg, thumbnail_provider=forbidden)
    second = producer2.produce(rank=1, now=NOW, job_only=True)
    summary = second["thumbnail"]["openrouter"]
    assert summary["calls_made"] == 0
    assert summary["variants_from_cache"] == 3
    assert summary["prior_committed_usd"] == 0.12
    assert summary["cost_committed_usd"] == 0.12
    assert second["thumbnail"]["source"] == "openrouter_variants"


def test_prior_spend_near_cap_blocks_new_calls(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture-key")
    store, cfg, package_dir = seed_opportunity(tmp_path)
    thumb_dir = package_dir / "production" / "thumbnail"
    thumb_dir.mkdir(parents=True)
    (thumb_dir / "manifest.json").write_text(json.dumps({
        "status": "pending_derik", "variants": [],
        "openrouter": {"cost_committed_usd": 0.98}}))
    calls = []
    producer = make_producer(store, cfg,
                             thumbnail_provider=ok_provider(calls))
    result = producer.produce(rank=1, now=NOW, job_only=True)
    assert calls == []
    summary = result["thumbnail"]["openrouter"]
    assert summary["cost_committed_usd"] == 0.98
    assert result["thumbnail"]["source"] == "local_variants"


def test_corrupt_manifest_blocks_paid_calls(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture-key")
    store, cfg, package_dir = seed_opportunity(tmp_path)
    thumb_dir = package_dir / "production" / "thumbnail"
    thumb_dir.mkdir(parents=True)
    (thumb_dir / "manifest.json").write_text("{quebrado")
    calls = []
    producer = make_producer(store, cfg,
                             thumbnail_provider=ok_provider(calls))
    result = producer.produce(rank=1, now=NOW, job_only=True)
    assert calls == []
    assert "manifest" in result["thumbnail"]["openrouter"]["blocker"]
    assert result["thumbnail"]["source"] == "local_variants"


def test_approved_vci_variant_no_paid_calls(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture-key")
    store, cfg, _ = seed_opportunity(tmp_path)
    from cloud_hub.viral_content_intelligence import vci_analyses
    vci_package = tmp_path / "vci-pacote"
    (vci_package / "geradas").mkdir(parents=True)
    (vci_package / "geradas" / "variante_B.jpg").write_bytes(
        mock_image_bytes())
    with store.engine.begin() as conn:
        conn.execute(vci_analyses.insert().values(
            id="vci-1", profile_key="us_aibusinessus",
            video_id="RefVideo123", mode="live",
            approval_status="approved_by_derik", approved_variant="B",
            package_dir=str(vci_package), created_at=NOW,
            updated_at=NOW, expires_at=NOW + timedelta(days=30)))

    def forbidden(prompt, variant):  # pragma: no cover
        raise AssertionError("aprovada não pode gastar")

    producer = make_producer(store, cfg, thumbnail_provider=forbidden)
    result = producer.produce(rank=1, now=NOW, job_only=True)
    assert result["thumbnail"]["status"] == "approved"
    assert result["openrouter_calls"] == 0


# ------------------------------------------------------------- dry-run/Make
def test_dry_run_estimate_zero_spend(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture-key")
    store, cfg, package_dir = seed_opportunity(tmp_path)
    calls = []
    producer = make_producer(store, cfg,
                             thumbnail_provider=ok_provider(calls))
    plan = producer.produce(rank=1, now=NOW, dry_run=True)
    thumb = plan["thumbnail"]["openrouter"]
    assert calls == []
    assert thumb["would_call"] is True
    assert thumb["model"] == THUMBNAIL_DEFAULT_MODEL
    assert thumb["cap_usd"] == 1.00
    assert thumb["estimated_cost_usd"] == 0.12
    assert thumb["worst_case_reserved_usd"] == 0.24
    assert thumb["max_calls_planned"] == 6
    assert thumb["dry_run_cost_usd"] == 0.0
    assert plan["provider_calls_planned"][
        "openrouter_thumbnail_estimated_cost_usd"] == 0.12
    assert not (package_dir / "production").exists()


def test_dry_run_no_key_declares_fallback(tmp_path):
    store, cfg, _ = seed_opportunity(tmp_path)
    producer = make_producer(store, cfg)
    plan = producer.produce(rank=1, now=NOW, dry_run=True)
    thumb = plan["thumbnail"]["openrouter"]
    assert thumb["would_call"] is False
    assert thumb["api_key_present"] is False
    assert "OPENROUTER_API_KEY" in thumb["blocker"]
    assert thumb["estimated_cost_usd"] == 0.0


def test_make_affiliate_plan_and_disclosure(tmp_path):
    store, cfg, _ = seed_opportunity(tmp_path)
    affiliate = {"US": {"category": "AI automation software",
                        "product_name": "Make", "url": MAKE_URL}}
    producer = make_producer(store, cfg, affiliate=affiliate)
    plan = producer.produce(rank=1, now=NOW, dry_run=True)
    assert plan["affiliate"]["status"] == "product_configured"
    assert plan["affiliate"]["product_name"] == "Make"
    assert plan["affiliate_url_present"] is True
    result = producer.produce(rank=1, now=NOW, job_only=True)
    assert MAKE_URL in result["description"]
    assert "Affiliate disclosure" in result["description"]
    assert MAKE_URL in result["pinned_comment"]


def test_cli_thumbnail_flags_help_and_combo(capsys):
    with pytest.raises(SystemExit):
        opp_main(["--help"])
    help_text = capsys.readouterr().out
    assert "--thumbnail-max-cost-usd" in help_text
    assert "--thumbnail-model" in help_text
    assert opp_main(["--thumbnail-max-cost-usd", "0.50"]) == 2
    blocked = json.loads(capsys.readouterr().out)
    assert blocked["status"] == "blocked"


def test_corrupt_manifest_still_blocks_next_run(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture-key")
    store, cfg, package_dir = seed_opportunity(tmp_path)
    thumb_dir = package_dir / "production" / "thumbnail"
    thumb_dir.mkdir(parents=True)
    (thumb_dir / "manifest.json").write_text("{quebrado")
    producer = make_producer(store, cfg,
                             thumbnail_provider=ok_provider([]))
    first = producer.produce(rank=1, now=NOW, job_only=True)
    assert first["thumbnail"]["openrouter"][
        "prior_spend_unknown"] is True
    calls = []
    producer2 = make_producer(store, cfg,
                              thumbnail_provider=ok_provider(calls))
    second = producer2.produce(rank=1, now=NOW, job_only=True)
    assert calls == []  # gasto desconhecido não "some" no manifest novo
    assert second["thumbnail"]["openrouter"]["calls_made"] == 0


def test_provider_download_error_keeps_usage_cost(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture-key")
    provider = OpenRouterThumbnailProvider(
        ProductionConfig(),
        http_post=lambda *a: (200, {
            "data": [{"url": "https://evil.example/x.jpg"}],
            "usage": {"cost": 0.04}}))
    with pytest.raises(ThumbnailProviderError) as exc:
        provider("prompt", "A")
    assert exc.value.cost_usd == 0.04


def test_provider_byok_upstream_cost_counts(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture-key")
    encoded = base64.b64encode(mock_image_bytes()).decode()
    provider = OpenRouterThumbnailProvider(
        ProductionConfig(),
        http_post=lambda *a: (200, {
            "data": [{"b64_json": encoded}],
            "usage": {"cost": 0, "cost_details": {
                "upstream_inference_cost": 0.04}}}))
    assert provider("prompt", "A")["cost_usd"] == 0.04


def test_missing_manifest_with_variants_blocks_paid(tmp_path,
                                                    monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture-key")
    store, cfg, package_dir = seed_opportunity(tmp_path)
    thumb_dir = package_dir / "production" / "thumbnail"
    thumb_dir.mkdir(parents=True)
    (thumb_dir / "variante_A.jpg").write_bytes(mock_image_bytes())
    calls = []
    producer = make_producer(store, cfg,
                             thumbnail_provider=ok_provider(calls))
    result = producer.produce(rank=1, now=NOW, job_only=True)
    assert calls == []
    assert result["thumbnail"]["openrouter"][
        "prior_spend_unknown"] is True


def test_actual_cost_above_cap_declared_partial(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture-key")
    store, cfg, _ = seed_opportunity(tmp_path)
    calls = []
    producer = make_producer(
        store, cfg, thumbnail_provider=ok_provider(calls, cost=5.0))
    result = producer.produce(rank=1, now=NOW, job_only=True)
    summary = result["thumbnail"]["openrouter"]
    assert len(calls) == 1  # nenhuma chamada adicional após estourar
    assert summary["cap_exceeded_by_provider"] is True
    assert summary["partial"] is True


def test_resume_after_http_402_no_new_paid_call(tmp_path, monkeypatch):
    """Falha real 2026-12-14: HTTP 402, reserva US$0.04 comprometida,
    fallback local. Retomada não regasta; custo/tentativa preservados."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture-key")
    monkeypatch.delenv("OPP_THUMBNAIL_RETRY_AFTER_HTTP_ERROR",
                       raising=False)
    store, cfg, package_dir = seed_opportunity(tmp_path)
    thumb_dir = package_dir / "production" / "thumbnail"
    thumb_dir.mkdir(parents=True)
    (thumb_dir / "manifest.json").write_text(json.dumps({
        "status": "pending_derik", "variants": [],
        "openrouter": {
            "cost_committed_usd": 0.04,
            "attempts": [{"variant": "A", "attempt": 1,
                          "reserved_usd": 0.04,
                          "actual_cost_usd": None,
                          "outcome": "error:http"}],
            "errors": ["variante A tentativa 1: "
                       "OpenRouter Images HTTP 402"]}}))
    calls = []
    producer = make_producer(store, cfg,
                             thumbnail_provider=ok_provider(calls))
    result = producer.produce(rank=1, now=NOW, job_only=True)
    assert calls == []
    summary = result["thumbnail"]["openrouter"]
    assert summary["calls_made"] == 0
    assert summary["prior_committed_usd"] == 0.04
    assert summary["cost_committed_usd"] == 0.04
    assert "402" in summary["blocker"] or \
        "HTTP" in summary["blocker"]
    assert result["thumbnail"]["source"] == "local_variants"
    # Tentativa/erro anteriores não somem do manifest novo.
    manifest = json.loads(
        (thumb_dir / "manifest.json").read_text())
    assert manifest["openrouter"]["attempts"][0]["outcome"] == \
        "error:http"
    assert any("402" in e
               for e in manifest["openrouter"]["errors"])
    # Segunda retomada continua sem gastar.
    calls2 = []
    producer2 = make_producer(store, cfg,
                              thumbnail_provider=ok_provider(calls2))
    producer2.produce(rank=1, now=NOW, job_only=True)
    assert calls2 == []


def test_resume_errors_do_not_accumulate(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture-key")
    monkeypatch.delenv("OPP_THUMBNAIL_RETRY_AFTER_HTTP_ERROR",
                       raising=False)
    store, cfg, package_dir = seed_opportunity(tmp_path)
    thumb_dir = package_dir / "production" / "thumbnail"
    thumb_dir.mkdir(parents=True)
    (thumb_dir / "manifest.json").write_text(json.dumps({
        "status": "pending_derik", "variants": [],
        "openrouter": {
            "cost_committed_usd": 0.04,
            "attempts": [{"variant": "A", "attempt": 1,
                          "reserved_usd": 0.04,
                          "actual_cost_usd": None,
                          "outcome": "error:http"}],
            "errors": ["variante A tentativa 1: "
                       "OpenRouter Images HTTP 402"]}}))
    for _ in range(3):
        producer = make_producer(
            store, cfg, thumbnail_provider=ok_provider([]))
        result = producer.produce(rank=1, now=NOW, job_only=True)
    errors = result["thumbnail"]["openrouter"]["errors"]
    assert len(errors) == len(set(errors))


def test_http_error_followed_by_success_unblocks_resume(
        tmp_path, monkeypatch):
    # Retry com crédito já provou que o provider voltou: a
    # retomada seguinte não exige o opt-in ligado para sempre.
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture-key")
    monkeypatch.delenv("OPP_THUMBNAIL_RETRY_AFTER_HTTP_ERROR",
                       raising=False)
    store, cfg, package_dir = seed_opportunity(tmp_path)
    thumb_dir = package_dir / "production" / "thumbnail"
    thumb_dir.mkdir(parents=True)
    (thumb_dir / "manifest.json").write_text(json.dumps({
        "status": "pending_derik", "variants": [],
        "openrouter": {
            "cost_committed_usd": 0.08,
            "attempts": [
                {"variant": "A", "attempt": 1,
                 "reserved_usd": 0.04, "actual_cost_usd": None,
                 "outcome": "error:http"},
                {"variant": "A", "attempt": 1,
                 "reserved_usd": 0.04, "actual_cost_usd": 0.04,
                 "outcome": "generated"}],
            "errors": ["variante A tentativa 1: "
                       "OpenRouter Images HTTP 402"]}}))
    calls = []
    producer = make_producer(store, cfg,
                             thumbnail_provider=ok_provider(calls))
    producer.produce(rank=1, now=NOW, job_only=True)
    assert calls  # gerou as variantes restantes sem opt-in


def test_variant_texts_punchy_not_generic():
    from cloud_hub.opportunity_production import thumbnail_variant_texts
    texts = thumbnail_variant_texts(
        "MAKING MONEY REAL COST",
        "7 Ways to Make Money With AI Without Burning Money on Tools")
    assert texts == {"A": "STOP WASTING $$$", "B": "REAL COST?",
                     "C": "7 WAYS"}
    assert all(len(t.split()) <= 3 for t in texts.values())


def test_local_variant_uses_licensed_still_and_hook_text(tmp_path):
    # Still licenciado (foto) com pessoa/cartão simulados por blocos
    # de cor: base nunca é gradiente genérico quando há still.
    still = tmp_path / "scene.jpg"
    img = Image.new("RGB", (1280, 720), (70, 90, 120))
    d = ImageDraw.Draw(img)
    d.ellipse((820, 90, 1120, 390), fill=(245, 200, 160))
    d.rectangle((760, 420, 1220, 660), fill=(30, 30, 90))
    img.save(still, "JPEG", quality=92)
    producer = OpportunityProduction.__new__(OpportunityProduction)
    materialized = [{
        "kind": "licensed", "beat": "hook",
        "query": "person reviewing credit card invoice shocked",
        "relevance_score": 8.0,
        "local_asset_path": str(still),
        "selected_asset": {"source": "pexels",
                           "source_asset_id": "pexels-1"}}]
    shas = set()
    for letter, expected in (("A", "STOP WASTING $$$"),
                             ("B", "REAL COST?"), ("C", "7 WAYS")):
        variant = producer._local_thumbnail_variant(
            letter, "MAKING MONEY REAL COST", materialized, tmp_path)
        assert variant["text"] == expected
        assert variant["base"] == "licensed_scene_still"
        assert variant["base_source_asset_id"] == "pexels-1"
        assert variant["composition"] == \
            "original_local_pillow_punchy_v4"
        assert variant["legibility"]["pass"] is True
        assert (variant["width"], variant["height"]) == (1280, 720)
        shas.add(variant["sha256"])
    assert len(shas) == 3


def test_local_variant_gradient_only_without_still(tmp_path):
    producer = OpportunityProduction.__new__(OpportunityProduction)
    variant = producer._local_thumbnail_variant(
        "A", "MAKING MONEY REAL COST", [], tmp_path)
    assert variant["base"] == "gradient"
    assert variant["text"] == "STOP WASTING $$$"
    assert variant["legibility"]["pass"] is True


def test_variant_texts_localized_distinct_no_substring():
    from cloud_hub.opportunity_production import thumbnail_variant_texts
    de = thumbnail_variant_texts("REAL COST", "7 Wege", "de-DE")
    assert de == {"A": "STOPP VERSCHWENDEN $$$", "B": "ECHTE KOSTEN?",
                  "C": "7 WEGE"}
    generic = thumbnail_variant_texts("AI AGENTS GUIDE", "Guide")
    assert len(set(generic.values())) == 3
    pay = thumbnail_variant_texts("PAYMENT APPS REVIEW", "Apps")
    assert pay["A"] != "STOP WASTING $$$"


def test_resume_after_no_credit_no_new_paid_call(tmp_path, monkeypatch):
    """402 pos-#48 grava outcome error:no_credit; retomada sem
    opt-in nao rechama nem reserva US$0,04 fantasma."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture-key")
    monkeypatch.delenv("OPP_THUMBNAIL_RETRY_AFTER_HTTP_ERROR",
                       raising=False)
    store, cfg, package_dir = seed_opportunity(tmp_path)
    thumb_dir = package_dir / "production" / "thumbnail"
    thumb_dir.mkdir(parents=True)
    (thumb_dir / "manifest.json").write_text(json.dumps({
        "status": "pending_derik", "variants": [],
        "openrouter": {
            "cost_committed_usd": 0.04,
            "attempts": [{"variant": "A", "attempt": 1,
                          "reserved_usd": 0.04,
                          "actual_cost_usd": None,
                          "outcome": "error:no_credit"}],
            "errors": ["variante A tentativa 1: OpenRouter "
                       "HTTP 402: sem credito"]}}))
    calls = []
    producer = make_producer(store, cfg,
                             thumbnail_provider=ok_provider(calls))
    result = producer.produce(rank=1, now=NOW, job_only=True)
    assert calls == []
    summary = result["thumbnail"]["openrouter"]
    assert summary["calls_made"] == 0
    assert summary["cost_committed_usd"] == 0.04
    assert summary["blocker"]
    # Segunda retomada continua sem gastar.
    calls2 = []
    make_producer(store, cfg,
                  thumbnail_provider=ok_provider(calls2)).produce(
                      rank=1, now=NOW, job_only=True)
    assert calls2 == []
