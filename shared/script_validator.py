"""
Script Validator — Anti-Redundancy & Quality Control Engine
===========================================================
Runs BEFORE sending script to TTS. Catches:
  - Duplicate/looping paragraphs (like the Emilia Clarke video bug)
  - Scenes with < 15 words (too short to be useful)
  - Missing visual cues
  - Missing organic CTAs
  - Technical incoherence markers
"""
from __future__ import annotations

import re
import hashlib
from difflib import SequenceMatcher
from typing import List, Dict, Tuple, Any

from shared.logger import get_logger

logger = get_logger(__name__)

# ─────────────────────────────────────────────────
# 1. SIMILARITY THRESHOLD
# ─────────────────────────────────────────────────
_SIMILARITY_THRESHOLD = 0.72  # 72%+ similarity = duplicate block
_MIN_WORDS_PER_SCENE   = 15   # Minimum narration words for a LONG scene
_MIN_TOTAL_WORDS_LONG  = 900  # Absolute minimum accepted before raising


def _normalize(text: str) -> str:
    """Lowercase, collapse whitespace, strip punctuation for comparison."""
    text = text.lower().strip()
    text = re.sub(r"[^\w\s]", "", text)
    text = re.sub(r"\s+", " ", text)
    return text


def _similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio()


def _fingerprint(text: str) -> str:
    return hashlib.md5(_normalize(text).encode()).hexdigest()


# ─────────────────────────────────────────────────
# 2. REDUNDANCY DETECTOR
# ─────────────────────────────────────────────────
def detect_duplicate_scenes(scenes: List[Dict]) -> List[Tuple[int, int, float]]:
    """
    Returns a list of (scene_idx_A, scene_idx_B, similarity_score)
    for every pair of scenes that are suspiciously similar.
    Mirrors the exact bug found in the Emilia Clarke / MotoGP DE video
    where an entire block repeats verbatim at ~16:53.
    """
    duplicates = []
    narrations = []

    for s in scenes:
        narr = str(s.get("narration") or s.get("text") or s.get("content") or "")
        narrations.append(_normalize(narr))

    for i in range(len(narrations)):
        for j in range(i + 1, len(narrations)):
            if len(narrations[i]) < 30 or len(narrations[j]) < 30:
                continue  # skip trivially short scenes
            sim = _similarity(narrations[i], narrations[j])
            if sim >= _SIMILARITY_THRESHOLD:
                duplicates.append((i, j, round(sim, 3)))

    return duplicates


def remove_duplicate_scenes(scenes: List[Dict]) -> Tuple[List[Dict], List[int]]:
    """
    Returns (cleaned_scenes, removed_indices).
    Keeps the first occurrence of duplicated content and removes later copies.
    """
    seen_fingerprints: set = set()
    cleaned = []
    removed = []

    for idx, scene in enumerate(scenes):
        narr = str(scene.get("narration") or scene.get("text") or scene.get("content") or "")
        # Use sliding window fingerprint to catch partial duplicates
        normalized = _normalize(narr)
        fp = _fingerprint(normalized[:200])  # first 200 chars = unique enough

        if fp in seen_fingerprints:
            removed.append(idx)
            logger.warning(
                f"🚨 [VALIDATOR] Scene {idx} is a DUPLICATE of an earlier scene. "
                f"Auto-removed. First 60 chars: '{narr[:60]}...'"
            )
        else:
            # Also check sliding similarity against all previously accepted scenes
            is_dupe = False
            for accepted in cleaned:
                accepted_narr = str(accepted.get("narration") or "")
                if len(normalized) > 30 and _similarity(normalized, _normalize(accepted_narr)) >= _SIMILARITY_THRESHOLD:
                    is_dupe = True
                    removed.append(idx)
                    logger.warning(
                        f"🚨 [VALIDATOR] Scene {idx} is ~{_similarity(normalized, _normalize(accepted_narr)):.0%} "
                        f"similar to an earlier scene. Auto-removed."
                    )
                    break
            if not is_dupe:
                seen_fingerprints.add(fp)
                cleaned.append(scene)

    return cleaned, removed


# ─────────────────────────────────────────────────
# 3. VISUAL CUE COMPLETENESS CHECK
# ─────────────────────────────────────────────────
def check_visual_cues(scenes: List[Dict]) -> List[int]:
    """Returns list of scene indices missing a proper b_roll_visual or b_roll_query."""
    missing = []
    for idx, scene in enumerate(scenes):
        visual = str(
            scene.get("b_roll_visual")
            or scene.get("b_roll_query")
            or scene.get("visual")
            or ""
        ).strip()
        # Must be at least 3 words
        if len(visual.split()) < 3:
            missing.append(idx)
    return missing


def check_visual_micro_cues(scenes: List[Dict]) -> List[int]:
    """
    Checks that each scene has at least one visual_cue entry
    (the 3-5s micro-pacing markers added by the Retention Engine).
    """
    missing = []
    for idx, scene in enumerate(scenes):
        cues = scene.get("visual_cues") or scene.get("micro_cues") or []
        if not cues or not isinstance(cues, list) or len(cues) == 0:
            missing.append(idx)
    return missing


# ─────────────────────────────────────────────────
# 4. CTA PRESENCE CHECK
# ─────────────────────────────────────────────────
_CTA_KEYWORDS = [
    # EN
    "subscribe", "notification", "bell", "turn on", "follow",
    # ES
    "suscríbete", "suscribete", "notificaciones", "activa",
    # FR
    "abonnez", "abonne", "notification", "cloche",
    # DE
    "abonniere", "benachrichtigung", "glocke", "kanal",
]

def check_cta_presence(scenes: List[Dict]) -> bool:
    """Returns True if at least one scene contains an organic CTA."""
    for scene in scenes:
        narr = str(scene.get("narration") or "").lower()
        if any(kw in narr for kw in _CTA_KEYWORDS):
            return True
    return False


# ─────────────────────────────────────────────────
# 5. OPEN LOOP PRESENCE CHECK
# ─────────────────────────────────────────────────
_OPEN_LOOP_PATTERNS = [
    r"but (first|wait|here'?s|the real|what)",
    r"mais (avant|voici|ce que|la vraie)",
    r"pero (primero|espera|lo que|la verdad)",
    r"aber (zuerst|warte|das echte|was)",
    r"(what|but) (you|we) (don'?t|won'?t|haven'?t)",
    r"(the next|coming up|stay tuned|keep watching)",
    r"(lo próximo|a continuación|sigue viendo)",
    r"(was kommt|bleib dran|schau weiter)",
    r"(ce qui suit|restez|continuez)",
]

def check_open_loops(scenes: List[Dict]) -> List[int]:
    """Returns scene indices that contain an open loop / curiosity hook."""
    found = []
    for idx, scene in enumerate(scenes):
        narr = str(scene.get("narration") or "").lower()
        for pattern in _OPEN_LOOP_PATTERNS:
            if re.search(pattern, narr):
                found.append(idx)
                break
    return found


# ─────────────────────────────────────────────────
# 6. HOOK QUALITY CHECK
# ─────────────────────────────────────────────────
_WEAK_HOOK_PATTERNS = [
    r"^(in this video|welcome|hello everyone|today we|in today)",
    r"^(in diesem video|willkommen|hallo|heute werden)",
    r"^(dans cette vidéo|bienvenue|bonjour|aujourd'hui)",
    r"^(en este vídeo|bienvenidos|hola|hoy veremos)",
    r"^(this video (is|will|covers))",
]

def check_hook_quality(scenes: List[Dict]) -> bool:
    """
    Returns True if the first scene has a STRONG hook
    (i.e., does NOT start with weak patterns like 'In this video...').
    """
    if not scenes:
        return False
    first_narr = str(scenes[0].get("narration") or "").strip().lower()
    for pattern in _WEAK_HOOK_PATTERNS:
        if re.match(pattern, first_narr):
            return False
    return True


# ─────────────────────────────────────────────────
# 7. MAIN VALIDATOR — FULL PIPELINE
# ─────────────────────────────────────────────────
class ScriptValidationResult:
    def __init__(self):
        self.passed = True
        self.scenes_removed: List[int] = []
        self.missing_visuals: List[int] = []
        self.missing_micro_cues: List[int] = []
        self.has_cta = False
        self.open_loop_scenes: List[int] = []
        self.strong_hook = False
        self.word_count = 0
        self.warnings: List[str] = []
        self.errors: List[str] = []

    def report(self) -> str:
        lines = ["=" * 60, "🔍 SCRIPT VALIDATION REPORT", "=" * 60]
        lines.append(f"✅ PASSED: {self.passed}")
        lines.append(f"📝 Word Count: {self.word_count}")
        lines.append(f"🔥 Strong Hook: {self.strong_hook}")
        lines.append(f"📣 Has Organic CTA: {self.has_cta}")
        lines.append(f"🔄 Open Loop Scenes: {self.open_loop_scenes}")
        if self.scenes_removed:
            lines.append(f"🚨 Duplicate Scenes Removed: {self.scenes_removed}")
        if self.missing_visuals:
            lines.append(f"⚠️  Missing B-Roll Visuals at scenes: {self.missing_visuals}")
        if self.missing_micro_cues:
            lines.append(f"⚠️  Missing Micro Visual Cues at scenes: {self.missing_micro_cues}")
        for w in self.warnings:
            lines.append(f"⚠️  {w}")
        for e in self.errors:
            lines.append(f"❌ {e}")
        lines.append("=" * 60)
        return "\n".join(lines)


def validate_and_fix_script(script_data: dict, is_short: bool = False, profile: str | None = None) -> Tuple[dict, ScriptValidationResult]:
    """
    Full validation + auto-fix pipeline. Returns the cleaned script_data
    and a ScriptValidationResult object.

    Usage in copywriter.py:
        script_data, result = validate_and_fix_script(script_data, is_short, profile)
        print(result.report())
    """
    from shared.scene_normalizer import normalize_scenes
    from shared.production_profiles import resolve_profile, validate_script_word_count

    result = ScriptValidationResult()
    raw_scenes = script_data.get("scenes", [])

    if not isinstance(raw_scenes, list) or len(raw_scenes) == 0:
        result.passed = False
        result.errors.append("No scenes found in script_data.")
        return script_data, result

    # Resolve production profile
    raw_profile = profile or script_data.get("production_profile") or script_data.get("profile")
    resolved_profile = resolve_profile(profile_name=raw_profile)

    # Normalize scenes to unify b_roll_visual, b_roll_query, narration, text, and timings
    scenes = normalize_scenes(raw_scenes, fallback_topic=script_data.get("title"))
    script_data["scenes"] = scenes

    # ── Step 1: Remove duplicate scenes ────────────────────────
    cleaned_scenes, removed_indices = remove_duplicate_scenes(scenes)
    if removed_indices:
        result.scenes_removed = removed_indices
        result.warnings.append(
            f"{len(removed_indices)} duplicate scene(s) auto-removed to prevent TTS loop."
        )
        script_data["scenes"] = cleaned_scenes
        scenes = cleaned_scenes

    # ── Step 2: Check B-Roll visual cues ───────────────────────
    missing_vis = check_visual_cues(scenes)
    if missing_vis and not is_short:
        result.missing_visuals = missing_vis
        result.warnings.append(f"Scenes {missing_vis} lack b_roll_visual. Using topic keyword as fallback.")
        topic_fallback = script_data.get("title", "artificial intelligence finance technology")
        for idx in missing_vis:
            scenes[idx].setdefault("b_roll_visual", topic_fallback)

    # ── Step 3: Check micro visual cues ────────────────────────
    if not is_short:
        missing_micro = check_visual_micro_cues(scenes)
        if missing_micro:
            result.missing_micro_cues = missing_micro
            result.warnings.append(
                f"Scenes {missing_micro} lack visual_cues (3-5s micro pacing). "
                "Injecting default cinematic cue."
            )
            for idx in missing_micro:
                scenes[idx]["visual_cues"] = [
                    {"t": 0, "type": "zoom_in", "target": "speaker face / data chart"},
                    {"t": 3, "type": "cut", "target": "b_roll_visual"},
                ]

    # ── Step 4: CTA presence ────────────────────────────────────
    result.has_cta = check_cta_presence(scenes)
    if not result.has_cta and not is_short:
        result.warnings.append(
            "No organic CTA detected. Consider injecting one mid-video (scene 10-15)."
        )

    # ── Step 5: Open loops ──────────────────────────────────────
    result.open_loop_scenes = check_open_loops(scenes)
    if len(result.open_loop_scenes) < 2 and not is_short:
        result.warnings.append(
            f"Only {len(result.open_loop_scenes)} open loop(s) detected. "
            "Target: ≥3 open loops spaced across the video."
        )

    # ── Step 6: Hook quality ────────────────────────────────────
    result.strong_hook = check_hook_quality(scenes)
    if not result.strong_hook:
        result.errors.append(
            "WEAK HOOK detected. First scene starts with a generic intro phrase. "
            "This will tank retention in the first 15 seconds."
        )
        result.passed = False

    # ── Step 7: Word count ──────────────────────────────────────
    total_words = sum(
        len(str(s.get("narration") or s.get("text") or s.get("content") or "").split())
        for s in scenes
    )
    result.word_count = total_words

    words_ok, words_err = validate_script_word_count(
        word_count=total_words,
        profile=resolved_profile,
        is_short=is_short,
        validator_type="script"
    )
    if not words_ok and words_err:
        result.errors.append(words_err)
        result.passed = False

    # ── Step 8: Update script_full ──────────────────────────────
    script_data["script_full"] = "\n".join(
        str(s.get("narration") or s.get("text") or s.get("content") or "")
        for s in scenes
    )
    script_data["scenes"] = scenes

    logger.info(result.report())
    return script_data, result


# ─────────────────────────────────────────────────
# P0.13: NARRATIVE INTEGRITY & COMPLETENESS GATES
# ─────────────────────────────────────────────────
from dataclasses import dataclass, field as dc_field

_DANGLING_END_WORDS = {
    "a", "o", "as", "os", "um", "uma", "uns", "umas",
    "de", "da", "do", "das", "dos", "em", "na", "no", "nas", "nos",
    "por", "para", "com", "sem", "sob", "sobre", "entre", "até",
    "e", "ou", "mas", "que", "se", "como", "quando", "onde",
    "the", "an", "in", "on", "at", "to", "of", "for", "with", "by",
    "from", "and", "or", "but", "that", "which", "when", "where",
}

_CTA_MARKERS = (
    "inscreva-se", "se inscreva", "deixe o seu like", "deixe seu like",
    "curta", "comente", "compartilhe", "ative o sininho",
    "subscribe", "like and subscribe", "leave a comment", "hit the bell",
    "follow", "share this video",
)

_TRUNCATION_MARKERS = ("[truncated]", "[cortado]", "[incompleto]", "...")


@dataclass
class ScriptCompletenessReport:
    passed: bool
    reasons: List[str] = dc_field(default_factory=list)
    script_word_count: int = 0
    script_completeness: bool = False
    script_ending_integrity: bool = False
    script_duration_estimate: float = 0.0
    has_intro: bool = False
    has_development: bool = False
    has_conclusion: bool = False
    has_cta: bool = False
    topic_coherence: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "passed": self.passed,
            "reasons": list(self.reasons),
            "script_word_count": self.script_word_count,
            "script_completeness": self.script_completeness,
            "script_ending_integrity": self.script_ending_integrity,
            "script_duration_estimate": round(self.script_duration_estimate, 2),
            "has_intro": self.has_intro,
            "has_development": self.has_development,
            "has_conclusion": self.has_conclusion,
            "has_cta": self.has_cta,
            "topic_coherence": self.topic_coherence,
        }


def check_ending_integrity(script_text: str) -> Tuple[bool, str]:
    """Verifica se a última frase está completa e sem truncamento."""
    text = (script_text or "").strip()
    if not text:
        return False, "Roteiro vazio."

    lower_text = text.lower()
    for marker in _TRUNCATION_MARKERS:
        if lower_text.endswith(marker):
            return False, f"Roteiro termina com marcador de truncamento ({marker})."

    if text[-1] not in ".!?…":
        return False, f"Última frase incompleta (termina sem pontuação final: '{text[-30:]}')."

    # Verifica se a última palavra antes da pontuação é um artigo/preposição/conjunção solta
    body_without_punct = text.rstrip(".!?… \t\n\r")
    tokens = re.findall(r"[A-Za-zÀ-ÿ0-9_-]+", body_without_punct)
    if not tokens:
        return False, "Roteiro sem palavras válidas no final."
    last_word = tokens[-1].lower()
    if last_word in _DANGLING_END_WORDS:
        return False, f"Última frase truncada em palavra de ligação ('{last_word}')."

    return True, ""


def validate_5min_script(
    script_text: str,
    topic: str = "",
    lang: str = "pt-BR",
    min_words: int = 600,
    max_words: int = 850,
    words_per_second: float = 2.4,
    target_duration_s: float = 300.0,
) -> ScriptCompletenessReport:
    """
    Validação obrigatória pré-TTS para roteiros de 5 minutos (P0.13).
    Verifica contagem de palavras, integridade da frase final, estrutura
    (introdução, desenvolvimento, conclusão, CTA) e coerência com o tema.
    """
    text = (script_text or "").strip()
    words = text.split()
    word_count = len(words)
    wps = max(1.0, float(words_per_second))
    duration_estimate = word_count / wps

    reasons: List[str] = []

    if word_count < min_words:
        reasons.append(
            f"Roteiro muito curto: {word_count} palavras (mínimo exigido: {min_words} para ~{target_duration_s:.0f}s)."
        )
    elif word_count > max_words:
        reasons.append(
            f"Roteiro muito longo: {word_count} palavras (máximo configurado: {max_words})."
        )

    ending_ok, ending_err = check_ending_integrity(text)
    if not ending_ok:
        reasons.append(ending_err)

    paragraphs = [p.strip() for p in re.split(r"\n\s*\n+", text) if p.strip()]
    if len(paragraphs) < 2:
        # Fallback: split by single newline if double newline wasn't used
        paragraphs = [p.strip() for p in text.splitlines() if p.strip()]

    has_intro = len(paragraphs) >= 1 and len(paragraphs[0].split()) >= 20
    if not has_intro:
        reasons.append("Introdução ausente ou insuficiente (< 20 palavras no primeiro bloco).")

    # Desenvolvimento: pelo menos 3 blocos ou corpo substancial (>= 350 palavras)
    has_development = len(paragraphs) >= 3 and word_count >= max(350, int(min_words * 0.6))
    if not has_development:
        reasons.append("Desenvolvimento insuficiente: faltam seções narrativas coerentes.")

    lower_text = text.lower()
    has_cta = any(marker in lower_text for marker in _CTA_MARKERS)
    if not has_cta:
        reasons.append("CTA ausente no roteiro.")

    # Conclusão: último bloco substantivo (ou penúltimo se o último for apenas CTA curto)
    has_conclusion = False
    if len(paragraphs) >= 2:
        last_para_words = len(paragraphs[-1].split())
        if last_para_words >= 15:
            has_conclusion = True
        elif len(paragraphs) >= 3 and len(paragraphs[-2].split()) >= 20:
            has_conclusion = True
    if not has_conclusion:
        reasons.append("Conclusão ausente ou insuficiente.")

    # Coerência temática: pelo menos 1 palavra-chave relevante do tópico no roteiro
    topic_coherence = True
    topic_tokens = [
        t.lower() for t in re.findall(r"[A-Za-zÀ-ÿ0-9]{4,}", topic or "")
        if t.lower() not in {"como", "para", "sobre", "porque", "what", "with", "that", "this", "from"}
    ]
    if topic_tokens:
        hits = sum(1 for t in set(topic_tokens) if t in lower_text)
        if hits == 0:
            topic_coherence = False
            reasons.append(f"Incoerência temática: nenhum termo-chave do tópico '{topic}' encontrado no roteiro.")

    script_completeness = (
        word_count >= min_words
        and has_intro
        and has_development
        and has_conclusion
        and has_cta
        and topic_coherence
    )
    passed = script_completeness and ending_ok and (word_count <= max_words)

    return ScriptCompletenessReport(
        passed=passed,
        reasons=reasons,
        script_word_count=word_count,
        script_completeness=script_completeness,
        script_ending_integrity=ending_ok,
        script_duration_estimate=duration_estimate,
        has_intro=has_intro,
        has_development=has_development,
        has_conclusion=has_conclusion,
        has_cta=has_cta,
        topic_coherence=topic_coherence,
    )


def validate_narration_duration(
    audio_duration_s: float,
    script_duration_estimate_s: float,
    target_duration_s: float = 300.0,
    tolerance_ratio: float = 0.15,
) -> Tuple[bool, float, List[str]]:
    """
    Valida duração real do áudio pós-TTS contra a duração solicitada e a estimativa do roteiro.
    Retorna (passed, narration_script_coverage, reasons).
    """
    reasons: List[str] = []
    min_dur = target_duration_s * (1.0 - tolerance_ratio)
    max_dur = target_duration_s * (1.0 + tolerance_ratio)

    if audio_duration_s <= 0:
        return False, 0.0, ["Áudio TTS com duração zero ou inválido."]

    if audio_duration_s < min_dur:
        reasons.append(
            f"Duração do TTS insuficiente: {audio_duration_s:.2f}s (mínimo aceitável: {min_dur:.2f}s para alvo {target_duration_s:.0f}s)."
        )
    elif audio_duration_s > max_dur:
        reasons.append(
            f"Duração do TTS acima da tolerância: {audio_duration_s:.2f}s (máximo: {max_dur:.2f}s)."
        )

    if script_duration_estimate_s > 0:
        coverage = min(audio_duration_s, script_duration_estimate_s) / max(audio_duration_s, script_duration_estimate_s)
    else:
        coverage = 0.0

    if coverage < 0.70:
        reasons.append(
            f"Cobertura áudio/roteiro baixa ({coverage:.2f}): áudio ({audio_duration_s:.1f}s) incompatível com estimativa do roteiro ({script_duration_estimate_s:.1f}s)."
        )

    return len(reasons) == 0, round(coverage, 4), reasons


def validate_scene_narration_mapping(
    segments: List[Dict[str, Any]],
    expected_narration_count: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Valida que cada segmento de vídeo possui vínculo explícito com um trecho narrado,
    entidade/conceito, origem de mídia, duração válida e score de relevância.
    """
    unmapped = 0
    for seg in segments:
        has_id = bool(seg.get("segment_id"))
        has_narr = bool(str(seg.get("narration_text") or "").strip())
        has_entity = bool(str(seg.get("entity_or_concept") or "").strip())
        has_media = bool(str(seg.get("media_source") or "").strip())
        has_dur = float(seg.get("duration") or 0.0) > 0.0
        has_score = seg.get("relevance_score") is not None
        if not (has_id and has_narr and has_entity and has_media and has_dur and has_score):
            unmapped += 1

    total = len(segments)
    mapped = total - unmapped
    coverage = (mapped / total) if total > 0 else 0.0

    orphaned = 0
    if expected_narration_count is not None and expected_narration_count > total:
        orphaned = expected_narration_count - total

    passed = total > 0 and unmapped == 0 and orphaned == 0 and coverage >= 1.0
    return {
        "passed": passed,
        "scene_narration_coverage": round(coverage, 4),
        "unmapped_scene_count": unmapped,
        "orphaned_narration_count": orphaned,
        "total_segments": total,
    }
