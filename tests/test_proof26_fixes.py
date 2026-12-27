import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from cloud_hub.manual_dynamic import (
    BLOCKLIST_VERSION, blocked_candidate_reason,
    vetting_description_blocked, affiliate_qr_windows,
    select_shot_candidates, hands_card_family, closeup_penalty,
    evidence_relevance, rescue_deficit)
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
    assert affiliate_qr_windows(full) == [[120, 150]]  # so CTA final
    # janela real alem da prova e cortada/fora, nunca antecipada
    assert affiliate_qr_windows(full, 90) == []  # CTA fora da prova: sem QR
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


def test_blocklist_v9_metadata_and_hyphen_variants():
    for tags in ("financial graph screen", "stock graph monitor",
                 "http screen browser", "https browser window",
                 "developer console screen", "network requests panel",
                 "syntax highlighted code", "non english text screen",
                 "текст на экране"):
        assert blocked_candidate_reason(cand(1, tags)), tags
    for desc in ("non-english text on screen",
                 "foreign-language text visible",
                 "syntax-highlighted code on monitor",
                 "developer console visible", "console window open"):
        assert vetting_description_blocked(desc), desc
    # falso positivo: dashboard limpo, QR code e URL do asset
    assert blocked_candidate_reason(
        cand(2, "person dashboard report qr code")) is None
    # dashboard/relatorio com chart e demo legitima (metadado);
    # descricao de tela de grafico continua vetando
    assert blocked_candidate_reason(
        cand(2, "weekly report dashboard chart")) is None
    assert vetting_description_blocked(
        "candlestick chart screen with price graph")
    assert not vetting_description_blocked(
        "person scanning a QR code beside clean dashboard")
    assert not hands_card_family(
        cand(3, "woman typing keyboard dashboard software"))
    assert closeup_penalty(
        cand(3, "woman typing keyboard dashboard software")) <= 0
    assert not hands_card_family(
        cand(4, "person comparing credit card statement calculator"))
    assert hands_card_family(
        cand(5, "hands holding credit card closeup"))


def test_qr_invalid_proof_and_section_way4():
    full = [{"duration_seconds": 60, "section": "way_4"},
            {"duration_seconds": 30, "section": "cta_affiliate"}]
    assert affiliate_qr_windows(full) == [[60, 90]]
    assert affiliate_qr_windows(full, 0) == [[60, 90]]
    for bad in (-5, float("nan"), float("inf"), "abc", True):
        assert affiliate_qr_windows(full, bad) == [], bad


def test_evidence_fail_closed_regressions_restored():
    shot = {"index": 5, "beat": "hook", "kind": "licensed",
            "query": "worried person reviewing bank statement charges",
            "narration_excerpt": "monthly subscription charges add up"}
    def ev(cid, desc="person holding smartphone calculator reviewing "
                     "monthly subscription invoice costs"):
        return {"candidate_id": cid, "beat": "hook",
                "decision": "APPROVE", "description": desc,
                "correspondence": "matches subscription cost intent",
                "relevance_score": 90, "model": "llava",
                "image_sha256_sent": "a" * 64,
                "preview_sha256": "b" * 64}
    blocked = cand(1, "subscribe button smartphone calculator")
    assert evidence_relevance(blocked, shot, ev("pexels:1")) is None
    clean = cand(1, "smartphone calculator desk")
    assert evidence_relevance(clean, shot, ev("pexels:999")) is None
    weak = {**ev("pexels:1", desc="monthly beach sunset"),
            "correspondence": "nice monthly view"}
    assert evidence_relevance(clean, shot, weak) is None
    # duplicado conflitante nao e last-wins
    sel, _ = select_shot_candidates(
        [shot], {"hook": [clean]},
        vetted_ids={"hook": {"pexels:1"}},
        vetting_evidence=[ev("pexels:1"), weak])
    assert sel[0].get("relevance_fallback_graphic"), sel
    assert sel[0]["evidence_relevance_score"] is None
    assert rescue_deficit({"hook": "x"}, {"hook": None},
                          {"hook": None}, {"hook": -2}) == {"hook": 0}
