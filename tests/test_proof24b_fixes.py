import os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from cloud_hub.manual_dynamic import (BLOCKLIST_VERSION,
    blocked_candidate_reason, vetting_description_blocked)
from cloud_hub.vision_vetting import (contact_sheet_schema,
    normalize_evaluations)

def test_blocklist_v6_trello_code():
    assert BLOCKLIST_VERSION == 6
    assert blocked_candidate_reason({"tags_text": "trello board laptop"})
    assert blocked_candidate_reason({"tags_text": "laptop with code screen"})
    assert not blocked_candidate_reason(
        {"tags_text": "dashboard report spreadsheet laptop person"})
    assert vetting_description_blocked(
        "Trello board with cards on laptop", "task planning")
    assert vetting_description_blocked(
        "screen showing code lines", "automation")
    assert not vetting_description_blocked(
        "dashboard report, no logo visible", "weekly report")
    assert vetting_description_blocked(
        "no logo, but Trello board visible", "planning")

def test_normalize_single_evaluation():
    single = {"index": 1, "description": "person laptop",
              "correspondence": "defines job",
              "relevance_score": 80, "decision": "APPROVE"}
    out = normalize_evaluations(single, contact_sheet_schema())
    assert out == {"evaluations": [single]}
    assert normalize_evaluations({"evaluations": [single]},
        contact_sheet_schema()) == {"evaluations": [single]}
    assert normalize_evaluations({"foo": 1},
        contact_sheet_schema()) == {"foo": 1}

def test_qr_overlay_filter():
    # desktop_node importa runtime pesado; extrai so a funcao QR
    import ast
    src = open(os.path.join(os.path.dirname(__file__), "..",
                            "desktop_node.py")).read()
    tree = ast.parse(src)
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef)
             and n.name in ("qr_overlay_filter",
                            "validate_filter_complex_media_types",
                            "_split_filter_graph")]
    consts = [n for n in tree.body if isinstance(n, ast.Assign)
              and getattr(n.targets[0], "id", "").startswith("QR_")]
    import re
    ns = {"os": os, "re": re}
    exec(compile(ast.Module(body=consts + nodes, type_ignores=[]),
                 "desktop_node_qr", "exec"), ns)
    class dn: pass
    dn.qr_overlay_filter = ns["qr_overlay_filter"]
    dn.validate_filter_complex_media_types = \
        ns["validate_filter_complex_media_types"]
    assert dn.qr_overlay_filter(None) is None
    assert dn.qr_overlay_filter("/nonexistent/qr.png") is None
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
        f.write(b"\x89PNG"); path = f.name
    try:
        fx = dn.qr_overlay_filter(path, 1920, 1080)
        assert fx and "overlay=1640:708" in fx and "scale=220:220" in fx
        # QR termina y=940-12.. acima legenda? faixa inferior direita
    finally:
        os.unlink(path)

if __name__ == "__main__":
    test_blocklist_v6_trello_code()
    test_normalize_single_evaluation()
    test_qr_overlay_filter()
    print("3 passed")
