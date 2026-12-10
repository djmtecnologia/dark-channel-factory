"""
Subtitle Style & Validation (Sprint P0.19.2).
Padrão obrigatório: amarelo (#FFD700 / &H0000D7FF), Arial Bold,
32-36px em 1920x1080, contorno preto, sombra discreta, máximo 2 linhas.
"""
from __future__ import annotations

from typing import Any, Dict, List


P0192_SUBTITLE_STYLE: Dict[str, Any] = {
    "color_hex": "#FFD700",
    "ass_primary_colour": "&H0000D7FF",  # BGR for #FFD700
    "ass_outline_colour": "&H00000000",
    "font_name": "Arial",
    "bold": 1,
    "target_px_1080p": 34,
    "libass_font_size": 10,  # ~35px em 1080p (PlayResY=288)
    "outline": 2,
    "shadow": 1,
    "alignment": 2,  # bottom-center
    "margin_v_libass": 22,  # ~82px em 1080p
    "max_lines": 2,
}


def build_ffmpeg_force_style(style: Dict[str, Any] | None = None) -> str:
    s = style or P0192_SUBTITLE_STYLE
    return (
        f"FontName={s['font_name']},Bold={s['bold']},FontSize={s['libass_font_size']},"
        f"PrimaryColour={s['ass_primary_colour']},OutlineColour={s['ass_outline_colour']},"
        f"Outline={s['outline']},Shadow={s['shadow']},Alignment={s['alignment']},"
        f"MarginV={s['margin_v_libass']}"
    )


def format_semantic_two_lines(text: str, max_chars_per_line: int = 44) -> str:
    """Quebra a legenda em no máximo 2 linhas equilibradas por sentido."""
    words = text.strip().split()
    if len(text) <= max_chars_per_line or len(words) <= 3:
        return text.strip()
    mid = len(words) // 2
    line1 = " ".join(words[:mid])
    line2 = " ".join(words[mid:])
    return f"{line1}\n{line2}"


def validate_subtitle_style(style: Dict[str, Any]) -> Dict[str, Any]:
    """Rejeita legendas brancas ou acima do tamanho configurado."""
    issues: List[str] = []
    if style.get("color_hex", "").upper() != "#FFD700":
        issues.append(f"Cor inválida: {style.get('color_hex')} (esperado #FFD700).")
    if style.get("ass_primary_colour", "").upper() == "&H00FFFFFF":
        issues.append("Legenda branca (&H00FFFFFF) proibida.")
    px = int(style.get("target_px_1080p", 0))
    if not (32 <= px <= 36):
        issues.append(f"Tamanho {px}px fora do intervalo permitido (32-36px).")
    if int(style.get("max_lines", 99)) > 2:
        issues.append("Máximo de 2 linhas excedido.")

    return {
        "subtitle_color_verified": len([i for i in issues if "Cor" in i or "branca" in i]) == 0,
        "subtitle_font_size_verified": len([i for i in issues if "Tamanho" in i]) == 0,
        "subtitle_position_verified": style.get("alignment") == 2 and int(style.get("margin_v_libass", 0)) >= 18,
        "subtitle_readability_verified": len(issues) == 0,
        "issues": issues,
    }
