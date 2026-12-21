"""Manual 7 maneiras + cenas dinâmicas + prova de 60s (fixtures)."""
from __future__ import annotations

import hashlib

from cloud_hub.manual_dynamic import (
    BLOCKLIST_VERSION, build_manual_script, build_shot_list, contact_sheet_vetting,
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
            "tags_text": ("subscription bills receipts calculator "
                          "notebook planning checklist workflow "
                          "automation calendar spreadsheet laptop "
                          "typing comment budget minimal workspace "
                          "files notes renewals cancelling closing "
                          "tidy reviewing comparing prices statement "
                          "charges manual paperwork dashboard timer "
                          "deadline marking goals list whiteboard "
                          "organized digital analysis numbers"),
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
    # Abertura do hook: 3 cortes curtos 0-7s (Derik 2026-12-19);
    # resto 5-8.5s.
    assert all(5 <= s["duration_seconds"] <= 8.5 for s in shots
               if not (s["beat"] == "hook"
                       and s["start_seconds"] < 7.0))
    assert sum(1 for s in shots if s["beat"] == "hook"
               and s["start_seconds"] < 7.0) >= 3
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
            "original_local_pillow_punchy_v4"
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


def test_relevance_floor_graphic_fallback_and_chapters(tmp_path):
    from cloud_hub.manual_dynamic import (
        MIN_RELEVANCE_SCORE, graphic_fallback_budget)
    # Teto gráfico conta planejados: 83 planos/16 cards -> só 4
    # fallbacks (total 20 = 25%), nunca 20 por cima dos cards.
    assert graphic_fallback_budget(83, 16) == 4
    assert graphic_fallback_budget(9, 1) == 1
    assert graphic_fallback_budget(9, 3) == 0
    from cloud_hub.opportunity_production import OpportunityProduction
    # Plano só com candidato genérico relevância 0: gráfico local
    # declarado, nunca cena genérica silenciosa.
    shot = {"index": 2, "kind": "licensed", "beat": "hook",
            "way_number": None, "duration_seconds": 6.0,
            "query": "credit card statement charges close up",
            "on_screen_text": "7 WAYS - THE MANUAL"}
    generic = {**_candidate("hook", 9),
               "tags_text": "woman smartphone selfie city street",
               "page_url": "https://www.pexels.com/video/"
                           "woman-smartphone-selfie-9/"}
    selected, missing = select_shot_candidates(
        [shot], {"hook": [generic]})
    assert missing == []
    assert selected[0]["kind"] == "graphic"
    assert selected[0]["relevance_fallback_graphic"] is True
    assert selected[0]["relevance_score"] < MIN_RELEVANCE_SCORE
    # Pool vazio continua recusa (sem fonte), não gráfico silencioso.
    selected, missing = select_shot_candidates([shot], {"hook": []})
    assert missing and selected[0]["kind"] == "licensed"
    # Capítulos do manual + disclosure na descrição.
    script = build_manual_script(
        title="t", brief={"theme": "make_money"},
        affiliate_configured=True)
    desc = OpportunityProduction._description(
        "7 Ways", {"theme": "make_money"}, script["scenes"],
        {"url": "https://example.invalid/make",
         "product_name": "Make"})
    for n in range(1, 8):
        assert f"Way {n}:" in desc
    assert "Checklist: apply it today" in desc
    assert "The real bill" not in desc
    assert "Affiliate disclosure" in desc
    import re as _re
    chapters = [line for line in desc.splitlines()
                if _re.match(r"^\d+:\d{2} ", line)]
    assert chapters[0].startswith("00:00")
    assert len(chapters) == 10


def test_proof_researches_when_cache_relevance_zero(tmp_path):
    # Cache envenenado com candidatos genéricos relevância 0 não
    # reusa: prova busca de novo dentro do teto e reporta relevância.
    import json as _json
    from pathlib import Path as _Path
    store, cfg, package_dir = seed_opportunity(tmp_path)
    producer, calls = make_producer(store, cfg)
    first = producer.produce(rank=1, now=NOW, proof_seconds=60)
    assert first["dynamic"]["search_calls_used"] > 0
    dyn = _Path(first["production_dir"]) / "dynamic"
    manifest = _json.loads(
        (dyn / "candidates.json").read_text(encoding="utf-8"))
    poisoned = {beat: [{**c, "tags_text": "woman smartphone selfie",
                        "page_url": "https://www.pexels.com/video/"
                                    "woman-smartphone-selfie-1/"}
                       for c in pool]
                for beat, pool in manifest.items()
                if not beat.startswith('_')}
    (dyn / "candidates.json").write_text(
        _json.dumps({"_blocklist_version": BLOCKLIST_VERSION, **poisoned}),
        encoding="utf-8")
    calls["search"].clear()
    second = producer.produce(rank=1, now=NOW, proof_seconds=60)
    assert second["status"] == "proof_ready_for_derik"
    assert second["dynamic"]["cache_rejected_irrelevant"] > 0
    assert second["dynamic"]["search_calls_used"] > 0
    assert calls["search"]
    for entry in second["dynamic"]["relevance_by_shot"]:
        if entry["kind"] == "licensed":
            assert entry["relevance_score"] >= 1.0


def test_subscribe_trap_blocked_invoice_passes_and_cache_researches(
        tmp_path):
    # Prova pós-PR #32: "subscription bills" entregou animação de
    # botão SUBSCRIBE/green screen com relevância alta por palavra.
    from cloud_hub.manual_dynamic import (
        blocked_candidate_reason, candidate_relevance)
    script = build_manual_script(
        title="t", brief={}, affiliate_configured=True)
    shots = build_shot_list(script)
    hook_queries = {s["query"] for s in shots if s["beat"] == "hook"}
    assert not any("subscription" in q for q in hook_queries)
    shot = {"index": 1, "kind": "licensed", "beat": "hook",
            "way_number": None, "duration_seconds": 6.0,
            "query": "person reviewing credit card invoice "
                     "laptop shocked",
            "on_screen_text": "7 WAYS - THE MANUAL"}
    trap = {**_candidate("hook", 1), "width": 3840,
            "tags_text": "subscribe button green screen "
                         "subscription notification bell invoice "
                         "credit card reviewing shocked",
            "page_url": "https://www.pexels.com/video/"
                        "subscribe-button-green-screen-1/"}
    invoice = {**_candidate("hook", 2), "width": 1280,
               "tags_text": "credit card invoice receipts "
                            "calculator subscription bills",
               "page_url": "https://www.pexels.com/video/"
                           "credit-card-invoice-receipts-2/"}
    assert blocked_candidate_reason(trap)
    assert blocked_candidate_reason(invoice) is None
    # Variantes de escrita e slug só na URL de download também
    # vetam; fatura com "subscriptions" continua passando.
    for variant in (
            {"tags_text": "subscribing animation invoice"},
            {"tags_text": "subscribed bell icon invoice"},
            {"tags_text": "invoice receipts",
             "download_url": "https://cdn.example.com/"
                             "subscribe-now-animation.mp4"}):
        assert blocked_candidate_reason(
            {**_candidate("hook", 9), **variant})
    assert blocked_candidate_reason(
        {**_candidate("hook", 10),
         "tags_text": "subscriptions invoice bills calculator",
         "page_url": "https://www.pexels.com/video/"
                     "subscriptions-invoice-10/"}) is None
    assert candidate_relevance(trap, shot) < 1.0
    selected, missing = select_shot_candidates(
        [shot], {"hook": [trap, invoice]})
    assert missing == []
    assert selected[0]["selected_asset"]["source_asset_id"] == \
        invoice["source_asset_id"]
    assert selected[0]["blocklist_vetoes"] == 1
    # Só armadilha no pool: gráfico declarado, nunca subscribe.
    selected, missing = select_shot_candidates(
        [shot], {"hook": [trap]})
    assert missing == [] and selected[0]["kind"] == "graphic"
    # Cache envenenado com subscribe: rejeita e busca de novo.
    import json as _json
    from pathlib import Path as _Path
    store, cfg, package_dir = seed_opportunity(tmp_path)
    producer, calls = make_producer(store, cfg)
    first = producer.produce(rank=1, now=NOW, proof_seconds=60)
    dyn = _Path(first["production_dir"]) / "dynamic"
    manifest = _json.loads(
        (dyn / "candidates.json").read_text(encoding="utf-8"))
    poisoned = {beat: [{**c,
                        "tags_text": "subscribe button green "
                                     "screen invoice receipts",
                        "page_url": "https://www.pexels.com/"
                                    "video/subscribe-button-1/"}
                       for c in pool]
                for beat, pool in manifest.items()
                if not beat.startswith('_')}
    (dyn / "candidates.json").write_text(
        _json.dumps({"_blocklist_version": BLOCKLIST_VERSION, **poisoned}),
        encoding="utf-8")
    calls["search"].clear()
    second = producer.produce(rank=1, now=NOW, proof_seconds=60)
    assert second["status"] == "proof_ready_for_derik"
    assert second["dynamic"]["cache_rejected_blocked"] > 0
    assert second["dynamic"]["search_calls_used"] > 0
    assert calls["search"]


def test_audit_hook_short_way1_early_and_sync_gate():
    script = build_manual_script(
        title="t", brief={}, affiliate_configured=True)
    hook_words = len(script["scenes"][0]["narration"].split())
    assert hook_words / 3.15 <= 25
    shots = build_shot_list(script)
    way1 = [s for s in shots if s["beat"] == "way_1"][0]
    assert way1["start_seconds"] <= 25
    assert validate_manual_script(
        script, affiliate_configured=True) == []
    # hook longo (formato antigo ~41s) reprova
    script["scenes"][0]["narration"] += " extra" * 80
    assert any("hook longo" in r for r in validate_manual_script(
        script, affiliate_configured=True))


def test_audit_thematic_dedup_prefers_new_theme():
    shot = {"index": 1, "beat": "way_4", "way_number": 4,
            "kind": "licensed",
            "query": "automation workflow builder screen demonstration"}
    shot2 = dict(shot, index=2)
    cands = [
        {"source": "pexels", "source_asset_id": "a1",
         "asset_type": "video", "width": 1920,
         "tags_text": "automation workflow builder screen",
         "page_url": "https://www.pexels.com/video/a1/",
         "sha256": "a" * 64},
        {"source": "pexels", "source_asset_id": "a2",
         "asset_type": "video", "width": 1920,
         "tags_text": "automation workflow builder screen",
         "page_url": "https://www.pexels.com/video/a2/",
         "sha256": "b" * 64},
        {"source": "pexels", "source_asset_id": "a3",
         "asset_type": "video", "width": 1280,
         "tags_text": "automation dashboard runs results",
         "page_url": "https://www.pexels.com/video/a3/",
         "sha256": "c" * 64},
    ]
    selected, missing = select_shot_candidates(
        [shot, shot2], {"way_4": cands})
    assert missing == []
    ids = [s["selected_asset"]["source_asset_id"] for s in selected]
    assert ids[0] == "a1" and ids[1] == "a3"  # tema novo > repetido


def test_p020_theme_cap_notebook_and_audit_and_overlay():
    from cloud_hub.manual_dynamic import (
        audit_manual_script, render_graphic_overlay, visual_theme)
    # Teto de tema: pool so de caderno + alternativas de tela;
    # seletor nao enche a prova de escrita em caderno.
    shots = [{"index": i, "beat": "way_1", "section": "way_1",
              "way_number": 1, "kind": "licensed",
              "duration_seconds": 6.5,
              "query": "person defining task list software screen "
                       "demonstration notebook writing plan"}
             for i in range(1, 9)]
    def cand(i, tags):
        return {"source": "pexels", "source_asset_id": f"c-{i}",
                "asset_type": "video",
                "page_url": f"https://www.pexels.com/video/c-{i}/",
                "download_url": f"https://videos.pexels.com/c-{i}.mp4",
                "license": "pexels_license", "width": 1920,
                "height": 1080, "tags_text": tags,
                "sha256": hashlib.sha256(f"c{i}".encode()).hexdigest()}
    pool = [cand(i, "notebook writing pen plan task list software "
                    "screen demonstration") for i in range(6)] + \
           [cand(10 + i, "software dashboard screen demonstration "
                         "task list workflow automation report")
            for i in range(6)] + \
           [cand(20 + i, "spreadsheet report chart analysis task list") for i in range(4)]
    selected, missing = select_shot_candidates(
        shots, {"way_1": pool})
    assert missing == []
    themes = [s["visual_theme"] for s in selected]
    assert themes.count("notebook_writing") <= 3
    assert len(set(themes)) >= 2
    assert visual_theme(pool[0]) == "notebook_writing"
    # Auditoria do roteiro: 7 maneiras completas, template honesto.
    script = build_manual_script(
        title="7 Ways to Make Money With AI Without Burning Money "
              "on Tools", brief={}, affiliate_configured=True)
    audit = audit_manual_script(
        script, title=script["title"], affiliate_configured=True,
        script_info={"source": "template_manual7",
                     "llm_calls_used": 2,
                     "llm_errors": ["timeout: 300s"]})
    assert audit["ok"] is True and len(audit["ways"]) == 7
    assert audit["origin"]["is_template"] is True
    assert audit["origin"]["presented_as_llm"] is False
    assert audit["origin"]["llm_errors"] == ["timeout: 300s"]
    assert audit["human_validation_required"] is True
    # Overlay integrado sobre cena (nao cartao cheio).
    from PIL import Image
    import io as _io
    base = Image.new("RGB", (640, 360), (80, 90, 110))
    buf = _io.BytesIO(); base.save(buf, format="JPEG")
    overlay = render_graphic_overlay(buf.getvalue(), "WAY 1/7",
                                     "STEP BY STEP")
    assert overlay[:2] == b"\xff\xd8" and len(overlay) > 5000
    # Queries sem caderno nas batidas criticas.
    from cloud_hub.manual_dynamic import _BEAT_QUERIES, _WAY_QUERIES
    assert all("notebook" not in q
               for q in _WAY_QUERIES[1] + _BEAT_QUERIES["cta_affiliate"])


def test_p020_vetting_default_on_and_thumbnail_v4_no_fictional():
    import os
    from unittest.mock import patch
    from cloud_hub.opportunity_production import (
        ProductionConfig, build_thumbnail_prompts)
    with patch.dict(os.environ, {}, clear=False):
        os.environ.pop("OPP_DYNAMIC_VISION_VETTING", None)
        assert ProductionConfig().dynamic_vision_vetting_enabled
    with patch.dict(os.environ,
                    {"OPP_DYNAMIC_VISION_VETTING": "0"}):
        assert not ProductionConfig().dynamic_vision_vetting_enabled
    prompts = build_thumbnail_prompts(
        title="7 Ways to Make Money With AI Without Burning Money "
              "on Tools", brief={"theme": "make_money"},
        text="MAKING MONEY REAL COST")
    joined = " ".join(prompts.values())
    assert "STOP WASTING $$$" in prompts["A"]
    assert "45.20" not in joined and "32.45" not in joined
    assert "NO prices" in joined


def test_review_p020_audit_multilingual_and_unique_ways():
    from cloud_hub.manual_dynamic import audit_manual_script
    script = build_manual_script(
        title="7 Ways to Make Money With AI Without Burning Money "
              "on Tools", brief={}, affiliate_configured=True)
    # Roteiro em PT: marcadores localizados contam.
    for scene in script["scenes"]:
        if str(scene.get("section", "")).startswith("way_"):
            scene["narration"] = ("Passo a passo: defina a tarefa. "
                                  "Exemplo hipotético simples. "
                                  "Custo: zero no plano gratuito. "
                                  "Erro a evitar: comprar antes.")
    audit = audit_manual_script(
        script, title=script["title"], affiliate_configured=True,
        script_info={"source": "template_manual7"})
    assert all(w["has_steps"] and w["has_example"]
               and w["has_cost"] and w["has_mistake"]
               for w in audit["ways"])
    # Maneiras duplicadas nao passam como 7 maneiras.
    for scene in script["scenes"]:
        if str(scene.get("section", "")).startswith("way_"):
            scene["way_number"] = 1
    dup = audit_manual_script(
        script, title=script["title"], affiliate_configured=True,
        script_info={"source": "template_manual7"})
    assert dup["ok"] is False


def test_blocked_proof_writes_output_file_with_diagnostic(
        tmp_path, monkeypatch):
    # Prova 2026-12-16: blocked sem resultado-prova60.txt.
    import json as _json
    from cloud_hub import opportunity_production as prod_mod
    from cloud_hub.opportunity_engine import (
        OpportunityBlocked, main as opp_main)

    class _BlockedProducer:
        def __init__(self, *a, **k):
            pass

        def produce(self, *a, **k):
            raise OpportunityBlocked(
                "relevância insuficiente: 4/9 planos",
                diagnostic={"shots": [{"index": 1, "beat": "hook",
                                       "query": "invoice",
                                       "relevance_score": 0}],
                            "rescue": {"research_calls": 2}})

    monkeypatch.setattr(prod_mod, "OpportunityProduction",
                        _BlockedProducer)
    out = tmp_path / "resultado-prova60.txt"
    rc = opp_main(["--profile", "us_aibusinessus",
                   "--produce-approved-rank", "1",
                   "--proof-seconds", "60", "--quiet",
                   "--db-url", f"sqlite:///{tmp_path}/x.db",
                   "--output-file", str(out)])
    assert rc == 2
    data = _json.loads(out.read_text(encoding="utf-8"))
    assert data["status"] == "blocked"
    assert data["diagnostic"]["shots"][0]["beat"] == "hook"
    assert data["diagnostic"]["rescue"]["research_calls"] == 2


def test_vetting_rejecting_all_does_not_block_proof_alone(tmp_path):
    # llava reprovando tudo nao esvazia a prova: rebusca/relaxamento
    # registrado e selecao por relevancia/licenca (parcial honesto).
    store, cfg, _ = seed_opportunity(tmp_path)
    producer, calls = make_producer(store, cfg)
    lines = []
    producer._progress = lines.append
    producer._vision_provider = (
        lambda beat, pool: {"approved_ids": []})
    result = producer.produce(rank=1, now=NOW, proof_seconds=60)
    assert result["status"] == "proof_ready_for_derik"
    rescue = result["dynamic"]["rescue"]
    assert rescue["research_calls"] > 0 or \
        rescue["vetting_relaxed_beats"]
    # Vetagem reprovando tudo / resgate sem vetagem nunca consta
    # como vetagem ok (review PR #37).
    assert result["dynamic"]["vision_vetting"]["status"] == "partial"
    assert any("vetagem visual batida" in line
               and "aprovado" in line for line in lines)


def test_research_rescue_saves_shot_before_blocking(tmp_path):
    # Pool inicial irrelevante; rebusca com query variante relevante
    # salva os planos dentro do teto, sem bloquear.
    store, cfg, _ = seed_opportunity(tmp_path)
    producer, calls = make_producer(store, cfg)
    original = producer._search_transport
    state = {"calls": 0}

    def flaky(source, query, asset_type, per_page):
        state["calls"] += 1
        found = original(source, query, asset_type, per_page)
        if state["calls"] <= 4:
            for cand in found:
                cand["tags_text"] = "unrelated beach sunset ocean"
                cand["page_url"] = (
                    "https://www.pexels.com/video/beach-"
                    f"{cand['source_asset_id']}/")
        return found

    producer._search_transport = flaky
    producer._vision_provider = None
    producer.pconfig.dynamic_vision_vetting_enabled = False
    result = producer.produce(rank=1, now=NOW, proof_seconds=60)
    assert result["status"] == "proof_ready_for_derik"
    assert result["dynamic"]["search_calls_used"] <= 40
