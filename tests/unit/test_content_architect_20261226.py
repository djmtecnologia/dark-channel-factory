"""Arquiteto de Conteúdo (spec Derik 26/12 23:42)."""
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from cloud_hub.bofu_engine import load_affiliates_config
from cloud_hub.content_architect import (
    PILLARS, build_content_package, choose_pillar,
    validate_content_package)

CONFIG = load_affiliates_config(
    Path(__file__).resolve().parents[2] / "config" / "affiliates.json")


def _pkg(lang="EN-US", pilar="tutorial_pratico", **kw):
    return build_content_package(
        idioma_alvo=lang, pilar=pilar, ferramenta_foco="Make",
        tema_video="lead follow-up", config=CONFIG, **kw)


def test_pillar_rotation_50_30_20():
    counts = Counter(choose_pillar(i) for i in range(10))
    assert counts == {"tutorial_pratico": 5,
                      "comparativo_bofu": 3,
                      "sistema_completo": 2}


def test_all_locales_and_pillars_structure():
    for lang in ("EN-US", "ES", "FR", "DE"):
        for pilar in PILLARS:
            pkg = _pkg(lang, pilar)
            assert 1300 <= pkg["word_count"] <= 2200
            assert 8 * 60 <= pkg["estimated_duration_seconds"] <= 15 * 60
            beats = [s["beat"] for s in pkg["sections"]]
            assert beats[:2] == ["hook", "mapa_logico"]
            assert beats[-2:] == ["erros_otimizacao", "veredito_cta"]
            assert pkg["sections"][0]["timestamp"] == "00:00"
            assert pkg["sections"][1]["timestamp"] == "00:45"
            assert pkg["sections"][2]["timestamp"] == "01:30"
            assert "[TELA:" in pkg["roteiro"]
            assert "[CTA AFILIADO:" in pkg["roteiro"]
            assert len(pkg["seo"]["titles"]) == 3
            assert pkg["seo"]["thumbnail_concept"]["word_count"] <= 4
            assert pkg["asset_map"]["demo_real_required"] is True
            assert pkg["asset_map"]["fail_closed"] is True
            assert validate_content_package(pkg) == []
            assert pkg["publishes"] is False


def test_cultural_localization_not_literal():
    es = _pkg("ES")
    assert "WhatsApp" in es["roteiro"] and es["moeda"] == "EUR"
    fr = _pkg("FR")
    assert "Brevo" in fr["roteiro"] and "PME" in fr["roteiro"]
    de = _pkg("DE")
    assert "DSGVO" in de["roteiro"] and de["moeda"] == "EUR"
    en = _pkg("EN-US")
    assert en["moeda"] == "USD" and "payroll" in en["roteiro"]


def test_monetization_make_real_stack_pending_no_placeholder():
    pkg = _pkg(stack_presented=("brevo", "hubspot", "semrush",
                                "elevenlabs", "gamma", "reclaim"))
    assert pkg["affiliate"]["status"] == "configured"
    assert pkg["affiliate"]["url"] == (
        "https://www.make.com/en/register?pc=derikmoretti")
    # landing ChamaLead vem primeiro; afiliado logo depois
    assert pkg["description"].splitlines()[0].startswith("ChamaLead:")
    assert pkg["affiliate"]["url"] in pkg["description"]
    assert pkg["affiliate"]["url"] in pkg["pinned_comment"]
    assert "Affiliate disclosure" in pkg["pinned_comment"]
    for st in pkg["stack_status"].values():
        assert st["status"] in ("pending", "not_presented") \
            and st["url"] is None
    publishable = pkg["roteiro"] + pkg["description"] + \
        (pkg["pinned_comment"] or "")
    assert not re.search(r"SEU_LINK|\{link_", publishable)
    # Região sem link Make configurado: pending, sem link inventado.
    es = _pkg("ES")
    assert es["affiliate"]["status"] == "pending"
    # pinned agora traz só a landing (sem afiliado inventado)
    assert es["pinned_comment"] == "ChamaLead: https://chamalead.shop/us"
    assert "make.com/en/register" not in es["description"]


def test_price_only_with_source_date_region():
    bad = _pkg(price_evidence={"amount": "9", "source":
                               "https://www.make.com/pricing",
                               "checked_at": "2026-12-26",
                               "region": "BR"})
    assert "9 USD (https://www.make.com/pricing" not in bad["roteiro"]
    good = _pkg(price_evidence={"amount": "9", "source":
                                "https://www.make.com/pricing",
                                "checked_at": "2026-12-26",
                                "region": "en-US", "currency": "USD",
                                "period": "month"})
    assert "9 USD / month (https://www.make.com/pricing, " \
           "2026-12-26, en-US)" in good["roteiro"]




def test_review_no_repeated_long_sentences_or_false_compare_title():
    import re as _re
    from collections import Counter as _Counter
    for lang in ("EN-US", "ES", "FR", "DE"):
        for pilar in PILLARS:
            pkg = _pkg(lang, pilar)
            sentences = [x.strip().lower() for x in _re.split(
                r"[.!?]+", pkg["roteiro"]) if len(x) > 80]
            assert max(_Counter(sentences).values()) == 1
            if pilar != "comparativo_bofu":
                assert not any(" vs " in t for t in
                               pkg["seo"]["titles"])


def test_review_stack_link_only_if_named_in_script():
    cfg = {"products": {
        "make": {"name": "Make", "links": {
            "en-US": "https://www.make.com/en/register?pc=x"}},
        "gamma": {"name": "Gamma", "links": {
            "en-US": "https://gamma.app/?ref=x"}}}}
    pkg = build_content_package(
        idioma_alvo="EN-US", pilar="tutorial_pratico",
        ferramenta_foco="Make", tema_video="lead follow-up",
        config=cfg, stack_presented=("gamma",))
    assert pkg["stack_status"]["gamma"]["status"] == "not_presented"
    assert "gamma.app" not in pkg["description"]


def test_review_price_needs_currency_and_period():
    base = {"amount": "9", "source": "https://www.make.com/pricing",
            "checked_at": "2026-12-26", "region": "en-US"}
    assert "9 USD" not in _pkg(price_evidence=base)["roteiro"]
    wrong = {**base, "currency": "EUR", "period": "month"}
    assert "9 USD" not in _pkg(price_evidence=wrong)["roteiro"]
    good = {**base, "currency": "USD",
            "period": "month, billed annually"}
    assert "9 USD / month, billed annually" in \
        _pkg(price_evidence=good)["roteiro"]


if __name__ == "__main__":
    for name, fn in sorted(dict(globals()).items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
