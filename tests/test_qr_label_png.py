import ast, os, re, shutil, subprocess, tempfile
from PIL import Image

_src = open(os.path.join(os.path.dirname(__file__), "..", "desktop_node.py"),
            encoding="utf-8").read()
_tree = ast.parse(_src)
_want = {"ffmpeg_error_tail", "ffmpeg_filter_path_escape", "_safe_relpath",
         "generate_qr_label_png", "qr_overlay_filter"}
_ns = {"os": os, "re": re, "QR_OVERLAY_SIZE": 220,
       "QR_OVERLAY_MARGIN": 48, "QR_LABEL_WIDTH": 760,
       "QR_LABEL_HEIGHT": 92}
for _n in _tree.body:
    if isinstance(_n, ast.FunctionDef) and _n.name in _want:
        exec(compile(ast.Module([_n], []), "desktop_node.py", "exec"), _ns)

def test_error_tail_keeps_real_error():
    err = ("ffmpeg version 8.0\nbuilt with gcc\nconfiguration: --enable-whisper\n"
           "libavutil 60.26.101\nFontconfig error: Cannot load default config\n"
           "[Parsed_drawtext] Cannot find a valid font\n"
           "Error initializing filter 'drawtext'\n")
    tail = _ns["ffmpeg_error_tail"](err)
    assert "Cannot find a valid font" in tail
    assert "ffmpeg version" not in tail and "libavutil" not in tail

def test_error_tail_redacts_secrets():
    tail=_ns["ffmpeg_error_tail"]("GET https://x.test/a?api_key=abc123&pc=me token=zzz Bearer qqq")
    assert "abc123" not in tail and "zzz" not in tail and "qqq" not in tail

def test_windows_path_escape():
    got = _ns["ffmpeg_filter_path_escape"](r"C:\Users\Derik\my subs [1].srt")
    assert got == r"C\:/Users/Derik/my subs \[1\].srt", got

def test_label_png_and_filter_no_drawtext():
    with tempfile.TemporaryDirectory() as td:
        qr = os.path.join(td, "qr.png"); Image.new("RGB", (220, 220), "white").save(qr)
        lab = os.path.join(td, "label.png")
        ok, why = _ns["generate_qr_label_png"](
            {"label": "TOOL IN DESCRIPTION",
             "disclosure": "Affiliate link - no extra cost"}, lab)
        assert ok, why
        assert Image.open(lab).size == (760, 92)
        fx = _ns["qr_overlay_filter"](qr, 1920, 1080, windows=[[0, 2]],
                                     label={"label": "x"},
                                     label_input_index=2)
        assert fx and "drawtext" not in fx and "[2:v]" in fx
        # Sem PNG/input: QR segue, rotulo omitido (fallback caller).
        fx2 = _ns["qr_overlay_filter"](qr, 1920, 1080, windows=[[0, 2]],
                                      label={"label": "x"})
        assert fx2 and "drawtext" not in fx2 and "[2:v]" not in fx2
        ok, _ = _ns["generate_qr_label_png"](None, lab)
        assert not ok

def test_synthetic_ffmpeg_subtitle_qr_label():
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return
    with tempfile.TemporaryDirectory() as td:
        qr = os.path.join(td, "qr.png"); Image.new("RGB", (220, 220), "white").save(qr)
        lab = os.path.join(td, "label.png")
        assert _ns["generate_qr_label_png"](
            {"label": "TOOL IN DESCRIPTION",
             "disclosure": "Affiliate link"}, lab)[0]
        srt = os.path.join(td, "subs test.srt")
        open(srt, "w", encoding="utf-8").write(
            "1\n00:00:00,000 --> 00:00:01,500\nHello affiliate\n")
        fx = _ns["qr_overlay_filter"](qr, 1280, 720, windows=[[0, 2]],
                                     label={"label": "x"},
                                     label_input_index=2)
        safe = _ns["ffmpeg_filter_path_escape"](srt)
        graph = fx + (f"subtitles='{safe}':force_style="
                      "'Alignment=2,FontSize=18,MarginV=30,"
                      "PrimaryColour=&H00FFFF&'[vout]")
        out = os.path.join(td, "out.mp4")
        res = subprocess.run(
            [ffmpeg, "-y", "-f", "lavfi", "-i",
             "color=c=navy:s=1280x720:r=30:d=2",
             "-loop", "1", "-i", qr, "-loop", "1", "-i", lab,
             "-filter_complex", graph, "-map", "[vout]",
             "-c:v", "libx264", "-preset", "ultrafast",
             "-pix_fmt", "yuv420p", "-t", "2", out],
            capture_output=True, text=True, timeout=120)
        assert res.returncode == 0, _ns["ffmpeg_error_tail"](res.stderr)
        assert os.path.getsize(out) > 1000

if __name__ == "__main__":
    test_error_tail_keeps_real_error(); test_error_tail_redacts_secrets(); test_windows_path_escape()
    test_label_png_and_filter_no_drawtext()
    test_synthetic_ffmpeg_subtitle_qr_label(); print("5/5 passed")
