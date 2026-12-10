"""
Strict Quality Gate (Sprint P0.19 + P0.19.1).
Inspeciona o MP4 real via ffprobe (resolução, FPS, bitrate, stream de áudio),
bloqueia painéis de storyboard, e exige ativos documentais reais.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional


def inspect_mp4_with_ffprobe(mp4_path: Path) -> Dict[str, Any]:
    """Inspeciona o MP4 final com ffprobe para extrair métricas reais."""
    if not mp4_path.exists():
        return {"exists": False}
    cmd = [
        "ffprobe", "-v", "quiet", "-print_format", "json",
        "-show_format", "-show_streams", str(mp4_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        return {"exists": True, "ffprobe_ok": False}

    data = json.loads(proc.stdout)
    fmt = data.get("format", {})
    streams = data.get("streams", [])
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), {})
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), {})

    fps_raw = v_stream.get("r_frame_rate", "0/1")
    num, den = (int(x) for x in fps_raw.split("/")) if "/" in fps_raw else (0, 1)
    fps = round(num / den, 2) if den else 0.0

    v_bitrate_bps = int(v_stream.get("bit_rate") or fmt.get("bit_rate") or 0)
    return {
        "exists": True,
        "ffprobe_ok": True,
        "path": str(mp4_path),
        "duration_s": round(float(fmt.get("duration", 0.0)), 2),
        "actual_video_resolution": f"{v_stream.get('width', 0)}x{v_stream.get('height', 0)}",
        "actual_video_fps": fps,
        "actual_video_bitrate_kbps": round(v_bitrate_bps / 1000.0, 1),
        "has_audio_stream": bool(a_stream),
        "audio_sample_rate": int(a_stream.get("sample_rate", 0)) if a_stream else 0,
    }


def evaluate_p019_quality_gate(
    *,
    render_integrity: bool,
    subtitle_integrity: bool,
    final_audio_mix_quality: float,
    true_peak_dbtp: float,
    hook_strength: float,
    hook_visual_impact: float,
    hook_audio_impact: float,
    hook_clarity: float,
    narrative_promise_clarity: float,
    curiosity_gap_quality: float,
    open_loop_resolution_rate: float,
    scene_narration_alignment: float,
    visual_semantic_relevance: float,
    historical_accuracy: float,
    visual_diversity: float,
    editorial_pacing: float,
    music_composition_quality: float,
    music_script_relevance: float,
    transition_sfx_audibility: str,
    transition_sfx_alignment: str,
    ffprobe_info: Dict[str, Any],
    storyboard_panel_count: int = 0,
    documentary_asset_count: int = 0,
    generic_visual_fallback_count: int = 0,
    subtitle_style_report: Optional[Dict[str, Any]] = None,
    duplicate_visual_asset_count: int = 0,
    sfx_transition_timestamp_error_ms: float = 0.0,
    music_human_validation_status: str = "NOT_HUMAN_VERIFIED",
    subtitle_audio_alignment: bool = True,
    asset_visual_identity_verified: bool = True,
    historical_context_verified: bool = True,
    min_duration_s: Optional[float] = None,
    max_duration_s: Optional[float] = None,
    audio_mix_true_peak_dbtp: Optional[float] = None,
    sound_design_true_peak_dbtp: Optional[float] = None,
    max_static_scene_duration_s: Optional[float] = None,
    actual_rendered_frame_match: bool = True,
    actual_asset_content_verified: bool = True,
) -> Dict[str, Any]:
    """Avalia o piloto P0.19.1 com inspeção real do MP4 e bloqueio rigoroso."""
    blocking_issues: List[str] = []

    if not render_integrity:
        blocking_issues.append("render_integrity=False: MP4 final não verificado ou corrompido.")
    if not subtitle_integrity:
        blocking_issues.append("subtitle_integrity=False: legendas ausentes ou dessincronizadas.")
    if subtitle_style_report is not None:
        if not subtitle_style_report.get("subtitle_color_verified", False):
            blocking_issues.append("subtitle_color_verified=False: legenda deve ser amarela (#FFD700).")
        if not subtitle_style_report.get("subtitle_font_size_verified", False):
            blocking_issues.append("subtitle_font_size_verified=False: tamanho fora do padrão 32-36px.")
        if not subtitle_style_report.get("subtitle_position_verified", False):
            blocking_issues.append("subtitle_position_verified=False: posição fora da área segura inferior.")
    if storyboard_panel_count > 0:
        blocking_issues.append(f"storyboard_panel_count={storyboard_panel_count}: painéis de storyboard proibidos no vídeo final.")
    if documentary_asset_count <= 0:
        blocking_issues.append("documentary_asset_count=0: nenhum ativo documental real utilizado.")
    if generic_visual_fallback_count > 0:
        blocking_issues.append(f"generic_visual_fallback_count={generic_visual_fallback_count}: fallback genérico detectado.")
    if duplicate_visual_asset_count > 0:
        blocking_issues.append(f"duplicate_visual_asset_count={duplicate_visual_asset_count}: duplicação visual não justificada.")
    if sfx_transition_timestamp_error_ms > 100.0:
        blocking_issues.append(f"sfx_transition_timestamp_error_ms={sfx_transition_timestamp_error_ms} > 100ms.")
    if not subtitle_audio_alignment:
        blocking_issues.append("subtitle_audio_alignment=False: legendas não sincronizadas com o áudio real.")
    if not asset_visual_identity_verified:
        blocking_issues.append("asset_visual_identity_verified=False: ativo visual incompatível.")
    if not historical_context_verified:
        blocking_issues.append("historical_context_verified=False: contexto histórico não verificado.")

    res = ffprobe_info.get("actual_video_resolution", "NOT_VERIFIED")
    fps = float(ffprobe_info.get("actual_video_fps", 0.0) or 0.0)
    bitrate_kbps = float(ffprobe_info.get("actual_video_bitrate_kbps", 0.0) or 0.0)
    if res != "1920x1080":
        blocking_issues.append(f"actual_video_resolution={res}: esperado 1920x1080.")
    if fps < 29.0:
        blocking_issues.append(f"actual_video_fps={fps}: esperado >= 30 FPS.")
    if bitrate_kbps < 4000.0:
        blocking_issues.append(f"actual_video_bitrate_kbps={bitrate_kbps}: bitrate insuficiente (< 4000 kbps).")
    if not ffprobe_info.get("has_audio_stream", False):
        blocking_issues.append("has_audio_stream=False: faixa de áudio ausente no MP4.")

    if true_peak_dbtp > -1.0:
        blocking_issues.append(f"true_peak_dbtp={true_peak_dbtp} acima do limite seguro (-1.0 dBTP).")
    if audio_mix_true_peak_dbtp is not None and sound_design_true_peak_dbtp is not None:
        if abs(audio_mix_true_peak_dbtp - sound_design_true_peak_dbtp) > 0.15:
            blocking_issues.append(
                f"audio_report_consistency_failed: mix={audio_mix_true_peak_dbtp} vs sound_design={sound_design_true_peak_dbtp}."
            )
    actual_dur = float(ffprobe_info.get("duration_s", 0.0) or 0.0)
    if min_duration_s is not None and actual_dur < min_duration_s:
        blocking_issues.append(f"actual_video_duration={actual_dur}s < mínimo {min_duration_s}s.")
    if max_duration_s is not None and actual_dur > max_duration_s:
        blocking_issues.append(f"actual_video_duration={actual_dur}s > máximo {max_duration_s}s.")
    if max_static_scene_duration_s is not None and max_static_scene_duration_s > 10.0:
        blocking_issues.append(f"static_scene_duration={max_static_scene_duration_s}s > 10.0s.")
    if not actual_rendered_frame_match:
        blocking_issues.append("actual_rendered_frame_match=False: frames renderizados divergem do planejamento.")
    if not actual_asset_content_verified:
        blocking_issues.append("actual_asset_content_verified=False: conteúdo real dos ativos não verificado.")
    if transition_sfx_audibility != "VERIFIED":
        blocking_issues.append(f"transition_sfx_audibility={transition_sfx_audibility}")
    if transition_sfx_alignment != "VERIFIED":
        blocking_issues.append(f"transition_sfx_alignment={transition_sfx_alignment}")

    numeric_checks = {
        "hook_strength": hook_strength,
        "hook_visual_impact": hook_visual_impact,
        "hook_audio_impact": hook_audio_impact,
        "hook_clarity": hook_clarity,
        "narrative_promise_clarity": narrative_promise_clarity,
        "curiosity_gap_quality": curiosity_gap_quality,
        "open_loop_resolution_rate": open_loop_resolution_rate,
        "scene_narration_alignment": scene_narration_alignment,
        "visual_semantic_relevance": visual_semantic_relevance,
        "historical_accuracy": historical_accuracy,
        "visual_diversity": visual_diversity,
        "editorial_pacing": editorial_pacing,
        "music_composition_quality": music_composition_quality,
        "music_script_relevance": music_script_relevance,
        "final_audio_mix_quality": final_audio_mix_quality,
    }

    for k, v in numeric_checks.items():
        if v is None or v <= 0.0:
            blocking_issues.append(f"{k}={v}: métrica crítica zerada ou não verificada.")
        elif v < 75.0:
            blocking_issues.append(f"{k}={v}: abaixo do mínimo aceitável (75.0).")

    technical_quality = round((
        (100.0 if render_integrity else 0.0)
        + (100.0 if subtitle_integrity else 0.0)
        + final_audio_mix_quality
    ) / 3.0, 2)
    musical_quality = round((music_composition_quality + music_script_relevance) / 2.0, 2)
    visual_quality = round((
        scene_narration_alignment + visual_semantic_relevance + historical_accuracy + visual_diversity
    ) / 4.0, 2)
    narrative_quality = round((
        hook_strength + hook_clarity + narrative_promise_clarity + curiosity_gap_quality + open_loop_resolution_rate
    ) / 5.0, 2)
    estimated_editorial_quality = round((
        technical_quality + musical_quality + visual_quality + narrative_quality + editorial_pacing
    ) / 5.0, 2)

    approved = len(blocking_issues) == 0 and estimated_editorial_quality >= 85.0

    return {
        "approved": approved,
        "blocking_issues": blocking_issues,
        "ffprobe_info": ffprobe_info,
        "dimensions": {
            "technical_quality": technical_quality,
            "musical_quality": musical_quality,
            "visual_quality": visual_quality,
            "narrative_quality": narrative_quality,
            "estimated_editorial_quality": estimated_editorial_quality,
            "real_retention": "NOT_PUBLISHED_YET",
        },
        "mandatory_metrics": {
            **numeric_checks,
            "actual_video_resolution": res,
            "actual_video_fps": fps,
            "actual_video_bitrate_kbps": bitrate_kbps,
            "storyboard_panel_count": storyboard_panel_count,
            "documentary_asset_count": documentary_asset_count,
            "generic_visual_fallback_count": generic_visual_fallback_count,
            "transition_sfx_audibility": transition_sfx_audibility,
            "transition_sfx_alignment": transition_sfx_alignment,
            "subtitle_integrity": subtitle_integrity,
            "render_integrity": render_integrity,
            "duplicate_visual_asset_count": duplicate_visual_asset_count,
            "sfx_transition_timestamp_error_ms": sfx_transition_timestamp_error_ms,
            "music_human_validation_status": music_human_validation_status,
            "subtitle_audio_alignment": subtitle_audio_alignment,
            "asset_visual_identity_verified": asset_visual_identity_verified,
            "historical_context_verified": historical_context_verified,
        },
    }
