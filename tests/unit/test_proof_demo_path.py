"""Integracao caminho prova: architect -> proof_slice -> demo_gate
-> apply_demo_assets -> select -> PVC. Regressao 30/12:
missing_scene DEMO_MISSING com VSL presente."""
import tempfile
from pathlib import Path

from cloud_hub.content_architect import (
    PAIN_THEMES, build_content_package, choose_pillar)
from cloud_hub.manual_dynamic import (
    architect_proof_report, build_architect_script,
    build_shot_list, proof_slice, select_shot_candidates)
from cloud_hub.playbook_integration import (
    apply_demo_assets, demo_gate)
from cloud_hub.professional_video_critic import evaluate_pvc


def _proof_shots_with_demo():
    root = Path(tempfile.mkdtemp())
    (root / "afiliado").mkdir()
    (root / "afiliado" / "vsl-chamalead-en.mp4").write_bytes(
        b"\x00" * 2000)
    prod = root / "opportunities" / "x" / "production"
    prod.mkdir(parents=True)
    pkg = build_content_package(
        idioma_alvo="EN-US", pilar=choose_pillar(0),
        ferramenta_foco="ChamaLead",
        tema_video=PAIN_THEMES["EN-US"][0],
        config={"products": {}}, target_words=1850)
    script = build_architect_script(pkg, language_code="en-US")
    full = build_shot_list(script)
    report = demo_gate(full, "ChamaLead", prod,
                       proof_seconds=60, language="en")
    assert report["ok"], report.get("error")
    proof_script, shots = proof_slice(
        script, full, 60, include_demo=True)
    assets = apply_demo_assets(shots, report, prod)
    return proof_script, shots, assets


def test_proof_demo_reaches_pvc():
    proof_script, shots, assets = _proof_shots_with_demo()
    assert assets, "demo nao injetada nos planos da prova"
    selected, _missing = select_shot_candidates(
        shots, {}, vetted_ids={}, preapproved_shots=assets)
    demo = [s for s in selected
            if (s.get("selected_asset") or {}).get("source")
            == "demo_real"]
    assert demo, "demo_real sumiu na selecao"
    for s in selected:
        s.setdefault("local_asset_path", "/tmp/x.mp4")
    pvc = evaluate_pvc(
        shots=selected, title="Leads", proof=True,
        planned_seconds=60, actual_seconds=60,
        vision_vetting_status="ok")
    codes = [i["code"] for i in pvc["issues"]]
    assert "DEMO_MISSING" not in codes, codes
    arch = architect_proof_report(
        proof_script, selected, require_assets=True)
    assert arch["ok"], arch["errors"]


def test_architect_gate_not_vacuous_without_demo():
    proof_script, shots, _assets = _proof_shots_with_demo()
    for s in shots:
        s["kind"] = "licensed"
        s.pop("selected_asset", None)
    arch = architect_proof_report(
        proof_script, shots, require_assets=True)
    assert not arch["ok"]


def test_graphic_midroll_still_gets_demo():
    _ps, shots, assets = _proof_shots_with_demo()
    assert assets
    mid = [s for s in shots
           if s.get("section") == "midroll_chamalead"]
    assert mid and all(s["kind"] == "demo" for s in mid)


def test_proof_slice_pulls_demo_when_midroll_scene_missing():
    # Regressao 30/12: demo ok no longo (scene39), prova
    # materializou so 3 licensed/10,2s demo_ratio 0.
    proof_script, shots, _a = _proof_shots_with_demo()
    script = {**proof_script, "scenes": [
        s for s in proof_script["scenes"]
        if s.get("section") != "midroll_chamalead"]}
    # roteiro completo sem midroll, planos completos com demo
    full_demo = [s for s in shots if s.get("kind") == "demo"]
    assert full_demo
    _ps, proof_shots = proof_slice(
        script, shots, 60, include_demo=True)
    demo = [s for s in proof_shots if s.get("kind") == "demo"]
    assert demo, [(s["section"], s["kind"]) for s in proof_shots]
    assert _ps["proof_demo_included"]


def test_proof_slice_forces_demo_kind_on_licensed_midroll():
    proof_script, shots, _a = _proof_shots_with_demo()
    script = {**proof_script, "scenes": [
        {**s, "visual_kind": "licensed"}
        if s.get("section") == "midroll_chamalead" else s
        for s in proof_script["scenes"]]}
    _ps, proof_shots = proof_slice(
        script, shots, 60, include_demo=True)
    mid = [s for s in proof_shots
           if s.get("section") == "midroll_chamalead"]
    assert mid and all(s["kind"] == "demo" for s in mid)
