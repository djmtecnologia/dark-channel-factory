"""Pos-#43: cache vetagem versionado, thumb aprovada, hook overlay."""
import io
import json

from PIL import Image

from cloud_hub.manual_dynamic import (
    BLOCKLIST_VERSION, blocked_candidate_reason,
    render_hook_overlay, vetting_description_blocked)
from cloud_hub.vision_vetting import (
    OllamaVisionClient, VETTING_CACHE_VERSION, contact_sheet_schema)


def test_blocklist_v4_cad_code_blurred_hands():
    assert BLOCKLIST_VERSION >= 4
    for tags in ("3d rendering architectural model",
                 "code on screen laptop",
                 "blurred hands typing laptop",
                 "software development screen code"):
        assert blocked_candidate_reason({"tags_text": tags}), tags
    assert blocked_candidate_reason(
        {"tags_text": "person hands calculator invoice dashboard"}
    ) is None


def test_description_v4():
    assert vetting_description_blocked(
        "laptop showing a 3d rendering of a building")
    assert vetting_description_blocked(
        "person coding on a laptop, code on the screen")
    assert vetting_description_blocked(
        "blurred hands over a keyboard")
    assert not vetting_description_blocked(
        "hands holding invoice, dashboard on laptop, no code")


def test_vetting_cache_old_version_invalidated(tmp_path):
    calls = []

    def http_post(url, payload, timeout):
        calls.append(1)
        return 200, {"response": json.dumps({"evaluations": [{
            "index": 1, "description": "woman invoice",
            "correspondence": "matches", "relevance_score": 80,
            "decision": "APPROVE"}]})}

    img = io.BytesIO()
    Image.new("RGB", (64, 64), (10, 20, 30)).save(img, "JPEG")
    client = OllamaVisionClient(
        "http://localhost:11434", "llava", 60,
        http_post=http_post, cache_dir=str(tmp_path))
    schema = contact_sheet_schema()
    first = client.generate("p", img.getvalue(), schema,
                            cache_key_parts="beat|hook|x|blocklist-v4")
    assert first["_vetting_meta"]["cache_version"] == \
        VETTING_CACHE_VERSION
    # Simula cache antigo sem versao: hit proibido, rechama.
    for f in tmp_path.glob("*.json"):
        data = json.loads(f.read_text())
        data["_vetting_meta"].pop("cache_version", None)
        f.write_text(json.dumps(data))
    client.generate("p", img.getvalue(), schema,
                    cache_key_parts="beat|hook|x|blocklist-v4")
    assert len(calls) == 2
    # Cache novo valido: hit 0 chamadas.
    third = client.generate("p", img.getvalue(), schema,
                            cache_key_parts="beat|hook|x|blocklist-v4")
    assert len(calls) == 2
    assert third["_vetting_meta"]["cache_hit"] is True


def test_hook_overlay_big_text_band():
    base = Image.new("RGB", (1280, 720), (200, 200, 200))
    out = render_hook_overlay(base, "STOP WASTING $$$")
    with Image.open(io.BytesIO(out)) as im:
        assert im.size == (1920, 1080)
        # Faixa no torso (review #44: topo/rosto e legenda livres).
        assert im.getpixel((430, 685))[0] < 60  # faixa area segura zoom
        assert im.getpixel((10, 10))[0] > 150


def test_thumbnail_approved_override_plan(tmp_path, monkeypatch):
    from cloud_hub.opportunity_production import (
        OpportunityProduction, ProductionConfig)
    thumb = tmp_path / "thumb-aprovada.jpg"
    Image.new("RGB", (1280, 720), (20, 20, 60)).save(thumb)
    monkeypatch.setenv("OPP_THUMBNAIL_APPROVED_FILE", str(thumb))
    producer = OpportunityProduction.__new__(OpportunityProduction)
    producer.pconfig = ProductionConfig()
    producer._thumbnail_strategy = lambda opp: {"source": "test"}
    producer._vci_thumbnail_row = lambda opp: None
    plan = producer._thumbnail_plan(
        {"brief": {}}, production_dir=tmp_path, brief={})
    assert plan["status"] == "approved"
    assert plan["source"] == "manual_ai_approved"
    assert plan["openrouter"]["max_calls_planned"] == 0


def test_review44_overlay_band_and_false_positives():
    base = Image.new("RGB", (1280, 720), (200, 200, 200))
    out = render_hook_overlay(base, "STOP WASTING $$$")
    with Image.open(io.BytesIO(out)) as im:
        assert im.getpixel((10, 10))[0] > 150  # rosto/topo livre
        assert im.getpixel((430, 685))[0] < 60  # faixa area segura zoom  # faixa no torso
        assert im.getpixel((10, 1000))[0] > 150  # legenda livre
    assert not vetting_description_blocked(
        "blueprint for a weekly report, dashboard on laptop")
    assert not vetting_description_blocked(
        "software development team reviewing invoice dashboard")
    assert vetting_description_blocked(
        "architectural blueprint on screen")


def test_review44_override_invalid_and_symlink(tmp_path, monkeypatch):
    from cloud_hub.opportunity_production import (
        OpportunityProduction, ProductionConfig)
    producer = OpportunityProduction.__new__(OpportunityProduction)
    producer.pconfig = ProductionConfig()
    producer._thumbnail_strategy = lambda opp: {"source": "test"}
    producer._vci_thumbnail_row = lambda opp: None
    bad = tmp_path / "thumb-aprovada.jpg"
    bad.write_text("not an image")
    monkeypatch.setenv("OPP_THUMBNAIL_APPROVED_FILE", str(bad))
    plan = producer._thumbnail_plan(
        {"brief": {}}, production_dir=tmp_path, brief={})
    assert plan["status"] != "approved"
    real = tmp_path / "real.jpg"
    Image.new("RGB", (1280, 720)).save(real)
    link = tmp_path / "link.jpg"
    try:
        link.symlink_to(real)
    except OSError:
        return
    monkeypatch.setenv("OPP_THUMBNAIL_APPROVED_FILE", str(link))
    plan = producer._thumbnail_plan(
        {"brief": {}}, production_dir=tmp_path, brief={})
    assert plan["status"] != "approved"


def test_review44_cache_future_version_miss(tmp_path):
    calls = []
    def http_post(url, payload, timeout):
        calls.append(1)
        return 200, {"response": json.dumps({"evaluations": [{
            "index": 1, "description": "woman invoice",
            "correspondence": "matches", "relevance_score": 80,
            "decision": "APPROVE"}]})}
    img = io.BytesIO()
    Image.new("RGB", (64, 64)).save(img, "JPEG")
    client = OllamaVisionClient(
        "http://localhost:11434", "llava", 60,
        http_post=http_post, cache_dir=str(tmp_path))
    schema = contact_sheet_schema()
    client.generate("p", img.getvalue(), schema,
                    cache_key_parts="beat|hook|x|blocklist-v4")
    for f in tmp_path.glob("*.json"):
        data = json.loads(f.read_text())
        data["_vetting_meta"]["cache_version"] = \
            VETTING_CACHE_VERSION + 99
        f.write_text(json.dumps(data))
    client.generate("p", img.getvalue(), schema,
                    cache_key_parts="beat|hook|x|blocklist-v4")
    assert len(calls) == 2
