"""VSL ChamaLead por pais em afiliado/ (Derik 28/12)."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from cloud_hub.playbook_integration import afiliado_vsl_path, annotate_demo_shots, demo_gate

SHOTS = [{"index": 1, "section": "way_4", "way_number": 4,
          "duration_seconds": 6.5}]


def _setup(tmp_path, monkeypatch, langs):
    root = tmp_path / "dark-channel-factory"
    (root / "afiliado").mkdir(parents=True)
    for lang in langs:
        (root / "afiliado" / f"vsl-chamalead-{lang}.mp4").write_bytes(
            f"fake-vsl-{lang}-".encode() * 64)
    monkeypatch.setenv("OPP_AFILIADO_DIR", str(root / "afiliado"))
    prod = root / "opportunities" / "x" / "production"
    prod.mkdir(parents=True)
    return root, prod


def test_each_language_resolves_own_vsl(tmp_path, monkeypatch):
    root, prod = _setup(tmp_path, monkeypatch,
                        ("en", "es", "fr", "de"))
    for lang in ("en", "es", "fr", "de"):
        assert afiliado_vsl_path(lang, prod) == (
            root / "afiliado" / f"vsl-chamalead-{lang}.mp4")
        report = demo_gate(SHOTS, "ChamaLead", prod, language=lang)
        assert report["ok"], report
        assert report["afiliado_vsl"]["language"] == lang
        satisfied = report["satisfied"][0]
        assert satisfied["path"] == f"demos/vsl-chamalead-{lang}.mp4"
        assert (prod / satisfied["path"]).is_file()


def test_missing_vsl_reports_exact_expected_path(tmp_path, monkeypatch):
    root, prod = _setup(tmp_path, monkeypatch, ("en",))
    report = demo_gate(SHOTS, "ChamaLead", prod, language="de")
    # en registrado nao cobre de: manifesto so tem en, mas reuso por
    # ferramenta aceitaria; gate deve declarar caminho de esperado.
    expected = str(root / "afiliado" / "vsl-chamalead-de.mp4")
    assert report["afiliado_vsl"]["expected_path"] == expected
    if not report["ok"]:
        assert expected in report["afiliado_vsl_error"]
        payload_path = prod / "demo-request.json"
        assert expected in payload_path.read_text(encoding="utf-8")


def test_missing_all_is_missing_demo_with_path(tmp_path, monkeypatch):
    root, prod = _setup(tmp_path, monkeypatch, ())
    report = demo_gate(SHOTS, "ChamaLead", prod, language="es")
    assert not report["ok"]
    assert report["status"] == "missing_demo"
    expected = str(root / "afiliado" / "vsl-chamalead-es.mp4")
    assert expected in report["afiliado_vsl_error"]
    assert "make" not in str(report).lower()


def test_midroll_and_end_card_qr_localized():
    from cloud_hub.content_architect import (
        PAIN_THEMES, build_content_package)
    from cloud_hub.manual_dynamic import build_architect_script
    for lang in ("EN-US", "ES", "FR", "DE"):
        pkg = build_content_package(
            idioma_alvo=lang, pilar="dor_mercado",
            ferramenta_foco="Make", tema_video=PAIN_THEMES[lang][0],
            config={"products": {}})
        beats = [s["beat"] for s in pkg["sections"]]
        assert "midroll_chamalead" in beats
        assert beats[-1] == "end_card_qr"
        mid = [s for s in pkg["sections"]
               if s["beat"] == "midroll_chamalead"][0]
        assert abs(mid["start_seconds"]
                   - pkg["estimated_duration_seconds"] / 2) < 90
        assert pkg["end_card_qr"]["qr_target"] == "landing"
        script = build_architect_script(pkg, language_code=lang)
        way4 = [s for s in script["scenes"]
                if s["section"] == "way_4"][0]
        cta = [s for s in script["scenes"]
               if s["section"] == "cta_affiliate"][0]
        assert "chamalead.shop/us" in way4["narration"]
        assert "QR" in cta["narration"]
        assert "chamalead.shop/us" in cta["narration"]
        assert "make.com" not in (
            pkg["roteiro"] + way4["narration"]).lower()


def test_review_midroll_middle_sequential_and_qr_last():
    from cloud_hub.content_architect import (
        PAIN_THEMES, build_content_package)
    from cloud_hub.manual_dynamic import build_architect_script
    for lang in ("EN-US", "ES", "FR", "DE"):
        pkg = build_content_package(
            idioma_alvo=lang, pilar="dor_mercado",
            ferramenta_foco="ChamaLead",
            tema_video=PAIN_THEMES[lang][0],
            config={"products": {}})
        secs = pkg["sections"]
        beats = [s["beat"] for s in secs]
        mid = beats.index("midroll_chamalead")
        assert 2 < mid < len(beats) - 3, beats
        starts = [s["start_seconds"] for s in secs]
        assert starts == sorted(starts), list(zip(beats, starts))
        for a, b in zip(secs, secs[1:]):
            assert a["end_seconds"] <= b["start_seconds"] + 0.2
        assert abs(secs[mid]["start_seconds"]
                   - pkg["estimated_duration_seconds"] / 2) < 90
        script = build_architect_script(pkg, language_code=lang)
        cta = [s for s in script["scenes"]
               if s["section"] == "cta_affiliate"][0]
        assert cta["narration"].rstrip().endswith(
            ("pinned comment.", "comentario fijado.",
             "commentaire épinglé.", "angehefteten Kommentar."))


def test_review_unsupported_language_and_corrupt_manifest(
        tmp_path, monkeypatch):
    root, prod = _setup(tmp_path, monkeypatch, ("en",))
    report = demo_gate(SHOTS, "ChamaLead", prod, language="pt")
    assert not report["ok"]
    assert "pt" in report["afiliado_vsl_error"]
    (prod / "demo-assets.json").write_text("{quebrado",
                                          encoding="utf-8")
    report = demo_gate(SHOTS, "ChamaLead", prod, language="en")
    assert not report["ok"]
    assert (prod / "demo-assets.json").read_text(
        encoding="utf-8") == "{quebrado"


def test_value_first_midroll_shots_use_afiliado_vsl_real_structure(
        tmp_path, monkeypatch):
    # Regressao 28/12 21:03: VSL existia/registrou/satisfez cena
    # sintetica, mas 4 planos reais do mid-roll (42-45) bloquearam
    # missing_tool_on_scene porque annotate so marcava way_4.
    root = tmp_path / "dark-channel-factory"
    (root / "afiliado").mkdir(parents=True)
    for lang in ("en", "es", "fr", "de"):
        (root / "afiliado" / f"vsl-chamalead-{lang}.mp4").write_bytes(
            f"fake-vsl-{lang}-".encode() * 64)
    prod = (root / "opportunities"
            / "making-money-with-ai-a-step-by-step-guide-ad5ecba2"
            / "production")
    prod.mkdir(parents=True)
    monkeypatch.delenv("OPP_AFILIADO_DIR", raising=False)
    monkeypatch.delenv("DARK_CHANNEL_ROOT", raising=False)
    monkeypatch.chdir(root)
    shots = [
        {"index": 40, "section": "way_3", "kind": "graphic",
         "visual_kind": "card"},
        *[{"index": i, "section": "midroll_chamalead",
           "beat": "midroll_chamalead",
           "architect_beat": "midroll_chamalead",
           "kind": "demo", "visual_kind": "demo"}
          for i in (42, 43, 44, 45)],
        {"index": 46, "section": "way_4", "way_number": 4,
         "kind": "graphic", "visual_kind": "diagram"},
    ]
    report = demo_gate(shots, "ChamaLead", prod, proof_seconds=60,
                       language="en-US")
    assert report["ok"], report.get("error")
    assert report["checked_tool_scenes"] == 4
    assert len(report["satisfied"]) == 4
    assert all(s["path"] == "demos/vsl-chamalead-en.mp4"
               for s in report["satisfied"])
    assert report["afiliado_vsl"]["expected_path"] == str(
        root / "afiliado" / "vsl-chamalead-en.mp4")


def test_missing_demo_error_names_reason_and_searched_path(
        tmp_path, monkeypatch):
    root, prod = _setup(tmp_path, monkeypatch, ())
    shots = [{"index": 42, "section": "midroll_chamalead",
              "kind": "demo", "visual_kind": "demo"}]
    report = demo_gate(shots, "ChamaLead", prod, language="en")
    assert not report["ok"]
    expected = str(root / "afiliado" / "vsl-chamalead-en.mp4")
    assert expected in report["error"]
    assert "motivo:" in report["error"]
    payload = (prod / "demo-request.json").read_text(encoding="utf-8")
    assert expected in payload and "motivo:" in payload


def test_review_annotate_preserves_tool_and_scene_id():
    # Review #85: demo explicita de outra ferramenta nao vira
    # ChamaLead; scene_id existente preservado; sem index, ids
    # unicos pela posicao (nunca demo_demo_None duplicado).
    out = annotate_demo_shots([
        {"index": 1, "kind": "demo", "tool": "Make",
         "scene_id": "keep_me"},
        {"kind": "demo"}, {"kind": "demo"}], "ChamaLead")
    assert out[0]["tool"] == "Make"
    assert out[0]["scene_id"] == "keep_me"
    assert out[1]["scene_id"] != out[2]["scene_id"]
    assert "None" not in out[1]["scene_id"]
