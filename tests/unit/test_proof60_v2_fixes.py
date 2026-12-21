"""Prova60 2026-12-21: thumb factory, overlay seguro, blocklist v5."""
import io

import pytest
from PIL import Image

from cloud_hub.manual_dynamic import (
    BLOCKLIST_VERSION, blocked_candidate_reason,
    render_hook_overlay, vetting_description_blocked)
from cloud_hub.opportunity_production import (
    OpenRouterThumbnailProvider, ProductionConfig,
    ThumbnailProviderError)


def test_blocklist_v5_proof60_defects():
    assert BLOCKLIST_VERSION >= 5
    for tags in ("random numbers graph animation",
                 "abstract graph numbers",
                 "cartoon report character",
                 "flat illustration report",
                 "2d animation character office",
                 "medical heart ecg monitor",
                 "heartbeat line ecg",
                 "crowd street people walking",
                 "protest crowd street"):
        assert blocked_candidate_reason({"tags_text": tags}), tags
    # Demonstracao real nao veta.
    for tags in ("person hands keyboard weekly report laptop",
                 "spreadsheet numbers analysis laptop office",
                 "person heart hands chest office",
                 "dashboard graph report screen person"):
        assert blocked_candidate_reason({"tags_text": tags}) is None, tags


def test_vetting_description_v5():
    for desc in ("abstract graph with random numbers",
                 "cartoon character holding a report",
                 "flat illustration of a dashboard",
                 "medical heart with ecg line",
                 "crowd of people on the street"):
        assert vetting_description_blocked(desc), desc
    assert not vetting_description_blocked(
        "person reviewing weekly report on laptop, no cartoon, "
        "no crowd")


def test_hook_overlay_safe_area_zoom():
    base = io.BytesIO()
    Image.new("RGB", (1920, 1080), (200, 200, 200)).save(
        base, "JPEG")
    out = render_hook_overlay(base.getvalue(),
                              "REAL STEPS. REAL COST.")
    img = Image.open(io.BytesIO(out)).convert("RGB")
    # Fora da area segura central (zoom 1.6x corta bordas) a
    # faixa nao pode existir: cantos da faixa antiga limpos.
    for x, y in ((10, 635), (1910, 635), (960, 540), (960, 750)):
        r, g, b = img.getpixel((x, y))
        assert r > 150 and g > 150, (x, y, (r, g, b))
    # Faixa existe no centro, menor que o bloco antigo.
    r, g, b = img.getpixel((430, 635))
    assert r < 80 and g < 80


def test_openrouter_402_no_credit_clear(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key-not-real")
    provider = OpenRouterThumbnailProvider(
        ProductionConfig(),
        http_post=lambda *a: (402, {}))
    with pytest.raises(ThumbnailProviderError) as exc:
        provider("prompt", "A")
    assert exc.value.kind == "no_credit"
    assert "sem credito" in exc.value.detail
    assert "US$ 1" in exc.value.detail
    assert not exc.value.retryable


def test_vetting_crowd_office_not_false_positive():
    assert not vetting_description_blocked(
        "small crowd of colleagues in office reviewing report")
    assert vetting_description_blocked(
        "street crowd walking, protest march")


def test_blocklist_minors_dashboard_and_isolated_tokens():
    # Dashboard real com grafico/numeros nao e falso positivo.
    assert blocked_candidate_reason(
        {"tags_text": "dashboard graph numbers screen"}) is None
    assert blocked_candidate_reason(
        {"tags_text": "dashboard abstract graph numbers"})
    # Token isolado veta sem esperar vetagem visual.
    for tags in ("ecg monitor hospital", "cartoon office",
                 "crowd walking city"):
        assert blocked_candidate_reason({"tags_text": tags}), tags


def test_hook_overlay_pathological_text_fits():
    base = io.BytesIO()
    Image.new("RGB", (1920, 1080), (200, 200, 200)).save(
        base, "JPEG")
    out = render_hook_overlay(base.getvalue(), "W" * 32)
    img = Image.open(io.BytesIO(out)).convert("RGB")
    # Texto nao encosta nas bordas da faixa (400..1520).
    for x in (405, 1515):
        r, g, b = img.getpixel((x, 635))
        assert r < 80 and g < 80, (x, (r, g, b))
