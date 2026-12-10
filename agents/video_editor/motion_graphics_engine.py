"""
Motion Graphics Engine (Sprint P0.14).
Aplica overlays gráficos animados com entrada/saída e área segura (sem cobrir legendas).
"""
from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Tuple


def apply_motion_graphic_overlay(
    input_clip: Path,
    output_clip: Path,
    motion_spec: str,
    duration_s: float,
) -> Tuple[bool, str]:
    """
    Aplica um elemento gráfico animado (keyword_highlight, concept_callout,
    timeline_historical, data_flow_diagram) no topo seguro do vídeo (y=70..140)
    para não colidir com as legendas na parte inferior.
    """
    if not motion_spec or motion_spec == "none":
        return False, "none"

    kind, _, label = motion_spec.partition(":")
    text = (label or kind).strip().replace("'", "").replace(":", " -")
    fade_out = max(0.4, duration_s - 0.4)
    # Movimento horizontal suave de entrada + barra de destaque no terço superior
    vf = (
        f"drawbox=x=60:y=64:w=iw-120:h=68:color=black@0.62:t=fill:enable='between(t,0.2,{fade_out:.2f})',"
        f"drawbox=x=60:y=64:w=8:h=68:color=0x00D4FF@0.95:t=fill:enable='between(t,0.2,{fade_out:.2f})',"
        f"drawtext=text='{text}':fontcolor=white:fontsize=34:x='if(lt(t,0.5),80+(1-t/0.5)*40,80)':y=82"
        f":enable='between(t,0.2,{fade_out:.2f})'"
    )
    try:
        subprocess.run(
            [
                "ffmpeg", "-y", "-i", str(input_clip),
                "-vf", vf,
                "-c:v", "libx264", "-preset", "fast", "-crf", "22", "-pix_fmt", "yuv420p",
                "-an", str(output_clip),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return True, kind
    except Exception:
        return False, "fallback_skipped"
