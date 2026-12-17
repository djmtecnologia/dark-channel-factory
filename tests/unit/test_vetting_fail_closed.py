"""P0.22 fail-closed: bypass da vetagem nao produz longo.

Auditoria ChatGPT 2026-12-17: vetagem desligada/teto 0 (skipped)
nao bloqueava, override env generico sem auditoria, sem evidencia
semantica individual, prompt generico, blocklist lexical.
"""
from __future__ import annotations

import hashlib
import io
import json

import pytest
from PIL import Image

from cloud_hub.manual_dynamic import (
    beat_visual_intent, blocked_candidate_reason,
    contact_sheet_vetting)
from cloud_hub.opportunity_engine import OpportunityBlocked
from cloud_hub.vision_vetting import VisionVettingError
from tests.unit.test_opportunity_production import (
    NOW, evidenced_vision, jobs, make_producer, seed_opportunity)


def _long_blocked(tmp_path, mutate):
    store, cfg, _ = seed_opportunity(tmp_path)
    producer, calls = make_producer(store, cfg)
    mutate(producer)
    with pytest.raises(OpportunityBlocked, match="fail-closed"):
        producer.produce(rank=1, now=NOW)
    assert calls["render"] == []
    return producer, calls


def test_vetting_off_blocks_long_but_proof_allowed(tmp_path):
    def off(producer):
        producer._vision_provider = None
        producer.pconfig.dynamic_vision_vetting_enabled = False
    _long_blocked(tmp_path, off)
    store, cfg, _ = seed_opportunity(tmp_path / "proof")
    producer, _ = make_producer(store, cfg)
    off(producer)
    result = producer.produce(rank=1, now=NOW, proof_seconds=60)
    assert result["status"] == "proof_ready_for_derik"
    vetting = result["dynamic"]["vision_vetting"]
    assert vetting["status"] == "skipped"
    assert vetting["not_vetted_beats"]
    assert vetting["long_production_auto_approval_blocked"] is True


def test_vetting_cap_zero_blocks_long(tmp_path):
    _long_blocked(tmp_path, lambda p: setattr(
        p.pconfig, "dynamic_vision_max_calls", 0))


def test_vetting_timeout_blocks_long(tmp_path):
    def boom(beat, pool):
        raise VisionVettingError("timeout", "timeout apos 180s",
                                 stage="http_post", model="llava")
    _long_blocked(tmp_path, lambda p: setattr(
        p, "_vision_provider", boom))


def test_vetting_http_error_blocks_long(tmp_path):
    def boom(beat, pool):
        raise VisionVettingError(
            "http", "Ollama vetagem HTTP 500: exploded",
            stage="http_post", http_status=500, model="llava")
    _long_blocked(tmp_path, lambda p: setattr(
        p, "_vision_provider", boom))


def test_vetting_no_preview_blocks_long(tmp_path):
    def boom(beat, pool):
        raise VisionVettingError(
            "no_preview", "nenhum preview baixou p/ vetagem",
            stage="download_previews", model="llava")
    _long_blocked(tmp_path, lambda p: setattr(
        p, "_vision_provider", boom))


def test_vetting_partial_blocks_long(tmp_path):
    state = {"calls": 0}

    def flaky(beat, pool):
        state["calls"] += 1
        if state["calls"] == 1:
            return evidenced_vision(beat, pool)
        raise VisionVettingError("timeout", "timeout",
                                 stage="http_post", model="llava")
    _long_blocked(tmp_path, lambda p: setattr(
        p, "_vision_provider", flaky))


def test_approved_without_evidence_blocks_long(tmp_path):
    _long_blocked(tmp_path, lambda p: setattr(
        p, "_vision_provider",
        lambda beat, pool: {"approved_ids": [
            f"{c.get('source')}:{c.get('source_asset_id')}"
            for c in pool]}))


def test_generic_env_override_no_longer_releases(tmp_path,
                                                  monkeypatch):
    monkeypatch.setenv("OPP_ALLOW_NOT_VETTED_LONG", "1")

    def off(producer):
        producer._vision_provider = None
        producer.pconfig.dynamic_vision_vetting_enabled = False
    _long_blocked(tmp_path, off)


def test_registered_override_releases_and_is_audited(tmp_path):
    store, cfg, _ = seed_opportunity(tmp_path)
    producer, calls = make_producer(store, cfg)
    producer._vision_provider = None
    producer.pconfig.dynamic_vision_vetting_enabled = False
    with pytest.raises(OpportunityBlocked) as excinfo:
        producer.produce(rank=1, now=NOW)
    diag = excinfo.value.diagnostic
    # Override incompleto continua bloqueando.
    override_path = diag["override_path"]
    with open(override_path, "w", encoding="utf-8") as fh:
        json.dump({"authorized_by": "Derik"}, fh)
    producer2, calls2 = make_producer(store, cfg)
    producer2._vision_provider = None
    producer2.pconfig.dynamic_vision_vetting_enabled = False
    with pytest.raises(OpportunityBlocked, match="fail-closed"):
        producer2.produce(rank=1, now=NOW)
    assert calls2["render"] == []
    # Registro completo cobrindo batidas + hashes libera.
    with open(override_path, "w", encoding="utf-8") as fh:
        json.dump({
            "authorized_by": "Derik",
            "waived_beats": diag["problem_beats"],
            "reason": "revisao visual manual da contact sheet",
            "authorized_at": "2026-12-14T16:00:00-03:00",
            "asset_hashes": diag["asset_hashes"]}, fh)
    producer3, calls3 = make_producer(store, cfg)
    producer3._vision_provider = None
    producer3.pconfig.dynamic_vision_vetting_enabled = False
    result = producer3.produce(rank=1, now=NOW)
    assert result["status"] == "awaiting_derik_review"
    assert calls3["render"]
    override = result["dynamic"]["vetting_override"]
    assert override["authorized_by"] == "Derik"
    assert override["problems_waived"]


def test_skipped_vetting_is_not_vetted_everywhere():
    out = contact_sheet_vetting(
        {"hook": [{"source": "p"}], "way_1": [{"source": "p"}]},
        None, max_calls=6)
    assert out["status"] == "skipped"
    assert out["not_vetted_beats"] == ["hook", "way_1"]
    assert out["long_production_auto_approval_blocked"] is True
    out0 = contact_sheet_vetting(
        {"hook": [{"source": "p"}]},
        lambda b, pool: {"approved_ids": []}, max_calls=0)
    assert out0["not_vetted_beats"] == ["hook"]
    assert out0["long_production_auto_approval_blocked"] is True


def test_blocklist_contextual():
    # Falso positivo lexical nao veta dashboard/relatorio.
    assert not blocked_candidate_reason(
        {"tags_text": "matrix dashboard weekly report chart"})
    assert not blocked_candidate_reason(
        {"tags_text": "airport terminal dashboard report"})
    assert not blocked_candidate_reason(
        {"tags_text": "glitch art portrait photography"})
    # Contexto inadequado veta.
    assert blocked_candidate_reason(
        {"tags_text": "hacker terminal dark screen"})
    assert blocked_candidate_reason(
        {"tags_text": "green characters code lines"})
    assert blocked_candidate_reason(
        {"tags_text": "matrix code rain"})
    assert blocked_candidate_reason(
        {"tags_text": "glitch effect corrupted screen"})
    assert not blocked_candidate_reason(
        {"tags_text": "weekly report dashboard spreadsheet"})


def test_beat_intent_is_specific_per_way():
    assert "weekly report" in beat_visual_intent("way_1")
    assert "calendar" in beat_visual_intent("way_5")
    assert "cancelling" in beat_visual_intent("way_7")
    assert beat_visual_intent("way_1") != beat_visual_intent("way_6")


def test_provider_prompt_and_evidence(tmp_path, monkeypatch):
    # Provider real com cliente fake: prompt leva intencao da
    # batida; evidencia traz SHA256 enviado + descricao + modelo.
    store, cfg, _ = seed_opportunity(tmp_path)
    producer, _ = make_producer(store, cfg)
    buf = io.BytesIO()
    Image.new("RGB", (320, 180), (30, 60, 90)).save(buf, "JPEG")
    jpeg = buf.getvalue()
    producer._download_asset = lambda url, kind: jpeg
    captured = {}

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        def generate(self, prompt, image_bytes, schema, **kwargs):
            captured["prompt"] = prompt
            captured["schema"] = schema
            return {"evaluations": [{
                        "index": 1,
                        "description": "person planning weekly report",
                        "correspondence": "matches way 1 intent",
                        "relevance_score": 88,
                        "decision": "APPROVE"}],
                    "_vetting_meta": {
                        "model": "llava", "http_calls": 1,
                        "image_sha256_sent": hashlib.sha256(
                            image_bytes).hexdigest(),
                        "pixels_sent": True}}
    monkeypatch.setattr(
        "cloud_hub.vision_vetting.OllamaVisionClient", FakeClient)
    candidates = [{
        "source": "pexels", "source_asset_id": "abc",
        "preview_url": "https://images.pexels.com/photos/1.jpg",
        "tags_text": "weekly report dashboard"}]
    out = producer._ollama_contact_sheet_vetting("way_1", candidates)
    assert "weekly report" in captured["prompt"]
    assert "evaluations" in captured["schema"]["properties"]
    assert out["approved_ids"] == ["pexels:abc"]
    [evidence] = out["evidence"]
    assert evidence["candidate_id"] == "pexels:abc"
    assert evidence["model"] == "llava"
    assert len(evidence["image_sha256_sent"]) == 64
    assert len(evidence["preview_sha256"]) == 64
    assert evidence["description"]
    vet = contact_sheet_vetting(
        {"way_1": candidates},
        lambda beat, pool: out, max_calls=6)
    assert vet["status"] == "ok"
    assert vet["candidate_evidence"][0]["candidate_id"] == "pexels:abc"


def test_evidence_from_other_beat_blocks_long(tmp_path):
    # Review #39: aprovado/evidenciado p/ way_1 nao prova
    # correspondencia do mesmo candidato selecionado em outra
    # batida; gate exige (beat, candidate_id).
    store, cfg, _ = seed_opportunity(tmp_path)
    producer, _ = make_producer(store, cfg)
    producer._dynamic_info = {"vision_vetting": {
        "status": "ok", "not_vetted_beats": [],
        "beats": ["way_3"],
        "candidate_evidence": [{
            "candidate_id": "pexels:abc", "beat": "way_1",
            "decision": "APPROVE", "description": "scene",
            "model": "llava",
            "image_sha256_sent": "a" * 64}]}}
    materialized = [{"kind": "licensed", "beat": "way_3",
                     "downloaded_sha256": "b" * 64,
                     "selected_asset": {
                         "source": "pexels",
                         "source_asset_id": "abc"}}]
    with pytest.raises(OpportunityBlocked, match="fail-closed"):
        producer._enforce_long_vetting_gate(
            tmp_path, materialized, [])


def test_override_future_expired_or_malformed_blocks(tmp_path):
    store, cfg, _ = seed_opportunity(tmp_path)
    producer, _ = make_producer(store, cfg)
    producer._vision_provider = None
    producer.pconfig.dynamic_vision_vetting_enabled = False
    with pytest.raises(OpportunityBlocked) as excinfo:
        producer.produce(rank=1, now=NOW)
    diag = excinfo.value.diagnostic
    base = {"authorized_by": "Derik",
            "waived_beats": diag["problem_beats"],
            "reason": "revisao manual",
            "asset_hashes": diag["asset_hashes"]}
    for bad in ({"authorized_at": "2999-01-01T00:00:00+00:00"},
                {"authorized_at": "2020-01-01T00:00:00+00:00"},
                {"authorized_at": "2026-12-17T13:00:00-03:00",
                 "waived_beats": "hook",
                 "asset_hashes": "abc"}):
        with open(diag["override_path"], "w",
                  encoding="utf-8") as fh:
            json.dump({**base, **bad}, fh)
        producer2, calls2 = make_producer(store, cfg)
        producer2._vision_provider = None
        producer2.pconfig.dynamic_vision_vetting_enabled = False
        with pytest.raises(OpportunityBlocked, match="fail-closed"):
            producer2.produce(rank=1, now=NOW)
        assert calls2["render"] == []


def _valid_evidence(**overrides):
    entry = {"candidate_id": "pexels:abc", "beat": "way_1",
             "decision": "APPROVE", "description": "scene",
             "correspondence": "matches way 1 intent",
             "relevance_score": 88, "model": "llava",
             "image_sha256_sent": "a" * 64,
             "preview_sha256": "c" * 64}
    entry.update(overrides)
    return entry


_BAD_EVIDENCE = [
    {"correspondence": ""},
    {"correspondence": "   "},
    {"correspondence": None},
    {"relevance_score": None},
    {"relevance_score": "88"},
    {"relevance_score": True},
    {"relevance_score": 49},
    {"relevance_score": 101},
    {"relevance_score": float("nan")},
    {"preview_sha256": None},
    {"preview_sha256": ""},
    {"preview_sha256": "xyz"},
    {"preview_sha256": "C" * 64},
    {"preview_sha256": "c" * 63},
]


@pytest.mark.parametrize("bad", _BAD_EVIDENCE)
def test_incomplete_evidence_not_created_in_vetting(bad):
    # P1 reauditoria: correspondencia vazia, nota invalida ou
    # preview_sha256 ausente/adulterado nao viram evidencia.
    candidates = [{"source": "pexels", "source_asset_id": "abc"}]
    out = contact_sheet_vetting(
        {"way_1": candidates},
        lambda beat, pool: {
            "approved_ids": ["pexels:abc"],
            "evidence": [_valid_evidence(**bad)]},
        max_calls=6)
    assert out["status"] == "partial"
    assert out["candidate_evidence"] == []
    assert out["long_production_auto_approval_blocked"] is True


@pytest.mark.parametrize("bad", _BAD_EVIDENCE)
def test_incomplete_evidence_blocks_at_final_gate(tmp_path, bad):
    # Defesa em profundidade: mesmo com status ok forcado, o
    # gate final revalida a evidencia completa.
    store, cfg, _ = seed_opportunity(tmp_path)
    producer, _ = make_producer(store, cfg)
    producer._dynamic_info = {"vision_vetting": {
        "status": "ok", "not_vetted_beats": [],
        "beats": ["way_1"],
        "candidate_evidence": [_valid_evidence(**bad)]}}
    materialized = [{"kind": "licensed", "beat": "way_1",
                     "downloaded_sha256": "b" * 64,
                     "selected_asset": {
                         "source": "pexels",
                         "source_asset_id": "abc"}}]
    with pytest.raises(OpportunityBlocked, match="fail-closed"):
        producer._enforce_long_vetting_gate(
            tmp_path, materialized, [], now=NOW)


def test_complete_evidence_passes_final_gate(tmp_path):
    store, cfg, _ = seed_opportunity(tmp_path)
    producer, _ = make_producer(store, cfg)
    producer._dynamic_info = {"vision_vetting": {
        "status": "ok", "not_vetted_beats": [],
        "beats": ["way_1"],
        "candidate_evidence": [_valid_evidence()]}}
    materialized = [{"kind": "licensed", "beat": "way_1",
                     "downloaded_sha256": "b" * 64,
                     "selected_asset": {
                         "source": "pexels",
                         "source_asset_id": "abc"}}]
    producer._enforce_long_vetting_gate(
        tmp_path, materialized, [], now=NOW)


def test_override_minutes_in_future_blocks(tmp_path):
    # P1 reauditoria: sem tolerancia de 1h — authorized_at
    # poucos minutos apos a referencia ja bloqueia.
    store, cfg, _ = seed_opportunity(tmp_path)
    producer, _ = make_producer(store, cfg)
    producer._dynamic_info = {"vision_vetting": {
        "status": "skipped", "not_vetted_beats": ["hook"],
        "beats": ["hook"], "candidate_evidence": []}}
    materialized = [{"kind": "licensed", "beat": "hook",
                     "downloaded_sha256": "b" * 64,
                     "selected_asset": {
                         "source": "pexels",
                         "source_asset_id": "abc"}}]
    with open(tmp_path / "vetting-override.json", "w",
              encoding="utf-8") as fh:
        json.dump({
            "authorized_by": "Derik",
            "waived_beats": ["hook"],
            "reason": "revisao manual",
            # NOW = 2026-12-14T19:40Z; +5 minutos.
            "authorized_at": "2026-12-14T19:45:00+00:00",
            "asset_hashes": ["b" * 64]}, fh)
    with pytest.raises(OpportunityBlocked, match="fail-closed"):
        producer._enforce_long_vetting_gate(
            tmp_path, materialized, [], now=NOW)
