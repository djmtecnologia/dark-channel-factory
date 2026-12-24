"""Direção editorial 24/12: valor + retenção + afiliado honesto."""
from __future__ import annotations

import copy

from cloud_hub.manual_dynamic import (
    build_manual_script, validate_manual_script)


def _script(affiliate=True, product="Make"):
    return build_manual_script(
        title="7 Ways", brief={"theme": "make_money"},
        affiliate_configured=affiliate, affiliate_product=product)


def test_template_editorial_valido_com_e_sem_afiliado():
    for affiliate in (True, False):
        script = _script(affiliate)
        assert validate_manual_script(
            script, affiliate_configured=affiliate) == []


def test_hook_promete_valor_e_ways_tem_hoje_e_loop():
    script = _script()
    hook = script["scenes"][0]["narration"].lower()
    assert "by the end" in hook and "checklist" in hook
    for scene in script["scenes"][1:8]:
        low = scene["narration"].lower()
        assert "today" in low
        assert ("way " in low.split("today")[-1]
                or "checklist" in low)


def test_demo_afiliado_uma_maneira_completa():
    script = _script()
    way4 = script["scenes"][4]["narration"]
    for marker in ("Make", "Before:", "After:", "worth it",
                   "Skip it", "Cost compared", "Objection",
                   "pinned comment", "QR code", "affiliate link",
                   "commission", "no extra cost"):
        assert marker in way4, marker
    # demo só na way_4, não espalhada como anúncio
    others = " ".join(s["narration"] for s in script["scenes"]
                      if s["section"] not in ("way_4", "cta_affiliate"))
    assert "Make" not in others


def test_final_proximo_video_e_pergunta_sem_url_inventada():
    cta = _script()["scenes"][-1]["narration"]
    assert "Next video on this channel:" in cta
    assert "comments" in cta and "?" in cta
    assert "http" not in cta


def test_validador_reprova_sem_valor_cta_e_com_hype():
    base = _script()
    sem_loop = copy.deepcopy(base)
    sem_loop["scenes"][1]["narration"] = sem_loop["scenes"][1][
        "narration"].replace("Way two fixes that.", "Done.")
    assert any("loop" in r for r in validate_manual_script(
        sem_loop, affiliate_configured=True))
    sem_demo = copy.deepcopy(base)
    sem_demo["scenes"][4]["narration"] = sem_demo["scenes"][4][
        "narration"].replace("Skip it", "Consider it")
    assert any("não vale" in r for r in validate_manual_script(
        sem_demo, affiliate_configured=True))
    hype = copy.deepcopy(base)
    hype["scenes"][2]["narration"] += (
        " This is guaranteed income, get rich with this secret trick.")
    assert any("promessa proibida" in r
               for r in validate_manual_script(
                   hype, affiliate_configured=True))
    sem_next = copy.deepcopy(base)
    sem_next["scenes"][-1]["narration"] = sem_next["scenes"][-1][
        "narration"].replace("Next video on this channel:",
                             "Someday:")
    assert any("próximo vídeo" in r for r in validate_manual_script(
        sem_next, affiliate_configured=True))


def test_review55_hype_negation_scoped_and_product_stale():
    hype = _script()
    hype["scenes"][2]["narration"] += (
        " This is not guaranteed income. Later: guaranteed "
        "income for everyone.")
    assert any("promessa proibida" in r for r in
               validate_manual_script(hype, affiliate_configured=True))
    ok = _script()
    ok["scenes"][2]["narration"] += " This is not guaranteed income."
    assert validate_manual_script(
        ok, affiliate_configured=True,
        affiliate_product="Make") == []
    # cache com produto velho nao passa p/ produto novo
    assert any("produto configurado" in r for r in
               validate_manual_script(
                   _script(), affiliate_configured=True,
                   affiliate_product="OtherTool"))


def test_review55_qr_only_when_available_and_unicode_product():
    no_qr = build_manual_script(
        title="7 Ways", brief={}, affiliate_configured=True,
        affiliate_product="Müller Tool", qr_available=False)
    text = " ".join(s["narration"] for s in no_qr["scenes"])
    assert "QR code" not in text and "Müller" in text
    assert validate_manual_script(
        no_qr, affiliate_configured=True,
        affiliate_product="Müller Tool", qr_available=False) == []
    topic = build_manual_script(
        title="7 Ways", brief={}, affiliate_configured=True,
        affiliate_product="Make",
        next_video_topic="guaranteed income secrets")
    assert "guaranteed" not in topic["scenes"][-1]["narration"]
