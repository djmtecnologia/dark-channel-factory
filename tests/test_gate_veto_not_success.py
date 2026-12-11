"""Regressão log 12 en-US 11/12/2026: gate vetou (14/24) mas elite
anunciou sucesso; cenas PIL escuras (fundo 10,8,19) contadas como pretas;
thumbnail repetia falha DNS da Hugging Face a cada variante.
"""
import ast
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load_gate():
    src = (ROOT / "desktop_node.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    wanted = {"duplicate_subtitle_sidecar", "_frame_top_luma",
              "quality_gate_black_and_subtitle"}
    nodes = [n for n in tree.body
             if isinstance(n, ast.FunctionDef) and n.name in wanted]
    ns = {"os": os, "re": re, "subprocess": subprocess, "ffmpeg_exe": "ffmpeg"}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "desktop_node.py", "exec"), ns)
    return ns


class TestGateVetoNotSuccess(unittest.TestCase):
    def test_elite_failed_qc_is_not_success(self):
        src = (ROOT / "elite_production_test.py").read_text(encoding="utf-8")
        self.assertIn("if success is True:", src)
        self.assertNotIn("        if success:\n", src)
        self.assertIn("SEM aprovação total", src)

    def test_pil_background_not_near_black(self):
        src = (ROOT / "desktop_node.py").read_text(encoding="utf-8")
        self.assertNotIn("color=(10, 8, 19, 255)", src)

    def test_hf_router_endpoint_and_circuit_breaker(self):
        src = (ROOT / "agents/designer/thumbnail_generator.py").read_text(encoding="utf-8")
        self.assertIn("router.huggingface.co/hf-inference", src)
        self.assertNotIn("https://api-inference.huggingface.co", src)
        self.assertIn("_HF_UNAVAILABLE = True", src)
        self.assertIn("if _HF_UNAVAILABLE:", src)

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg ausente")
    def test_dark_content_passes_true_black_vetoed(self):
        ns = _load_gate()
        with tempfile.TemporaryDirectory() as tmp:
            dark = os.path.join(tmp, "dark.mp4")
            # Fundo escuro tipo PIL antigo + caixa/texto brilhante: média
            # baixa, pico alto = conteúdo, não preto.
            subprocess.run(
                ["ffmpeg", "-v", "error", "-y", "-f", "lavfi",
                 "-i", "color=c=0x0a0813:s=640x360:r=30:d=6",
                 "-vf", "drawbox=x=80:y=60:w=480:h=120:color=white:t=fill,"
                        "drawbox=x=80:y=220:w=320:h=40:color=yellow:t=fill",
                 "-c:v", "libx264", "-pix_fmt", "yuv420p", dark],
                check=True)
            ok, reason = ns["quality_gate_black_and_subtitle"](dark, 6)
            self.assertTrue(ok, reason)

            black = os.path.join(tmp, "black.mp4")
            subprocess.run(
                ["ffmpeg", "-v", "error", "-y", "-f", "lavfi",
                 "-i", "color=c=black:s=640x360:r=30:d=6",
                 "-c:v", "libx264", "-pix_fmt", "yuv420p", black],
                check=True)
            ok, reason = ns["quality_gate_black_and_subtitle"](black, 6)
            self.assertFalse(ok)
            self.assertIn("pretas", reason)


if __name__ == "__main__":
    unittest.main()
