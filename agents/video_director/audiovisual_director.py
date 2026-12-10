"""
Intelligent Audiovisual Director & Audience Retention Engine (Sprint P0.14).
Interpreta o roteiro real e gera um plano audiovisual estruturado por cena,
com direção de câmera, trilha adaptativa, efeitos sonoros, motion graphics e retenção.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List


@dataclass
class AudiovisualScenePlan:
    scene_id: str
    narration_start: float
    narration_end: float
    narration_text: str
    narrative_purpose: str
    emotional_intent: str
    attention_level: str
    visual_direction: str
    camera_direction: str
    motion_graphics: str
    transition_type: str
    music_cue: str
    sound_effects: List[str] = field(default_factory=list)
    ambience: str = "none"
    expected_duration: float = 0.0
    retention_function: str = "maintain_interest"
    historical_period: str = "contemporary"
    time_context: str = "contemporary"
    visual_era: str = "2020s"
    asset_creation_period: str = "contemporary"
    historical_accuracy: str = "not_applicable"
    historical_source_type: str = "contemporary_broll"
    anachronism_detection: bool = False
    temporal_relevance_score: float = 1.0
    # P0.18 — Visual Storytelling Integration
    narrative_function: str = "progression"
    curiosity_function: str = "maintain_interest"
    visual_revelation: str = "contextual_evidence"
    emotional_intensity: float = 0.6
    attention_change: str = "steady_focus"
    scene_transition_reason: str = "narrative_continuity"
    visual_payoff: str = "supports_narration"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


_CAMERA_CYCLE = ["zoom_in", "pan_right", "zoom_out", "pan_left", "parallax_depth"]


def _detect_historical_context(text: str, progress: float) -> Dict[str, Any]:
    """Detecta o período histórico e exigência de precisão temporal pelo contexto completo."""
    lower = text.lower()
    historical_1930s_markers = (
        "1929", "1930", "anos 1930", "década de 1930", "grande depressão",
        "quebra da bolsa", "howard scott", "movimento tecnocrata",
        "cientistas e engenheiros", "engenheiros e cientistas",
        "século xx", "crise de 29", "colapso econômico", "naquela época",
    )
    comparative_markers = ("hoje", "atualmente", "nos dias de hoje", "contemporâneo", "agora")
    is_1930s = any(m in lower for m in historical_1930s_markers)
    has_modern_comparison = any(m in lower for m in comparative_markers)

    if is_1930s and not has_modern_comparison:
        return {
            "historical_period": "1930-1939",
            "time_context": "historical",
            "visual_era": "1930s",
            "asset_creation_period": "historical_archive",
            "historical_accuracy": "required",
            "historical_source_type": "archival_photograph",
            "anachronism_detection": True,
            "temporal_relevance_score": 1.0,
        }
    if is_1930s and has_modern_comparison:
        return {
            "historical_period": "1930-1939_to_present",
            "time_context": "comparative",
            "visual_era": "1930s_and_2020s",
            "asset_creation_period": "historical_archive",
            "historical_accuracy": "required",
            "historical_source_type": "archival_photograph",
            "anachronism_detection": True,
            "temporal_relevance_score": 0.9,
        }
    return {
        "historical_period": "contemporary",
        "time_context": "contemporary",
        "visual_era": "2020s",
        "asset_creation_period": "contemporary",
        "historical_accuracy": "not_applicable",
        "historical_source_type": "contemporary_broll",
        "anachronism_detection": False,
        "temporal_relevance_score": 1.0,
    }


def _classify_scene(text: str, start_s: float, total_s: float, idx: int, total_scenes: int) -> Dict[str, Any]:
    lower = text.lower()
    progress = start_s / max(1.0, total_s)
    hist = _detect_historical_context(text, progress)

    if start_s < 5.0:
        res = {
            "narrative_purpose": "hook",
            "emotional_intent": "suspense",
            "attention_level": "peak",
            "visual_direction": "Fast cuts of currency, surveillance, data centers, automated decisions",
            "camera_direction": "zoom_in",
            "motion_graphics": "none",
            "transition_type": "hard_cut",
            "music_cue": "suspense",
            "sound_effects": ["impact"],
            "ambience": "none",
            "retention_function": "hook_curiosity",
        }
        res.update(hist)
        return res
    if start_s < 15.0:
        res = {
            "narrative_purpose": "provocation",
            "emotional_intent": "curiosity",
            "attention_level": "high",
            "visual_direction": "Alternation between people, institutions, and algorithms",
            "camera_direction": "pan_right",
            "motion_graphics": "none",
            "transition_type": "crossfade",
            "music_cue": "suspense",
            "sound_effects": [],
            "ambience": "none",
            "retention_function": "open_loop",
        }
        res.update(hist)
        return res
    # Verificar CTA e conclusão ANTES de conflict/tech para evitar classificação incorreta da cena final
    if idx >= total_scenes - 1 or any(k in lower for k in ("inscreva-se", "like", "comente", "compartilhe", "deixe seu comentário")):
        res = {
            "narrative_purpose": "cta",
            "emotional_intent": "reflection",
            "attention_level": "high",
            "visual_direction": "Human and social scenes with channel call-to-action",
            "camera_direction": "zoom_out",
            "motion_graphics": "none",
            "transition_type": "crossfade",
            "music_cue": "reflection",
            "sound_effects": [],
            "ambience": "none",
            "retention_function": "close_and_convert",
        }
        res.update(hist)
        return res
    if progress >= 0.85:
        res = {
            "narrative_purpose": "conclusion",
            "emotional_intent": "reflection",
            "attention_level": "high",
            "visual_direction": "Human and social perspective tying back to opening question",
            "camera_direction": "zoom_out",
            "motion_graphics": "none",
            "transition_type": "crossfade",
            "music_cue": "reflection",
            "sound_effects": [],
            "ambience": "none",
            "retention_function": "payoff_hook",
        }
        res.update(hist)
        return res
    if start_s < 30.0 or ("tecnocracia" in lower and idx < 4):
        res = {
            "narrative_purpose": "concept_intro",
            "emotional_intent": "investigation",
            "attention_level": "high",
            "visual_direction": "Connected systems and transfer of human decisions to technical systems",
            "camera_direction": "zoom_out",
            "motion_graphics": "keyword_highlight:TECNOCRACIA",
            "transition_type": "crossfade",
            "music_cue": "investigation",
            "sound_effects": ["whoosh"],
            "ambience": "none",
            "retention_function": "define_core_concept",
        }
        res.update(hist)
        return res
    if hist["time_context"] == "historical" or any(k in lower for k in ("1929", "grande depressão", "história", "século", "movimento", "engenharia social")):
        res = {
            "narrative_purpose": "historical_context",
            "emotional_intent": "investigation",
            "attention_level": "medium",
            "visual_direction": "Historical 1930s archival photographs, Great Depression streets, 1930s scientists and engineers, newspapers",
            "camera_direction": _CAMERA_CYCLE[idx % len(_CAMERA_CYCLE)],
            "motion_graphics": "none",
            "transition_type": "crossfade",
            "music_cue": "investigation",
            "sound_effects": [],
            "ambience": "none",
            "retention_function": "contextualize",
        }
        res.update(hist)
        return res
    if any(k in lower for k in ("liberdade", "controle", "eficiência", "conflito", "risco", "perigo", "vigilância")):
        res = {
            "narrative_purpose": "conflict",
            "emotional_intent": "tension",
            "attention_level": "peak",
            "visual_direction": "Visual contrast between algorithmic efficiency and human freedom",
            "camera_direction": "zoom_in",
            "motion_graphics": "concept_callout:EFICIÊNCIA vs LIBERDADE" if idx % 6 == 0 else "none",
            "transition_type": "crossfade",
            "music_cue": "tension",
            "sound_effects": [],
            "ambience": "none",
            "retention_function": "escalate_conflict",
        }
        res.update(hist)
        return res
    if any(k in lower for k in ("algoritmo", "dados", "crédito", "banco central", "sistema", "ia", "inteligência")):
        res = {
            "narrative_purpose": "contemporary_tech",
            "emotional_intent": "tension" if progress >= 0.55 else "investigation",
            "attention_level": "high",
            "visual_direction": "Digital infrastructure, data flows, financial systems, modern servers",
            "camera_direction": _CAMERA_CYCLE[idx % len(_CAMERA_CYCLE)],
            "motion_graphics": "none",
            "transition_type": "crossfade",
            "music_cue": "tension" if progress >= 0.55 else "investigation",
            "sound_effects": [],
            "ambience": "none",
            "retention_function": "deliver_mechanism",
        }
        res.update(hist)
        return res
    res = {
        "narrative_purpose": "development",
        "emotional_intent": "investigation" if progress < 0.55 else "tension",
        "attention_level": "medium",
        "visual_direction": "Documentary B-roll aligned with narration concept",
        "camera_direction": _CAMERA_CYCLE[idx % len(_CAMERA_CYCLE)],
        "motion_graphics": "none",
        "transition_type": "crossfade",
        "music_cue": "investigation" if progress < 0.55 else "tension",
        "sound_effects": [],
        "ambience": "none",
        "retention_function": "sustain_progression",
    }
    res.update(hist)
    return res


def build_audiovisual_plan(
    script_text: str,
    total_duration_s: float,
    topic: str = "",
    target_scene_duration_s: float = 8.0,
) -> List[AudiovisualScenePlan]:
    """Constrói o plano audiovisual cena a cena a partir do roteiro real."""
    sentences = [s.strip() for s in re.split(r"(?<=[.!?…])\s+", (script_text or "").strip()) if s.strip()]
    if not sentences:
        return []

    total_words = sum(len(s.split()) for s in sentences)
    if total_words == 0:
        return []

    # Agrupa sentenças em blocos de ~target_scene_duration_s (5-10s)
    target_words_per_scene = max(12, int((total_words / max(1.0, total_duration_s)) * target_scene_duration_s))
    chunks: List[str] = []
    buf: List[str] = []
    buf_words = 0
    for sent in sentences:
        w = len(sent.split())
        if buf and buf_words + w > target_words_per_scene * 1.35:
            chunks.append(" ".join(buf))
            buf = [sent]
            buf_words = w
        else:
            buf.append(sent)
            buf_words += w
    if buf:
        chunks.append(" ".join(buf))

    plans: List[AudiovisualScenePlan] = []
    cursor = 0.0
    total_chunks = len(chunks)
    for idx, chunk in enumerate(chunks):
        w = len(chunk.split())
        dur = total_duration_s * (w / total_words)
        end = min(total_duration_s, cursor + dur)
        meta = _classify_scene(chunk, cursor, total_duration_s, idx, total_chunks)
        plans.append(
            AudiovisualScenePlan(
                scene_id=f"scene_{idx:03d}",
                narration_start=round(cursor, 2),
                narration_end=round(end, 2),
                narration_text=chunk,
                narrative_purpose=meta["narrative_purpose"],
                emotional_intent=meta["emotional_intent"],
                attention_level=meta["attention_level"],
                visual_direction=meta["visual_direction"],
                camera_direction=meta["camera_direction"],
                motion_graphics=meta["motion_graphics"],
                transition_type=meta["transition_type"],
                music_cue=meta["music_cue"],
                sound_effects=meta["sound_effects"],
                ambience=meta["ambience"],
                expected_duration=round(end - cursor, 2),
                retention_function=meta["retention_function"],
                historical_period=meta["historical_period"],
                time_context=meta["time_context"],
                visual_era=meta["visual_era"],
                asset_creation_period=meta["asset_creation_period"],
                historical_accuracy=meta["historical_accuracy"],
                historical_source_type=meta["historical_source_type"],
                anachronism_detection=meta["anachronism_detection"],
                temporal_relevance_score=meta["temporal_relevance_score"],
            )
        )
        cursor = end
    return plans


def evaluate_retention_pacing(plans: List[AudiovisualScenePlan]) -> Dict[str, Any]:
    """Avalia ritmo, gancho inicial, diversidade de câmera/música e progressão narrativa."""
    if not plans:
        return {
            "retention_pacing_score": 0.0,
            "opening_hook_score": 0.0,
            "narrative_progression_score": 0.0,
            "issues": ["Plano audiovisual vazio."],
        }

    issues: List[str] = []
    opening_hook_score = 100.0 if plans[0].narrative_purpose == "hook" else 40.0
    if opening_hook_score < 80.0:
        issues.append("Abertura lenta: primeira cena não é um gancho de curiosidade.")

    long_static = [p.scene_id for p in plans if p.expected_duration > 12.0]
    if long_static:
        issues.append(f"Trechos longos (>12s) sem mudança audiovisual: {len(long_static)} cena(s).")

    unique_cameras = len({p.camera_direction for p in plans})
    unique_music = len({p.music_cue for p in plans})
    unique_purposes = len({p.narrative_purpose for p in plans})

    pacing_score = max(0.0, 100.0 - len(long_static) * 10.0)
    progression_score = min(100.0, (unique_purposes / 5.0) * 60.0 + (unique_music / 4.0) * 40.0)

    return {
        "retention_pacing_score": round(pacing_score, 2),
        "opening_hook_score": round(opening_hook_score, 2),
        "narrative_progression_score": round(progression_score, 2),
        "unique_camera_directions": unique_cameras,
        "unique_music_cues": unique_music,
        "issues": issues,
    }
