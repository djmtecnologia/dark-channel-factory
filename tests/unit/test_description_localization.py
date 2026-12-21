"""Descrição/capítulos/disclosure no idioma do perfil (en/de/es/fr/pt).

Falha real da bateria: perfis DE/ES/FR recebiam descrição, capítulos
e disclosure sempre em inglês, e o primeiro capítulo saía "0:00"
em vez de "00:00". Zero rede/quota: cenas sintéticas em memória.
"""
from __future__ import annotations

import re

import pytest

from cloud_hub.manual_dynamic import build_manual_script
from cloud_hub.opportunity_production import (
    OpportunityProduction, _timestamp)

AFFILIATE = {"url": "https://example.invalid/make",
             "product_name": "Make"}


def _desc(language_code, affiliate=AFFILIATE):
    script = build_manual_script(
        title="t", brief={"theme": "make_money"},
        affiliate_configured=True)
    return OpportunityProduction._description(
        "7 Ways", {"theme": "make_money"}, script["scenes"],
        affiliate, language_code=language_code)


def _chapters(desc):
    return [line for line in desc.splitlines()
            if re.match(r"^\d{2}:\d{2} ", line)]


def test_timestamp_zero_padded():
    assert _timestamp(0) == "00:00"
    assert _timestamp(9) == "00:09"
    assert _timestamp(65) == "01:05"
    assert _timestamp(600) == "10:00"
    assert _timestamp(4500) == "75:00"


@pytest.mark.parametrize("language_code,markers,english_leftovers", [
    ("en-US",
     ["A practical manual for", "No income promise.",
      "Disclosure: this video was produced with AI assistance.",
      "Chapters:", "Way 1:", "Way 7:",
      "Checklist: apply it today", "Tool mentioned: Make",
      "Affiliate disclosure"],
     []),
    ("de-DE",
     ["Ein praktisches Handbuch", "Geld verdienen mit KI",
      "Kein Einkommensversprechen.", "Offenlegung: Dieses Video",
      "Kapitel:", "Weg 1:", "Weg 7:",
      "Checkliste: heute anwenden", "Erwähntes Tool: Make",
      "Affiliate-Offenlegung"],
     ["Chapters:", "Way 1:", "Affiliate disclosure",
      "No income promise"]),
    ("es-ES",
     ["Un manual práctico", "ganar dinero con IA",
      "Sin promesas de ingresos.", "Divulgación: este vídeo",
      "Capítulos:", "Manera 1:", "Manera 7:",
      "Lista de verificación: aplícala hoy",
      "Herramienta mencionada: Make",
      "Divulgación de afiliado"],
     ["Chapters:", "Way 1:", "Affiliate disclosure",
      "No income promise"]),
    ("fr-FR",
     ["Un manuel pratique", "gagner de l'argent avec l'IA",
      "Aucune promesse de revenu.", "Divulgation : cette vidéo",
      "Chapitres :", "Façon 1:", "Façon 7:",
      "Checklist : à appliquer aujourd'hui",
      "Outil mentionné : Make",
      "Divulgation d'affiliation"],
     ["Chapters:", "Way 1:", "Affiliate disclosure",
      "No income promise"]),
    ("pt-BR",
     ["Um manual prático", "ganhar dinheiro com IA",
      "Sem promessa de renda.", "Divulgação: este vídeo",
      "Capítulos:", "Maneira 1:", "Maneira 7:",
      "Checklist: aplique hoje", "Ferramenta mencionada: Make",
      "Divulgação de afiliado"],
     ["Chapters:", "Way 1:", "Affiliate disclosure",
      "No income promise"]),
])
def test_description_localized_by_profile_language(
        language_code, markers, english_leftovers):
    desc = _desc(language_code)
    for marker in markers:
        assert marker in desc, (language_code, marker)
    for leftover in english_leftovers:
        assert leftover not in desc, (language_code, leftover)
    chapters = _chapters(desc)
    assert len(chapters) == 10
    assert chapters[0].startswith("00:00 ")
    assert not any(line.startswith("0:00 ") for line in chapters)


def test_description_comment_question_localized_without_affiliate():
    assert "Welche Kosten" in _desc("de", affiliate={})
    assert "¿Qué coste" in _desc("es", affiliate={})
    assert "Quel coût" in _desc("fr", affiliate={})
    assert "Qual custo" in _desc("pt", affiliate={})
    assert "Which cost surprised" in _desc("en", affiliate={})


def test_description_unknown_language_falls_back_to_english():
    desc = _desc("xx-YY")
    assert "Chapters:" in desc
    assert "Affiliate disclosure" in desc
    assert _chapters(desc)[0].startswith("00:00 ")


@pytest.mark.parametrize("lang,marker", [
    ("en", "affiliate link"), ("de", "Affiliate-Link"),
    ("es", "enlace de afiliado"), ("fr", "lien d'affiliation"),
    ("pt", "link de afiliado"), ("xx", "affiliate link")])
def test_pinned_comment_localized(lang, marker):
    # Review PR #47: pinned continuava em inglês p/ DE/ES/FR/PT.
    pinned = OpportunityProduction._pinned_comment(
        AFFILIATE, language_code=lang)
    assert marker in pinned
    assert AFFILIATE["url"] in pinned
    assert OpportunityProduction._pinned_comment(
        {}, language_code=lang) is None
