"""Thumb/hook/cenas prova60 2026-12-19 (feedback Derik)."""
import io

from cloud_hub.manual_dynamic import (
    BLOCKLIST_VERSION, OVERLAY_BAND, blocked_candidate_reason,
    build_manual_script, build_shot_list, contact_sheet_vetting,
    render_graphic_overlay, rhythm_gate, select_shot_candidates,
    vetting_description_blocked)


def test_blocklist_smoke_trading_blurred_logo():
    for tags in ("blue smoke abstract background",
                 "candlestick trading chart screen",
                 "forex chart graph",
                 "blurred inbox email screen",
                 "website logo laptop screen",
                 "abstract cloud smoke"):
        assert blocked_candidate_reason({"tags_text": tags}), tags
    assert blocked_candidate_reason(
        {"tags_text": "weekly report dashboard chart screen"}) is None
    assert BLOCKLIST_VERSION >= 2


def test_vetting_description_blocked_with_negation():
    assert vetting_description_blocked(
        "laptop showing a realtor.com website logo")
    assert vetting_description_blocked("blue smoke abstract")
    assert vetting_description_blocked(
        "candlestick trading chart")
    assert vetting_description_blocked("blurred inbox on screen")
    assert not vetting_description_blocked(
        "person reviewing dashboard, no logo visible")
    assert not vetting_description_blocked(
        "calculator and invoice on desk")


def test_hook_opening_three_short_shots():
    script = build_manual_script(
        title="7 Ways", brief={}, affiliate_configured=True)
    shots = build_shot_list(script)
    hook = [s for s in shots if s["beat"] == "hook"]
    opening = [s for s in hook if s["start_seconds"] < 7.0]
    assert len(opening) >= 3
    assert all(s["duration_seconds"] <= 2.6 for s in opening[:3])
    assert opening[0]["on_screen_text"] == "STOP WASTING $$$"
    assert opening[0]["motion"] == "zoom_in"
    assert len({s["query"] for s in opening[:3]}) >= 2
    gate = rhythm_gate(shots)
    assert not any("hook estatico" in r for r in gate["reasons"])


def test_rejected_never_returns_via_relaxed_selection():
    shot = {"index": 1, "beat": "hook", "kind": "licensed",
            "query": "credit card invoice screen",
            "duration_seconds": 6.5, "start_seconds": 0}
    bad = {"source": "pexels", "source_asset_id": "bad",
           "asset_type": "video", "width": 1920,
           "tags_text": "credit card invoice screen laptop",
           "page_url": "https://pexels.com/video/bad"}
    good = {"source": "pexels", "source_asset_id": "good",
            "asset_type": "video", "width": 1920,
            "tags_text": "credit card invoice calculator",
            "page_url": "https://pexels.com/video/good"}
    # Relaxado: vetted_ids=None (sem restricao), mas rejeitado
    # explicito continua fora.
    selected, missing = select_shot_candidates(
        [shot], {"hook": [bad, good]}, vetted_ids=None,
        excluded_ids={"hook": {"pexels:bad"}})
    assert not missing
    assert selected[0]["selected_asset"]["source_asset_id"] == "good"


def test_contact_sheet_rejected_and_description_filter():
    candidates = {"hook": [
        {"source": "pexels", "source_asset_id": "a",
         "tags_text": "invoice"},
        {"source": "pexels", "source_asset_id": "b",
         "tags_text": "invoice"}]}

    def provider(beat, cands):
        ev = []
        for cid, desc in (("pexels:a", "laptop with realtor logo"),
                          ("pexels:b", "invoice and calculator")):
            ev.append({
                "candidate_id": cid, "beat": beat,
                "model": "llava", "decision": "APPROVE",
                "description": desc,
                "correspondence": "matches the beat",
                "relevance_score": 80,
                "image_sha256_sent": "a" * 64,
                "preview_sha256": "b" * 64})
        return {"approved_ids": ["pexels:a", "pexels:b"],
                "rejected_ids": [], "evidence": ev,
                "meta": {"http_calls": 1}}

    out = contact_sheet_vetting(candidates, provider, max_calls=1)
    assert out["approved_ids"]["hook"] == {"pexels:b"}
    assert "pexels:a" in out["rejected_ids"]["hook"]


def test_card_overlay_text_fits_band():
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (1920, 1080), (30, 30, 60)).save(
        buf, format="JPEG")
    out = render_graphic_overlay(
        buf.getvalue(), "WAY 1/7",
        "STEP BY STEP · EXAMPLE · COST · MISTAKE TO AVOID")
    img = Image.open(io.BytesIO(out))
    # Nada do card (amarelo/branco do texto) vazando a direita da
    # faixa: coluna logo apos band_x1 mantem o fundo.
    x = OVERLAY_BAND[2] + 30
    pixels = [img.getpixel((x, y)) for y in range(60, 290, 20)]
    assert all(b > r for r, g, b in pixels)


def test_thumbnail_text_fills_panel_legible_168(tmp_path):
    from PIL import Image
    from cloud_hub.opportunity_production import (
        OpportunityProduction, thumbnail_legibility)
    still = tmp_path / "still.jpg"
    Image.new("RGB", (1280, 720), (200, 30, 30)).save(still)
    producer = OpportunityProduction.__new__(OpportunityProduction)
    materialized = [{
        "beat": "hook", "kind": "video",
        "query": "person shocked invoice money",
        "local_asset_path": str(still),
        "selected_asset": {"source": "pexels",
                           "source_asset_id": "x1"}}]
    variant = producer._local_thumbnail_variant(
        "A", "STOP WASTING $$$", materialized, tmp_path,
        title="7 Ways", language_code="en")
    layout = variant["layout"]
    assert layout["text_overlaps_subject"] is False
    assert layout["text_occupancy"] >= 0.55
    assert max(layout["line_font_sizes"]) >= 140
    assert thumbnail_legibility(
        open(variant["path"], "rb").read())["pass"]
    with Image.open(variant["path"]) as img:
        r, g, b = img.getpixel((1100, 200))
        assert r > 150 and g < 90  # still intacto, sem texto


def test_review_negation_clause_and_blurred_background():
    # Negacao nao atravessa clausula; fundo desfocado (bokeh) de
    # pessoa legitima nao veta; palavra inteira (smokeless).
    assert vetting_description_blocked(
        "no visible logo, but blue smoke fills the frame")
    assert not vetting_description_blocked(
        "person at laptop, blurred background, no logo visible")
    assert not vetting_description_blocked(
        "smokeless office, dashboard on screen")
    assert vetting_description_blocked("blurred screen unreadable")


def test_review_rejected_global_across_beats():
    script = build_manual_script(
        title="t", brief={}, affiliate_configured=True)
    shots = build_shot_list(script)
    cand = {"source": "pexels", "source_asset_id": "logo1",
            "asset_type": "video", "tags_text": "weekly report "
            "dashboard screen", "license": "pexels",
            "download_url": "https://example.com/v.mp4",
            "width": 1920, "height": 1080}
    pool = {b: [dict(cand)] for b in
            {s["beat"] for s in shots}}
    selected, _ = select_shot_candidates(
        shots, pool, excluded_ids={"hook": {"pexels:logo1"}})
    assert all((s.get("selected_asset") or {}).get(
        "source_asset_id") != "logo1" for s in selected)
