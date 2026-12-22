"""Regressão da falha real de render do piloto (2026-12-14).

O piloto sem música gerava ``[voice]copy[a_final]`` — ``copy`` é
filtro de vídeo ligado à saída de áudio do loudnorm — e o FFmpeg
recusava o grafo no QSV e de novo no fallback CPU. Zero live/custo:
mídia sintética curta gerada localmente com ffmpeg.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import types
from pathlib import Path

import pytest

# Snapshot parcial: módulos de runtime do notebook não vêm no repo
# de testes; stub mínimo só p/ importar desktop_node.
for _name in ("dependency_manager", "saas_manager"):
    sys.modules.setdefault(_name, types.ModuleType(_name))

import desktop_node  # noqa: E402

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
needs_ffmpeg = pytest.mark.skipif(
    not FFMPEG, reason="ffmpeg ausente no ambiente de teste")


def test_validator_rejects_loudnorm_into_video_copy():
    graph = ("[1:v]scale=1920:1080[v_final];"
             "[0:a]loudnorm=I=-14:TP=-1.5:LRA=11[voice];"
             "[voice]copy[a_final]")
    errors = desktop_node.validate_filter_complex_media_types(graph)
    assert errors and any("copy" in e for e in errors)


def test_validator_accepts_acopy_and_amix():
    for tail in ("[voice]aresample=48000,acopy[a_final]",
                 "[voice][bgm]amix=inputs=2,aresample=48000[a_final]"):
        graph = ("[1:v]scale=1920:1080,setsar=1[v_final];"
                 "[0:a]loudnorm=I=-14:TP=-1.5:LRA=11[voice];"
                 "[2:a]volume=0.04[bgm];" + tail)
        assert desktop_node.validate_filter_complex_media_types(
            graph) == []


def test_validator_requires_final_labels():
    errors = desktop_node.validate_filter_complex_media_types(
        "[0:a]loudnorm[voice]")
    assert any("v_final" in e for e in errors)
    assert any("a_final" in e for e in errors)


def test_filter_graph_error_detection():
    real = ("[Parsed_loudnorm_1590] Media type mismatch between "
            "the 'Parsed_loudnorm_1590' filter output pad 0 (audio) "
            "and the 'Parsed_copy_1591' filter input pad 0 (video)\n"
            "[AVFilterGraph] Error linking filters\n"
            "Error : Invalid argument")
    assert desktop_node._is_filter_graph_error(real)
    assert not desktop_node._is_filter_graph_error(
        "h264_qsv: Error initializing an internal MFX session")


def _make_synthetic_inputs(tmp_path: Path):
    """7 cenas mistas vídeo/imagem + narração + SRT, tudo sintético."""
    scenes = []
    for i in range(7):
        if i % 2 == 0:
            path = tmp_path / f"scene_{i}.mp4"
            subprocess.run(
                [FFMPEG, "-y", "-f", "lavfi", "-i",
                 f"color=c=0x{0x204060 + i * 0x101010:06x}:"
                 "s=640x360:r=30:d=0.4",
                 "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)],
                check=True, capture_output=True)
        else:
            path = tmp_path / f"scene_{i}.jpg"
            subprocess.run(
                [FFMPEG, "-y", "-f", "lavfi", "-i",
                 f"color=c=0x{0x604020 + i * 0x010101:06x}:s=640x360",
                 "-frames:v", "1", str(path)],
                check=True, capture_output=True)
        scenes.append(str(path))
    audio = tmp_path / "narration.mp3"
    subprocess.run(
        [FFMPEG, "-y", "-f", "lavfi", "-i",
         "sine=frequency=440:duration=2.1",
         "-c:a", "libmp3lame", str(audio)],
        check=True, capture_output=True)
    srt = tmp_path / "subs.srt"
    srt.write_text(
        "1\n00:00:00,000 --> 00:00:02,000\nReal cost check\n",
        encoding="utf-8")
    return scenes, str(audio), str(srt)


def _pilot_job_data():
    return {"opportunity_pilot": True, "upload_enabled": False,
            "render_width": 1920, "render_height": 1080,
            "skip_shorts": True, "skip_background_music": True,
            "_pilot_result": {}}


@needs_ffmpeg
def test_assemble_pilot_seven_mixed_scenes_synthetic(
        tmp_path, monkeypatch):
    scenes, audio, srt = _make_synthetic_inputs(tmp_path)
    out_dir = tmp_path / "videos_finais"
    out_dir.mkdir()
    monkeypatch.setattr(desktop_node, "OUTPUT_DIR", str(out_dir))
    monkeypatch.setattr(
        desktop_node, "detect_best_encoder",
        lambda: {"encoder": "libx264", "preset": "ultrafast",
                 "pix_fmt": "yuv420p", "args": []})
    monkeypatch.chdir(tmp_path)
    captured = {}
    real_run = desktop_node.run_monitored_subprocess

    def capturing_run(args, **kwargs):
        for arg in args:
            if str(arg).endswith("filter_synthetic-pilot.txt"):
                captured["graph"] = Path(arg).read_text(
                    encoding="utf-8")
        return real_run(args, **kwargs)

    monkeypatch.setattr(
        desktop_node, "run_monitored_subprocess", capturing_run)
    job_data = _pilot_job_data()
    ok = desktop_node.assemble_production(
        "synthetic-pilot", scenes, audio, srt,
        "The True Cost of Making Money with AI",
        [0.3] * 7, 2.1, job_data)
    assert ok is True, job_data["_pilot_result"]
    final = out_dir / "final_synthetic-pilot.mp4"
    assert final.is_file() and final.stat().st_size > 0
    graph = captured["graph"]
    assert "[voice]aresample=48000,acopy[a_final]" in graph
    assert "[voice]copy" not in graph
    assert desktop_node.validate_filter_complex_media_types(
        graph) == []
    if FFPROBE:
        probe = json.loads(subprocess.run(
            [FFPROBE, "-v", "error", "-show_streams", "-of", "json",
             str(final)], check=True, capture_output=True,
            text=True).stdout)
        streams = {s["codec_type"]: s for s in probe["streams"]}
        assert streams["video"]["width"] == 1920
        assert streams["video"]["height"] == 1080
        assert streams["audio"]["codec_name"] == "aac"
        assert streams["audio"]["sample_rate"] == "48000"


@needs_ffmpeg
def test_graph_error_does_not_retry_cpu_fallback(
        tmp_path, monkeypatch):
    scenes, audio, srt = _make_synthetic_inputs(tmp_path)
    out_dir = tmp_path / "videos_finais"
    out_dir.mkdir()
    monkeypatch.setattr(desktop_node, "OUTPUT_DIR", str(out_dir))
    monkeypatch.setattr(
        desktop_node, "detect_best_encoder",
        lambda: {"encoder": "h264_qsv", "preset": "medium",
                 "pix_fmt": "nv12", "args": []})
    calls = []

    class _Result:
        returncode = 1
        stderr = ("Media type mismatch between Parsed_loudnorm "
                  "and Parsed_copy\nError linking filters")

    def fake_run(args, **kwargs):
        calls.append(args)
        return _Result()

    monkeypatch.setattr(
        desktop_node, "run_monitored_subprocess", fake_run)
    monkeypatch.chdir(tmp_path)
    job_data = _pilot_job_data()
    ok = desktop_node.assemble_production(
        "synthetic-graph-error", scenes, audio, srt, "T",
        [0.3] * 7, 2.1, job_data)
    assert ok is False
    assert len(calls) == 1  # sem repetir o mesmo grafo no CPU
    assert job_data["_pilot_result"]["failure_stage"] == \
        "ffmpeg_filter_graph"


def test_validator_rejects_undefined_and_duplicate_labels():
    # Review PR #28: label indefinido/duplicado passava e só
    # quebrava no FFmpeg, depois de gastar o render.
    undefined = ("[1:v]scale=1920:1080[v_final];"
                 "[voice]acopy[a_final]")
    errors = desktop_node.validate_filter_complex_media_types(
        undefined)
    assert any("voice" in e for e in errors)
    duplicate = ("[0:a]acopy[v_final];"
                 "[1:v]scale=100:100[v_final];"
                 "[0:a]acopy[a_final]")
    errors = desktop_node.validate_filter_complex_media_types(
        duplicate)
    assert any("mais de uma vez" in e for e in errors)


def test_validator_mixed_inputs_and_audio_concat():
    # amix com uma entrada de vídeo é mismatch mesmo havendo
    # outra de áudio; concat de áudio (v=0:a=1) é válido.
    mixed = ("[1:v]scale=100:100[v_final];"
             "[1:v][0:a]amix=inputs=2[a_final]")
    assert desktop_node.validate_filter_complex_media_types(mixed)
    audio_concat = ("[1:v]scale=100:100[v_final];"
                    "[0:a][2:a]concat=n=2:v=0:a=1[a_final]")
    assert desktop_node.validate_filter_complex_media_types(
        audio_concat) == []


def test_validator_quoted_separators_are_not_filters():
    graph = ("[1:v]drawtext=text='a;b,acopy',scale=100:100"
             "[v_final];[0:a]acopy[a_final]")
    assert desktop_node.validate_filter_complex_media_types(
        graph) == []


def test_qsv_encoder_failure_is_not_filter_graph_error():
    # Stderr real do FFmpeg 8: a linha de depreciação contém
    # "filter"; falha comum de encoder QSV não pode matar o
    # fallback CPU.
    stderr = ("-filter_complex_script is deprecated, use "
              "-/filter_complex videos_finais/filter_x.txt instead\n"
              "[h264_qsv] Error initializing an internal MFX "
              "session: unsupported (-3)\nInvalid argument")
    assert not desktop_node._is_filter_graph_error(stderr)


@needs_ffmpeg
def test_assemble_legacy_music_sfx_and_short_synthetic(
        tmp_path, monkeypatch):
    scenes, audio, srt = _make_synthetic_inputs(tmp_path)
    music = tmp_path / "music.mp3"
    sfx = tmp_path / "sfx.mp3"
    for path, freq, rate in ((music, 220, 44100),
                             (sfx, 880, 22050)):
        subprocess.run(
            [FFMPEG, "-y", "-f", "lavfi", "-i",
             f"sine=frequency={freq}:duration=3", "-ar", str(rate),
             "-c:a", "libmp3lame", str(path)],
            check=True, capture_output=True)
    out_dir = tmp_path / "videos_finais"
    out_dir.mkdir()
    monkeypatch.setattr(desktop_node, "OUTPUT_DIR", str(out_dir))
    monkeypatch.setattr(
        desktop_node, "detect_best_encoder",
        lambda: {"encoder": "libx264", "preset": "ultrafast",
                 "pix_fmt": "yuv420p", "args": []})
    monkeypatch.setattr(desktop_node, "fetch_background_music",
                        lambda mood: str(music))
    monkeypatch.chdir(tmp_path)
    job_data = {"skip_shorts": True, "_pilot_result": {}}
    assert desktop_node.assemble_production(
        "synthetic-music", scenes, audio, srt, "T", [0.3] * 7,
        2.1, job_data, sfx_paths=[str(sfx)] + [None] * 6) is True
    thumb = tmp_path / "thumb.jpg"
    subprocess.run(
        [FFMPEG, "-y", "-f", "lavfi", "-i",
         "color=c=red:s=720x1280", "-frames:v", "1", str(thumb)],
        check=True, capture_output=True)
    short_job = {"skip_background_music": True,
                 "_pilot_result": {}}
    assert desktop_node.assemble_production(
        "synthetic-short", scenes, audio, srt, "T", [0.3] * 7,
        2.1, short_job, is_short=True,
        thumb_path=str(thumb)) is True


def test_audit_sync_gate_rejects_mute_tail():
    # Auditoria piloto 60s: MP4 65,9s vs audio 59,2s.
    ok, reason = desktop_node.sync_gate(65.9, 59.2)
    assert ok is False and "sync" in reason
    assert desktop_node.sync_gate(59.4, 59.2)[0] is True
    assert desktop_node.sync_gate(None, 59.2)[0] is False
    assert desktop_node.sync_gate(59.2, 0)[0] is False


def test_sync_gate_probe_failure_never_self_compares():
    # Review PR #35: probe falhou nao pode virar sync ok comparando
    # total_audio_sec consigo mesmo no call site.
    assert desktop_node.sync_gate(None, None)[0] is False
    import inspect
    src = inspect.getsource(desktop_node.render_video) \
        if hasattr(desktop_node, "render_video") else ""
    if not src:
        import pathlib
        src = pathlib.Path(desktop_node.__file__).read_text(
            encoding="utf-8", errors="ignore")
    assert "sync_gate(_v_dur, _a_dur)" in src


def test_filter_complex_option_old_and_new_ffmpeg(monkeypatch):
    # -filter_complex_script: depreciado no FFmpeg 8, removido no 9
    # ("Unrecognized option" recusava o render). -/filter_complex
    # não existe em FFmpeg antigo. A escolha é por capacidade.
    class _Res:
        def __init__(self, stdout):
            self.stdout = stdout
            self.stderr = ""
            self.returncode = 0

    def fake_run_factory(version_line, help_text=""):
        def fake_run(args, **kwargs):
            if "-version" in args:
                return _Res(version_line)
            return _Res(help_text)
        return fake_run

    cases = [
        # (exe único p/ não reusar cache, versão, help, esperado)
        ("ffmpeg-old-6", "ffmpeg version 6.1.1 Copyright", "",
         "-filter_complex_script"),
        ("ffmpeg-8", "ffmpeg version 8.0 Copyright", "",
         "-/filter_complex"),
        ("ffmpeg-9", "ffmpeg version 9.1 Copyright", "",
         "-/filter_complex"),
        ("ffmpeg-n7", "ffmpeg version n7.1 Copyright",
         "-filter_complex_script <filename>  read graph",
         "-filter_complex_script"),
        ("ffmpeg-git-new", "ffmpeg version N-120000-gabcdef",
         "-filter_complex <graph>  create a complex filtergraph",
         "-/filter_complex"),
        ("ffmpeg-git-old", "ffmpeg version N-110000-gabcdef",
         "-filter_complex_script <filename>  read graph",
         "-filter_complex_script"),
    ]
    for exe, version_line, help_text, expected in cases:
        monkeypatch.setattr(
            desktop_node.subprocess, "run",
            fake_run_factory(version_line, help_text))
        assert desktop_node._filter_complex_file_option(exe) == \
            expected, exe

    # Probe que explode mantém o comportamento antigo, sem quebrar.
    def boom(args, **kwargs):
        raise OSError("ffmpeg ausente")

    monkeypatch.setattr(desktop_node.subprocess, "run", boom)
    assert desktop_node._filter_complex_file_option(
        "ffmpeg-missing") == "-filter_complex_script"


def test_validator_accepts_pipa_music_ducking_graph():
    graph = ("[1:v]scale=1920:1080,setsar=1[v_final];"
             "[0:a]loudnorm=I=-14:TP=-1.5:LRA=11[voice];"
             "[voice]asplit=2[voice_mix][voice_key];"
             "[8:a]volume=0.10,aloop=loop=-1:size=2e+09[bgm_raw];"
             "[bgm_raw][voice_key]sidechaincompress="
             "threshold=0.03:ratio=8:attack=20:release=300[bgm];"
             "[voice_mix][bgm]amix=inputs=2:duration=first:"
             "normalize=0,loudnorm=I=-14:TP=-1.5:LRA=11,"
             "aresample=48000[a_final]")
    assert desktop_node.validate_filter_complex_media_types(
        graph) == []
