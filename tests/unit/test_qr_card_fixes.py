from cloud_hub.manual_dynamic import (
    OVERLAY_BAND, affiliate_qr_label, correct_subtitle_text,
    merge_rescue_vetting, render_graphic_card)


def test_qr_label_localized_trial():
    assert affiliate_qr_label("en-US")["label"] == \
        "Try ChamaLead free for 30 days"
    assert "30 días" in affiliate_qr_label("es")["label"]
    assert "30 jours" in affiliate_qr_label("fr")["label"]
    assert "30 Tage" in affiliate_qr_label("de")["label"]
    assert "30 dias grátis" in affiliate_qr_label("pt-BR")["label"]


def test_subtitle_slash_us():
    assert correct_subtitle_text(
        "go to Chamalead.shop.slashus now") == \
        "go to chamalead.shop/us now"
    assert correct_subtitle_text(
        "camelat.shop slash us") == "chamalead.shop/us"
    # Prova 30/12: Whisper ouviu Chamalee.
    assert correct_subtitle_text(
        "go to Chamalee.shop.slashus now") == \
        "go to chamalead.shop/us now"
    # URL falada ES/FR/DE.
    assert correct_subtitle_text(
        "entra en chamalí punto shop barra us") == \
        "entra en chamalead.shop/us"
    assert correct_subtitle_text(
        "allez sur schamalead point shop slash us") == \
        "allez sur chamalead.shop/us"
    assert correct_subtitle_text(
        "geh auf tchamalead Punkt shop slash us") == \
        "geh auf chamalead.shop/us"
    # Marca solta nas variantes.
    assert correct_subtitle_text("Try Chamalee today") == \
        "Try ChamaLead today"
    assert correct_subtitle_text("prueba xamalead hoy") == \
        "prueba ChamaLead hoy"


def test_subtitle_i_form():
    assert correct_subtitle_text(
        "the customer arrives by I form, message or call",
        known_text="arrives, by form, message") == \
        "the customer arrives by form, message or call"
    assert correct_subtitle_text(
        "fill I form today", known_text="fill a form today") == \
        "fill a form today"
    # Verbo legitimo sem roteiro dizendo form: nao toca.
    assert correct_subtitle_text("I form a team") == "I form a team"


def test_overlay_band_inside_zoom_safe_area():
    assert OVERLAY_BAND[0] >= 360 and OVERLAY_BAND[2] <= 1560


def test_cards_render():
    assert render_graphic_card("LEAD > REPLY > CLOSE",
                               style="flow_diagram")
    assert render_graphic_card("CHAMALEAD.SHOP/US",
                               style="end_card")


def test_rescue_excluded_no_partial_when_needed_met():
    vetting = {"status": "ok", "approved_ids": {"way_1": {"a:1"}},
               "needed_by_beat": {"way_1": 1},
               "preapproved_by_beat": {}}
    excluded = merge_rescue_vetting(
        vetting, {"way_1": [{"source": "a",
                             "source_asset_id": "2"}]},
        lambda *a: {}, remaining_calls=1,
        needed_by_beat={"way_1": 1})
    assert excluded == ["a:2"]
    assert vetting["status"] == "ok"
