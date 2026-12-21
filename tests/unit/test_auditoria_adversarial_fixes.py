"""Auditoria adversarial pos-#47: 3 furos fechados.

1. JPEG truncado passava no fail-fast da thumb (verify() so
   checa estrutura) e so falhava apos a vetagem.
2. Score NaN/inf/fora da faixa era cacheado pela vetagem e o
   hit reaproveitava o invalido p/ sempre.
3. reserve_quota/_call com units negativo decrementava o
   ledger (e units_used), furando os tetos de quota.
Sem rede/live/secrets: fixtures sinteticas locais.
"""
import io
import json
import math
import random
from datetime import datetime, timezone

import pytest
from PIL import Image
from sqlalchemy import create_engine

from cloud_hub.global_viral_scout import (
    GlobalViralScout, MonitoringProfile, QuotaBudgetExceeded,
    ScoutStore)
from cloud_hub.opportunity_engine import OpportunityBlocked
from cloud_hub.opportunity_production import OpportunityProduction
from cloud_hub.vision_vetting import (
    OllamaVisionClient, contact_sheet_schema, single_image_schema)

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)


# --- 1. thumb truncada ---------------------------------------------------

def _noise_jpeg_bytes():
    rng = random.Random(1)
    raw = bytes(rng.randrange(256) for _ in range(1280 * 720 * 3))
    buf = io.BytesIO()
    Image.frombytes("RGB", (1280, 720), raw).save(
        buf, format="JPEG", quality=90)
    return buf.getvalue()


def test_truncated_jpeg_blocks_fail_fast(tmp_path, monkeypatch):
    data = _noise_jpeg_bytes()
    thumb = tmp_path / "thumb-aprovada.jpg"
    thumb.write_bytes(data[:len(data) // 2])  # verify() aceitava
    monkeypatch.setenv("OPP_THUMBNAIL_APPROVED_FILE", str(thumb))
    state = OpportunityProduction._thumbnail_override_state()
    assert state["valid"] is False
    assert "ilegivel" in state["reason"]
    producer = OpportunityProduction.__new__(OpportunityProduction)
    producer._monotonic = lambda: 0.0
    producer._started = 0.0
    producer._load_opportunity = lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("nao deveria carregar oportunidade/vetar"))
    with pytest.raises(OpportunityBlocked):
        producer.produce(rank=1, proof_seconds=60)


def test_intact_jpeg_still_valid(tmp_path, monkeypatch):
    thumb = tmp_path / "thumb-aprovada.jpg"
    thumb.write_bytes(_noise_jpeg_bytes())
    monkeypatch.setenv("OPP_THUMBNAIL_APPROVED_FILE", str(thumb))
    assert OpportunityProduction._thumbnail_override_state()["valid"]


# --- 2. score invalido nao cacheia ---------------------------------------

def _single(score):
    return {"description": "person", "correspondence": "ok",
            "incompatible_elements": [], "relevance_score": score,
            "decision": "APPROVE", "justification": "ok"}


@pytest.mark.parametrize("score", [math.nan, math.inf, -math.inf,
                                   -1, 100.5, 10**9, True, "80"])
def test_payload_matches_schema_rejects_bad_score(score):
    assert not OllamaVisionClient._payload_matches_schema(
        _single(score), single_image_schema())


@pytest.mark.parametrize("score", [0, 55.5, 100])
def test_payload_matches_schema_accepts_good_score(score):
    assert OllamaVisionClient._payload_matches_schema(
        _single(score), single_image_schema())


@pytest.mark.parametrize("score", [math.nan, math.inf, -5, 101])
def test_evaluations_bad_score_rejected(score):
    payload = {"evaluations": [{
        "index": 0, "description": "d", "correspondence": "c",
        "relevance_score": score, "decision": "APPROVE"}]}
    assert not OllamaVisionClient._payload_matches_schema(
        payload, contact_sheet_schema())


def test_nan_score_response_not_cached(tmp_path):
    calls = []

    def post(url, payload, timeout):
        calls.append(1)
        # json.dumps emite NaN (json.loads aceita): era cacheado.
        return 200, {"response": json.dumps(_single(math.nan))}

    cache = tmp_path / "cache"
    client = OllamaVisionClient(
        "http://x", "llava", 10, http_post=post,
        cache_dir=str(cache))
    img = tmp_path / "frame.jpg"
    Image.new("RGB", (640, 360), (40, 80, 120)).save(img)
    client.generate("p", img.read_bytes(), single_image_schema())
    client.generate("p", img.read_bytes(), single_image_schema())
    assert len(calls) == 2  # sem hit: nada invalido foi cacheado
    assert not list(cache.glob("*.json"))


# --- 3. quota nunca decrementa -------------------------------------------

def _store_profile():
    store = ScoutStore(create_engine("sqlite:///:memory:"))
    profile = MonitoringProfile(
        target_countries=["US"], primary_keywords=["AI business"],
        secondary_keywords=[])
    return store, profile


@pytest.mark.parametrize("method,units", [
    ("videos.list", -100), ("videos.list", 0),
    ("commentThreads.list", -1), ("commentThreads.list", 0),
    ("comments.list", -1), ("search.list", -1),
    ("videos.list", True), ("videos.list", 1.5),
])
def test_reserve_quota_rejects_invalid_units(method, units):
    store, profile = _store_profile()
    assert store.reserve_quota(
        method=method, units=1, now=NOW, run_search_used=0,
        run_units_used=0, profile=profile)
    before = store.quota_usage(NOW)
    assert not store.reserve_quota(
        method=method, units=units, now=NOW, run_search_used=0,
        run_units_used=0, profile=profile)
    assert store.quota_usage(NOW) == before  # ledger intacto


def test_reserve_quota_search_zero_units_still_ok():
    # search.list tem bucket proprio e e contado por chamadas.
    store, profile = _store_profile()
    assert store.reserve_quota(
        method="search.list", units=0, now=NOW, run_search_used=0,
        run_units_used=0, profile=profile)
    assert store.quota_usage(NOW) == {"search_calls": 1, "units": 0}


@pytest.mark.parametrize("method,units", [
    ("commentThreads.list", -1), ("commentThreads.list", 0),
    ("videos.list", -100), ("search.list", -1),
])
def test_call_rejects_invalid_units_aci_path(method, units):
    # Caminho ACI: scout._call direto, sem tocar API nem ledger.
    store, profile = _store_profile()
    calls = []
    scout = GlobalViralScout(
        store, transport=lambda url, params: calls.append(url)
        or (200, {}))
    with pytest.raises(QuotaBudgetExceeded):
        scout._call(profile, method, "x", {}, units, NOW,
                    use_cache=False)
    assert calls == []
    assert scout.units_used == 0
    assert store.quota_usage(NOW) == {"search_calls": 0, "units": 0}
