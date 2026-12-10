"""
Media & Visual Frame Validator — Dark Channel Factory (Sprint P0)
Validação obrigatória de B-roll (FFprobe + integridade) e detecção de vídeos pretos/congelados.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional


def _resolve_bin(name: str) -> str:
    root_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    for sub in ("app_data/bin", "bin"):
        candidate = os.path.join(root_dir, sub, f"{name}.exe")
        if os.path.exists(candidate):
            return candidate
    return name


@dataclass
class BrollValidationRecord:
    job_id: str
    scene_id: str
    search_query: str
    provider: str = "unknown"
    source_url: Optional[str] = None
    local_path: Optional[str] = None
    download_started_at: Optional[str] = None
    download_completed_at: Optional[str] = None
    file_size_bytes: int = 0
    duration_seconds: float = 0.0
    width: int = 0
    height: int = 0
    video_codec: Optional[str] = None
    validation_status: str = "PENDING"
    failure_reason: Optional[str] = None
    attempts: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _is_text_or_html_file(path: str) -> bool:
    """Detecta arquivos HTML, JSON ou texto salvos indevidamente como MP4."""
    try:
        with open(path, "rb") as f:
            head = f.read(512).lstrip()
        lower = head.lower()
        if lower.startswith((b"<!doctype", b"<html", b"<head", b"<body", b"{", b"[", b"<?xml")):
            return True
    except OSError:
        return True
    return False


def validate_media_file(
    path: str,
    *,
    min_size_bytes: int = 10_240,
    min_duration_seconds: float = 0.2,
    ffprobe_exe: Optional[str] = None,
) -> Dict[str, Any]:
    """Valida existência, tamanho, assinatura binária, stream de vídeo, duração e dimensões via FFprobe."""
    if not path or not os.path.exists(path):
        return {"valid": False, "reason": "file_not_found", "file_size_bytes": 0}

    size_bytes = os.path.getsize(path)
    if size_bytes < min_size_bytes:
        return {
            "valid": False,
            "reason": f"file_too_small ({size_bytes} < {min_size_bytes} bytes)",
            "file_size_bytes": size_bytes,
        }

    if _is_text_or_html_file(path):
        return {
            "valid": False,
            "reason": "invalid_content_html_or_json",
            "file_size_bytes": size_bytes,
        }

    probe = ffprobe_exe or _resolve_bin("ffprobe")
    cmd = [
        probe,
        "-v", "error",
        "-show_entries", "format=duration:stream=codec_type,codec_name,width,height",
        "-of", "json",
        path,
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    except Exception as exc:
        return {"valid": False, "reason": f"ffprobe_exec_error: {exc}", "file_size_bytes": size_bytes}

    if res.returncode != 0 or not res.stdout.strip():
        return {
            "valid": False,
            "reason": f"ffprobe_failed: {(res.stderr or '').strip()[:200]}",
            "file_size_bytes": size_bytes,
        }

    try:
        data = json.loads(res.stdout)
    except json.JSONDecodeError:
        return {"valid": False, "reason": "ffprobe_invalid_json", "file_size_bytes": size_bytes}

    streams = data.get("streams", [])
    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not video_stream:
        return {"valid": False, "reason": "no_video_stream", "file_size_bytes": size_bytes}

    width = int(video_stream.get("width") or 0)
    height = int(video_stream.get("height") or 0)
    codec = video_stream.get("codec_name")
    duration = float((data.get("format") or {}).get("duration") or 0.0)

    if width <= 0 or height <= 0:
        return {
            "valid": False,
            "reason": f"invalid_dimensions ({width}x{height})",
            "file_size_bytes": size_bytes,
        }
    if duration < min_duration_seconds:
        return {
            "valid": False,
            "reason": f"invalid_duration ({duration:.2f}s < {min_duration_seconds}s)",
            "file_size_bytes": size_bytes,
            "duration_seconds": duration,
            "width": width,
            "height": height,
            "video_codec": codec,
        }

    return {
        "valid": True,
        "reason": None,
        "file_size_bytes": size_bytes,
        "duration_seconds": duration,
        "width": width,
        "height": height,
        "video_codec": codec,
    }


def analyze_video_visuals(
    video_path: str,
    *,
    dark_intent: bool = False,
    black_luma_threshold: float = 21.0,
    dark_luma_threshold: float = 28.0,
    max_black_ratio: float = 0.35,
    max_dark_ratio: float = 0.85,
    sample_fps: float = 1.0,
    ffmpeg_exe: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Analisa frames do vídeo com FFmpeg (signalstats + blackdetect) para detectar:
    - Frames totalmente pretos
    - Sequências excessivamente escuras (respeitando dark_intent)
    - Congelamento / falta de variação entre frames
    """
    if not video_path or not os.path.exists(video_path):
        return {"passed": False, "reason": "video_not_found", "issues": ["video_not_found"]}

    ff = ffmpeg_exe or _resolve_bin("ffmpeg")
    cmd = [
        ff,
        "-v", "info",
        "-i", video_path,
        "-vf", f"fps={sample_fps},signalstats,metadata=print:file=-",
        "-f", "null",
        "-",
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    except Exception as exc:
        return {"passed": False, "reason": f"visual_analysis_error: {exc}", "issues": ["ffmpeg_timeout_or_error"]}

    if res.returncode != 0 and not res.stdout:
        return {
            "passed": False,
            "reason": f"decode_error: {(res.stderr or '')[-200:]}",
            "issues": ["decode_error"],
        }

    yavg_vals = [float(m) for m in re.findall(r"lavfi\.signalstats\.YAVG=([0-9.]+)", res.stdout)]
    ydif_vals = [float(m) for m in re.findall(r"lavfi\.signalstats\.YDIF=([0-9.]+)", res.stdout)]

    if not yavg_vals:
        return {"passed": False, "reason": "no_frames_decoded", "issues": ["no_frames_decoded"]}

    total_frames = len(yavg_vals)
    mean_luma = sum(yavg_vals) / total_frames
    sorted_luma = sorted(yavg_vals)
    p10_luma = sorted_luma[max(0, int(0.10 * (total_frames - 1)))]
    p50_luma = sorted_luma[total_frames // 2]

    black_frames = [i for i, y in enumerate(yavg_vals) if y <= black_luma_threshold]
    dark_frames = [i for i, y in enumerate(yavg_vals) if y <= dark_luma_threshold]
    black_ratio = len(black_frames) / total_frames
    dark_ratio = len(dark_frames) / total_frames

    mean_diff = (sum(ydif_vals) / len(ydif_vals)) if ydif_vals else 0.0
    frozen_frames = [i for i, d in enumerate(ydif_vals) if d < 0.05]
    frozen_ratio = (len(frozen_frames) / len(ydif_vals)) if ydif_vals else 0.0

    issues: List[str] = []
    if black_ratio > max_black_ratio and not dark_intent:
        issues.append(f"excessive_black_frames ({black_ratio:.0%} > {max_black_ratio:.0%})")
    elif dark_ratio > max_dark_ratio and not dark_intent:
        issues.append(f"excessive_dark_frames ({dark_ratio:.0%} > {max_dark_ratio:.0%}, mean_luma={mean_luma:.1f})")
    elif black_ratio > 0.85 and dark_intent:
        issues.append(f"totally_black_even_with_dark_intent ({black_ratio:.0%})")

    if total_frames >= 5 and frozen_ratio > 0.90 and mean_diff < 0.05:
        issues.append(f"frozen_video (frozen_ratio={frozen_ratio:.0%}, mean_ydif={mean_diff:.3f})")

    return {
        "passed": len(issues) == 0,
        "issues": issues,
        "metrics": {
            "sampled_frames": total_frames,
            "mean_luma": round(mean_luma, 2),
            "p10_luma": round(p10_luma, 2),
            "p50_luma": round(p50_luma, 2),
            "black_ratio": round(black_ratio, 3),
            "dark_ratio": round(dark_ratio, 3),
            "mean_frame_diff": round(mean_diff, 3),
            "frozen_ratio": round(frozen_ratio, 3),
            "first_frame_luma": round(yavg_vals[0], 2),
            "last_frame_luma": round(yavg_vals[-1], 2),
        },
        "black_timestamps_sec": [round(i / sample_fps, 2) for i in black_frames[:20]],
    }
