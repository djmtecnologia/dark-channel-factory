"""Thumb IA + icone/CAD/codigo prova pos-#42 (2026-12-19)."""
from cloud_hub.manual_dynamic import (
    BLOCKLIST_VERSION, blocked_candidate_reason,
    vetting_description_blocked)
from cloud_hub.opportunity_production import build_thumbnail_prompts


def test_blocklist_v3_icon_cad_code():
    for tags in ("animated icon laptop shopping cart",
                 "line art cartoon laptop",
                 "flat icon vector illustration",
                 "cad screen 3d model engineering",
                 "lines of code programming screen",
                 "terminal screen code editor",
                 "person coding laptop"):
        assert blocked_candidate_reason({"tags_text": tags}), tags
    assert blocked_candidate_reason(
        {"tags_text": "person reviewing weekly report dashboard"}
    ) is None
    assert BLOCKLIST_VERSION >= 3


def test_vetting_description_icon_cad_code():
    assert vetting_description_blocked(
        "icon of a laptop with a shopping cart")
    assert vetting_description_blocked(
        "laptop screen showing CAD 3d model")
    assert vetting_description_blocked(
        "person at laptop with lines of code")
    assert vetting_description_blocked("cartoon illustration")
    assert not vetting_description_blocked(
        "person reviewing dashboard, no cartoon, no logo visible")
    assert not vetting_description_blocked(
        "woman with invoice and calculator")


def test_thumbnail_prompt_photorealistic_no_icon():
    prompts = build_thumbnail_prompts(
        title="7 Ways to Make Money With AI",
        brief={"theme": "make_money"}, text="STOP WASTING $$$")
    for prompt in prompts.values():
        low = prompt.lower()
        assert "photorealistic" in low
        assert "looking at the camera" in low
        assert "no icon" in low and "no cartoon" in low
        assert "no line art" in low


def test_blocklist_no_false_positive_qr_app_icon_dashboard():
    assert blocked_candidate_reason(
        {"tags_text": "person laptop qr code screen dashboard"}) is None
    assert blocked_candidate_reason(
        {"tags_text": "woman laptop app icon dashboard report"}) is None
    assert blocked_candidate_reason(
        {"tags_text": "animated icon shopping cart"})
