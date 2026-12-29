"""Prova 28/12 22:21: card cortado/chato, frase quebrada,
mid-roll ~3s cortado, QR sobre card comum."""
import pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
ROOT = pathlib.Path(__file__).resolve().parents[2]


def _pkg_script(lang, code, pilar="dor_mercado"):
    from cloud_hub.bofu_engine import load_affiliates_config
    from cloud_hub.content_architect import build_content_package
    from cloud_hub.manual_dynamic import build_architect_script
    cfg = load_affiliates_config(ROOT / "config" / "affiliates.json")
    pkg = build_content_package(
        idioma_alvo=lang, pilar=pilar, ferramenta_foco="ChamaLead",
        tema_video="lead follow-up", config=cfg, target_words=1850)
    return pkg, build_architect_script(pkg, language_code=code)


def test_card_text_always_fits_safe_margin():
    from PIL import Image, ImageDraw
    from cloud_hub.manual_dynamic import (
        CARD_SAFE_X0, CARD_SAFE_X1, wrap_card_text)
    draw = ImageDraw.Draw(Image.new("RGB", (1920, 1080)))
    max_w = CARD_SAFE_X1 - CARD_SAFE_X0
    for text in ("THE COST OF SILENCE IS GROWING EVERY SINGLE WEEK",
                 "STEP 1/6 - APPLY IT BEFORE THE CUSTOMER FORGETS YOU",
                 "CHAMALEAD.SHOP/US",
                 "SUPERCALIFRAGILISTICEXPIALIDOCIOUSLONGWORDWITHOUTSPACES"):
        lines, font = wrap_card_text(draw, text, max_w, 110,
                                     max_lines=3)
        assert lines
        assert all(draw.textlength(x, font=font) <= max_w
                   for x in lines), (text, lines)


def test_value_layouts_varied_and_rendered():
    from cloud_hub.manual_dynamic import (
        build_shot_list, render_graphic_card)
    _, script = _pkg_script("EN-US", "en-US")
    shots = build_shot_list(script)
    layouts = [s["graphic_style"] for s in shots
               if s["kind"] == "graphic"]
    assert len(set(layouts)) >= 5, layouts
    assert layouts[-1] == "end_card"
    assert all(s["camera_motion"] == "static_text" for s in shots
               if s["kind"] == "graphic")
    assert all(s["camera_motion"] == "demo_fit" for s in shots
               if s["kind"] == "demo")
    renders = {render_graphic_card(
        "THE COST OF SILENCE", "apply it today", seed=i, style=st,
        body="Reply fast. Follow up on schedule. Ask for the review.")
        for i, st in enumerate(sorted(set(layouts)))}
    assert len(renders) == len(set(layouts))


def test_proof_midroll_visible_all_languages():
    from cloud_hub.manual_dynamic import build_shot_list, proof_slice
    for lang, code in (("EN-US", "en-US"), ("ES", "es"),
                       ("FR", "fr"), ("DE", "de")):
        _, script = _pkg_script(lang, code)
        ps, pshots = proof_slice(
            script, build_shot_list(script), 60, include_demo=True)
        demo = sum(s["duration_seconds"] for s in pshots
                   if s["kind"] == "demo")
        assert 7.0 <= demo <= 10.5, (lang, demo)
        mid = [s for s in ps["scenes"]
               if s["section"] == "midroll_chamalead"][0]
        assert "chamalead.shop/us" in mid["narration"]
        assert len(mid["narration"].split()) >= 23


def test_script_grammar_no_broken_templates():
    for lang, code in (("EN-US", "en-US"), ("ES", "es"),
                       ("FR", "fr"), ("DE", "de")):
        for pilar in ("dor_mercado", "tutorial_chamalead",
                      "sistema_completo"):
            pkg, script = _pkg_script(lang, code, pilar)
            text = " ".join(s["narration"]
                            for s in script["scenes"])
            for broken in ("while you past", "while you speed",
                           "; focus check", "check while you",
                           "prueba práctica al velocidad",
                           "pratique pour vitesse"):
                assert broken not in text.lower(), (lang, pilar, broken)
            # frases completas: sem run-on de paragrafo inteiro
            assert pkg["word_count"] >= 1800


def test_desktop_no_zoom_on_text_or_demo_and_big_qr():
    src = (ROOT / "desktop_node.py").read_text()
    assert "_text_bearing" in src and "static_text" in src
    assert "if director_fx and not _text_bearing and not _demo_txt" in src
    assert "and not _text_bearing and not _demo_txt:" in src
    assert "force_original_aspect_ratio=decrease" in src
    assert "end_card=False" in src and "min(460" in src
    assert "affiliate_qr_end_card" in src
    opp = (ROOT / "cloud_hub/opportunity_production.py").read_text()
    assert '"affiliate_qr_end_card": bool(' in opp
    assert "body=_excerpt" in opp


def test_review_long_word_localized_big_number_qr_window():
    from PIL import Image, ImageDraw
    from cloud_hub.manual_dynamic import (
        CARD_SAFE_X0, CARD_SAFE_X1, landing_qr_windows,
        render_graphic_card, wrap_card_text)
    draw = ImageDraw.Draw(Image.new("RGB", (1920, 1080)))
    max_w = CARD_SAFE_X1 - CARD_SAFE_X0
    lines, font = wrap_card_text(draw, "X" * 80, max_w, 110,
                                 max_lines=3)
    assert all(draw.textlength(x, font=font) <= max_w
               for x in lines), lines
    # Rotulos do layout no idioma do canal, nao ingles fixo.
    es = render_graphic_card("EL COSTE DEL SILENCIO", seed=1,
                             style="before_after",
                             language_code="es")
    de = render_graphic_card("DER PREIS DER STILLE", seed=1,
                             style="flow_diagram",
                             language_code="de")
    en = render_graphic_card("THE COST OF SILENCE", seed=1,
                             style="before_after",
                             language_code="en")
    assert es != en and de != en
    # QR nao invade cena anterior ao end-card.
    scenes = [{"section": "way_4", "duration_seconds": 50},
              {"section": "cta_affiliate",
               "duration_seconds": 5}]
    assert landing_qr_windows(scenes) == [[50.0, 55.0]]
    opp = (ROOT / "cloud_hub/opportunity_production.py").read_text()
    assert '!= "end_card"' in opp
    assert "language_code=language_code" in opp


if __name__ == "__main__":
    for n, f in sorted(globals().items()):
        if n.startswith("test_"):
            f(); print(n, "PASS")
