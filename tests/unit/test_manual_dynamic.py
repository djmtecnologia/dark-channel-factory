"""Manual 7 maneiras + cenas dinâmicas + prova de 60s (fixtures)."""
from __future__ import annotations

import hashlib

from cloud_hub.manual_dynamic import (
    build_manual_script, build_shot_list, contact_sheet_vetting,
    manual_title, proof_slice, render_graphic_card, rhythm_gate,
    select_shot_candidates, validate_manual_script,
)
from tests.unit.test_opportunity_production import (
    NOW, jobs, make_producer, seed_opportunity,
)


def _candidate(beat, i, asset_type="video"):
    return {"source": "pexels",
            "source_asset_id": f"{beat}-{i}",
            "asset_type": asset_type,
            "page_url": f"https://www.pexels.com/video/{beat}-{i}/",
            "download_url": f"https://videos.pexels.com/{beat}-{i}.mp4",
            "license": "pexels_license", "width": 1920, "height": 1080,
            "sha256": hashlib.sha256(
                f"{beat}-{i}".encode()).hexdigest()}


def test_manual_title_and_script_structure_duration():
    assert manual_title({"theme": "make_money"}) == (
        "7 Ways to Make Money With AI Without Burning Money on Tools")
    for affiliate in (True, False):
        script = build_manual_script(
            title="t", brief={"theme": "make_money"},
            affiliate_configured=affiliate)
        assert validate_manual_script(
            script, affiliate_configured=affiliate) == []
        words = sum(len(s["narration"].split())
                    for s in script["scenes"])
        assert 540 <= words / 3.15 <= 600
        assert [s["section"] for s in script["scenes"]] == (
            ["hook"] + [f"way_{i}" for i in range(1, 8)]
            + ["checklist", "cta_affiliate"])


def test_shot_list_80_100_unique_cuts_and_rhythm_gate():
    script = build_manual_script(
        title="t", brief={}, affiliate_configured=True)
    shots = build_shot_list(script)
    assert 80 <= len(shots) <= 100
    assert all(5 <= s["duration_seconds"] <= 8.5 for s in shots)
    beats = {s["beat"] for s in shots if s["kind"] == "licensed"}
    candidates = {beat: [_candidate(beat, i) for i in range(30)]
                  for beat in beats}
    selected, missing = select_shot_candidates(shots, candidates)
    assert missing == []
    gate = rhythm_gate(selected)
    assert gate["ok"] is True and gate["graphics"] >= 8
    ids = [s["selected_asset"]["source_asset_id"]
           for s in selected if s["kind"] == "licensed"]
    assert len(ids) == len(set(ids))


def test_rhythm_gate_rejects_long_repeated_and_photo_heavy():
    long_shot = [{"index": 1, "kind": "licensed",
                  "duration_seconds": 84.0,
                  "selected_asset": _candidate("a", 1)}]
    assert rhythm_gate(long_shot)["ok"] is False
    repeated = [
        {"index": i, "kind": "licensed", "duration_seconds": 6.0,
         "selected_asset": _candidate("a", 1)} for i in (1, 2)]
    assert any("repetido" in r
               for r in rhythm_gate(repeated)["reasons"])
    photos = [
        {"index": i, "kind": "licensed", "duration_seconds": 6.0,
         "selected_asset": _candidate("a", i, "image")}
        for i in range(1, 11)]
    assert any("fotos" in r for r in rhythm_gate(photos)["reasons"])


def test_video_first_photo_cap_and_contact_sheet_cap():
    script = build_manual_script(
        title="t", brief={}, affiliate_configured=False)
    shots = build_shot_list(script)
    beats = {s["beat"] for s in shots if s["kind"] == "licensed"}
    candidates = {beat: [_candidate(beat, i, "image")
                         for i in range(5)]
                  + [_candidate(beat, 100 + i) for i in range(30)]
                  for beat in beats}
    selected, missing = select_shot_candidates(shots, candidates)
    assert missing == []
    assert all(s["selected_asset"]["asset_type"] == "video"
               for s in selected if s["kind"] == "licensed")
    calls = []
    def vision(beat, pool):
        calls.append(beat)
        return {"approved_ids": [
            f"pexels:{c['source_asset_id']}" for c in pool]}
    vetting = contact_sheet_vetting(candidates, vision, max_calls=3)
    assert vetting["calls_used"] == 3 and len(calls) == 3
    assert vetting["status"] == "partial"


def test_graphic_card_and_proof_slice():
    card = render_graphic_card("WAY 1/7", "passo a passo")
    assert card[:2] == b"\xff\xd8" and len(card) > 5000
    script = build_manual_script(
        title="t", brief={}, affiliate_configured=True)
    shots = build_shot_list(script)
    proof_script, proof_shots = proof_slice(script, shots, 60)
    assert abs(sum(s["duration_seconds"]
                   for s in proof_shots) - 60) < 0.1
    words = sum(len(s["narration"].split())
                for s in proof_script["scenes"])
    assert words <= int(60 * 3.15)


def test_proof_60_production_no_publish_no_final_status(tmp_path):
    store, cfg, _ = seed_opportunity(tmp_path)
    producer, calls = make_producer(store, cfg)
    result = producer.produce(rank=1, now=NOW, proof_seconds=60)
    assert result["status"] == "proof_ready_for_derik"
    assert result["db_status"] == "QUEUED"
    assert result["proof_seconds"] == 60
    assert result["upload_enabled"] is False
    assert result["publishes"] is False
    assert result["title_final"].startswith("7 Ways to")
    assert 8 <= len(result["scenes"]) <= 12
    assert result["dynamic"]["rhythm_gate"]["ok"] is True
    [job_data] = calls["render"]
    assert job_data["proof_seconds"] == 60
    assert job_data["production_profile"] == "PROOF_60S"
    assert job_data["dynamic_shots"] is True
    assert len(jobs(store)) == 1
    assert jobs(store)[0].idempotency_key == \
        "opp-pilot-proof:opp-pilot-1"


def test_review_proof_range_and_partial_vetting(tmp_path):
    import pytest
    from cloud_hub.opportunity_engine import OpportunityBlocked
    store, cfg, _ = seed_opportunity(tmp_path)
    producer, calls = make_producer(store, cfg)
    for bad in (0, -5, 121, 600):
        with pytest.raises(OpportunityBlocked, match="15s e 120s"):
            producer.produce(rank=1, now=NOW, proof_seconds=bad)
    assert jobs(store) == [] and calls["render"] == []
    # Vetagem parcial: batida vetada restringe, não vetada não trava.
    script = build_manual_script(
        title="t", brief={}, affiliate_configured=False)
    shots = build_shot_list(script)
    beats = sorted({s["beat"] for s in shots
                    if s["kind"] == "licensed"})
    candidates = {beat: [_candidate(beat, i) for i in range(30)]
                  for beat in beats}
    def vision(beat, pool):
        return {"approved_ids": [
            f"pexels:{c['source_asset_id']}" for c in pool]}
    vetting = contact_sheet_vetting(candidates, vision, max_calls=2)
    selected, missing = select_shot_candidates(
        shots, candidates, vetted_ids=vetting["approved_ids"])
    assert missing == []


def test_review_proof_report_separate_and_key(tmp_path):
    store, cfg, package_dir = seed_opportunity(tmp_path)
    producer, _ = make_producer(store, cfg)
    result = producer.produce(rank=1, now=NOW, proof_seconds=60)
    assert result["idempotency_key"] == "opp-pilot-proof:opp-pilot-1"
    assert result["qc_report_path"].endswith(
        "production-report-proof.json")
    from pathlib import Path
    assert Path(result["qc_report_path"]).is_file()
    assert not (Path(result["qc_report_path"]).parent
                / "production-report.json").exists()


def test_proof_fixes_english_card_relevance_and_queries():
    from cloud_hub.manual_dynamic import (
        candidate_relevance, graphic_subtitle)
    # Card gráfico: subtítulo no idioma do perfil, sem rótulo interno.
    for beat in ("hook", "way_1", "checklist", "cta_affiliate"):
        sub = graphic_subtitle({"beat": beat})
        assert "plano" not in sub.lower()
        assert "passo" not in sub.lower()
    assert "STEP BY STEP" in graphic_subtitle({"beat": "way_1"})
    # Queries específicas por batida, sem celular genérico no hook.
    script = build_manual_script(
        title="t", brief={}, affiliate_configured=True)
    shots = build_shot_list(script)
    hook_queries = {s["query"] for s in shots if s["beat"] == "hook"}
    assert len(hook_queries) >= 2
    assert not any("phone" in q for q in hook_queries)
    way1 = [s for s in shots if s["beat"] == "way_1"
            and s["kind"] == "licensed"]
    assert len({s["query"] for s in way1}) >= 2
    # Relevância: específico vence genérico mesmo com resolução menor.
    shot = {"index": 1, "kind": "licensed", "beat": "way_3",
            "way_number": 3, "duration_seconds": 6.0,
            "query": "calculator bills budgeting desk"}
    generic = {**_candidate("way_3", 1), "width": 3840,
               "tags_text": "woman smartphone selfie city street",
               "page_url": "https://www.pexels.com/video/"
                           "woman-smartphone-selfie-city-1/"}
    specific = {**_candidate("way_3", 2), "width": 1280,
                "tags_text": "calculator bills budgeting desk",
                "page_url": "https://www.pexels.com/video/"
                            "calculator-bills-budgeting-2/"}
    assert candidate_relevance(specific, shot) > \
        candidate_relevance(generic, shot)
    selected, missing = select_shot_candidates(
        [shot], {"way_3": [generic, specific]})
    assert missing == []
    assert selected[0]["selected_asset"]["source_asset_id"] == \
        specific["source_asset_id"]
    # Texto na tela em PT é rejeitado na validação do roteiro.
    script["scenes"][1]["on_screen_text"] = "plano 7 - passo a passo"
    assert any("idioma" in r for r in validate_manual_script(
        script, affiliate_configured=True))


def test_local_thumbnail_bold_no_overlap_legible(tmp_path):
    from cloud_hub.manual_dynamic import render_graphic_card
    from cloud_hub.opportunity_production import (
        OpportunityProduction, thumbnail_legibility)
    producer = object.__new__(OpportunityProduction)
    # Base gráfica (card WAY 1/7) nunca vira fundo da thumbnail.
    graphic = tmp_path / "shot_007_graphic.jpg"
    graphic.write_bytes(render_graphic_card(
        "WAY 1/7", "STEP BY STEP"))
    materialized = [{"kind": "graphic",
                     "local_asset_path": str(graphic),
                     "selected_asset": {"source": "local_graphic"}}]
    for letter in "ABC":
        variant = producer._local_thumbnail_variant(
            letter, "MAKING MONEY REAL COST", materialized,
            tmp_path)
        assert variant["base"] == "gradient"
        assert variant["composition"] == \
            "original_local_pillow_bold"
        assert variant["legibility"]["pass"] is True
        data = (tmp_path / f"variante_{letter}.jpg").read_bytes()
        assert thumbnail_legibility(data)["pass"] is True


def test_graphic_subtitle_honors_profile_language():
    from cloud_hub.manual_dynamic import graphic_subtitle
    # Review PR #31: language_code era ignorado; perfil PT/DE/ES/FR
    # recebia card em inglês (vazamento inverso ao da prova).
    assert "PASSO A PASSO" in graphic_subtitle(
        {"beat": "way_1"}, "pt-BR")
    assert graphic_subtitle({"beat": "checklist"}, "de-DE") == \
        "HEUTE ANWENDEN"
    assert "PASO A PASO" in graphic_subtitle(
        {"beat": "way_2"}, "es-ES")
    assert "STEP BY STEP" in graphic_subtitle(
        {"beat": "way_1"}, "en-US")
    assert "STEP BY STEP" in graphic_subtitle(
        {"beat": "way_1"}, "xx-XX")
