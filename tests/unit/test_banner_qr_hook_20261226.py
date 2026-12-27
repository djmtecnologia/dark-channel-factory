"""Prova 26/12 21:26: banner Pipa, QR cedo, hook quebrado."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from cloud_hub.demo_contract import demo_crop_top_ratio
from cloud_hub.manual_dynamic import (
    affiliate_qr_windows, build_manual_script,
    validate_manual_script)


def test_crop_default_remove_barra():
    assert demo_crop_top_ratio({"demo_kind": "workflow"}) == 0.12
    src = open("cloud_hub/opportunity_production.py",
               encoding="utf-8").read()
    # crop nao pode se perder na materializacao
    assert src.count('"crop_top_ratio",') >= 2
    desk = open("desktop_node.py", encoding="utf-8").read()
    assert "_dcrop = 0.12" in desk  # fallback demo sem ratio


def test_qr_so_cta_final_depois_da_demo():
    proof = [{"duration_seconds": 45, "section": "way_1"},
             {"duration_seconds": 6, "section": "way_4",
              "proof_demo_excerpt": True,
              "selected_asset": {"source": "demo_real"}}]
    assert affiliate_qr_windows(proof, 60) == []  # sem CTA real
    full = [{"duration_seconds": 60, "section": "way_4",
             "demo_first": True},
            {"duration_seconds": 60, "section": "way_5"},
            {"duration_seconds": 30, "section": "cta_affiliate"}]
    assert affiliate_qr_windows(full) == [[120, 150]]
    assert affiliate_qr_windows(full, 90) == []
    # CTA antes da demo marcada: sem QR
    early = [{"duration_seconds": 30, "section": "cta_affiliate"},
             {"duration_seconds": 60, "section": "way_4",
              "demo_first": True},
             {"duration_seconds": 10, "section": "cta_affiliate"}]
    assert affiliate_qr_windows(early) == [[90, 100]]


def test_hook_ingles_correto_e_validacao():
    script = build_manual_script(
        title="7 Ways", brief={}, affiliate_configured=True,
        affiliate_product="make")
    hook = script["scenes"][0]["narration"]
    assert hook.startswith(
        "Watch Make finish one repeated task"), hook
    assert validate_manual_script(
        script, affiliate_configured=True,
        affiliate_product="make") == []
    broken = build_manual_script(
        title="7 Ways", brief={}, affiliate_configured=True,
        affiliate_product="Make")
    broken["scenes"][0]["narration"] = (
        "Watch make Finish 1 repeated task end to end. "
        "But which step saves money first?")
    reasons = validate_manual_script(
        broken, affiliate_configured=True,
        affiliate_product="Make")
    assert any("capitalizado" in r for r in reasons), reasons
    assert any("minuscula" in r for r in reasons), reasons


def test_review75_regressoes():
    # verbo "make" legitimo nao e marca minuscula
    ok = build_manual_script(
        title="7 Ways", brief={}, affiliate_configured=True,
        affiliate_product="Make")
    ok["scenes"][0]["narration"] = (
        "Watch Make finish one task, and make sure you see "
        "which step saves money first?")
    assert validate_manual_script(
        ok, affiliate_configured=True,
        affiliate_product="Make") == []
    # QR no CTA final mesmo com tease depois; nunca com way depois
    tease = [{"duration_seconds": 60, "section": "way_4",
              "demo_first": True},
             {"duration_seconds": 30, "section": "cta_affiliate"},
             {"duration_seconds": 10, "section": "next_video"}]
    assert affiliate_qr_windows(tease) == [[60, 90]]
    meio = [{"duration_seconds": 30, "section": "cta_affiliate"},
            {"duration_seconds": 60, "section": "way_5"}]
    assert affiliate_qr_windows(meio) == []


if __name__ == "__main__":
    test_crop_default_remove_barra()
    test_qr_so_cta_final_depois_da_demo()
    test_hook_ingles_correto_e_validacao()
    test_review75_regressoes()
    print("4/4 PASS")
