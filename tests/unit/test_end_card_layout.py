"""End-card sem sobreposicao (prova 30/12: WHICH WAY FIRST?
sobre a URL/rotulo do QR). Zonas do card nao podem cruzar as
faixas reservadas ao overlay desktop (QR + logo/trial/URL)
nem a zona da legenda."""
from cloud_hub.manual_dynamic import END_CARD_ZONES, render_graphic_card


def _overlaps(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def test_end_card_zones_nao_sobrepoem():
    reserved = [END_CARD_ZONES[k]
                for k in ("qr", "qr_label", "subtitle")]
    for name in ("title", "question", "url"):
        for zone in reserved:
            assert not _overlaps(END_CARD_ZONES[name], zone), name
    # Titulo, pergunta e URL tambem nao se cruzam.
    drawn = [END_CARD_ZONES[k] for k in ("title", "question", "url")]
    for i, a in enumerate(drawn):
        for b in drawn[i + 1:]:
            assert not _overlaps(a, b)


def test_end_card_renderiza_com_pergunta():
    assert render_graphic_card(
        "CHAMALEAD.SHOP/US", subtitle="WHICH WAY FIRST?",
        style="end_card")
