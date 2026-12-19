"""Prova60 2026-12-19: data local, legenda, thumb, blocklist."""
from datetime import datetime, timezone

from cloud_hub.manual_dynamic import (
    OVERLAY_BAND, SUBTITLE_ZONE_TOP, blocked_candidate_reason)


def test_pilot_folder_today_sao_paulo_not_utc_tomorrow():
    from cloud_hub.manual_dynamic import output_date_folder
    # 2026-12-20 01:30 UTC = 2026-12-19 22:30 em Sao Paulo.
    now = datetime(2026, 12, 20, 1, 30, tzinfo=timezone.utc)
    assert output_date_folder({}, is_pilot=True, now=now) == "19-12-2026"
    assert output_date_folder(
        {"proof_seconds": 60}, now=now) == "19-12-2026"
    # Legado sem agendamento mantem amanha local.
    assert output_date_folder({}, now=now) == "20-12-2026"
    # scheduled_at UTC converte p/ Sao Paulo.
    assert output_date_folder(
        {"scheduled_at": "2026-12-20T01:30:00Z"},
        is_pilot=True, now=now) == "19-12-2026"


def test_long_subtitle_margin_lower_without_cutting():
    src = open("desktop_node.py", encoding="utf-8").read()
    assert "LONG_SUBTITLE_MARGIN_V = 30" in src
    assert "MarginV=50" not in src
    assert src.count("MarginV={LONG_SUBTITLE_MARGIN_V}") == 4


def test_overlay_band_above_subtitle_zone():
    assert OVERLAY_BAND[3] < SUBTITLE_ZONE_TOP


def test_blocklist_logo_cad_library_icon():
    for tags in ("realtor.com logo laptop screen",
                 "cad software 3d modeling screen",
                 "young man reading book library",
                 "animated shopping cart icon laptop"):
        assert blocked_candidate_reason({"tags_text": tags}), tags
    assert blocked_candidate_reason(
        {"tags_text": "weekly report dashboard chart screen"}) is None
    assert blocked_candidate_reason(
        {"tags_text": "automation workflow dashboard"}) is None


def test_thumbnail_text_never_overlaps_subject(tmp_path):
    from PIL import Image
    from cloud_hub.opportunity_production import (
        THUMB_TEXT_ZONE_W, OpportunityProduction)
    still = tmp_path / "still.jpg"
    Image.new("RGB", (1280, 720), (200, 30, 30)).save(still)
    producer = OpportunityProduction.__new__(OpportunityProduction)
    materialized = [{
        "beat": "hook", "kind": "video",
        "query": "person invoice money",
        "local_asset_path": str(still),
        "selected_asset": {"source": "pexels",
                           "source_asset_id": "x1"}}]
    variant = producer._local_thumbnail_variant(
        "A", "STOP WASTING $$$", materialized, tmp_path,
        title="7 Ways", language_code="en")
    layout = variant["layout"]
    assert layout["text_overlaps_subject"] is False
    assert layout["text_zone"][2] == THUMB_TEXT_ZONE_W
    assert layout["subject_zone"][0] == THUMB_TEXT_ZONE_W
    with Image.open(variant["path"]) as img:
        # Painel direito mantem o still (vermelho), sem texto por cima.
        r, g, b = img.getpixel((1100, 360))
        assert r > 150 and g < 90


def test_vetting_picks_orders_by_computed_relevance():
    # Pool nao carrega relevance_score: ordenar pelo campo ausente
    # mantinha os 6 primeiros da busca, nao os mais relevantes.
    from cloud_hub.opportunity_production import vetting_picks
    generic = [{"preview_url": f"https://x/{i}.jpg",
                "tags_text": "person phone street city"}
               for i in range(6)]
    relevant = {"preview_url": "https://x/r.jpg",
                "tags_text": "weekly report dashboard chart screen"}
    picks = vetting_picks(generic + [relevant], "way_1",
                          lambda url: True, limit=6)
    assert picks[0] is relevant
    assert len(picks) == 6


def test_layout_claim_only_for_local_split_variant():
    src = open("cloud_hub/opportunity_production.py",
               encoding="utf-8").read()
    # So a variante local dividida declara sem sobreposicao;
    # cache/OpenRouter declaram layout nao verificado.
    assert src.count('"text_overlaps_subject": False') == 1
    assert src.count('"text_overlaps_subject": None') == 2
    assert "image.paste(layer, (0, 70), layer)" in src
