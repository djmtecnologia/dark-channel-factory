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
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCENE_PROVENANCE = "pipa_gemini_web_scene"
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
        "Ultra realistic photorealistic cinematic still, 16:9, "
        "1920x1080, natural light, shallow depth of field, "
        f"for a YouTube video titled \"{sanitize_text(title, 160)}\" "
        f"about {sanitize_text(theme, 160)}. "
        f"Scene intent: {sanitize_text(intent, 300)}. "
        f"Visual: {sanitize_text(query, 200)}. "
        f"Narration at this moment: \"{sanitize_text(narration, 300)}\". "
        "Real people in a real workplace/home setting, expressive "
        "and natural. NO text, NO letters, NO numbers, NO logo, "
        "NO watermark, NO brand, NO famous/known face, NO cartoon, "
        "NO illustration, NO chart with fake numbers. "
        "Leave the lower third relatively clean for subtitles.")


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
        with path.open("rb") as fh:
            head = fh.read(64)
        if head[4:8] != b"ftyp":
            return None, f"{path.name} nao e mp4 valido (sem ftyp)"
        return {"asset_type": "video", "width": None,
                "height": None, "bytes": size}, None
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
    requests, fulfilled = [], {}
    for shot in shots:
        if shot.get("kind") != "licensed":
            continue
        beat = str(shot.get("beat") or "scene")
        index = int(shot.get("index") or 0)
        expected_jpg = scenes_dir / scene_filename(beat, index)
        expected_mp4 = scenes_dir / scene_filename(beat, index, ".mp4")
        found, invalid = None, None
        for candidate in (expected_mp4, expected_jpg):
            info, reason = validate_scene_file(candidate)
            if info:
                found = {"path": str(candidate), **info}
                break
            if reason:
                invalid = reason
        if found:
            invalid = None
        status = ("fulfilled_pipa_gemini_web" if found
                  else "pending_pipa")
        if found:
            fulfilled[index] = found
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
            "expected_path": str(expected_jpg),
            "expected_path_video": str(expected_mp4),
            "invalid_reason": invalid,
        })
    pending = sum(1 for r in requests if r["status"] == "pending_pipa")
    payload = {
        "contract": "scene-requests/v1",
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
            "Pipa gera cada cena ultra realista no Gemini/ChatGPT "
            "web do Chrome do Derik com o prompt, salva no "
            "expected_path (.jpg) ou expected_path_video (.mp4 Veo); "
            "factory usa com prioridade sobre banco licenciado, "
            "proveniencia pipa_gemini_web_scene. Ausente: fallback "
            "banco licenciado, sem bloquear a prova."),
        "created_at": _now(),
    }
    md_lines = [f"# Scene requests — {payload['title']}", "",
                f"Tema: {payload['theme']}",
                f"Pendentes: {pending} · prontas: {len(fulfilled)}", ""]
    for r in requests:
        md_lines += [f"## Plano {r['index']} ({r['beat']}) — "
                     f"{r['status']}",
                     f"Narracao: {r['narration_excerpt']}",
                     f"Salvar em: `{r['expected_path']}` "
                     f"(ou `{r['expected_path_video']}`)",
                     "", "```", r["prompt"], "```", ""]
    _write_pair(production_dir, "scene-requests", payload,
                "\n".join(md_lines))
    return {"status": payload["status"], "pending_count": pending,
            "fulfilled_count": len(fulfilled),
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
        "mix": ("sob narracao com ducking (sidechain), volume "
                "baixo, loudnorm I=-14 TP=-1.5 no master"),
        "instructions": (
            "Pipa gera trilha instrumental sem voz no Gemini/"
            "ChatGPT web do Chrome do Derik e salva trilha-gerada."
            "mp3/.wav; factory mixa com ducking, proveniencia "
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
