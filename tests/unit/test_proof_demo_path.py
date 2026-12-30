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


def test_materialize_all_proof_shots_not_only_preapproved():
    # Regressao 30/12: materializacao incompleta 3/15. O break
    # da busca da cena vizinha p/ overlay grafico estava no loop
    # de planos: o 1o grafico (plano 4) encerrava a
    # materializacao e so os 3 planos anteriores sobreviviam.
    import hashlib
    import os
    _ps, shots, assets = _proof_shots_with_demo()
    assert len(shots) == 15
    assert shots[3]["kind"] == "graphic"
    for asset in assets.values():
        path = Path(asset["local_path"])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"D" * 6000)
        asset["sha256"] = hashlib.sha256(b"D" * 6000).hexdigest()
    prod = Path(tempfile.mkdtemp()) / "production"
    prod.mkdir(parents=True)
    counter = [0]
    licenses = {"pexels": "pexels_license",
                "pixabay": "pixabay_content_license",
                "coverr": "coverr_license"}

    def transport(source, query, asset_type, _n):
        out = []
        for _i in range(30):
            counter[0] += 1
            k = counter[0]
            out.append({
                "source": source,
                "source_asset_id": f"{source}-{k}",
                "asset_type": asset_type,
                "license": licenses[source],
                "page_url": f"https://www.pexels.com/video/{k}/",
                "download_url": (
                    f"https://videos.pexels.com/video-files/{k}.mp4"
                    if asset_type == "video" else
                    f"https://images.pexels.com/photos/{k}.jpg"),
                "width": 1920, "height": 1080,
                "tags_text": ("small business owner answering "
                              "customer phone messages laptop "
                              "missed call waiting"),
                "title": "small business owner phone customer"})
        return out

    os.environ["OPP_DYNAMIC_VISION_VETTING"] = "0"
    os.environ["PEXELS_API_KEY"] = "test"
    os.environ["PIXABAY_API_KEY"] = "test"
    from cloud_hub.opportunity_production import (
        OpportunityProduction, ProductionConfig)
    producer = OpportunityProduction(
        store=None, production_config=ProductionConfig(),
        search_transport=transport,
        download_transport=lambda url: (url.encode() * 200)[:4000])
    producer._demo_assets = assets
    # No PC o still vem do frame real do MP4 licenciado (ffmpeg);
    # sem ele o break errado nao dispara e o teste nao regressa.
    from PIL import Image
    producer._thumbnail_still = lambda _path: Image.new(
        "RGB", (1920, 1080),
        (hash(str(_path)) % 200 + 20, 30, 40))
    materialized = producer._materialize_dynamic_shots(
        {"title_final": "Leads", "brief": {}}, shots, prod, "en-US")
    assert len(materialized) == 15, [
        (m["index"], m["kind"]) for m in materialized]
    kinds = {m["kind"] for m in materialized}
    assert {"licensed", "graphic", "demo"} <= kinds, kinds
    assert materialized[3]["asset_origin"] == "local_graphic"
    assert all(Path(m["local_asset_path"]).is_file()
               for m in materialized)
