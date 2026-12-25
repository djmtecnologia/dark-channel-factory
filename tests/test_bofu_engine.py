"""BoFu multi-região: placeholders, apresentado, CTA 4 idiomas, sem publish."""
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from cloud_hub.bofu_engine import (  # noqa: E402
    build_bofu_plan, load_affiliates_config, publish_plan,
    resolve_affiliate, validate_affiliate_link)

ROOT = pathlib.Path(__file__).resolve().parents[1]
CONFIG = load_affiliates_config(ROOT / "config" / "affiliates.json")
PRODUCTS = [{"key": "semrush", "name": "Semrush"},
            {"key": "make", "name": "Make"}]


def test_placeholder_refused_all_regions():
    for region in ("en-US", "es-ES", "fr-FR", "de-DE"):
        r = resolve_affiliate(CONFIG, "semrush", region,
                              ["semrush", "make"])
        assert r["status"] == "pending" and r["url"] is None, r
    assert validate_affiliate_link("https://SEU_LINK_US")
    assert validate_affiliate_link("http://make.com/x")
    assert validate_affiliate_link(
        "https://www.make.com/en/register?pc=derikmoretti") is None


def test_link_only_presented_product():
    r = resolve_affiliate(CONFIG, "make", "en-US", ["semrush"])
    assert r["status"] == "not_presented" and r["url"] is None
    plan = build_bofu_plan(format="comparison", region="en-US",
                           products=PRODUCTS, config=CONFIG,
                           affiliate_product="make", qr_available=True)
    assert plan["script"]["affiliate"]["status"] == "configured"
    assert "pc=derikmoretti" in plan["description"]
    assert "pc=derikmoretti" in plan["pinned_comment"]
    assert "SEU_LINK" not in plan["description"]


def test_cta_four_languages_and_pending_no_link():
    markers = {"en-US": "pinned comment", "es-ES": "comentario fijado",
               "fr-FR": "commentaire épinglé",
               "de-DE": "angepinnten"}
    for region, marker in markers.items():
        plan = build_bofu_plan(format="review", region=region,
                               products=[PRODUCTS[1]], config=CONFIG,
                               affiliate_product="make")
        text = " ".join(b["narration"]
                        for b in plan["script"]["beats"])
        if region == "en-US":
            assert marker in text
            assert plan["pinned_comment"]
        else:  # make só tem link US; demais pending, sem link inventado
            assert plan["script"]["affiliate"]["status"] == "pending"
            assert plan["pinned_comment"] is None
            assert "SEU_LINK" not in plan["description"]
        assert plan["script"]["currency"] == (
            "USD" if region == "en-US" else "EUR")


def test_no_publish_dry_run_blockers():
    plan = build_bofu_plan(format="alternative", region="de-DE",
                           products=PRODUCTS, config=CONFIG,
                           affiliate_product="semrush")
    pub = plan["publish_plan"]
    assert pub["executes"] is False and pub["publishes"] is False
    assert pub["upload_enabled"] is False and pub["blockers"]
    # Mesmo autorizado no papel, esta entrega não executa.
    script = plan["script"]
    pub2 = publish_plan(script, explicit_authorization=True,
                        proof_approved=True, vetting_status="ok")
    assert pub2["executes"] is False


def test_price_only_with_evidence():
    products = [{"key": "make", "name": "Make",
                 "price_evidence": {"amount": "999",
                                    "source": "", "checked_at": ""}}]
    plan = build_bofu_plan(format="review", region="en-US",
                           products=products, config=CONFIG,
                           affiliate_product="make")
    text = " ".join(b["narration"] for b in plan["script"]["beats"])
    assert "999" not in text
    assert "Check the current price" in text


def test_cta_narrated_all_four_languages_valid_links():
    import copy
    cfg = copy.deepcopy(CONFIG)
    for region in ("en-US", "es-ES", "fr-FR", "de-DE"):
        cfg["products"]["make"]["links"][region] = \
            "https://www.make.com/en/register?pc=derikmoretti"
    markers = {"en-US": "pinned comment", "es-ES": "comentario fijado",
               "fr-FR": "commentaire épinglé", "de-DE": "angepinnten"}
    for region, marker in markers.items():
        plan = build_bofu_plan(format="review", region=region,
                               products=[PRODUCTS[1]], config=cfg,
                               affiliate_product="make")
        cta = [b for b in plan["script"]["beats"]
               if b["beat"] == "cta_affiliate"][0]
        assert cta["scene"] == "dedicated_cta"
        assert marker in cta["narration"], (region, cta)
        assert plan["pinned_comment"]


if __name__ == "__main__":
    for name, fn in sorted(dict(globals()).items()):
        if name.startswith("test_"):
            fn(); print("ok", name)
    print("bofu tests passed")

def test_review_price_date_qr_localized_placeholder_variants():
    assert validate_affiliate_link("https://seu-link.com/x")
    assert validate_affiliate_link("https://localhost/x")
    for checked in ("9999-99-99", "2999-01-01"):
        plan = build_bofu_plan(
            format="review", region="es-ES", products=[{
                "key": "make", "name": "Make",
                "price_evidence": {"amount": "10", "source": "site",
                                   "checked_at": checked}}],
            config=CONFIG, affiliate_product="make", qr_available=True)
        text = " ".join(b["narration"] for b in plan["script"]["beats"])
        assert "10 (EUR" not in text
    cfg = __import__("copy").deepcopy(CONFIG)
    cfg["products"]["make"]["links"]["es-ES"] = "https://make.com/x"
    plan = build_bofu_plan(format="review", region="es-ES",
                           products=[PRODUCTS[1]], config=cfg,
                           affiliate_product="make", qr_available=True)
    text = " ".join(b["narration"] for b in plan["script"]["beats"])
    assert "Código QR en pantalla" in text
    assert "QR code on screen" not in text
    assert plan["script"]["title"].startswith("reseña de")
