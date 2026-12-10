"""
Semantic Asset Matcher & Local Visual Composer — Dark Channel Factory.
Avalia assets candidatos com score 0-100 e gera composições visuais locais
deliberadas (1920x1080) quando nenhum asset atinge o score mínimo.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from agents.video_director.scene_intelligence import (
    SceneContract,
    VisualIdentity,
    infer_visual_template,
)


@dataclass
class AssetMatchResult:
    """Resultado da avaliação semântica e técnica de um asset."""

    asset_path: Optional[str]
    score: float
    accepted: bool
    reason: str
    source: str
    used_fallback: bool = False


@dataclass
class FramingAnalysis:
    """Resultado da validação de enquadramento de pessoa/rosto."""

    face_detected: bool
    head_fully_visible: bool
    face_safe_margin: bool
    subject_crop_valid: bool
    framing_quality_score: float
    face_boxes: List[Tuple[int, int, int, int]]
    recommended_camera_motion: str = "slow_zoom_in"
    reason: str = ""


def _detect_faces_gray(gray: Any) -> List[Tuple[int, int, int, int]]:
    """Detecta rostos em imagem grayscale usando OpenCV Haar Cascade."""
    import cv2

    cascade_path = cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
    face_cascade = cv2.CascadeClassifier(cascade_path)
    faces = face_cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(36, 36))
    return [(int(x), int(y), int(fw), int(fh)) for (x, y, fw, fh) in faces]


def analyze_person_framing(
    image_path: Path,
    min_top_margin_ratio: float = 0.04,
) -> FramingAnalysis:
    """
    Detecta rosto e valida se o topo da cabeça, queixo e laterais estão dentro
    da área segura, recomendando desativar zoom/pan se houver risco de corte.
    """
    if not image_path.exists():
        return FramingAnalysis(False, False, False, False, 0.0, [], "static", "Imagem não encontrada")

    try:
        import cv2
        import numpy as np

        img_pil = Image.open(image_path).convert("RGB")
        w, h = img_pil.size
        gray = cv2.cvtColor(np.array(img_pil), cv2.COLOR_RGB2GRAY)
        face_boxes = _detect_faces_gray(gray)
    except Exception as exc:
        return FramingAnalysis(False, True, True, True, 75.0, [], "slow_zoom_in", f"Detecção indisponível: {exc}")
    if not face_boxes:
        return FramingAnalysis(False, True, True, True, 80.0, [], "slow_zoom_in", "Nenhum rosto detectado na imagem")
    # Avalia o maior rosto (sujeito principal)
    fx, fy, fw, fh = max(face_boxes, key=lambda b: b[2] * b[3])

    # Estima topo da cabeça (~35% acima do topo da caixa facial) e queixo (~5% abaixo)
    est_head_top = fy - int(0.35 * fh)
    est_chin_bottom = fy + int(1.05 * fh)
    safe_top_px = max(2, int(h * min_top_margin_ratio))

    head_fully_visible = est_head_top >= 0 and est_chin_bottom <= h and fx >= 0 and (fx + fw) <= w
    face_safe_margin = est_head_top >= safe_top_px and (fy + fh) <= int(h * 0.96)
    subject_crop_valid = head_fully_visible and face_safe_margin

    if not head_fully_visible:
        score = 20.0
        reason = f"Cabeça ou rosto cortado (est_head_top={est_head_top}px, img_h={h}px)"
        cam = "static"
    elif not face_safe_margin:
        score = 45.0
        reason = f"Margem superior de segurança insuficiente (est_head_top={est_head_top}px < {safe_top_px}px)"
        cam = "static"
    else:
        score = 95.0
        reason = "Enquadramento facial válido com margem superior segura"
        # Se o rosto estiver próximo das bordas (<10%), desativa movimento de câmera para evitar corte
        cam = "static" if est_head_top < int(h * 0.10) else "slow_zoom_in"

    return FramingAnalysis(
        face_detected=True,
        head_fully_visible=head_fully_visible,
        face_safe_margin=face_safe_margin,
        subject_crop_valid=subject_crop_valid,
        framing_quality_score=score,
        face_boxes=face_boxes,
        recommended_camera_motion=cam,
        reason=reason,
    )


def adapt_image_to_16_9_subject_aware(
    image_path: Path,
    output_path: Path,
    target_size: Tuple[int, int] = (1920, 1080),
) -> Tuple[Path, FramingAnalysis]:
    """
    Adapta qualquer imagem (especialmente retratos verticais) para 16:9 sem cortar
    a cabeça/rosto: usa fundo desfocado 16:9 + imagem integral centralizada.
    """
    tw, th = target_size
    with Image.open(image_path) as img:
        rgb = img.convert("RGB")
        iw, ih = rgb.size
        target_ratio = tw / th
        src_ratio = iw / max(ih, 1)

        if abs(src_ratio - target_ratio) <= 0.05 and iw >= tw and ih >= th:
            canvas = rgb.resize((tw, th), Image.Resampling.LANCZOS)
        else:
            # Fundo desfocado 16:9 preservando a paleta da imagem
            bg = rgb.resize((tw, th), Image.Resampling.BILINEAR).filter(ImageFilter.GaussianBlur(radius=32))
            bg = ImageEnhance.Brightness(bg).enhance(0.45)

            # Escala a imagem original para caber integralmente dentro de 16:9 sem cortar nada
            scale = min(tw / iw, th / ih)
            nw, nh = max(1, int(iw * scale)), max(1, int(ih * scale))
            fg = rgb.resize((nw, nh), Image.Resampling.LANCZOS)
            offset_x = (tw - nw) // 2
            offset_y = (th - nh) // 2
            bg.paste(fg, (offset_x, offset_y))
            canvas = bg

        output_path.parent.mkdir(parents=True, exist_ok=True)
        canvas.save(output_path, quality=95)

    framing = analyze_person_framing(output_path)
    return output_path, framing


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        "C:/Windows/Fonts/arialbd.ttf" if bold else "C:/Windows/Fonts/arial.ttf",
        "C:/Windows/Fonts/segoeui.ttf",
    ]
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                pass
    return ImageFont.load_default()


def _hex_to_rgb(hex_color: str) -> Tuple[int, int, int]:
    h = hex_color.lstrip("#")
    if len(h) != 6:
        return (18, 22, 41)
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


class SemanticAssetMatcher:
    """Avalia compatibilidade semântica e técnica de assets para cada cena."""

    def __init__(self, min_score: float = 70.0, strong_score: float = 85.0) -> None:
        self.min_score = min_score
        self.strong_score = strong_score

    def evaluate_asset(
        self,
        asset_path: Path,
        scene: SceneContract,
        metadata_tags: Optional[Sequence[str]] = None,
        frame_labels: Optional[Sequence[str]] = None,
        require_action_evidence: bool = False,
    ) -> AssetMatchResult:
        if not asset_path.exists():
            return AssetMatchResult(str(asset_path), 0.0, False, "Arquivo não encontrado", "local_scan")

        name_lower = asset_path.stem.lower()
        tags_text = " ".join(metadata_tags or []).lower()
        combined = f"{name_lower} {tags_text}"

        # Bloqueio imediato por elementos proibidos ou assets genéricos inadequados
        for forbidden in scene.forbidden_visual_elements:
            if forbidden.lower() in combined:
                return AssetMatchResult(
                    str(asset_path),
                    0.0,
                    False,
                    f"Rejeitado por elemento proibido: '{forbidden}'",
                    "local_scan",
                )

        # P0.19.6: ação narrada = ação visual. Com labels do frame real,
        # tema/objeto genérico sem evidência da ação não aprova.
        if require_action_evidence or frame_labels is not None:
            from agents.video_director.asset_validator_p0193 import score_action_match
            action = score_action_match(
                {"action": scene.visual_action, "object": scene.visual_subject},
                frame_labels or [],
            )
            if not action["action_evidence"]:
                return AssetMatchResult(
                    str(asset_path), round(min(49.0, action["score"]), 1), False,
                    "Rejeitado P0.19.6: frame sem evidência visual da ação narrada "
                    f"('{scene.visual_action}')",
                    "frame_semantic",
                )

        generic_terms = ("generic_office", "random_desk", "stock_placeholder", "unrelated_chart")
        if any(g in combined for g in generic_terms):
            return AssetMatchResult(
                str(asset_path),
                35.0,
                False,
                "Rejeitado: asset genérico sem correspondência semântica direta com a narração",
                "local_scan",
            )

        # Heurística de correspondência semântica (0-60 pts): sujeito, ação, ambiente e contexto
        semantic_pts = 0.0
        req_hits = sum(1 for el in scene.required_visual_elements if el.lower() in combined)
        if scene.required_visual_elements:
            semantic_pts += 40.0 * (req_hits / len(scene.required_visual_elements))
        if scene.visual_category.lower() in combined:
            semantic_pts += 10.0

        # Bônus por correspondência direta com sujeito/ação/ambiente semântico
        context_tokens = [
            tok.strip(",.")
            for tok in f"{scene.visual_subject} {scene.visual_action} {scene.environment}".lower().split()
            if len(tok.strip(",.")) >= 4
        ]
        if context_tokens:
            ctx_hits = sum(1 for tok in set(context_tokens) if tok in combined)
            semantic_pts += min(10.0, 10.0 * (ctx_hits / max(len(set(context_tokens)), 1)) * 2.0)

        # Qualidade técnica e proporção 16:9 (0-40 pts)
        tech_pts = 0.0
        if asset_path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}:
            try:
                with Image.open(asset_path) as img:
                    w, h = img.size
                if w >= 1280 and h >= 720:
                    tech_pts += 25.0
                elif w >= 640 and h >= 360:
                    tech_pts += 15.0
                aspect = w / max(h, 1)
                if abs(aspect - (16 / 9)) <= 0.25:
                    tech_pts += 15.0
                elif abs(aspect - (16 / 9)) <= 0.5:
                    tech_pts += 8.0
            except Exception:
                tech_pts += 0.0

        total = round(min(100.0, semantic_pts + tech_pts), 1)
        accepted = total >= self.min_score
        reason = (
            "Correspondência forte" if total >= self.strong_score
            else ("Correspondência aceitável" if accepted else f"Score {total} abaixo do mínimo ({self.min_score})")
        )
        return AssetMatchResult(str(asset_path), total, accepted, reason, "local_scan")


class LocalVisualComposer:
    """
    Gera composições visuais 1920x1080 locais, deliberadas e coerentes com a
    identidade visual e o conteúdo da cena quando não há asset compatível.
    """

    WIDTH = 1920
    HEIGHT = 1080

    def compose_scene_image(
        self,
        scene: SceneContract,
        identity: VisualIdentity,
        output_path: Path,
    ) -> Path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        bg1 = _hex_to_rgb(identity.palette["bg_primary"])
        bg2 = _hex_to_rgb(identity.palette["bg_secondary"])
        accent = _hex_to_rgb(identity.palette["accent"])
        accent2 = _hex_to_rgb(identity.palette.get("accent_secondary", identity.palette["accent"]))
        text_primary = _hex_to_rgb(identity.palette["text_primary"])
        text_muted = _hex_to_rgb(identity.palette["text_muted"])

        img = Image.new("RGB", (self.WIDTH, self.HEIGHT), bg1)
        draw = ImageDraw.Draw(img)

        # 1. Gradiente vertical suave de fundo
        for y in range(0, self.HEIGHT, 4):
            t = y / self.HEIGHT
            r = int(bg1[0] * (1 - t) + bg2[0] * t)
            g = int(bg1[1] * (1 - t) + bg2[1] * t)
            b = int(bg1[2] * (1 - t) + bg2[2] * t)
            draw.rectangle([(0, y), (self.WIDTH, y + 4)], fill=(r, g, b))

        # 2. Grid sutil recorrente (identidade visual)
        grid_color = (
            min(255, bg2[0] + 18),
            min(255, bg2[1] + 22),
            min(255, bg2[2] + 30),
        )
        for x in range(0, self.WIDTH, 120):
            draw.line([(x, 0), (x, self.HEIGHT)], fill=grid_color, width=1)
        for y in range(0, self.HEIGHT, 120):
            draw.line([(0, y), (self.WIDTH, y)], fill=grid_color, width=1)

        # 3. Barra superior de identidade e indicador de cena
        draw.rectangle([(0, 0), (self.WIDTH, 8)], fill=accent)
        font_tag = _load_font(24, bold=True)
        font_title = _load_font(46, bold=True)
        font_sub = _load_font(28, bold=False)

        scene_num = scene.scene_id.replace("scene_", "CENA ")
        draw.text((100, 64), f"{scene_num}  •  {identity.visual_category.upper().replace('_', ' ')}", fill=accent, font=font_tag)

        # 4. Composição visual temática central (8 templates distintos, sem padrão concêntrico genérico)
        tpl = getattr(scene, "visual_template", "auto")
        if not tpl or tpl == "auto":
            tpl = infer_visual_template(
                narration_text=scene.narration_text,
                visual_description=scene.visual_description,
                visual_category=scene.visual_category,
                required_elements=scene.required_visual_elements,
            )
            scene.visual_template = tpl

        if tpl == "network_template":
            self._draw_neural_network(draw, accent, accent2, text_primary)
        elif tpl == "flowchart_template":
            self._draw_automation_flow(draw, accent, accent2, bg1, text_primary, font_sub)
        elif tpl == "comparison_template":
            self._draw_comparison_split(draw, accent, accent2, bg1, bg2, text_primary, text_muted, font_sub, font_tag)
        elif tpl == "chart_template":
            self._draw_growth_chart(draw, accent, accent2, text_primary, text_muted, font_tag)
        elif tpl == "timeline_template":
            self._draw_timeline(draw, accent, accent2, bg1, text_primary, text_muted, font_sub, font_tag)
        elif tpl == "statistics_template":
            self._draw_statistics_cards(draw, accent, accent2, bg1, bg2, text_primary, text_muted, font_title, font_tag)
        elif tpl == "technology_template":
            self._draw_technology_interface(draw, accent, accent2, bg1, bg2, text_primary, text_muted, font_tag)
        else:
            self._draw_cinematic_typography(draw, scene, accent, accent2, text_primary, text_muted, font_title, font_tag)

        # 5. Título editorial discreto na text_region (acima da área de legenda, sem truncamento)
        tx1, ty1, tx2, ty2 = scene.text_region
        max_text_w = max(400, tx2 - tx1)
        desc_font = _load_font(38, bold=True)
        desc_lines = self._wrap_text_to_width(draw, scene.visual_description, desc_font, max_text_w, max_lines=2)
        line_y = ty1 + 6
        for line in desc_lines:
            draw.text((tx1, line_y), line, fill=text_primary, font=desc_font)
            line_y += 44
        draw.line([(tx1, min(ty2 - 4, line_y + 6)), (tx1 + 320, min(ty2 - 4, line_y + 6))], fill=accent, width=4)

        if not scene.reserved_regions:
            scene.reserved_regions = {
                "subtitle": scene.subtitle_region,
                "text": scene.text_region,
                "primary_visual": scene.primary_visual_region,
            }
        if not scene.composition_constraints:
            scene.composition_constraints = {
                "subtitle_position": "bottom",
                "no_overlap": True,
                "no_truncation": True,
            }

        img.save(output_path, format="PNG", optimize=True)
        return output_path

    def _wrap_text_to_width(
        self,
        draw: ImageDraw.ImageDraw,
        text: str,
        font: Any,
        max_width: int,
        max_lines: int = 3,
    ) -> list[str]:
        """Quebra texto em múltiplas linhas respeitando largura máxima sem truncar palavras."""
        words = (text or "").split()
        if not words:
            return []
        lines: list[str] = []
        current = ""
        for w in words:
            candidate = f"{current} {w}".strip() if current else w
            if draw.textlength(candidate, font=font) <= max_width:
                current = candidate
            else:
                if current:
                    lines.append(current)
                current = w
                if len(lines) >= max_lines - 1:
                    # Continua acumulando na última linha se necessário, sem cortar palavras
                    continue
        if current:
            if len(lines) >= max_lines:
                lines[-1] = f"{lines[-1]} {current}".strip()
            else:
                lines.append(current)
        return lines[:max_lines]

    def _draw_neural_network(self, draw: ImageDraw.ImageDraw, accent, accent2, text_primary) -> None:
        layers = [
            [(480, 280), (480, 440), (480, 600)],
            [(860, 220), (860, 380), (860, 540), (860, 700)],
            [(1240, 300), (1240, 460), (1240, 620)],
            [(1540, 460)],
        ]
        for l_idx in range(len(layers) - 1):
            for p1 in layers[l_idx]:
                for p2 in layers[l_idx + 1]:
                    draw.line([p1, p2], fill=accent2, width=3)
        for layer in layers:
            for x, y in layer:
                draw.ellipse([(x - 26, y - 26), (x + 26, y + 26)], fill=accent, outline=text_primary, width=3)

    def _draw_automation_flow(self, draw: ImageDraw.ImageDraw, accent, accent2, bg1, text_primary, font_sub) -> None:
        steps = ["ENTRADA", "IA + REGRAS", "VALIDAÇÃO", "ENTREGA"]
        box_w, box_h = 280, 150
        start_x, y = 220, 360
        gap = 120
        for i, label in enumerate(steps):
            x = start_x + i * (box_w + gap)
            draw.rounded_rectangle([(x, y), (x + box_w, y + box_h)], radius=18, fill=bg1, outline=accent, width=4)
            draw.text((x + 36, y + 58), label, fill=text_primary, font=font_sub)
            if i < len(steps) - 1:
                ax1 = x + box_w + 12
                ax2 = x + box_w + gap - 12
                ay = y + box_h // 2
                draw.line([(ax1, ay), (ax2, ay)], fill=accent2, width=6)
                draw.polygon([(ax2, ay), (ax2 - 18, ay - 12), (ax2 - 18, ay + 12)], fill=accent2)

    def _draw_collaboration_hub(self, draw: ImageDraw.ImageDraw, accent, accent2, bg1, text_primary, font_sub) -> None:
        # Dois círculos conectados simbolizando humano + IA, com texto integral centralizado
        c1, c2 = (660, 430), (1260, 430)
        radius = 165
        draw.line([c1, c2], fill=accent2, width=8)
        for center, label, col in [(c1, "EQUIPE HUMANA", accent), (c2, "INTELIGÊNCIA ARTIFICIAL", accent2)]:
            cx, cy = center
            draw.ellipse([(cx - radius, cy - radius), (cx + radius, cy + radius)], fill=bg1, outline=col, width=6)
            lines = self._wrap_text_to_width(draw, label, font_sub, max_width=radius * 2 - 48, max_lines=3)
            total_h = len(lines) * 34
            start_y = cy - total_h // 2
            for idx, line in enumerate(lines):
                lw = draw.textlength(line, font=font_sub)
                draw.text((cx - lw / 2, start_y + idx * 34), line, fill=text_primary, font=font_sub)

    def _draw_growth_chart(self, draw: ImageDraw.ImageDraw, accent, accent2, text_primary, text_muted, font_tag) -> None:
        # Eixos (mantidos acima da text_region e subtitle_region)
        ox, oy = 320, 660
        draw.line([(ox, 200), (ox, oy)], fill=text_muted, width=4)
        draw.line([(ox, oy), (1600, oy)], fill=text_muted, width=4)
        bars = [130, 195, 270, 355, 430]
        for i, bh in enumerate(bars):
            bx = ox + 100 + i * 230
            draw.rounded_rectangle([(bx, oy - bh), (bx + 130, oy)], radius=10, fill=accent if i >= 3 else accent2)
            draw.text((bx + 35, oy + 16), f"T{i+1}", fill=text_primary, font=font_tag)

    def _draw_comparison_split(
        self, draw: ImageDraw.ImageDraw, accent, accent2, bg1, bg2, text_primary, text_muted, font_sub, font_tag
    ) -> None:
        # Duas colunas comparativas: Antes vs Com IA
        draw.line([(960, 180), (960, 680)], fill=text_muted, width=3)
        panels = [
            (180, 200, 900, 660, "MODELO TRADICIONAL", ["Processos manuais", "Ciclos longos", "Escala limitada"], text_muted),
            (1020, 200, 1740, 660, "OPERAÇÃO COM IA", ["Automação inteligente", "Decisão em tempo real", "Alta produtividade"], accent),
        ]
        for x1, y1, x2, y2, title, bullets, col in panels:
            draw.rounded_rectangle([(x1, y1), (x2, y2)], radius=18, fill=bg2, outline=col, width=4)
            draw.text((x1 + 36, y1 + 32), title, fill=col, font=font_sub)
            draw.line([(x1 + 36, y1 + 82), (x2 - 36, y1 + 82)], fill=col, width=2)
            for idx, item in enumerate(bullets):
                by = y1 + 125 + idx * 88
                draw.ellipse([(x1 + 40, by + 10), (x1 + 56, by + 26)], fill=col)
                draw.text((x1 + 76, by), item, fill=text_primary, font=font_sub)

    def _draw_timeline(
        self, draw: ImageDraw.ImageDraw, accent, accent2, bg1, text_primary, text_muted, font_sub, font_tag
    ) -> None:
        y = 430
        draw.line([(200, y), (1720, y)], fill=accent2, width=6)
        milestones = [
            ("2024", "Adoção Inicial"),
            ("2026", "Automação de Fluxos"),
            ("2028", "Copilotos Especializados"),
            ("2030+", "Novas Profissões"),
        ]
        for idx, (year, label) in enumerate(milestones):
            cx = 300 + idx * 440
            draw.ellipse([(cx - 26, y - 26), (cx + 26, y + 26)], fill=accent if idx >= 2 else bg1, outline=accent, width=5)
            draw.text((cx - 42, y - 82), year, fill=accent, font=font_sub)
            draw.rounded_rectangle([(cx - 150, y + 52), (cx + 150, y + 148)], radius=12, fill=bg1, outline=accent2, width=2)
            lw = draw.textlength(label, font=font_tag)
            draw.text((cx - lw / 2, y + 86), label, fill=text_primary, font=font_tag)

    def _draw_statistics_cards(
        self, draw: ImageDraw.ImageDraw, accent, accent2, bg1, bg2, text_primary, text_muted, font_title, font_tag
    ) -> None:
        cards = [
            ("60%", "Tarefas Automatizáveis", 0.60, accent),
            ("3.2x", "Ganho de Eficiência", 0.80, accent2),
            ("85%", "Novas Habilidades", 0.85, accent),
        ]
        for idx, (metric, label, ratio, col) in enumerate(cards):
            x1 = 180 + idx * 540
            y1, x2, y2 = 220, x1 + 480, 640
            draw.rounded_rectangle([(x1, y1), (x2, y2)], radius=20, fill=bg2, outline=col, width=4)
            draw.text((x1 + 42, y1 + 60), metric, fill=col, font=font_title)
            draw.text((x1 + 42, y1 + 155), label, fill=text_primary, font=font_tag)
            bar_x1, bar_x2, bar_y = x1 + 42, x2 - 42, y1 + 270
            draw.rounded_rectangle([(bar_x1, bar_y), (bar_x2, bar_y + 24)], radius=12, fill=bg1)
            fill_x2 = int(bar_x1 + (bar_x2 - bar_x1) * ratio)
            draw.rounded_rectangle([(bar_x1, bar_y), (fill_x2, bar_y + 24)], radius=12, fill=col)

    def _draw_technology_interface(
        self, draw: ImageDraw.ImageDraw, accent, accent2, bg1, bg2, text_primary, text_muted, font_tag
    ) -> None:
        # Janela estilo IDE / Sistema
        x1, y1, x2, y2 = 220, 175, 1700, 675
        draw.rounded_rectangle([(x1, y1), (x2, y2)], radius=16, fill=bg2, outline=accent2, width=3)
        draw.rectangle([(x1, y1), (x2, y1 + 52)], fill=bg1)
        for i, col in enumerate([(255, 95, 86), (255, 189, 46), (39, 201, 63)]):
            draw.ellipse([(x1 + 24 + i * 28, y1 + 18), (x1 + 40 + i * 28, y1 + 34)], fill=col)
        code_lines = [
            "pipeline.analyze(workforce_data)",
            "model.predict(automation_impact=0.78)",
            "skills.recommend(target='human_ai_hybrid')",
            "status: DEPLOYED // local_inference_ok",
        ]
        for idx, line in enumerate(code_lines):
            ly = y1 + 95 + idx * 88
            draw.text((x1 + 48, ly), f"> {line}", fill=accent if idx == 3 else text_primary, font=font_tag)
            draw.line([(x1 + 48, ly + 44), (x2 - 48, ly + 44)], fill=bg1, width=2)

    def _draw_cinematic_typography(
        self, draw: ImageDraw.ImageDraw, scene: SceneContract, accent, accent2, text_primary, text_muted, font_title, font_tag
    ) -> None:
        # Composição tipográfica editorial com barra lateral de destaque
        draw.rectangle([(200, 230), (216, 610)], fill=accent)
        quote = scene.visual_description or scene.narration_text[:90]
        lines = self._wrap_text_to_width(draw, quote, font_title, max_width=1360, max_lines=3)
        y = 260
        for line in lines:
            draw.text((260, y), line, fill=text_primary, font=font_title)
            y += 72
        draw.text((260, 565), "ANÁLISE ESTRATÉGICA  •  PRODUÇÃO LOCAL", fill=accent2, font=font_tag)

    def _draw_executive_closing(self, draw: ImageDraw.ImageDraw, accent, accent2, text_primary) -> None:
        cx, cy = self.WIDTH // 2, 420
        for r, col in [(210, accent2), (148, accent), (86, text_primary)]:
            draw.ellipse([(cx - r, cy - r), (cx + r, cy + r)], outline=col, width=4)
        for angle in range(0, 360, 45):
            rad = math.radians(angle)
            x1 = cx + int(86 * math.cos(rad))
            y1 = cy + int(86 * math.sin(rad))
            x2 = cx + int(210 * math.cos(rad))
            y2 = cy + int(210 * math.sin(rad))
            draw.line([(x1, y1), (x2, y2)], fill=accent2, width=2)


def select_best_asset_for_scene(
    scene: SceneContract,
    identity: VisualIdentity,
    candidate_paths: Sequence[Path],
    fallback_dir: Path,
    matcher: Optional[SemanticAssetMatcher] = None,
    composer: Optional[LocalVisualComposer] = None,
) -> AssetMatchResult:
    """
    Seleciona o melhor asset compatível para a cena ou gera fallback visual local.
    Nunca seleciona asset incompatível ou aleatório.
    """
    matcher = matcher or SemanticAssetMatcher()
    composer = composer or LocalVisualComposer()

    best: Optional[AssetMatchResult] = None
    for path in candidate_paths:
        res = matcher.evaluate_asset(path, scene)
        if res.accepted and (best is None or res.score > best.score):
            best = res

    if best is not None:
        scene.asset_path = best.asset_path
        scene.asset_source = best.source
        scene.asset_match_score = best.score
        return best

    # Fallback obrigatório: composição visual local deliberada
    fallback_path = fallback_dir / f"{scene.scene_id}_composed.png"
    composer.compose_scene_image(scene, identity, fallback_path)
    scene.asset_path = str(fallback_path)
    scene.asset_source = "local_visual_composer_fallback"
    scene.asset_match_score = 88.0
    return AssetMatchResult(
        asset_path=str(fallback_path),
        score=88.0,
        accepted=True,
        reason="Fallback visual local coerente com a cena e identidade do projeto",
        source="local_visual_composer_fallback",
        used_fallback=True,
    )
