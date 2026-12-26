import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from cloud_hub.manual_dynamic import (
    BLOCKLIST_VERSION, blocked_candidate_reason,
    vetting_description_blocked, affiliate_qr_windows,
    select_shot_candidates, hands_card_family, closeup_penalty)
from cloud_hub.vision_vetting import VETTING_CACHE_VERSION


def cand(i, tags="software dashboard report laptop"):
    return {"source": "pexels", "source_asset_id": str(i),
            "asset_type": "video", "width": 1920, "height": 1080,
            "tags_text": tags,
            "page_url": "https://pexels.com/video/"
                        + tags.replace(" ", "-"),
            "preview_url": "https://images.pexels.com/x.jpg",
            "download_url": "https://videos.pexels.com/x.mp4"}


def test_blocklist_v9_description_rejects_despite_approve():
    # Prova 26/12: devtools russo 53s + candlestick no fim
    # passaram aprovados; descricao denunciando = rejeitado.
    assert BLOCKLIST_VERSION == 9
    assert VETTING_CACHE_VERSION == 5  # cache antigo invalidado
    for desc in (
            "tablet showing browser devtools network panel",
            "screen with HTTP requests in developer tools",
            "https address bar and console panel visible",
            "IDE with syntax highlighting on monitor",
            "russian text on the screen",
            "текст на экране ноутбука",
            "candlestick graph at the end",
            "trading chart with price movements",
            "financial chart on a monitor",
            "line graph showing stock market data"):
        assert vetting_description_blocked(desc), desc
    # limpo continua limpo; negacao na mesma clausula nao veta
    assert not vetting_description_blocked(
        "person reviewing invoice dashboard report")
    assert not vetting_description_blocked(
        "no chart or graph, clean software dashboard")
    # metadado: devtools/console/trading vetam; URL https do
    # proprio asset nao veta candidato limpo
    for tags in ("browser console panel screen",
                 "trading screen monitor",
                 "russian interface laptop"):
        assert blocked_candidate_reason(cand(1, tags)), tags
    assert blocked_candidate_reason(cand(2)) is None


def test_qr_only_real_cta_window():
    proof = [{"duration_seconds": 30, "section": "hook"},
             {"duration_seconds": 33, "section": "way_1",
              "way_number": 1}]
    # prova truncada sem CTA/way_4: sem QR (nada de ultimos 12s)
    assert affiliate_qr_windows(proof, 60) == []
    assert affiliate_qr_windows(proof) == []
    full = [{"duration_seconds": 60, "section": "hook"},
            {"duration_seconds": 60, "section": "way_4",
             "way_number": 4},
            {"duration_seconds": 30, "section": "cta_affiliate"}]
    assert affiliate_qr_windows(full) == [[60, 150]]
    # janela real alem da prova e cortada/fora, nunca antecipada
    assert affiliate_qr_windows(full, 90) == [[60, 90]]
    assert affiliate_qr_windows(full, 60) == []


def test_hands_card_anti_repetition():
    hands = cand(1, "hands holding credit card office closeup")
    person = cand(2, "person calculator invoice office meeting")
    assert hands_card_family(hands)
    assert not hands_card_family(person)
    assert closeup_penalty(hands) > closeup_penalty(person)
    shots = [{"index": i, "beat": "hook", "kind": "licensed",
              "query": "credit card invoice calculator",
              "narration_excerpt": "credit card invoice charges"}
             for i in range(1, 5)]
    pool = {"hook": [
        cand(1, "hands holding credit card invoice closeup"),
        cand(2, "hands typing keyboard credit card closeup"),
        cand(3, "person calculator invoice office meeting"),
        cand(4, "woman reviewing invoice report office window")]}
    sel, missing = select_shot_candidates(
        shots, pool,
        vetted_ids={"hook": {f"pexels:{i}" for i in range(1, 5)}})
    assert not missing
    families = [hands_card_family(s["selected_asset"])
                for s in sel]
    # familia maos/cartao nao domina nem repete em sequencia
    assert sum(families) <= 2
    assert not any(a and b for a, b in zip(families, families[1:]))
