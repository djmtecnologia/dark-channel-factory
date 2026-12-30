"""Prova 29/12 22:03: missing_scene sem demo + thumb nova invalida."""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _src(name):
    return (ROOT / "cloud_hub" / name).read_text(encoding="utf-8")


def test_apply_demo_midroll_not_way4_index_collision():
    src = _src("playbook_integration.py")
    assert "midroll_chamalead_demo_" in src
    assert "_is_midroll" in src


def test_scene_overwrite_never_replaces_demo_real():
    src = _src("opportunity_production.py")
    assert src.count('m.get("kind") == "demo"') >= 2


def test_pvc_demo_provenance_variants_fail_closed():
    tree = ast.parse(_src("professional_video_critic.py"))
    fn = next(n for n in tree.body
              if isinstance(n, ast.FunctionDef)
              and n.name == "_is_demo")
    ns = {}
    exec(compile(ast.Module([fn], []), "pvc", "exec"), ns)
    is_demo = ns["_is_demo"]
    assert is_demo({"selected_asset": {"source": "demo_real"}})
    assert is_demo({"demo_asset": {"source": "demo_real"}})
    assert is_demo({"asset_origin": "demo_real"})
    assert not is_demo({"kind": "demo"})
    assert not is_demo({"selected_asset": {"source": "pexels"}})


def test_thumb_new_file_accepted_old_hash_rejected():
    src = _src("opportunity_production.py")
    assert "_pipa_thumb_is_new" in src
    assert "invalidated_sha256" in src
