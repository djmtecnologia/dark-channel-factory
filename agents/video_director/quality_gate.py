"""
Quality Gate Audiovisual — Dark Channel Factory.
Avalia cada cena e o MP4 final antes da entrega para aprovação humana.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from PIL import Image, ImageStat

from agents.video_director.scene_intelligence import SceneContract, VisualIdentity


@dataclass
class SceneQualityScore:
    scene_id: str
    narrative_visual_match: float  # /30
    composition_quality: float     # /20
    aesthetic_continuity: float    # /15
    text_legibility: float         # /15
    av_sync: float                 # /15
    technical_integrity: float     # /5
    total_score: float
    issues: List[str] = field(default_factory=list)
    blocking_issues: List[str] = field(default_factory=list)
    justification: str = ""


@dataclass
class QualityGateReport:
    approved: bool
    overall_score: float
    min_required_score: float
    blocking_issues: List[str]
    warnings: List[str]
    scene_scores: List[SceneQualityScore]
    ffprobe_info: Dict[str, Any]
    contract_geometry_verified: bool = False
    rendered_visual_overlap: str = "NOT_VERIFIED"
    cinematic_asset_coverage: float = 0.0
    procedural_card_coverage: float = 0.0
    semantic_match_coverage: float = 0.0
    high_confidence_asset_coverage: float = 0.0
    ai_generated_scene_coverage: float = 0.0
    generic_asset_rejection_count: int = 0
    cta_present: bool = False
    cta_narration_present: bool = False
    cta_like_request_present: bool = False
    cta_subscribe_request_present: bool = False
    cta_comment_request_present: bool = False
    cta_scene_duration: float = 0.0
    cta_audio_sync_validated: bool = False
    # Entity-Based Visual Intelligence & Framing Metrics
    named_entities_detected: int = 0
    named_entities_with_assets: int = 0
    named_entities_visual_coverage: float = 1.0
    official_or_reliable_asset_ratio: float = 0.0
    generic_substitution_count: int = 0
    entity_scene_match_score: float = 0.0
    person_framing_failure_count: int = 0
    # Métricas explícitas de auditoria (Fase 7) — iniciam como não verificadas até avaliação real
    topic_novelty_score: Optional[float] = None
    topic_history_check: str = "NOT_VERIFIED"
    script_fact_validation: str = "NOT_VERIFIED"
    entity_detection_coverage: Optional[float] = None
    entity_visual_coverage: Optional[float] = None
    person_identity_match: Optional[float] = None
    company_visual_match: Optional[float] = None
    location_visual_match: Optional[float] = None
    visual_repetition_rate: Optional[float] = None
    asset_license_verified: str = "NOT_VERIFIED"
    face_crop_integrity: Optional[float] = None
    scene_semantic_relevance: Optional[float] = None
    # Padronização Audiovisual & Sistema Único de Legendas (Sprint P0.12)
    aspect_ratio_compliance: bool = False
    source_aspect_ratio_handling: str = "NOT_VERIFIED"
    subtitle_burnin_count: int = 0
    subtitle_source: str = "none"
    subtitle_duplicate_detected: bool = False
    external_srt_generated: bool = False
    subtitle_safe_area: bool = False
    subtitle_scene_overlap: bool = False
    subtitle_readability: bool = False
    scene_content_preservation: bool = False
    target_duration_compliance: bool = False
    audio_video_sync: bool = False
    # Integridade Narrativa & Completude de Roteiro (Sprint P0.13)
    script_word_count: int = 0
    script_completeness: bool = False
    script_ending_integrity: bool = False
    script_duration_estimate: float = 0.0
    tts_duration: float = 0.0
    narration_script_coverage: float = 0.0
    # P0.17 — Intelligent Music Direction & Audible Scene Transitions
    music_direction_brief_generated: bool = False
    music_script_relevance: float = 0.0
    music_genre_match: float = 0.0
    music_instrumentation_match: float = 0.0
    music_identity_score: float = 0.0
    music_continuity_score: float = 0.0
    music_audibility_verified: bool = False
    music_hum_artifact_detected: bool = False
    music_to_voice_balance: float = 0.0
    transition_sfx_count: int = 0
    transition_sfx_audibility: str = "NOT_VERIFIED"
    transition_sfx_alignment: str = "NOT_VERIFIED"
    transition_sfx_repetition: float = 0.0
    final_audio_perceptual_review: str = "NOT_VERIFIED"
    # P0.18 — Intelligent Storytelling & Audience Retention Director
    opening_hook_strength: float = 0.0
    central_question_clarity: float = 0.0
    curiosity_gap_quality: float = 0.0
    open_loop_resolution_rate: float = 0.0
    narrative_progression: float = 0.0
    discovery_density: float = 0.0
    pattern_interrupt_quality: float = 0.0
    narrative_repetition: float = 0.0
    emotional_variation: float = 0.0
    climax_effectiveness: float = 0.0
    final_payoff_quality: float = 0.0
    narrative_coherence: float = 0.0
    retention_pacing_score: float = 0.0
    estimated_editorial_quality: float = 0.0
    real_retention_status: str = "NOT_PUBLISHED_YET"
    scene_narration_coverage: float = 0.0
    unmapped_scene_count: int = 0
    orphaned_narration_count: int = 0
    # Direção Audiovisual, Sound Design & Retenção (Sprint P0.14)
    background_music_coverage: float = 0.0
    music_emotional_alignment: float = 0.0
    sound_effect_coverage: float = 0.0
    sound_effect_sync: float = 0.0
    audio_mix_quality: float = 0.0
    voice_intelligibility: str = "NOT_VERIFIED"
    visual_storytelling_score: float = 0.0
    motion_graphics_coverage: float = 0.0
    visual_diversity_score: float = 0.0
    scene_repetition_score: float = 0.0
    narration_visual_alignment: float = 0.0
    retention_pacing_score: float = 0.0
    opening_hook_score: float = 0.0
    narrative_progression_score: float = 0.0
    cinematic_transition_score: float = 0.0
    subtitle_integrity: bool = False
    render_integrity: bool = False
    verification_breakdown: Dict[str, Any] = field(default_factory=dict)
    # P0.15: Sound Design, Música Audível, Overlays & Critérios Eliminatórios
    audible_music_verified: bool = False
    music_continuity_score: float = 0.0
    music_to_voice_balance: float = 0.0
    music_gap_count: int = 0
    sfx_event_validity: float = 0.0
    sfx_transition_alignment: float = 0.0
    sfx_mid_narration_violation_count: int = 0
    sfx_duplicate_event_count: int = 0
    visual_overlay_intrusion_score: float = 0.0
    visual_content_preservation: float = 0.0
    visual_semantic_relevance: float = 0.0
    unjustified_motion_graphics_count: int = 0
    final_audio_mix_verified: bool = False
    # P0.16: Coerência Histórica, Correspondência Semântica & Mix Musical
    historical_period_detection_coverage: float = 0.0
    historical_asset_coverage: float = 0.0
    historical_accuracy_score: float = 0.0
    anachronism_detection_count: int = 0
    anachronism_rejection_count: int = 0
    historical_source_verification: str = "NOT_VERIFIED"
    temporal_visual_match: float = 0.0
    semantic_visual_match: float = 0.0
    music_audibility_verified: Any = "NOT_VERIFIED"
    music_gain_change_db: float = 0.0
    final_mix_true_peak: float = 0.0
    final_mix_integrated_lufs: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "approved": self.approved,
            "overall_score": self.overall_score,
            "min_required_score": self.min_required_score,
            "blocking_issues": self.blocking_issues,
            "warnings": self.warnings,
            "scene_scores": [asdict(s) for s in self.scene_scores],
            "ffprobe_info": self.ffprobe_info,
            "contract_geometry_verified": self.contract_geometry_verified,
            "rendered_visual_overlap": self.rendered_visual_overlap,
            "cinematic_asset_coverage": self.cinematic_asset_coverage,
            "procedural_card_coverage": self.procedural_card_coverage,
            "semantic_match_coverage": self.semantic_match_coverage,
            "high_confidence_asset_coverage": self.high_confidence_asset_coverage,
            "ai_generated_scene_coverage": self.ai_generated_scene_coverage,
            "generic_asset_rejection_count": self.generic_asset_rejection_count,
            "cta_present": self.cta_present,
            "cta_narration_present": self.cta_narration_present,
            "cta_like_request_present": self.cta_like_request_present,
            "cta_subscribe_request_present": self.cta_subscribe_request_present,
            "cta_comment_request_present": self.cta_comment_request_present,
            "cta_scene_duration": self.cta_scene_duration,
            "cta_audio_sync_validated": self.cta_audio_sync_validated,
            "named_entities_detected": self.named_entities_detected,
            "named_entities_with_assets": self.named_entities_with_assets,
            "named_entities_visual_coverage": self.named_entities_visual_coverage,
            "official_or_reliable_asset_ratio": self.official_or_reliable_asset_ratio,
            "generic_substitution_count": self.generic_substitution_count,
            "entity_scene_match_score": self.entity_scene_match_score,
            "person_framing_failure_count": self.person_framing_failure_count,
            "topic_novelty_score": self.topic_novelty_score,
            "topic_history_check": self.topic_history_check,
            "script_fact_validation": self.script_fact_validation,
            "entity_detection_coverage": self.entity_detection_coverage,
            "entity_visual_coverage": self.entity_visual_coverage,
            "person_identity_match": self.person_identity_match,
            "company_visual_match": self.company_visual_match,
            "location_visual_match": self.location_visual_match,
            "visual_repetition_rate": self.visual_repetition_rate,
            "asset_license_verified": self.asset_license_verified,
            "face_crop_integrity": self.face_crop_integrity,
            "scene_semantic_relevance": self.scene_semantic_relevance,
            "aspect_ratio_compliance": self.aspect_ratio_compliance,
            "source_aspect_ratio_handling": self.source_aspect_ratio_handling,
            "subtitle_burnin_count": self.subtitle_burnin_count,
            "subtitle_source": self.subtitle_source,
            "subtitle_duplicate_detected": self.subtitle_duplicate_detected,
            "external_srt_generated": self.external_srt_generated,
            "subtitle_safe_area": self.subtitle_safe_area,
            "subtitle_scene_overlap": self.subtitle_scene_overlap,
            "subtitle_readability": self.subtitle_readability,
            "scene_content_preservation": self.scene_content_preservation,
            "target_duration_compliance": self.target_duration_compliance,
            "audio_video_sync": self.audio_video_sync,
            "script_word_count": self.script_word_count,
            "script_completeness": self.script_completeness,
            "script_ending_integrity": self.script_ending_integrity,
            "script_duration_estimate": self.script_duration_estimate,
            "tts_duration": self.tts_duration,
            "narration_script_coverage": self.narration_script_coverage,
            "scene_narration_coverage": self.scene_narration_coverage,
            "unmapped_scene_count": self.unmapped_scene_count,
            "orphaned_narration_count": self.orphaned_narration_count,
            "background_music_coverage": self.background_music_coverage,
            "music_emotional_alignment": self.music_emotional_alignment,
            "sound_effect_coverage": self.sound_effect_coverage,
            "sound_effect_sync": self.sound_effect_sync,
            "audio_mix_quality": self.audio_mix_quality,
            "voice_intelligibility": self.voice_intelligibility,
            "visual_storytelling_score": self.visual_storytelling_score,
            "motion_graphics_coverage": self.motion_graphics_coverage,
            "visual_diversity_score": self.visual_diversity_score,
            "scene_repetition_score": self.scene_repetition_score,
            "narration_visual_alignment": self.narration_visual_alignment,
            "retention_pacing_score": self.retention_pacing_score,
            "opening_hook_score": self.opening_hook_score,
            "narrative_progression_score": self.narrative_progression_score,
            "cinematic_transition_score": self.cinematic_transition_score,
            "subtitle_integrity": self.subtitle_integrity,
            "render_integrity": self.render_integrity,
            "verification_breakdown": self.verification_breakdown,
            "audible_music_verified": self.audible_music_verified,
            "music_continuity_score": self.music_continuity_score,
            "music_to_voice_balance": self.music_to_voice_balance,
            "music_gap_count": self.music_gap_count,
            "sfx_event_validity": self.sfx_event_validity,
            "sfx_transition_alignment": self.sfx_transition_alignment,
            "sfx_mid_narration_violation_count": self.sfx_mid_narration_violation_count,
            "sfx_duplicate_event_count": self.sfx_duplicate_event_count,
            "visual_overlay_intrusion_score": self.visual_overlay_intrusion_score,
            "visual_content_preservation": self.visual_content_preservation,
            "visual_semantic_relevance": self.visual_semantic_relevance,
            "unjustified_motion_graphics_count": self.unjustified_motion_graphics_count,
            "final_audio_mix_verified": self.final_audio_mix_verified,
            "historical_period_detection_coverage": self.historical_period_detection_coverage,
            "historical_asset_coverage": self.historical_asset_coverage,
            "historical_accuracy_score": self.historical_accuracy_score,
            "anachronism_detection_count": self.anachronism_detection_count,
            "anachronism_rejection_count": self.anachronism_rejection_count,
            "historical_source_verification": self.historical_source_verification,
            "temporal_visual_match": self.temporal_visual_match,
            "semantic_visual_match": self.semantic_visual_match,
            "music_audibility_verified": self.music_audibility_verified,
            "music_gain_change_db": self.music_gain_change_db,
            "final_mix_true_peak": self.final_mix_true_peak,
            "final_mix_integrated_lufs": self.final_mix_integrated_lufs,
        }


def apply_audiovisual_direction_gate(
    report: QualityGateReport,
    *,
    background_music_coverage: float,
    music_emotional_alignment: float,
    sound_effect_coverage: float,
    sound_effect_sync: float,
    audio_mix_quality: float,
    visual_storytelling_score: float,
    motion_graphics_coverage: float,
    visual_diversity_score: float,
    scene_repetition_score: float,
    narration_visual_alignment: float,
    retention_pacing_score: float,
    opening_hook_score: float,
    narrative_progression_score: float,
    cinematic_transition_score: float,
    subtitle_integrity: bool,
    render_integrity: bool,
    voice_intelligibility: str = "NOT_VERIFIED",
) -> QualityGateReport:
    """Popula as métricas P0.14 e distingue verificação automatizada vs perceptual humana."""
    report.background_music_coverage = round(background_music_coverage, 4)
    report.music_emotional_alignment = round(music_emotional_alignment, 2)
    report.sound_effect_coverage = round(sound_effect_coverage, 4)
    report.sound_effect_sync = round(sound_effect_sync, 2)
    report.audio_mix_quality = round(audio_mix_quality, 2)
    report.voice_intelligibility = voice_intelligibility
    report.visual_storytelling_score = round(visual_storytelling_score, 2)
    report.motion_graphics_coverage = round(motion_graphics_coverage, 4)
    report.visual_diversity_score = round(visual_diversity_score, 2)
    report.scene_repetition_score = round(scene_repetition_score, 2)
    report.narration_visual_alignment = round(narration_visual_alignment, 2)
    report.retention_pacing_score = round(retention_pacing_score, 2)
    report.opening_hook_score = round(opening_hook_score, 2)
    report.narrative_progression_score = round(narrative_progression_score, 2)
    report.cinematic_transition_score = round(cinematic_transition_score, 2)
    report.subtitle_integrity = subtitle_integrity
    report.render_integrity = render_integrity
    report.verification_breakdown = {
        "automated": [
            "background_music_coverage", "sound_effect_coverage", "motion_graphics_coverage",
            "retention_pacing_score", "opening_hook_score", "subtitle_integrity", "render_integrity",
        ],
        "sampled": ["contact_sheet_frames", "ffprobe_stream_check"],
        "human_perceptual": ["voice_intelligibility", "emotional_engagement"],
        "unverified": ["voice_intelligibility"] if voice_intelligibility == "NOT_VERIFIED" else [],
    }
    if not render_integrity:
        report.blocking_issues.append("P0.14: Falha de integridade na renderização do MP4 final.")
        report.approved = False
    if not subtitle_integrity:
        report.blocking_issues.append("P0.14: Integridade das legendas reprovada.")
        report.approved = False
    if background_music_coverage < 0.85:
        report.blocking_issues.append("P0.15: Trilha sonora ausente ou com cobertura insuficiente.")
    if retention_pacing_score < 60.0:
        report.blocking_issues.append(f"P0.15: Retention pacing score ({retention_pacing_score}) abaixo do mínimo (60.0).")
    if report.blocking_issues:
        report.approved = False
    return report


def apply_narrative_integrity_gate(
    report: QualityGateReport,
    *,
    script_word_count: int,
    script_completeness: bool,
    script_ending_integrity: bool,
    script_duration_estimate: float,
    tts_duration: float,
    narration_script_coverage: float,
    scene_narration_coverage: float,
    unmapped_scene_count: int,
    orphaned_narration_count: int,
    target_duration_s: float = 300.0,
    duration_artificially_padded: bool = False,
) -> QualityGateReport:
    """
    Aplica as regras de bloqueio do Quality Gate P0.13 sobre um QualityGateReport.
    Reprova se o roteiro estiver incompleto, truncado, com áudio incompatível,
    segmentos sem correspondência narrativa ou duração preenchida artificialmente.
    """
    report.script_word_count = script_word_count
    report.script_completeness = script_completeness
    report.script_ending_integrity = script_ending_integrity
    report.script_duration_estimate = round(script_duration_estimate, 2)
    report.tts_duration = round(tts_duration, 2)
    report.narration_script_coverage = round(narration_script_coverage, 4)
    report.scene_narration_coverage = round(scene_narration_coverage, 4)
    report.unmapped_scene_count = unmapped_scene_count
    report.orphaned_narration_count = orphaned_narration_count

    if not script_completeness:
        report.blocking_issues.append("P0.13: Roteiro incompleto ou sem estrutura narrativa válida.")
    if not script_ending_integrity:
        report.blocking_issues.append("P0.13: Última frase do roteiro está truncada ou incompleta.")
    if narration_script_coverage < 0.70 or tts_duration < target_duration_s * 0.85:
        report.blocking_issues.append(
            f"P0.13: Áudio TTS ({tts_duration:.1f}s, cobertura {narration_script_coverage:.2f}) não corresponde ao roteiro/duração solicitada."
        )
    if unmapped_scene_count > 0 or orphaned_narration_count > 0 or scene_narration_coverage < 1.0:
        report.blocking_issues.append(
            f"P0.13: Segmentos sem correspondência narrativa (unmapped={unmapped_scene_count}, orphaned={orphaned_narration_count})."
        )
    if duration_artificially_padded:
        report.blocking_issues.append("P0.13: Duração completada artificialmente com silêncio/frames congelados.")

    if report.blocking_issues:
        report.approved = False
    return report


def build_visual_match_manifest(scenes: List[SceneContract]) -> List[Dict[str, Any]]:
    """Gera manifesto auditável de correspondência visual por cena."""
    return [
        {
            "scene_id": s.scene_id,
            "narration_text": s.narration_text,
            "visual_description": s.visual_description,
            "asset_source": s.asset_source,
            "asset_id": s.asset_id or (Path(s.asset_path).stem if s.asset_path else ""),
            "semantic_score": s.semantic_match_score or s.asset_match_score,
            "selection_reason": s.selection_reason,
            "fallback_reason": s.fallback_reason,
            "license": s.license_info,
            "visual_validation": s.visual_validation,
        }
        for s in scenes
    ]


def _rects_overlap(
    a: tuple[int, int, int, int],
    b: tuple[int, int, int, int],
) -> bool:
    """Retorna True se dois retângulos (x1, y1, x2, y2) se sobrepõem."""
    return not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])


def _rect_within_bounds(
    rect: tuple[int, int, int, int],
    bounds: tuple[int, int, int, int] = (0, 0, 1920, 1080),
) -> bool:
    """Retorna True se rect está integralmente dentro de bounds."""
    return (
        rect[0] >= bounds[0]
        and rect[1] >= bounds[1]
        and rect[2] <= bounds[2]
        and rect[3] <= bounds[3]
        and rect[2] > rect[0]
        and rect[3] > rect[1]
    )


def _check_image_composition(image_path: str) -> tuple[bool, float, str]:
    """Verifica se a imagem ou vídeo da cena não está vazia/monocromática e tem boa resolução."""
    p = Path(image_path)
    if not p.exists():
        return False, 0.0, "Asset visual não encontrado"
    if p.suffix.lower() in {".mp4", ".mov", ".webm", ".mkv"}:
        size_kb = p.stat().st_size / 1024.0
        if size_kb < 10.0:
            return False, 2.0, f"Vídeo B-roll muito pequeno ou corrompido ({size_kb:.1f} KB)"
        return True, 20.0, f"Vídeo B-roll válido ({size_kb:.0f} KB)"
    try:
        with Image.open(p) as img:
            rgb = img.convert("RGB")
            w, h = rgb.size
            stat = ImageStat.Stat(rgb)
            stddev_avg = sum(stat.stddev) / 3.0
            if stddev_avg < 6.0:
                return False, 2.0, f"Cena visualmente vazia ou monocromática (stddev={stddev_avg:.1f})"
            if w < 1280 or h < 720:
                return True, 12.0, f"Resolução abaixo de 720p ({w}x{h})"
            return True, 20.0, "Composição equilibrada e resolução adequada"
    except Exception as exc:
        return False, 0.0, f"Erro ao inspecionar imagem: {exc}"


class AudiovisualQualityGate:
    """
    Portão automático de qualidade audiovisual (mínimo 80 pontos, zero bloqueadores).
    Pesos por cena (total 100 pts):
      - Correspondência narrativa/visual: 30%
      - Qualidade de composição visual:   20%
      - Continuidade estética:            15%
      - Legibilidade de texto/legenda:    15%
      - Sincronização audiovisual:        15%
      - Integridade técnica do MP4:        5%
    O score global é a média ponderada pela duração de cada cena.
    """

    def __init__(
        self,
        min_score: float = 80.0,
        min_scene_score: float = 70.0,
        max_subtitle_font_size: int = 56,
        min_duration_s: Optional[float] = None,
        max_duration_s: Optional[float] = None,
    ) -> None:
        self.min_score = min_score
        self.min_scene_score = min_scene_score
        self.max_subtitle_font_size = max_subtitle_font_size
        self.min_duration_s = min_duration_s
        self.max_duration_s = max_duration_s

    def evaluate(
        self,
        scenes: List[SceneContract],
        identity: VisualIdentity,
        ffprobe_info: Dict[str, Any],
        subtitle_path: Optional[str] = None,
        subtitle_font_size: int = 42,
        require_audio: bool = True,
        require_cinematic_coverage: bool = False,
        require_cta: bool = True,
    ) -> QualityGateReport:
        blocking: List[str] = []
        warnings: List[str] = []
        scene_scores: List[SceneQualityScore] = []

        # 1. Integridade técnica do MP4 (5 pts)
        tech_pts = 0.0
        if not ffprobe_info.get("valid"):
            blocking.append("MP4 inválido ou falha de renderização no ffprobe")
        else:
            if ffprobe_info.get("video_codec") == "h264":
                tech_pts += 1.5
            else:
                blocking.append(f"Codec de vídeo incompatível: {ffprobe_info.get('video_codec')}")
            if ffprobe_info.get("pix_fmt") == "yuv420p":
                tech_pts += 1.5
            else:
                blocking.append(f"Pixel format incompatível (esperado yuv420p): {ffprobe_info.get('pix_fmt')}")
            if ffprobe_info.get("audio_codec") == "aac" or not require_audio:
                tech_pts += 1.0
            if ffprobe_info.get("width") == 1920 and ffprobe_info.get("height") == 1080:
                tech_pts += 1.0
            else:
                warnings.append(f"Resolução diferente de 1920x1080: {ffprobe_info.get('width')}x{ffprobe_info.get('height')}")

        if require_audio and not ffprobe_info.get("has_audio"):
            blocking.append("Faixa de áudio ausente no MP4 final")

        # 2. Legibilidade de textos / legendas (15 pts)
        text_pts = 15.0
        if subtitle_font_size > self.max_subtitle_font_size:
            text_pts -= 10.0
            blocking.append(f"Texto excessivamente grande: font_size={subtitle_font_size} > {self.max_subtitle_font_size}")
        if subtitle_path and Path(subtitle_path).exists():
            srt_content = Path(subtitle_path).read_text(encoding="utf-8", errors="ignore")
            for line in srt_content.splitlines():
                if "-->" not in line and not line.strip().isdigit() and line.strip():
                    if len(line.strip()) > 60:
                        text_pts = max(0.0, text_pts - 5.0)
                        blocking.append(f"Texto cortado ou linha longa demais na legenda: '{line.strip()[:40]}...'")
                        break

        # 3. Sincronização audiovisual global (15 pts)
        expected_dur = sum(s.duration_seconds for s in scenes)
        actual_dur = float(ffprobe_info.get("duration_s", 0.0))
        dur_diff = abs(actual_dur - expected_dur)
        if actual_dur <= 0:
            sync_pts = 0.0
            blocking.append("Duração do vídeo inválida (<= 0s)")
        elif self.min_duration_s is not None and actual_dur < self.min_duration_s:
            sync_pts = 0.0
            blocking.append(f"Duração abaixo do mínimo exigido: {actual_dur:.1f}s < {self.min_duration_s:.1f}s")
        elif self.max_duration_s is not None and actual_dur > self.max_duration_s:
            sync_pts = 0.0
            blocking.append(f"Duração acima do máximo permitido: {actual_dur:.1f}s > {self.max_duration_s:.1f}s")
        elif dur_diff <= 2.0:
            sync_pts = 15.0
        elif dur_diff <= 5.0:
            sync_pts = 11.0
            warnings.append(f"Diferença de duração áudio/vídeo de {dur_diff:.1f}s")
        else:
            sync_pts = 6.0
            warnings.append(f"Dessincronia de duração: esperado {expected_dur:.1f}s, obtido {actual_dur:.1f}s")

        # 4. Avaliação independente por cena
        for scene in scenes:
            issues: List[str] = []
            scene_blocking: List[str] = []

            # 4a. Correspondência narrativa/visual (30 pts)
            if scene.asset_match_score < 70.0 or not scene.asset_path:
                nav_pts = 0.0
                msg = f"{scene.scene_id}: asset incompatível ou ausente (score={scene.asset_match_score})"
                blocking.append(msg)
                scene_blocking.append(msg)
                issues.append("Asset incompatível")
            else:
                nav_pts = round(30.0 * (min(scene.asset_match_score, 100.0) / 100.0), 1)
                asset_lower = Path(scene.asset_path).stem.lower()
                for forb in scene.forbidden_visual_elements:
                    if forb.lower() in asset_lower:
                        nav_pts = 0.0
                        msg = f"{scene.scene_id}: asset contém elemento proibido '{forb}'"
                        blocking.append(msg)
                        scene_blocking.append(msg)
                        issues.append(f"Elemento proibido: {forb}")

            # 4b. Composição visual da cena (20 pts) + verificação determinística de bounding boxes
            if scene.asset_path:
                ok_comp, comp_pts, comp_msg = _check_image_composition(scene.asset_path)
                if not ok_comp:
                    msg = f"{scene.scene_id}: {comp_msg}"
                    blocking.append(msg)
                    scene_blocking.append(msg)
                    issues.append(comp_msg)
            else:
                comp_pts = 0.0
                msg = f"{scene.scene_id}: cena sem conteúdo visual intencional"
                blocking.append(msg)
                scene_blocking.append(msg)

            screen_bounds = (0, 0, 1920, 1080)
            for region_name, region in [
                ("primary_visual_region", scene.primary_visual_region),
                ("text_region", scene.text_region),
                ("subtitle_region", scene.subtitle_region),
            ]:
                if not _rect_within_bounds(region, screen_bounds):
                    comp_pts = max(0.0, comp_pts - 10.0)
                    msg = f"{scene.scene_id}: componente gráfico fora da tela ({region_name}={region})"
                    blocking.append(msg)
                    scene_blocking.append(msg)
                    issues.append(msg)

            if _rects_overlap(scene.subtitle_region, scene.primary_visual_region):
                comp_pts = max(0.0, comp_pts - 10.0)
                msg = f"{scene.scene_id}: legenda sobreposta ao elemento principal"
                blocking.append(msg)
                scene_blocking.append(msg)
                issues.append(msg)

            if _rects_overlap(scene.subtitle_region, scene.text_region):
                comp_pts = max(0.0, comp_pts - 8.0)
                msg = f"{scene.scene_id}: legenda sobreposta ao texto descritivo"
                blocking.append(msg)
                scene_blocking.append(msg)
                issues.append(msg)

            # 4c. Continuidade estética (15 pts)
            cont_pts = 15.0 if scene.visual_style == identity.image_style else 8.0
            if cont_pts < 15.0:
                issues.append(f"Estilo visual divergente ({scene.visual_style} != {identity.image_style})")

            # 4d. Legibilidade de texto/legenda por cena (15 pts)
            scene_text_pts = text_pts
            scene_sub = (scene.subtitle_text or scene.narration_text or "").strip()
            if len(scene_sub) > 160:
                scene_text_pts = max(0.0, scene_text_pts - 2.0)
                issues.append("Texto de legenda extenso para uma única cena")

            # 4e. Sincronização audiovisual por cena (15 pts)
            scene_sync_pts = sync_pts
            if scene.narration_end > scene.narration_start:
                narr_dur = scene.narration_end - scene.narration_start
                if abs(narr_dur - scene.duration_seconds) > 1.5:
                    scene_sync_pts = max(0.0, scene_sync_pts - 4.0)
                    issues.append(f"Dessincronia local: narração={narr_dur:.1f}s vs cena={scene.duration_seconds:.1f}s")

            total = round(nav_pts + comp_pts + cont_pts + scene_text_pts + scene_sync_pts + tech_pts, 1)
            if total < self.min_scene_score and not scene_blocking:
                msg = f"{scene.scene_id}: score individual ({total}) abaixo do mínimo por cena ({self.min_scene_score})"
                blocking.append(msg)
                scene_blocking.append(msg)

            justification = (
                f"Narrativa={nav_pts}/30, Composição={comp_pts}/20, Continuidade={cont_pts}/15, "
                f"Legibilidade={scene_text_pts}/15, Sync={scene_sync_pts}/15, Técnica={tech_pts}/5"
            )
            scene_scores.append(
                SceneQualityScore(
                    scene_id=scene.scene_id,
                    narrative_visual_match=nav_pts,
                    composition_quality=comp_pts,
                    aesthetic_continuity=cont_pts,
                    text_legibility=scene_text_pts,
                    av_sync=scene_sync_pts,
                    technical_integrity=tech_pts,
                    total_score=total,
                    issues=issues,
                    blocking_issues=scene_blocking,
                    justification=justification,
                )
            )

        # Score global ponderado pela duração de cada cena (evita mascaramento uniforme)
        total_dur = sum(max(s.duration_seconds, 0.0) for s in scenes)
        cinematic_sources = {"pexels", "pixabay", "ai_image", "ai_video", "local_video", "local_image"}
        procedural_sources = {"dcf_procedural_cinematic", "local_template", "procedural"}
        cinematic_dur = sum(
            max(s.duration_seconds, 0.0)
            for s in scenes
            if (s.asset_source or "").lower() in cinematic_sources
        )
        procedural_dur = sum(
            max(s.duration_seconds, 0.0)
            for s in scenes
            if (s.asset_source or "").lower() in procedural_sources
        )
        cinematic_cov = round(cinematic_dur / total_dur, 4) if total_dur > 0 else 0.0
        procedural_cov = round(procedural_dur / total_dur, 4) if total_dur > 0 else 0.0

        missing_scenes = [s.scene_id for s in scenes if (s.asset_source or "").lower() == "missing_asset"]
        if missing_scenes:
            blocking.append(
                f"Cenas sem asset visual adequado (fallback silencioso proibido): {', '.join(missing_scenes)}"
            )
        if require_cinematic_coverage and scenes and cinematic_cov < 0.85:
            blocking.append(
                f"Cobertura de assets cinematográficos reais/IA ({cinematic_cov:.1%}) abaixo do mínimo exigido (85.0%)"
            )

        # Métricas semânticas e de geração por IA
        n_scenes = max(len(scenes), 1)
        sem_ok_count = sum(1 for s in scenes if (s.semantic_match_score or s.asset_match_score) >= 70.0)
        high_conf_count = sum(1 for s in scenes if (s.semantic_match_score or s.asset_match_score) >= 85.0)
        ai_scenes = [s for s in scenes if (s.asset_source or "").lower() in {"ai_local", "ai_image", "ai_video"}]
        for ai_s in ai_scenes:
            if ai_s.visual_validation != "passed":
                blocking.append(f"{ai_s.scene_id}: cena gerada por IA sem validação aprovada ({ai_s.visual_validation})")

        semantic_cov = round(sem_ok_count / n_scenes, 4)
        high_conf_cov = round(high_conf_count / n_scenes, 4)
        ai_cov = round(len(ai_scenes) / n_scenes, 4)
        generic_rej_count = sum(
            1 for s in scenes if "genérico" in (s.selection_reason or "").lower() or "generic" in (s.fallback_reason or "").lower()
        )

        # Validação do CTA Universal obrigatório
        cta_scenes = [s for s in scenes if getattr(s, "is_cta", False) or "cta" in s.scene_id.lower()]
        cta_present = len(cta_scenes) > 0
        cta_narration_present = False
        cta_like_present = False
        cta_sub_present = False
        cta_comment_present = False
        cta_dur = 0.0
        cta_sync_ok = False

        if cta_present:
            cta_s = cta_scenes[-1]
            cta_dur = float(cta_s.duration_seconds)
            cta_text = (cta_s.narration_text or "").lower()
            cta_narration_present = len(cta_text.strip()) > 20
            cta_like_present = any(k in cta_text for k in ("like", "curtir", "curta", "gostei"))
            cta_sub_present = any(k in cta_text for k in ("inscreva", "inscrever"))
            cta_comment_present = any(k in cta_text for k in ("coment", "próximo vídeo", "próximos vídeos", "tema"))
            cta_sync_ok = bool((cta_s.subtitle_text or "").strip()) and (15.0 <= cta_dur <= 25.0)

        if require_cta:
            if not cta_present:
                blocking.append("Ausência de cena final de CTA no roteiro")
            else:
                if not cta_narration_present:
                    blocking.append("Ausência de narração na cena de CTA")
                if not cta_like_present:
                    blocking.append("CTA sem pedido explícito de curtida (like)")
                if not cta_sub_present:
                    blocking.append("CTA sem pedido explícito de inscrição no canal")
                if not cta_comment_present:
                    blocking.append("CTA sem pergunta solicitando sugestão de tema nos comentários")
                if not (15.0 <= cta_dur <= 25.0):
                    blocking.append(f"Cena final de CTA com duração inadequada ({cta_dur:.1f}s; esperado 15-25s)")
                if not cta_sync_ok:
                    blocking.append("Legendas do CTA ausentes ou dessincronizadas")

        if total_dur > 0 and len(scene_scores) == len(scenes):
            overall = round(
                sum(sc.total_score * max(s.duration_seconds, 0.0) for sc, s in zip(scene_scores, scenes)) / total_dur,
                1,
            )
        else:
            overall = round(sum(s.total_score for s in scene_scores) / max(len(scene_scores), 1), 1)
        approved = (overall >= self.min_score) and (len(blocking) == 0)
        geometry_ok = len(scenes) > 0 and not any(
            "fora da tela" in b or "sobreposta" in b for b in blocking
        )
        warnings.append("rendered_visual_overlap: NOT_VERIFIED (somente geometria do SceneContract foi verificada)")

        return QualityGateReport(
            approved=approved,
            overall_score=overall,
            min_required_score=self.min_score,
            blocking_issues=blocking,
            warnings=warnings,
            scene_scores=scene_scores,
            ffprobe_info=ffprobe_info,
            contract_geometry_verified=geometry_ok,
            rendered_visual_overlap="NOT_VERIFIED",
            cinematic_asset_coverage=cinematic_cov,
            procedural_card_coverage=procedural_cov,
            semantic_match_coverage=semantic_cov,
            high_confidence_asset_coverage=high_conf_cov,
            ai_generated_scene_coverage=ai_cov,
            generic_asset_rejection_count=generic_rej_count,
            cta_present=cta_present,
            cta_narration_present=cta_narration_present,
            cta_like_request_present=cta_like_present,
            cta_subscribe_request_present=cta_sub_present,
            cta_comment_request_present=cta_comment_present,
            cta_scene_duration=cta_dur,
            cta_audio_sync_validated=cta_sync_ok,
        )


def evaluate_entity_and_framing_gates(
    scenes: List[SceneContract],
    entity_plans: Optional[List[Any]] = None,
) -> Dict[str, Any]:
    """
    Avalia cobertura visual de entidades nomeadas, rejeição de substituições genéricas
    silenciosas e enquadramento de pessoas (cabeça/rosto) antes da renderização.
    """
    from agents.video_director.asset_matcher import analyze_person_framing

    blocking_issues: List[str] = []
    person_framing_failure_count = 0
    generic_substitution_count = 0
    official_or_reliable_count = 0
    total_with_assets = 0

    for scene in scenes:
        asset_path = Path(scene.asset_path) if scene.asset_path else None
        has_asset = bool(asset_path and asset_path.exists())
        if has_asset:
            total_with_assets += 1

        # Verifica substituição genérica silenciosa em cenas com entidades reais
        if scene.entities and not scene.is_conceptual_fallback:
            src_lower = (scene.asset_source or "").lower()
            path_lower = (scene.asset_path or "").lower()
            if (
                src_lower in ("local_template", "generic_stock", "unassigned")
                or any(g in path_lower for g in ("generic_office", "random_desk", "stock_placeholder"))
            ):
                generic_substitution_count += 1
                blocking_issues.append(
                    f"[{scene.scene_id}] Substituição genérica silenciosa para entidades {scene.entities}"
                )

        if (scene.asset_source or "").lower() in ("wikimedia_commons", "official", "press", "pexels", "pixabay"):
            official_or_reliable_count += 1

        # Validação de enquadramento de pessoa (rosto e topo da cabeça)
        if has_asset and asset_path.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):
            framing = analyze_person_framing(asset_path)
            if framing.face_detected and not framing.head_fully_visible:
                person_framing_failure_count += 1
                blocking_issues.append(
                    f"[{scene.scene_id}] Cabeça/rosto cortado no enquadramento: {framing.reason}"
                )

    plans = entity_plans or []
    named_entities_detected = len(plans)
    named_entities_with_assets = sum(
        1 for p in plans if getattr(p, "found_sources", None) or getattr(p, "asset_quality", "none") != "none"
    )
    coverage = (named_entities_with_assets / named_entities_detected) if named_entities_detected > 0 else 1.0
    official_ratio = (official_or_reliable_count / total_with_assets) if total_with_assets > 0 else 0.0
    match_scores = [s.semantic_match_score or s.asset_match_score for s in scenes if (s.semantic_match_score or s.asset_match_score) > 0]
    avg_match = (sum(match_scores) / len(match_scores)) if match_scores else 0.0

    return {
        "approved": len(blocking_issues) == 0,
        "blocking_issues": blocking_issues,
        "named_entities_detected": named_entities_detected,
        "named_entities_with_assets": named_entities_with_assets,
        "named_entities_visual_coverage": round(coverage, 3),
        "official_or_reliable_asset_ratio": round(official_ratio, 3),
        "generic_substitution_count": generic_substitution_count,
        "entity_scene_match_score": round(avg_match, 2),
        "person_framing_failure_count": person_framing_failure_count,
    }
