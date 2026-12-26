"""Prova 26/12 20:11: banner Pipa na demo, B-roll generico, preto."""
import hashlib
from cloud_hub.demo_contract import demo_crop_top_ratio, validate_demo_assets
from cloud_hub.manual_dynamic import candidate_relevance, generic_broll_penalty


def test_demo_crop_default_and_configurable(tmp_path):
    assert demo_crop_top_ratio({"demo_kind": "workflow"}) == 0.08
    assert demo_crop_top_ratio(
        {"demo_kind": "workflow", "crop_top_ratio": 0.12}) == 0.12
    assert demo_crop_top_ratio(
        {"demo_kind": "workflow", "crop_top_ratio": 0.9}) is None
    assert demo_crop_top_ratio({"demo_kind": "before_after"}) == 0.0


def test_demo_satisfied_carries_crop(tmp_path):
    f = tmp_path / "demos" / "make.mp4"
    f.parent.mkdir(); f.write_bytes(b"demo")
    sha = hashlib.sha256(b"demo").hexdigest()
    shots = [{"scene_id": "way_4_demo_1", "kind": "tool_demo",
              "requires_demo": True, "tool": "Make"}]
    assets = [{"scene_id": "way_4_demo_1", "tool": "Make",
               "demo_kind": "workflow", "path": "demos/make.mp4",
               "sha256": sha, "provenance": "provided",
               "rights_declared": True, "sanitized": True,
               "workflow_steps": ["open", "run"]}]
    rep = validate_demo_assets(shots, assets, asset_root=str(tmp_path))
    assert rep["ok"], rep
    assert rep["satisfied"][0]["crop_top_ratio"] == 0.08


def test_generic_broll_rebaixado_vs_dashboard():
    shot = {"beat": "hook", "query": "software subscription cost screen",
            "narration_excerpt": "stop paying for tools you do not use"}
    calc = {"source": "pexels", "source_asset_id": "1",
            "tags_text": "calculator meeting paper chart desk",
            "page_url": "https://www.pexels.com/video/calculator-1/"}
    dash = {"source": "pexels", "source_asset_id": "2",
            "tags_text": "automation workflow dashboard software screen",
            "page_url": "https://www.pexels.com/video/dashboard-2/"}
    assert generic_broll_penalty(calc, shot) >= 12
    assert candidate_relevance(dash, shot) > candidate_relevance(calc, shot)


def test_render_sem_fade_e_crop_demo():
    src = open("desktop_node.py", encoding="utf-8").read()
    assert 'trans_fx = ""' in src
    assert "fade=t=out" not in src.split("trans_fx =")[1][:200]
    assert "_scene_demo_crop" in src and "crop=iw:ih*(1-" in src
    assert "black > 1" in src

def test_calculator_screen_nao_isenta():
    shot = {"beat": "hook", "query": "software cost",
            "narration_excerpt": "tool costs"}
    calc = {"tags_text": "calculator screen desk", "page_url": ""}
    assert generic_broll_penalty(calc, shot) >= 12
    dash = {"tags_text": "calculator dashboard workflow", "page_url": ""}
    assert generic_broll_penalty(dash, shot) == 0.0


def test_demo_crop_alinhado_com_cenas():
    src = open("desktop_node.py", encoding="utf-8").read()
    assert 'job_data["_scene_demo_crop"] = demo_crops' in src
    assert "new_demo_crops.append(dcrop)" in src
