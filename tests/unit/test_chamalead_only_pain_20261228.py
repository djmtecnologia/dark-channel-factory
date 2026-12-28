"""Derik 28/12: dor de mercado -> ChamaLead, sem Make.com.

Unico destino chamalead.shop/us; afiliado desligado por padrao;
QR padrao landing; demo fail-closed = telas ChamaLead Web.
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from cloud_hub.content_architect import (
    PAIN_THEMES, PILLARS, build_content_package)
from cloud_hub.demo_contract import expected_demo_steps
from cloud_hub.manual_dynamic import (
    CHAMALEAD_BLUEPRINT, build_architect_script,
    validate_architect_script)

LANDING = "https://chamalead.shop/us"


def test_all_locales_pain_to_chamalead_no_make():
    for lang in ("EN-US", "ES", "FR", "DE"):
        for pilar in PILLARS:
            pkg = build_content_package(
                idioma_alvo=lang, pilar=pilar,
                ferramenta_foco="Make",  # legado nunca entra
                tema_video=PAIN_THEMES[lang][0],
                config={"products": {}})
            assert pkg["ferramenta_foco"] == "ChamaLead"
            assert pkg["affiliate"]["status"] == "disabled"
            text = (pkg["roteiro"] + pkg["description"] +
                    pkg["pinned_comment"]).lower()
            assert "make.com" not in text
            assert LANDING in text
            assert pkg["pinned_comment"] == f"ChamaLead: {LANDING}"
            assert pkg["asset_map"]["tool"] == "ChamaLead"
            assert all(
                a["source"] in ("own_recording_chamalead_web",
                                "generated_diagram")
                for a in pkg["asset_map"]["assets"])


def test_demo_steps_are_chamalead_web_not_make():
    steps = expected_demo_steps("ChamaLead")
    assert steps and steps[-1] == "cta_chamalead_shop_us_qr"
    assert expected_demo_steps("Make") == []
    assert [b["demo_step"] for b in CHAMALEAD_BLUEPRINT] == steps


def test_architect_script_validates_without_make():
    pkg = build_content_package(
        idioma_alvo="EN-US", pilar="dor_mercado",
        ferramenta_foco="ChamaLead",
        tema_video=PAIN_THEMES["EN-US"][1],
        config={"products": {}})
    script = build_architect_script(pkg, language_code="en-US")
    assert validate_architect_script(script) == []
    assert "make.com" not in str(script).lower()
    assert "chamalead.shop/us" in str(script).lower()


def test_affiliate_and_qr_defaults_in_production():
    try:
        from cloud_hub.opportunity_production import (
            OpportunityProduction)
    except ModuleNotFoundError:
        return  # deps completas so no PC/CI
    os.environ.pop("OPP_AFFILIATE_ENABLED", None)
    os.environ.pop("OPP_QR_TARGET", None)
    prod = OpportunityProduction.__new__(OpportunityProduction)
    aff = prod._affiliate({"theme": "general"},
                          type("P", (), {"target_countries": ["US"]})())
    assert aff["status"] == "affiliate_disabled"
    assert aff["url"] is None
    seen = {}
    prod._qr_writer = lambda url, target: seen.update(url=url) or True
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        r = prod._qr({"url": "https://example.invalid/x"}, Path(d))
    assert r["target"] == "landing" and seen["url"] == LANDING




def test_review_stack_link_needs_explicit_affiliate():
    cfg = {"products": {"gamma": {
        "name": "Gamma",
        "links": {"en-US": "https://gamma.app/?ref=x"}}}}
    pkg = build_content_package(
        idioma_alvo="EN-US", pilar="dor_mercado",
        ferramenta_foco="ChamaLead",
        tema_video=PAIN_THEMES["EN-US"][0], config=cfg,
        stack_presented=("gamma",))
    assert "gamma.app" not in pkg["description"]
    assert pkg["stack_status"]["gamma"]["status"] == "disabled"
    # Titulo nao duplica na descricao sem afiliado.
    lines = pkg["description"].splitlines()
    assert lines[1] != lines[2]


def test_review_theme_with_make_verb_is_kept():
    pkg = build_content_package(
        idioma_alvo="EN-US", pilar="dor_mercado",
        ferramenta_foco="ChamaLead",
        tema_video="how to make follow-up automatic",
        config={"products": {}})
    assert pkg["tema_video"] == "how to make follow-up automatic"
    pkg2 = build_content_package(
        idioma_alvo="EN-US", pilar="dor_mercado",
        ferramenta_foco="ChamaLead",
        tema_video="Make.com tutorial",
        config={"products": {}})
    assert pkg2["tema_video"] == PAIN_THEMES["EN-US"][0]




def test_proof_without_affiliate_env_defaults_chamalead():
    # Regressao prova 28/12: afiliado desligado/sem env bloqueou
    # com missing_demo ferramenta None.
    import json, tempfile
    from cloud_hub.playbook_integration import (
        demo_gate, derive_demo_tool)
    assert derive_demo_tool(
        {"status": "affiliate_disabled", "product_name": None},
        {}, {}) == "ChamaLead"
    assert derive_demo_tool(None, None, None) == "ChamaLead"
    assert derive_demo_tool(
        {"product_name": "Chamalead"}, {}, {}) == "ChamaLead"
    with tempfile.TemporaryDirectory() as d:
        report = demo_gate(
            [{"index": 1, "section": "way_4", "way_number": 4,
              "kind": "demo"}], "", Path(d), proof_seconds=60)
        assert report["tool"] == "ChamaLead"
        assert not report["ok"]  # asset realmente ausente
        req = json.loads(
            (Path(d) / "demo-request.json").read_text())
        assert req["tool"] == "ChamaLead"
        assert req["expected_demo_steps"] == expected_demo_steps(
            "ChamaLead")
        assert "--tool ChamaLead" in req["register_command"]
        assert "register_demo_assets" in req["register_command"]
        md = (Path(d) / "demo-request.md").read_text()
        assert "Ferramenta: ChamaLead" in md
        assert "cta_chamalead_shop_us_qr" in md


def test_title_capitalization():
    pkg = build_content_package(
        idioma_alvo="EN-US", pilar="dor_mercado",
        ferramenta_foco="ChamaLead",
        tema_video=PAIN_THEMES["EN-US"][0],
        config={"products": {}})
    assert pkg["seo"]["titles"][0].startswith(
        "Leads that never get a reply Is Costing")

def test_review82_bofu_no_fabricated_affiliate_and_legacy_make():
    from cloud_hub.playbook_integration import (
        _bofu_report, demo_gate, derive_demo_tool)
    from datetime import datetime, timezone
    now = datetime(2026, 12, 28, tzinfo=timezone.utc)
    # Padrao ChamaLead e da demo: BoFu sem afiliado explicito
    # continua affiliate_pending, sem produto fabricado.
    rep = _bofu_report({"status": "affiliate_disabled"}, None,
                       "en", now)
    assert rep["status"] == "affiliate_pending"
    rep = _bofu_report({}, None, "en", now)
    assert rep["status"] == "affiliate_pending"
    # Legado Make na oportunidade nao volta como demo.
    assert derive_demo_tool(
        None, {"product_name": "Make"}, {}) == "ChamaLead"
    assert derive_demo_tool(
        {"product_name": "make.com"}, {}, {}) == "ChamaLead"
    # Ferramenta explicita nao-ChamaLead: request nao fala em
    # telas ChamaLead.
    import json, tempfile
    with tempfile.TemporaryDirectory() as d:
        demo_gate([{"index": 1, "section": "way_4",
                    "way_number": 4, "kind": "demo"}],
                  "Gamma", Path(d), proof_seconds=60)
        req = json.loads(
            (Path(d) / "demo-request.json").read_text())
        assert req["tool"] == "Gamma"
        assert "ChamaLead" not in req["screens"]
        md = (Path(d) / "demo-request.md").read_text()
        assert "telas ChamaLead" not in md


def test_review82_title_theme_mid_sentence_not_capitalized():
    for pilar in PILLARS:
        pkg = build_content_package(
            idioma_alvo="EN-US", pilar=pilar,
            ferramenta_foco="ChamaLead",
            tema_video=PAIN_THEMES["EN-US"][0],
            config={"products": {}})
        for title in pkg["seo"]["titles"]:
            assert "Automate Leads" not in title
            assert "Doing Leads" not in title


if __name__ == "__main__":
    for name, fn in sorted(dict(globals()).items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)