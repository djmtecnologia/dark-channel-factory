"""Retenção nível AI Search/Skill Leap/Magnates (Derik 26/12).

Documentário + ajuda + curiosidade: hook com resultado e pergunta
aberta, capítulos com mini-cliffhanger, payoff só no final,
veredito vale/não vale e tease do próximo vídeo. Valor primeiro: ensino da dor/solucao pratica e o video;
ChamaLead so mid-roll curto (<=15%) + QR final.
Módulo puro: mede e gateia, nunca inventa demo/resultado.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Sequence

DEMO_TARGET_RATIO = 0.15
DEMO_MIN_RATIO = 0.0
DEMO_MAX_RATIO = 0.15
BROLL_MAX_SECONDS = 5.0
PATTERN_INTERRUPT_EVERY = (30.0, 45.0)
_OPEN_LOOP = re.compile(
    r"(?i)\b(but|mas|pero|mais|aber|however)\b[\s\S]{0,220}?"
    r"\b(way (two|three|four|five|six|seven)|step \d|"
    r"chapter|cap[ií]tulo|chapitre|kapitel|checklist|"
    r"next video|pr[oó]ximo v[ií]deo|prochaine vid[eé]o|"
    r"n[aä]chstes video)\b|\?")
_PAYOFF = re.compile(r"(?i)\bpayoff\b|here is the answer|"
                     r"the answer is|now the verdict")
_VERDICT = re.compile(
    r"(?i)verdict|worth it|skip it|vale|não vale|veredicto|"
    r"vale la pena|vaut le coup|lohnt sich|fazit")


def _seconds(shot: Dict[str, Any]) -> float:
    try:
        value = float(shot.get("duration_seconds") or 0)
    except (TypeError, ValueError):
        return 0.0
    return value if value > 0 else 0.0


def _is_demo(shot: Dict[str, Any]) -> bool:
    asset = shot.get("selected_asset") or {}
    return bool(shot.get("demo_first") or shot.get("demo_asset")
                or asset.get("source") == "demo_real"
                or shot.get("scene_kind") == "tool_demo")


def allocate_demo_first(shots: List[Dict[str, Any]], *,
                        target_ratio: float = DEMO_TARGET_RATIO
                        ) -> List[Dict[str, Any]]:
    """Marca planos demo até ~65% da duração (demo-first).

    Preferência: way_4 (demo narrada), depois planos de tela/
    dashboard/workflow, depois o resto — distribuídos ao longo do
    vídeo, nunca um bloco único. Cada plano demo ganha segmento
    rotativo da gravação + zoom progressivo p/ não repetir o mesmo
    trecho parado. Sem demo validada o chamador NÃO chama isto:
    B-roll nunca vira 'demo' por marcação.
    """
    total = sum(_seconds(s) for s in shots)
    if total <= 0:
        return shots
    target = total * min(max(target_ratio, 0.0), DEMO_MAX_RATIO)

    def _rank(shot):
        query = str(shot.get("query") or "").lower()
        if shot.get("section") == "way_4" or shot.get("way_number") == 4:
            tier = 0
        elif any(t in query for t in ("dashboard", "workflow",
                                      "automation", "screen",
                                      "demonstration", "software")):
            tier = 1
        elif shot.get("kind") == "graphic":
            tier = 3
        else:
            tier = 2
        return tier

    # Rodízio por seção: pega um plano de cada capítulo por vez,
    # p/ demo espalhada (documentário) e não concentrada.
    by_section: Dict[str, List[Dict[str, Any]]] = {}
    for shot in sorted(shots, key=lambda s: (_rank(s),
                                             s.get("index") or 0)):
        by_section.setdefault(str(shot.get("section") or ""), []).append(shot)
    ordered: List[Dict[str, Any]] = []
    while any(by_section.values()):
        for section in list(by_section):
            if by_section[section]:
                ordered.append(by_section[section].pop(0))
    demo_seconds = 0.0
    segment = 0
    offset_cursor = 0.0
    for shot in ordered:
        if demo_seconds >= target:
            shot.setdefault("visual_role", "broll_respiro")
            continue
        if shot.get("section") == "hook":
            shot.setdefault("visual_role", "hook")
            continue
        if shot.get("kind") == "graphic":
            shot.setdefault("visual_role", "graphic_card")
            continue
        # Valor primeiro (28/12): so mid-roll ChamaLead vira demo;
        # capitulos de ensino nunca viram tela de produto.
        if shot.get("section") not in ("midroll_chamalead",) and \
                shot.get("kind") != "demo" and not (
                    shot.get("section") == "way_4"
                    and not shot.get("visual_kind")):
            shot.setdefault("visual_role", "value_teaching")
            continue
        shot["demo_first"] = True
        shot["visual_role"] = "demo"
        shot["motion"] = "demo_zoom"
        shot["camera_motion"] = "demo_zoom"
        demo_seconds += _seconds(shot)
    # Segmentos cumulativos NA ORDEM DA TIMELINE (review PR #75):
    # atribuir na ordem de selecao (rodizio por secao) deixava
    # offsets fora de ordem no video e quebrava
    # test_segments_never_repeat. Timeline: crescente, sem
    # sobreposicao entre planos consecutivos.
    for shot in sorted((s for s in shots if s.get("demo_first")),
                       key=lambda s: s.get("index") or 0):
        shot["demo_segment_offset_seconds"] = round(offset_cursor, 3)
        shot["demo_segment_index"] = segment
        shot["demo_zoom"] = {
            "from": 1.0, "to": 1.08,
            "highlight": ("center", "left_third",
                          "right_third")[segment % 3]}
        # +1ms: sem isso epsilon de float fazia b.offset <
        # a.offset+a.duracao e o segmento "sobrepunha".
        offset_cursor += max(_seconds(shot) + 0.001, 11.0)  # stride VSL
        segment += 1
    # Pattern interrupt visual/sonoro a cada 30-45s.
    cursor = 0.0
    next_interrupt = PATTERN_INTERRUPT_EVERY[0]
    for shot in sorted(shots, key=lambda s: s.get("index") or 0):
        cursor += _seconds(shot)
        if cursor >= next_interrupt:
            shot["pattern_interrupt"] = True
            next_interrupt = cursor + 35.0
    return shots


def retention_report(script: Dict[str, Any],
                     shots: Sequence[Dict[str, Any]], *,
                     demo_expected: bool = True,
                     hook_valid: Any = None,
                     title: str = "",
                     thumbnail_text: str = "",
                     diagnostic: bool = False) -> Dict[str, Any]:
    scenes = [s for s in (script or {}).get("scenes") or []
              if isinstance(s, dict)]
    narrations = [str(s.get("narration") or "") for s in scenes]
    hook = narrations[0] if narrations else ""
    open_loops = sum(1 for text in narrations if _OPEN_LOOP.search(text))
    chapters = [{"section": s.get("section"),
                 "cliffhanger": bool(_OPEN_LOOP.search(
                     str(s.get("narration") or "")))}
                for s in scenes]
    payoff = any(_PAYOFF.search(t) for t in narrations[-2:])
    verdict = any(_VERDICT.search(t) for t in narrations[-2:])
    next_tease = bool(narrations and re.search(
        r"(?i)next video|próximo vídeo|próximo video|"
        r"prochaine vidéo|nächstes video", narrations[-1]))
    total = sum(_seconds(s) for s in shots or [])
    demo_seconds = sum(_seconds(s) for s in shots or [] if _is_demo(s))
    demo_ratio = round(demo_seconds / total, 3) if total else 0.0
    broll = [s for s in shots or [] if not _is_demo(s)
             and s.get("kind") != "graphic"]
    interrupts = [s for s in shots or [] if s.get("pattern_interrupt")]
    errors: List[str] = []
    if demo_expected and total >= 180 and demo_ratio > 0.20:
        errors.append(
            f"demo {demo_ratio:.0%} do tempo de tela acima do teto "
            f"{DEMO_MAX_RATIO:.0%} (valor primeiro, mid-roll curto)")
    if open_loops < 3:
        errors.append(f"open loops insuficientes: {open_loops} (<3)")
    if "?" not in hook:
        errors.append("hook sem pergunta aberta (open loop)")
    if not payoff:
        errors.append("sem payoff no final")
    if not verdict:
        errors.append("sem veredito vale/não vale")
    if not next_tease:
        errors.append("sem tease do próximo vídeo")
    thumb_words = len(re.findall(r"\S+", thumbnail_text or ""))
    title_low = (title or "").lower()
    thumb_coherence = {
        "words": thumb_words,
        "words_ok": thumb_words == 0 or 3 <= thumb_words <= 5,
        "title_has_tool_or_result": bool(re.search(
            r"(?i)\b(ai|tool|tools|cost|money|wasting|burning)\b",
            title_low)),
    }
    if thumbnail_text and not thumb_coherence["words_ok"]:
        errors.append("thumb fora de 3-5 palavras")
    # Prova curta e diagnostica: reporta sem gatear (o gate de
    # retencao vale pro longo; bloquear a prova impediria Derik
    # de auditar justamente o trecho demo).
    return {
        "ok": True if diagnostic else not errors,
        "diagnostic": diagnostic,
        "errors": [] if diagnostic else errors,
        "warnings": errors if diagnostic else [],
        "demo_ratio": demo_ratio,
        "demo_seconds": round(demo_seconds, 1),
        "total_seconds": round(total, 1),
        "open_loops": open_loops,
        "chapters": chapters,
        "payoff": payoff,
        "verdict": verdict,
        "next_video_tease": next_tease,
        "cuts_per_minute": (round(len(shots) / (total / 60), 2)
                            if total else 0.0),
        "pattern_interrupts": len(interrupts),
        "broll_shots": len(broll),
        "broll_max_seconds": (round(max(_seconds(s) for s in broll), 1)
                              if broll else 0.0),
        "hook_valid": hook_valid,
        "thumbnail_coherence": thumb_coherence,
    }
