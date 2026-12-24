"""Prova60 23/12: afiliado flat, banner hook, card WAY, P&B."""
from __future__ import annotations

import hashlib
import io
import json
import os

from cloud_hub.manual_dynamic import (
    OVERLAY_BAND, build_manual_script, build_shot_list,
    candidate_rank_score, grayscale_penalty, hook_overlay_allowed,
    render_graphic_overlay, select_shot_candidates)
from cloud_hub.opportunity_engine import (
    OpportunityConfig, affiliate_fit_for)
from cloud_hub.opportunity_production import OpportunityProduction


def test_affiliate_flat_json_exact_from_proof(monkeypatch):
    raw = ('{"product":"Make","url":'
           '"https://www.make.com/en/register?pc=derikmoretti",'
           '"disclosure":"Affiliate link: I may earn a commission '
           'at no extra cost to you."}')
    monkeypatch.setenv("OPP_AFFILIATE_JSON", raw)
    fit = affiliate_fit_for("make_money", ["US", "GB", "CA"],
                            OpportunityConfig())
    assert fit["status"] == "product_configured"
    assert fit["product_name"] == "Make"
    assert fit["url"].startswith("https://www.make.com/")
    assert "commission" in fit["disclosure"]
    affiliate = {"url": fit["url"], "product_name": "Make",
                 "disclosure": fit["disclosure"]}
    desc = OpportunityProduction._description(
        "T", {"theme": "make_money"}, [], affiliate, "en")
    assert fit["url"] in desc and fit["disclosure"] in desc
    pinned = OpportunityProduction._pinned_comment(affiliate, "en")
    assert fit["url"] in pinned
    # QR quando a lib existe (writer injetado = lib presente).
    import tempfile
    from pathlib import Path
    prod = object.__new__(OpportunityProduction)
    prod._qr_writer = lambda url, target: (
        Path(target).write_bytes(b"png"), True)[1]
    with tempfile.TemporaryDirectory() as td:
        qr = prod._qr(affiliate, Path(td))
    assert qr["status"] == "generated"


def test_affiliate_aliases_and_invalid_reason(monkeypatch):
    monkeypatch.setenv("OPP_AFFILIATE_JSON", json.dumps(
        {"name": "Tool", "link": "https://example.com/?ref=x"}))
    fit = affiliate_fit_for("general", ["US"], OpportunityConfig())
    assert fit["status"] == "product_configured"
    monkeypatch.setenv("OPP_AFFILIATE_JSON", json.dumps(
        {"product": "Tool", "url": "http://example.com/"}))
    fit = affiliate_fit_for("general", ["US"], OpportunityConfig())
    assert fit["status"] != "product_configured"
    assert "https" in fit["invalid_reason"]
    monkeypatch.setenv("OPP_AFFILIATE_JSON", "{quebrado")
    fit = affiliate_fit_for("general", ["US"], OpportunityConfig())
    assert fit["invalid_reason"]


def test_hook_banner_only_first_7s_never_way():
    script = build_manual_script(title="t", brief={},
                                 affiliate_configured=True)
    shots = build_shot_list(script)
    burned = [s for s in shots if hook_overlay_allowed(s)]
    assert len(burned) == 3
    assert all(s["beat"] == "hook" and s["start_seconds"] < 7
               for s in burned)
    assert not any(s["on_screen_text"] == "7 WAYS - THE MANUAL"
                   for s in shots)
    assert not any(hook_overlay_allowed(s) for s in shots
                   if str(s["beat"]).startswith("way_"))


def test_way_card_inside_ken_burns_safe_area():
    from PIL import Image
    base = Image.new("RGB", (1920, 1080), (200, 30, 30))
    buf = io.BytesIO(); base.save(buf, format="JPEG")
    out = render_graphic_overlay(
        buf.getvalue(), "WAY 1/7",
        "STEP BY STEP · EXAMPLE · COST · MISTAKE TO AVOID")
    img = Image.open(io.BytesIO(out)).convert("RGB")
    x0, y0, x1, y1 = OVERLAY_BAND
    assert x0 >= 360 and x1 <= 1560  # centro visível zoom 1.6x
    # Nada do card fora da faixa segura (fundo vermelho intacto).
    for x in (10, 100, 300, 1650, 1900):
        r, g, b = img.getpixel((x, 170))
        assert r > 150 and g < 90, (x, r, g, b)
    # Texto presente dentro da faixa (pixels claros).
    crop = img.crop((x0, y0, x1, y1))
    assert any(r > 220 and g > 220 and b > 220
               for r, g, b in crop.getdata())


def _cand(i, tags):
    return {"source": "pexels", "source_asset_id": str(i),
            "asset_type": "video", "width": 1920, "height": 1080,
            "page_url": f"https://www.pexels.com/video/x-{i}/",
            "download_url": f"https://videos.pexels.com/{i}.mp4",
            "license": "pexels_license", "tags_text": tags,
            "sha256": hashlib.sha256(str(i).encode()).hexdigest()}


def test_grayscale_penalized_but_not_vetoed():
    shot = {"index": 1, "beat": "way_1", "way_number": 1,
            "kind": "licensed",
            "query": "weekly report dashboard laptop"}
    color = _cand(1, "weekly report dashboard laptop color")
    bw = _cand(2, "weekly report dashboard laptop "
                  "black and white grayscale")
    assert grayscale_penalty(bw) > 0
    assert candidate_rank_score(color, shot) > \
        candidate_rank_score(bw, shot)
    selected, missing = select_shot_candidates(
        [shot], {"way_1": [bw, color]})
    assert selected[0]["selected_asset"]["source_asset_id"] == "1"
    # Única opção P&B continua selecionável (sem veto).
    selected, missing = select_shot_candidates(
        [shot], {"way_1": [bw]})
    assert not missing
    assert selected[0]["selected_asset"]["source_asset_id"] == "2"


def test_review54_whiteboard_not_grayscale_and_mixed_config(monkeypatch):
    assert grayscale_penalty(
        {"tags_text": "black whiteboard planning"}) == 0.0
    assert grayscale_penalty(
        {"tags_text": "black-and-white photo"}) > 0
    # category solta + entradas por pais nao vira config plana.
    monkeypatch.setenv("OPP_AFFILIATE_JSON", json.dumps(
        {"category": "x",
         "US": {"product": "A", "url": "https://a.example/"}}))
    fit = affiliate_fit_for("general", ["US"], OpportunityConfig())
    assert fit["status"] == "product_configured"
    # disclosure sem segundo destino embutido.
    monkeypatch.setenv("OPP_AFFILIATE_JSON", json.dumps(
        {"product": "A", "url": "https://a.example/",
         "disclosure": "Affiliate link https://evil.example/"}))
    fit = affiliate_fit_for("general", ["US"], OpportunityConfig())
    assert "evil" not in (fit["disclosure"] or "")
    desc = OpportunityProduction._description(
        "T", {}, [], {"url": fit["url"], "product_name": "A",
                      "disclosure": "English disclosure"}, "de")
    assert "English disclosure" not in desc
