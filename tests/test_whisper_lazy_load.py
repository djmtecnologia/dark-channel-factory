"""Regression: Elite mode renders without start_worker(), so Whisper must lazy-load.

desktop_node.model_whisper starts as None and is only loaded by
_ensure_runtime_initialized() (called from start_worker). The Elite-by-country
path calls generate_subtitles_locally() directly, which used to crash with
'NoneType' object has no attribute 'transcribe'.
"""
import ast
from pathlib import Path


def test_generate_subtitles_lazy_loads_whisper():
    src = Path(__file__).resolve().parents[1] / "desktop_node.py"
    tree = ast.parse(src.read_text(encoding="utf-8"))
    fn = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "generate_subtitles_locally"
    )
    body_src = ast.get_source_segment(src.read_text(encoding="utf-8"), fn)
    assert "global model_whisper" in body_src
    assert "if model_whisper is None:" in body_src
    assert "model_whisper = _dm.load_whisper_model()" in body_src
    # Lazy-load must happen before any transcribe call.
    assert body_src.index("load_whisper_model") < body_src.index(".transcribe(")
