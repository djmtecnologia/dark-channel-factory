import sys, pathlib, io
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from cloud_hub.manual_dynamic import (
    BLOCKLIST_VERSION, blocked_candidate_reason,
    vetting_description_blocked, contact_sheet_vetting,
    select_shot_candidates, affiliate_qr_label,
    motion_graphic_text, render_hook_overlay, OVERLAY_BAND,
    build_shot_list)


def cand(i, tags="software dashboard report laptop"):
    return {"source": "pexels", "source_asset_id": str(i),
            "asset_type": "video", "width": 1920, "height": 1080,
            "tags_text": tags,
            "page_url": "https://pexels.com/video/" + tags.replace(" ", "-"),
            "preview_url": "https://images.pexels.com/x.jpg",
            "download_url": "https://videos.pexels.com/x.mp4"}


def ev(cid):
    return {"candidate_id": cid, "decision": "APPROVE",
            "description": "person reviewing invoice dashboard",
            "correspondence": "matches beat intent",
            "relevance_score": 90, "model": "llava",
            "image_sha256_sent": "a" * 64,
            "preview_sha256": "b" * 64}


def test_blocklist_v8_code_devtools_russian_candlestick():
    assert BLOCKLIST_VERSION == 9
    for tags in ("code on laptop screen", "developer tools screen",
                 "russian text screen", "candlestick chart trading",
                 "ide screen programming"):
        assert blocked_candidate_reason(cand(1, tags)), tags
    # dashboard generico sem logo passa
    assert blocked_candidate_reason(
        cand(2, "software dashboard report laptop")) is None
    for desc in ("laptop screen showing code",
                 "developer tools panel with russian text",
                 "candlestick chart on monitor"):
        assert vetting_description_blocked(desc), desc
    assert not vetting_description_blocked(
        "no code on screen, clean dashboard report")
    assert not vetting_description_blocked(
        "person reviewing software dashboard report")


def test_qr_label_localized_and_motion_text():
    assert affiliate_qr_label("en-US")["label"] == \
        "TOOL IN DESCRIPTION"
    assert "afiliado" in affiliate_qr_label("es-ES")["disclosure"]
    assert affiliate_qr_label("de-DE")["label"].startswith("TOOL")
    assert motion_graphic_text(
        {"narration_excerpt": "55 over 4 finished pieces"}) == \
        "55  vs  4"
    assert motion_graphic_text(
        {"narration_excerpt": "divide cost by results"},
        "es-ES") == "COSTO / RESULTADO"


def test_preapproved_pipa_no_llava_rounds():
    pool = {"hook": [cand(i) for i in range(6)]}
    calls = []
    def provider(beat, cands):
        calls.append(beat)
        ids = [f"pexels:{c['source_asset_id']}" for c in cands[:4]]
        return {"approved_ids": ids, "shown_ids": ids,
                "evidence": [ev(i) for i in ids],
                "meta": {"http_calls": 1}}
    # hook 5 planos, 1 Pipa pre-aprovada -> vetagem cobre 4
    r = contact_sheet_vetting(pool, provider, max_calls=12,
                              needed_by_beat={"hook": 5},
                              preapproved_by_beat={"hook": 1})
    assert r["status"] == "ok" and r["calls_used"] == 1
    assert r["preapproved_by_beat"] == {"hook": 1}
    # tudo pre-aprovado: zero chamadas mesmo sem provider
    r2 = contact_sheet_vetting(pool, None, max_calls=0,
                               needed_by_beat={"hook": 1},
                               preapproved_by_beat={"hook": 1})
    assert r2["status"] == "ok" and r2["calls_used"] == 0
    assert not r2["long_production_auto_approval_blocked"]


def test_select_preapproved_and_anti_repetition():
    shots = [
        {"index": 1, "beat": "hook", "kind": "licensed",
         "query": "credit card invoice",
         "narration_excerpt": "credit card invoice charges"},
        {"index": 2, "beat": "hook", "kind": "licensed",
         "query": "credit card invoice",
         "narration_excerpt": "credit card invoice charges"},
        {"index": 3, "beat": "hook", "kind": "licensed",
         "query": "calculator bills desk",
         "narration_excerpt": "calculator bills"}]
    pool = {"hook": [
        cand(1, "hands holding credit card office closeup"),
        cand(2, "hands holding credit card office closeup"),
        cand(3, "person calculator bills desk office")]}
    pre = {1: {"source": "pipa_gemini_web_scene",
               "source_asset_id": "pipa-scene-hook-1",
               "asset_type": "video", "local_path": "/tmp/x.mp4"}}
    sel, missing = select_shot_candidates(
        shots, pool, vetted_ids={"hook": {"pexels:1", "pexels:2",
                                          "pexels:3"}},
        preapproved_shots=pre)
    assert not missing
    assert sel[0]["pipa_preapproved"]
    # close-up maos/cartao penalizado: plano 2 prefere
    # calculadora/fatura; maos nao repete em sequencia
    assert sel[1]["visual_theme"] == "invoice_cost"
    assert sel[2]["visual_theme"] != sel[1]["visual_theme"]


def test_hook_overlay_clean_band_and_motion_style():
    from PIL import Image
    base = Image.new("RGB", (1920, 1080), (30, 60, 90))
    buf = io.BytesIO(); base.save(buf, format="JPEG")
    out = render_hook_overlay(buf.getvalue(), "STOP WASTING $$$")
    img = Image.open(io.BytesIO(out))
    # fora da faixa limpa, pixel intacto (topo)
    assert img.getpixel((960, 40))[2] > 60
    x0, y0, x1, y1 = OVERLAY_BAND
    assert img.getpixel((x0 + 8, (y0 + y1) // 2))[0] > 180  # barra amarela
    script = {"scenes": [{"section": "way_6", "way_number": 6,
                          "narration": "Divide 55 dollars by 4 "
                                       "finished results today. "
                                       "Count every cost line now."}]}
    shots = build_shot_list(script)
    assert shots[0]["graphic_style"] == "motion_numbers"


def test_review62_motion_no_invented_comparison():
    # numeros soltos nao viram comparacao
    assert "vs" not in motion_graphic_text(
        {"narration_excerpt": "7 ways in 30 days"})
    assert motion_graphic_text(
        {"narration_excerpt": "divide 55 by 4 results"}) == \
        "55  vs  4"

def test_review62_needed_beat_without_pool_not_ok():
    pool = {"hook": [cand(i) for i in range(6)]}
    def provider(beat, cands):
        ids = [f"pexels:{c['source_asset_id']}" for c in cands[:4]]
        return {"approved_ids": ids, "shown_ids": ids,
                "evidence": [ev(i) for i in ids],
                "meta": {"http_calls": 1}}
    r = contact_sheet_vetting(
        pool, provider, max_calls=12,
        needed_by_beat={"hook": 1, "way_1": 2})
    assert r["status"] != "ok"
    assert any(x["beat"] == "way_1" for x in r["problem_beats"])
    assert r["long_production_auto_approval_blocked"]
