"""CTA landing ChamaLead (Derik 28/12): descrição/pinned/CTA
narrada localizada apontam p/ https://chamalead.shop/us antes do
afiliado; QR final configurável OPP_QR_TARGET sem quebrar afiliado."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from cloud_hub.bofu_engine import load_affiliates_config
from cloud_hub.content_architect import (
    CHAMALEAD_LANDING_URL, build_content_package)

CONFIG = load_affiliates_config(
    Path(__file__).resolve().parents[2] / "config" / "affiliates.json")
LANDING = "https://chamalead.shop/us"


def _pkg(lang="EN-US"):
    return build_content_package(
        idioma_alvo=lang, pilar="tutorial_pratico",
        ferramenta_foco="Make", tema_video="lead follow-up",
        config=CONFIG)


def test_landing_first_description_and_pinned_all_locales():
    assert CHAMALEAD_LANDING_URL == LANDING
    for lang in ("EN-US", "ES", "FR", "DE"):
        pkg = _pkg(lang)
        assert pkg["description"].splitlines()[0] == \
            f"ChamaLead: {LANDING}"
        assert pkg["pinned_comment"].startswith(
            f"ChamaLead: {LANDING}")
        assert pkg["chamalead_landing"]["url"] == LANDING
        # CTA narrada localizada menciona ChamaLead + descrição
        cta = pkg["sections"][-1]["narration"]
        assert "ChamaLead" in cta


def test_affiliate_and_disclosure_kept_after_landing():
    pkg = _pkg("EN-US")  # Make en-US configurado
    assert pkg["affiliate"]["status"] == "configured"
    assert pkg["description"].index(LANDING) < \
        pkg["description"].index(pkg["affiliate"]["url"])
    assert pkg["pinned_comment"].index(LANDING) < \
        pkg["pinned_comment"].index(pkg["affiliate"]["url"])
    # disclosure continua presente
    assert len(pkg["pinned_comment"]) > len(LANDING) + 20


def test_qr_target_configurable_default_affiliate(tmp_path=None):
    import tempfile
    try:
        from cloud_hub.opportunity_production import (
            OpportunityProduction)
    except ModuleNotFoundError:
        return  # deps (sqlalchemy) só no PC/CI completo
    seen = {}

    def writer(url, target):
        seen["url"] = url
        return True

    prod = OpportunityProduction.__new__(OpportunityProduction)
    prod._qr_writer = writer
    aff = {"url": "https://www.make.com/en/register?pc=x"}
    with tempfile.TemporaryDirectory() as d:
        os.environ.pop("OPP_QR_TARGET", None)
        r = prod._qr(aff, Path(d))
        assert r["target"] == "affiliate"
        assert seen["url"] == aff["url"]
        os.environ["OPP_QR_TARGET"] = "landing"
        try:
            r = prod._qr(aff, Path(d))
            assert r["target"] == "landing"
            assert seen["url"] == LANDING
            # landing gera QR mesmo sem afiliado configurado
            r = prod._qr({}, Path(d))
            assert r["status"] == "generated"
            assert seen["url"] == LANDING
        finally:
            os.environ.pop("OPP_QR_TARGET", None)
