"""Prova 28/12 chata: segmentos VSL, card, marca, QR, ritmo."""
import pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from cloud_hub.manual_dynamic import (OVERLAY_BAND, build_shot_list,
    correct_subtitle_text, landing_qr_windows, ARCHITECT_FORMAT)

def _script():
    scenes=[]
    for sec,visual,words in [("hook","demo",40),("way_1","diagram",60),
            ("way_2","demo",120),("way_4","demo",120),
            ("cta_affiliate","demo",60)]:
        scenes.append({"section":sec,"visual_kind":visual,
            "narration":" ".join(["word"]*words)+".",
            "on_screen_text":"LEAD > REPLY > CLOSE"})
    return {"format":ARCHITECT_FORMAT,"scenes":scenes}

def test_rhythm_and_segments():
    shots=build_shot_list(_script())
    assert all(s["duration_seconds"]<=5.01 for s in shots), shots
    demo=[s for s in shots if s["kind"]=="demo"]
    offs=[s["demo_segment_offset_seconds"] for s in demo]
    assert offs==sorted(offs) and len(set(offs))==len(offs)
    assert all(b-a>=8 for a,b in zip(offs,offs[1:])), offs
    assert offs[-1]>=55  # espalhado pelo VSL, nao so inicio

def test_card_small_not_center():
    x0,y0,x1,y1=OVERLAY_BAND
    assert x1-x0<=760 and y1-y0<=120 and y1<300

def test_brand_correction():
    assert correct_subtitle_text("Try Chamolid today")=="Try ChamaLead today"
    assert correct_subtitle_text("chamalead works")=="ChamaLead works"

def test_landing_qr_endcard_proof():
    scenes=[{"duration_seconds":20},{"duration_seconds":26}]
    assert landing_qr_windows(scenes,60)==[[38.0,46.0]]
    assert landing_qr_windows([{"duration_seconds":600}])==[[592.0,600.0]]

def test_desktop_demo_fit_no_double_subtitle():
    src=(pathlib.Path(__file__).resolve().parents[2]/"desktop_node.py").read_text()
    assert "force_original_aspect_ratio=decrease" in src
    assert "crop=iw:ih*0.86:0:0" in src  # faixa legenda queimada fora
    assert "is_hook_scene and not _is_demo_scene" in src

def test_missing_demo_blocks_proof():
    src=(pathlib.Path(__file__).resolve().parents[2]/"cloud_hub/opportunity_production.py").read_text()
    assert "missing_demo bloqueia prova e longo" in src
    assert "landing_qr_windows(" in src

def test_value_first_demo_cap():
    # Derik 28/12: valor primeiro, ChamaLead so mid-roll+QR.
    from cloud_hub.bofu_engine import load_affiliates_config
    from cloud_hub.content_architect import build_content_package
    from cloud_hub.manual_dynamic import (
        architect_proof_report, build_architect_script,
        build_shot_list, proof_slice, validate_architect_script)
    cfg = load_affiliates_config(
        pathlib.Path(__file__).resolve().parents[2]
        / "config" / "affiliates.json")
    pkg = build_content_package(
        idioma_alvo="EN-US", pilar="dor_mercado",
        ferramenta_foco="ChamaLead", tema_video="lead follow-up",
        config=cfg)
    assert pkg["asset_map"]["value_first"] is True
    assert pkg["asset_map"]["demo_max_ratio"] == 0.15
    script = build_architect_script(pkg, language_code="en-US")
    assert validate_architect_script(script) == []
    demo_scenes = [s for s in script["scenes"]
                   if s["visual_kind"] == "demo"]
    assert [s["section"] for s in demo_scenes] == ["midroll_chamalead"]
    shots = build_shot_list(script)
    total = sum(s["duration_seconds"] for s in shots)
    demo = sum(s["duration_seconds"] for s in shots
               if s["kind"] == "demo")
    assert demo / total <= 0.15
    assert 15 <= demo <= 35  # comentario rapido ~20-30s
    proof_script, proof_shots = proof_slice(
        script, shots, 60, include_demo=True)
    sections = [s["section"] for s in proof_script["scenes"]]
    assert sections[0] == "hook"
    assert "midroll_chamalead" in sections
    assert sections[-1] == "cta_affiliate"
    report = architect_proof_report(proof_script, proof_shots)
    assert report["ok"], report
    assert report["demo_ratio"] <= 0.15


def test_review84_value_card_and_qr_actual():
    root=pathlib.Path(__file__).resolve().parents[2]
    src=(root/"cloud_hub/opportunity_production.py").read_text()
    # Card de valor nunca cai em 7 WAYS nem usa still da demo
    # (tela ChamaLead fora do mid-roll) como fundo.
    assert 'or "7 WAYS"' not in src
    assert '_prev.get("kind") in ("licensed",)' in src
    # QR ancorado na duracao real da prova, nao no alvo 60s.
    assert 'script.get("proof_actual_seconds")' in src
    assert landing_qr_windows(
        [{"duration_seconds":60}],46.0)==[[38.0,46.0]]
    assert landing_qr_windows(
        [{"duration_seconds":46}],True)==[[38.0,46.0]]
if __name__=="__main__":
    for n,f in sorted(globals().items()):
        if n.startswith("test_"): f(); print(n,"PASS")
