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
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace


def _load_functions():
    src = (Path(__file__).resolve().parents[1] / "desktop_node.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    wanted = {"_get_whisper_model", "generate_subtitles_locally", "_ensure_runtime_initialized"}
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
        "_whisper_transcribe_lock": threading.Lock(),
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


def test_concurrent_transcribe_is_serialized():
    # Renders run in threads (asyncio.to_thread); the shared model must not
    # transcribe concurrently.
    state = {"active": 0, "peak": 0}
    guard = threading.Lock()

    def transcribe(*a, **k):
        with guard:
            state["active"] += 1
            state["peak"] = max(state["peak"], state["active"])
        time.sleep(0.05)
        with guard:
            state["active"] -= 1
        return {"segments": []}

    fake_model = SimpleNamespace(transcribe=transcribe)
    ns = _namespace(lambda: fake_model)
    # SSAFile/SSAEvent fakes are plain objects; make save/append no-ops.
    ns["SSAFile"] = lambda: SimpleNamespace(append=lambda e: None, save=lambda p: None)
    ns["SSAEvent"] = lambda **k: k
    threads = [
        threading.Thread(target=ns["generate_subtitles_locally"], args=("a.mp3", f"job{i}"))
        for i in range(4)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert state["peak"] == 1


def _ensure_namespace(load_whisper_model):
    _, module = _load_functions()
    calls = {"deps": 0, "access": 0, "tee": 0}

    class FakeTee:
        def __init__(self, *files):
            calls["tee"] += 1
            self.files = files

    def check_deps():
        calls["deps"] += 1
        time.sleep(0.05)  # widen the race window
        return {}

    def check_access():
        calls["access"] += 1
        return True, "ok"

    ns = {
        "sys": SimpleNamespace(stdout=sys.stdout, stderr=sys.stderr),
        "threading": threading,
        "Tee": FakeTee,
        "_dm": SimpleNamespace(
            check_and_download_dependencies=check_deps,
            load_whisper_model=load_whisper_model,
        ),
        "saas_manager": SimpleNamespace(
            check_access=check_access,
            block_screen=lambda msg: (_ for _ in ()).throw(SystemExit(1)),
        ),
        "_DEPS": {},
        "_RUNTIME_INITIALIZED": False,
        "_runtime_init_lock": threading.Lock(),
        "model_whisper": None,
        "_whisper_lock": threading.Lock(),
        "_whisper_transcribe_lock": threading.Lock(),
        "open": lambda *a, **k: SimpleNamespace(write=lambda s: None, flush=lambda: None),
    }
    exec(compile(module, "desktop_node.py", "exec"), ns)
    return ns, calls


def test_ensure_runtime_initialized_runs_once_under_concurrency():
    ns, calls = _ensure_namespace(lambda: SimpleNamespace(transcribe=lambda *a, **k: {}))
    threads = [threading.Thread(target=ns["_ensure_runtime_initialized"]) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert ns["_RUNTIME_INITIALIZED"] is True
    assert calls == {"deps": 1, "access": 1, "tee": 2}  # stdout + stderr, once each


def test_ensure_runtime_retry_after_whisper_failure_does_not_double_tee():
    attempts = {"n": 0}

    def flaky_load():
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise RuntimeError("download failed")
        return SimpleNamespace(transcribe=lambda *a, **k: {})

    ns, calls = _ensure_namespace(flaky_load)
    try:
        ns["_ensure_runtime_initialized"]()
    except RuntimeError:
        pass
    else:
        raise AssertionError("expected RuntimeError")
    assert ns["_RUNTIME_INITIALIZED"] is False
    assert calls["tee"] == 0  # Tee only after Whisper loads
    ns["_ensure_runtime_initialized"]()
    assert ns["_RUNTIME_INITIALIZED"] is True
    assert calls["tee"] == 2
