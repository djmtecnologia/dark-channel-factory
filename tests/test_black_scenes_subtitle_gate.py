"""Regressão vídeo US 11/12/2026: preto após 1ª cena + legenda duplicada.

Causas: (1) cue zoom em imagem anexava 2º zoompan pós-trim, expandindo o
segmento e apagando no fade-out; (2) .srt sidecar com mesmo nome do MP4
era auto-carregado pelo player sobre a legenda queimada.

Importar desktop_node tem efeitos pesados; extrai só as funções via AST.
"""
import ast
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


def _load():
    src = (Path(__file__).resolve().parents[1] / "desktop_node.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    wanted = {
        "_apply_visual_cue_fx",
        "duplicate_subtitle_sidecar",
        "_frame_top_luma",
        "quality_gate_black_and_subtitle",
    }
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in wanted]
    assert {n.name for n in nodes} == wanted, {n.name for n in nodes}
    ns = {"os": os, "re": re, "subprocess": subprocess, "ffmpeg_exe": "ffmpeg"}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "desktop_node.py", "exec"), ns)
    return ns


NS = _load()
BASE_IMAGE_FX = (
    "scale=4000:-1,zoompan=z='min(zoom+0.004,1.6)':d=136:s=1280x720,"
    "scale=1280:720,fps=30,trim=duration=4.5"
)


class TestBlackScenesSubtitleGate(unittest.TestCase):
    def test_image_zoom_cue_no_second_zoompan(self):
        for cue in ("zoom_in", "zoom_out"):
            out = NS["_apply_visual_cue_fx"](BASE_IMAGE_FX, [{"type": cue}], 4.5, is_image=True)
            self.assertEqual(out.count("zoompan"), 1)
            self.assertEqual(out, BASE_IMAGE_FX)

    def test_video_zoom_cue_still_applies(self):
        base = "scale=w=1280:h=720,crop=1280:720,fps=30,trim=duration=4.5"
        out = NS["_apply_visual_cue_fx"](base, [{"type": "zoom_in"}], 4.5, is_image=False)
        self.assertIn("crop=w='iw/1.15'", out)

    def test_duplicate_sidecar_vetoed(self):
        with tempfile.TemporaryDirectory() as tmp:
            video = os.path.join(tmp, "video_longo_x.mp4")
            Path(video).write_bytes(b"x")
            self.assertIsNone(NS["duplicate_subtitle_sidecar"](video))
            Path(os.path.join(tmp, "video_longo_x.srt")).write_text("1\n", encoding="utf-8")
            ok, reason = NS["quality_gate_black_and_subtitle"](video, 60)
            self.assertFalse(ok)
            self.assertIn("duplicada", reason)

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg ausente")
    def test_gate_vetoes_black_passes_color(self):
        def make(path, color):
            subprocess.run(
                ["ffmpeg", "-v", "error", "-y", "-f", "lavfi",
                 "-i", f"color=c={color}:s=320x180:r=30:d=6",
                 "-c:v", "libx264", "-pix_fmt", "yuv420p", path],
                check=True,
            )

        with tempfile.TemporaryDirectory() as tmp:
            black, color = os.path.join(tmp, "b.mp4"), os.path.join(tmp, "c.mp4")
            make(black, "black")
            make(color, "0x3366cc")
            ok, reason = NS["quality_gate_black_and_subtitle"](black, 6)
            self.assertFalse(ok)
            self.assertIn("pretas", reason)
            ok, _ = NS["quality_gate_black_and_subtitle"](color, 6)
            self.assertTrue(ok)


if __name__ == "__main__":
    unittest.main()
