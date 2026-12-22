"""Contratos scene-request/music-request p/ Pipa (Gemini/ChatGPT web).

Mesmo padrao do thumb-request (PR #49): a factory grava o pedido
com titulo/tema/narracao/prompt e a Pipa gera no Gemini/ChatGPT web
do Chrome do Derik (assinatura ja paga, zero API paga), salvando o
arquivo no caminho esperado. Ausente/invalido: fallback atual
(banco licenciado / sem trilha), declarado, sem bloquear a prova.
"""
from __future__ import annotations

import json
import re
import struct
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCENE_PROVENANCE = "pipa_gemini_web_scene"
# Mix audivel (Derik 2026-12-22: trilha inaudivel a 0.10/ratio8):
# ganho maior e ducking suave; master loudnorm TP=-1.5 protege.
MUSIC_MIX = {"volume": 0.28, "volume_db": -11.1,
             "sidechain_threshold": 0.06, "sidechain_ratio": 3,
             "sidechain_attack_ms": 50, "sidechain_release_ms": 500,
             "loudnorm": "I=-14:TP=-1.5:LRA=11"}
MUSIC_PROVENANCE = "pipa_gemini_web_music"
MAX_SCENE_BYTES = 250 * 1024 * 1024
MAX_MUSIC_BYTES = 100 * 1024 * 1024
_URL_RE = re.compile(r"https?://\S+|www\.\S+", re.I)
_SECRET_RE = re.compile(
    r"(api[_-]?key|token|secret|password|bearer)\s*[:=]\s*\S+", re.I)


def sanitize_text(value: Any, limit: int = 400) -> str:
    text = _SECRET_RE.sub("[removido]", _URL_RE.sub("", str(value or "")))
    return " ".join(text.split())[:limit]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def scene_filename(beat: str, index: int, ext: str = ".jpg") -> str:
    safe = re.sub(r"[^a-z0-9_]+", "_", str(beat or "scene").lower())
    return f"scene-{safe}-{int(index)}{ext}"


def scene_prompt(*, title: str, theme: str, narration: str,
                 intent: str, query: str) -> str:
    return (
        "Create a VIDEO, not an image: ultra realistic "
        "cinematic video clip, 8 seconds, 16:9, 1920x1080, "
        "photorealistic, natural light, shallow depth of field, "
        "continuous subject action and visible camera movement "
        "(slow dolly-in or smooth pan, no static shot, no "
        "slideshow, no Ken Burns on a still photo), "
        f"for a YouTube video titled \"{sanitize_text(title, 160)}\" "
        f"about {sanitize_text(theme, 160)}. "
        f"Scene intent: {sanitize_text(intent, 300)}. "
        f"Action/visual: {sanitize_text(query, 200)}. "
        f"Narration at this moment: \"{sanitize_text(narration, 300)}\". "
        "Real people in a real workplace/home setting, expressive "
        "and natural, hands and objects moving through the whole "
        "clip. NO text, NO letters, NO numbers, NO logo, "
        "NO watermark, NO brand, NO famous/known face, NO cartoon, "
        "NO illustration, NO chart with fake numbers. "
        "Leave the lower third relatively clean for subtitles. "
        "Deliver as MP4 video (Veo), 5-8 seconds usable.")


def music_prompt(*, title: str, theme: str, language: str = "en") -> str:
    return (
        "Instrumental background music track, no vocals, no lyrics, "
        "no copyrighted melody, original composition. Modern "
        "motivational corporate-tech mood, soft piano and warm "
        "synth pads, gentle steady pulse around 90-100 BPM, "
        "supporting narration without competing with speech, "
        f"for a YouTube video titled \"{sanitize_text(title, 160)}\" "
        f"about {sanitize_text(theme, 160)}. "
        "At least 2 minutes, loop-friendly intro/outro, clean mix, "
        "no sudden drops, no sound effects, no voice samples.")


def _write_pair(production_dir: Path, stem: str,
                payload: Dict[str, Any], md: str) -> None:
    for name in (f"{stem}.json", f"{stem}.md"):
        if (production_dir / name).is_symlink():
            raise ValueError(f"{name} e symlink; escrita recusada")
    (production_dir / f"{stem}.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8")
    (production_dir / f"{stem}.md").write_text(md, encoding="utf-8")


def _mp4_boxes(fh, start: int, end: int):
    """Itera boxes (tipo, inicio_payload, fim) sem ler o payload."""
    pos = start
    while pos + 8 <= end:
        fh.seek(pos)
        head = fh.read(8)
        if len(head) < 8:
            return
        size = struct.unpack(">I", head[:4])[0]
        kind = head[4:8]
        header = 8
        if size == 1:
            raw = fh.read(8)
            if len(raw) < 8:
                return
            size = struct.unpack(">Q", raw)[0]
            header = 16
        elif size == 0:
            size = end - pos
        if size < header or pos + size > end:
            return
        yield kind, pos + header, pos + size
        pos += size


def _mp4_duration(fh, start: int, end: int) -> Optional[float]:
    fh.seek(start)
    raw = fh.read(min(end - start, 32))
    if len(raw) < 20:
        return None
    version = raw[0]
    try:
        if version == 1:
            timescale, duration = struct.unpack(">IQ", raw[20:32])
        else:
            timescale, duration = struct.unpack(">II", raw[12:20])
    except struct.error:
        return None
    if not timescale:
        return None
    return duration / timescale


def _mp4_video_info(path: Path, size: int) -> Optional[Dict[str, Any]]:
    try:
        with path.open("rb") as fh:
            head = fh.read(8)
            if len(head) < 8 or head[4:8] != b"ftyp":
                return None
            moov = None
            for kind, start, end in _mp4_boxes(fh, 0, size):
                if kind == b"moov":
                    moov = (start, end)
                    break
            if moov is None:
                return None
            duration = None
            tracks = []
            for kind, start, end in _mp4_boxes(fh, *moov):
                if kind == b"mvhd":
                    duration = _mp4_duration(fh, start, end)
                elif kind == b"trak":
                    tracks.append((start, end))
            for t_start, t_end in tracks:
                width = height = samples = None
                handler = None
                track_duration = None
                for kind, start, end in _mp4_boxes(
                        fh, t_start, t_end):
                    if kind == b"tkhd" and end - start >= 8:
                        fh.seek(end - 8)
                        raw = fh.read(8)
                        width = struct.unpack(">I", raw[:4])[0] >> 16
                        height = struct.unpack(">I", raw[4:])[0] >> 16
                    elif kind == b"mdia":
                        for k2, s2, e2 in _mp4_boxes(fh, start, end):
                            if k2 == b"mdhd":
                                track_duration = _mp4_duration(
                                    fh, s2, e2)
                            elif k2 == b"hdlr":
                                fh.seek(s2 + 8)
                                handler = fh.read(4)
                            elif k2 == b"minf":
                                for k3, s3, e3 in _mp4_boxes(
                                        fh, s2, e2):
                                    if k3 != b"stbl":
                                        continue
                                    for k4, s4, e4 in _mp4_boxes(
                                            fh, s3, e3):
                                        if k4 == b"stsz" \
                                                and e4 - s4 >= 12:
                                            fh.seek(s4 + 8)
                                            samples = struct.unpack(
                                                ">I", fh.read(4))[0]
                if handler == b"vide" and width and height \
                        and samples is not None:
                    dur = track_duration or duration
                    if dur is None:
                        return None
                    return {"width": width, "height": height,
                            "duration_seconds": dur,
                            "samples": samples}
    except (OSError, struct.error):
        return None
    return None


def validate_scene_file(path: Path) -> Tuple[Optional[Dict[str, Any]],
                                              Optional[str]]:
    """Valida cena da Pipa: imagem >=960x540 ~16:9 ou mp4 real."""
    if path.is_symlink():
        return None, f"{path.name} e symlink; recusado"
    if not path.is_file():
        return None, None
    size = path.stat().st_size
    if size <= 0 or size > MAX_SCENE_BYTES:
        return None, f"{path.name} vazia/acima do teto"
    suffix = path.suffix.lower()
    if suffix == ".mp4":
        # ftyp sozinho nao prova video: arquivo falso/truncado ou
        # slideshow de 1 frame cumpriria o pedido sem movimento
        # (queixa do Derik). Exige moov com track de video real:
        # dimensoes >=960x540 ~16:9, duracao >=2s e >=24 samples
        # (frames) no stsz.
        info = _mp4_video_info(path, size)
        if info is None:
            return None, (f"{path.name} nao e video mp4 valido "
                          "(sem moov/track/duracao/frames)")
        width, height = info["width"], info["height"]
        if width < 960 or height < 540 or width > 3840 \
                or height > 2160 \
                or not (1.6 <= width / height <= 1.9):
            return None, (f"{path.name} {width}x{height} fora do "
                          "contrato >=960x540 paisagem ~16:9")
        if info["duration_seconds"] < 2.0 or info["samples"] < 24:
            return None, (f"{path.name} video curto/sem movimento "
                          f"({info['duration_seconds']:.1f}s, "
                          f"{info['samples']} frames)")
        return {"asset_type": "video", "width": width,
                "height": height, "bytes": size,
                "duration_seconds": round(
                    info["duration_seconds"], 2),
                "samples": info["samples"]}, None
    try:
        from PIL import Image
        with Image.open(path) as img:
            width, height = img.size
            img.load()  # decode completo: JPEG truncado nao passa
    except Exception as exc:
        return None, f"{path.name} invalida: {type(exc).__name__}"
    if width < 960 or height < 540 or width > 3840 or height > 2160 \
            or not (1.6 <= width / height <= 1.9):
        return None, (f"{path.name} {width}x{height} fora do "
                      "contrato >=960x540 paisagem ~16:9")
    return {"asset_type": "image", "width": width,
            "height": height, "bytes": size}, None


def validate_music_file(path: Path) -> Tuple[Optional[Dict[str, Any]],
                                              Optional[str]]:
    if path.is_symlink():
        return None, f"{path.name} e symlink; recusado"
    if not path.is_file():
        return None, None
    size = path.stat().st_size
    if size <= 0 or size > MAX_MUSIC_BYTES:
        return None, f"{path.name} vazia/acima do teto"
    with path.open("rb") as fh:
        head = fh.read(16)
    suffix = path.suffix.lower()
    if suffix == ".wav" and not head.startswith(b"RIFF"):
        return None, f"{path.name} nao e wav valido"
    if suffix == ".mp3" and not (
            head.startswith(b"ID3") or head[:1] == b"\xff"):
        return None, f"{path.name} nao e mp3 valido"
    return {"bytes": size, "format": suffix.lstrip(".")}, None


def write_scene_requests(production_dir: Path, *, title: str,
                         theme: str, shots: List[Dict[str, Any]],
                         intents: Dict[str, str],
                         video_job_id: Any = None) -> Dict[str, Any]:
    """Grava scene-requests.json/md e resolve cenas ja geradas.

    Retorna {status, requests, fulfilled: {index: {...}}}.
    """
    scenes_dir = production_dir / "pipa-scenes"
    if scenes_dir.is_symlink() or production_dir.is_symlink():
        raise ValueError("pipa-scenes/producao e symlink; recusado")
    scenes_dir.mkdir(parents=True, exist_ok=True)
    requests, fulfilled, static_fallback = [], {}, {}
    for shot in shots:
        if shot.get("kind") != "licensed":
            continue
        beat = str(shot.get("beat") or "scene")
        index = int(shot.get("index") or 0)
        expected_jpg = scenes_dir / scene_filename(beat, index)
        expected_mp4 = scenes_dir / scene_filename(beat, index, ".mp4")
        # Contrato v2 (Derik 2026-12-22): pedido e VIDEO
        # cinematografico (Veo mp4). JPG estatico e so
        # static_fallback declarado: NAO satisfaz o pedido,
        # status segue pending_pipa ate o mp4 existir.
        found, fallback, invalid = None, None, None
        info, reason = validate_scene_file(expected_mp4)
        if info and info.get("asset_type") == "video":
            found = {"path": str(expected_mp4), **info}
        elif reason:
            invalid = reason
        info_j, reason_j = validate_scene_file(expected_jpg)
        if info_j and info_j.get("asset_type") == "image":
            fallback = {"path": str(expected_jpg), **info_j,
                        "static_fallback": True}
        elif reason_j and not found:
            invalid = invalid or reason_j
        if found:
            invalid = None
        status = ("fulfilled_pipa_gemini_web" if found
                  else "pending_pipa")
        if found:
            fulfilled[index] = found
        if fallback and not found:
            static_fallback[index] = fallback
        requests.append({
            "index": index, "beat": beat, "status": status,
            "narration_excerpt": sanitize_text(
                shot.get("narration_excerpt"), 300),
            "visual_intent": sanitize_text(
                intents.get(beat) or shot.get("query"), 300),
            "query": sanitize_text(shot.get("query"), 200),
            "prompt": scene_prompt(
                title=title, theme=theme,
                narration=str(shot.get("narration_excerpt") or ""),
                intent=str(intents.get(beat) or ""),
                query=str(shot.get("query") or "")),
            "media_type": "video",
            "duration_seconds": "5-8",
            "expected_path": str(expected_mp4),
            "expected_path_video": str(expected_mp4),
            "expected_path_static_fallback": str(expected_jpg),
            "static_fallback": fallback if not found else None,
            "invalid_reason": invalid,
        })
    pending = sum(1 for r in requests if r["status"] == "pending_pipa")
    payload = {
        "contract": "scene-requests/v2",
        "media_type": "video",
        "video_count": len(fulfilled),
        "static_fallback_count": len(static_fallback),
        "status": "pending_pipa" if pending else
                  "fulfilled_pipa_gemini_web",
        "title": sanitize_text(title, 200),
        "theme": sanitize_text(theme, 200),
        "video_job_id": str(video_job_id) if video_job_id else None,
        "generator": "pipa_gemini_or_chatgpt_web",
        "provenance": SCENE_PROVENANCE,
        "pending_count": pending,
        "fulfilled_count": len(fulfilled),
        "requests": requests,
        "instructions": (
            "Pipa gera cada cena como VIDEO cinematografico "
            "(Veo) no Gemini web do Chrome do Derik com o prompt "
            "e salva o .mp4 em expected_path; factory usa com "
            "prioridade, proveniencia pipa_gemini_web_scene. "
            "JPG estatico e so static_fallback declarado e NAO "
            "satisfaz o pedido (status pending_pipa). Ausente: "
            "fallback banco licenciado, sem bloquear a prova."),
        "created_at": _now(),
    }
    md_lines = [f"# Scene requests — {payload['title']}", "",
                f"Tema: {payload['theme']}",
                f"Pendentes (video): {pending} · videos prontos: "
                f"{len(fulfilled)} · static_fallback jpg: "
                f"{len(static_fallback)}", ""]
    for r in requests:
        md_lines += [f"## Plano {r['index']} ({r['beat']}) — "
                     f"{r['status']}",
                     f"Narracao: {r['narration_excerpt']}",
                     f"Salvar VIDEO mp4 em: `{r['expected_path']}` "
                     f"(jpg estatico = static_fallback, nao cumpre: "
                     f"`{r['expected_path_static_fallback']}`)",
                     "", "```", r["prompt"], "```", ""]
    _write_pair(production_dir, "scene-requests", payload,
                "\n".join(md_lines))
    return {"status": payload["status"], "pending_count": pending,
            "fulfilled_count": len(fulfilled),
            "video_count": len(fulfilled),
            "static_fallback_count": len(static_fallback),
            "static_fallback": static_fallback,
            "requests": requests, "fulfilled": fulfilled,
            "request_json": str(production_dir / "scene-requests.json"),
            "request_md": str(production_dir / "scene-requests.md")}


def write_music_request(production_dir: Path, *, title: str,
                        theme: str, language: str = "en",
                        video_job_id: Any = None) -> Dict[str, Any]:
    if production_dir.is_symlink():
        raise ValueError("producao e symlink; recusado")
    found, invalid = None, None
    for name in ("trilha-gerada.mp3", "trilha-gerada.wav"):
        info, reason = validate_music_file(production_dir / name)
        if info:
            found = {"path": str(production_dir / name), **info}
            invalid = None
            break
        if reason:
            invalid = reason
    payload = {
        "contract": "music-request/v1",
        "status": ("fulfilled_pipa_gemini_web" if found
                   else "pending_pipa"),
        "title": sanitize_text(title, 200),
        "theme": sanitize_text(theme, 200),
        "language": language,
        "video_job_id": str(video_job_id) if video_job_id else None,
        "generator": "pipa_gemini_or_chatgpt_web",
        "provenance": MUSIC_PROVENANCE,
        "prompt": music_prompt(title=title, theme=theme,
                               language=language),
        "expected_path": str(production_dir / "trilha-gerada.mp3"),
        "expected_path_wav": str(production_dir / "trilha-gerada.wav"),
        "invalid_reason": invalid,
        "mix": MUSIC_MIX,
        "instructions": (
            "Pipa gera trilha instrumental sem voz no Gemini/"
            "ChatGPT web do Chrome do Derik e salva trilha-gerada."
            "mp3/.wav; factory mixa audivel sob narracao "
            "(volume 0.28/-11.1dB, ducking suave ratio 3, "
            "loudnorm TP=-1.5), proveniencia "
            "pipa_gemini_web_music. Ausente: sem trilha, declarado."),
        "created_at": _now(),
    }
    md = (f"# Music request — {payload['title']}\n\n"
          f"Tema: {payload['theme']}\nStatus: {payload['status']}\n"
          f"Salvar em: `{payload['expected_path']}` "
          f"(ou `{payload['expected_path_wav']}`)\n\n"
          f"```\n{payload['prompt']}\n```\n")
    _write_pair(production_dir, "music-request", payload, md)
    return {**payload, "fulfilled": found,
            "request_json": str(production_dir / "music-request.json"),
            "request_md": str(production_dir / "music-request.md")}
