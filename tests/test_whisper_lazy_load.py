"""Regression: Elite mode renders without start_worker(), so Whisper must lazy-load.

desktop_node.model_whisper starts as None and was only loaded by
_ensure_runtime_initialized() (called from start_worker). The Elite-by-country
path calls generate_subtitles_locally() directly, which used to crash with
'NoneType' object has no attribute 'transcribe'.

Importing desktop_node has heavy side effects, so these tests extract and
exec only the two relevant functions with fakes.
"""
import ast
import os
import threading
from pathlib import Path
from types import SimpleNamespace


def _load_functions():
    src = (Path(__file__).resolve().parents[1] / "desktop_node.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    wanted = {"_get_whisper_model", "generate_subtitles_locally"}
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in wanted]
    assert {n.name for n in nodes} == wanted
    module = ast.Module(body=nodes, type_ignores=[])
    return src, module


def _namespace(load_whisper_model):
    _, module = _load_functions()
    ns = {
        "os": os,
        "threading": threading,
        "_dm": SimpleNamespace(load_whisper_model=load_whisper_model),
        "model_whisper": None,
        "_whisper_lock": threading.Lock(),
        "OUTPUT_DIR": "/tmp",
        "SSAFile": object,
        "SSAEvent": object,
    }
    exec(compile(module, "desktop_node.py", "exec"), ns)
    return ns


def test_lazy_loads_once_and_reuses():
    calls = []
    fake_model = SimpleNamespace(transcribe=lambda *a, **k: {"segments": []})
    ns = _namespace(lambda: calls.append(1) or fake_model)
    assert ns["_get_whisper_model"]() is fake_model
    assert ns["_get_whisper_model"]() is fake_model
    assert len(calls) == 1


def test_load_failure_returns_none_instead_of_crashing_render():
    def boom():
        raise ImportError("No module named 'whisper'")

    ns = _namespace(boom)
    assert ns["generate_subtitles_locally"]("audio.mp3", "job1") is None


def test_lazy_load_inside_try_before_transcribe():
    src, _ = _load_functions()
    fn_src = src[src.index("def generate_subtitles_locally"):]
    assert fn_src.index("try:") < fn_src.index("_get_whisper_model()") < fn_src.index(".transcribe(")


def test_load_returning_none_raises_clear_error_and_subtitles_return_none():
    ns = _namespace(lambda: None)
    try:
        ns["_get_whisper_model"]()
    except RuntimeError as e:
        assert "retornou None" in str(e)
    else:
        raise AssertionError("expected RuntimeError")
    assert ns["model_whisper"] is None
    assert ns["generate_subtitles_locally"]("audio.mp3", "job1") is None
