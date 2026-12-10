"""Runner da Fase 3 — Produção Completa de 12 Minutos (DCF)."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

import requests
from dotenv import load_dotenv
from PIL import Image

from agents.video_director.quality_gate import AudiovisualQualityGate
from agents.video_director.scene_intelligence import (
    SceneContract,
    SceneIntelligenceEngine,
    infer_visual_template,
)
from agents.video_editor.subtitle_generator import (
    generate_hormozi_subtitles,
    get_audio_duration,
)
from agents.video_editor.video_assembler import SUBTITLE_FONT_SIZE, assemble_video
from personal_mode.pipeline import _generate_narration_with_fallback, probe_video_ffprobe
from PHASE_3_FULL.scenes_data import SCENES_DATA, TOPIC
from shared.storage import job_audio_path


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch_distinct_pexels_video(
    query: str,
    dest_path: Path,
    used_urls: Set[str],
    used_ids: Set[str],
    api_key: str,
) -> Optional[Dict[str, Any]]:
    """Busca um vídeo distinto no Pexels e baixa para dest_path."""
    headers = {"Authorization": api_key}
    for page in (1, 2, 3):
        resp = requests.get(
            "https://api.pexels.com/videos/search",
            headers=headers,
            params={"query": query, "per_page": 15, "page": page, "orientation": "landscape"},
            timeout=20,
        )
        if resp.status_code != 200:
            continue
        videos = resp.json().get("videos", [])
        for v in videos:
            vid = f"pexels:{v.get('id')}"
            if vid in used_ids:
                continue
            files = v.get("video_files", [])
            # Prefer HD 1920x1080 or 1280x720 mp4
            mp4_files = [
                f for f in files
                if f.get("file_type") == "video/mp4" and (f.get("width") or 0) >= 1280
            ]
            if not mp4_files:
                mp4_files = [f for f in files if f.get("file_type") == "video/mp4"]
            if not mp4_files:
                continue
            mp4_files.sort(key=lambda f: abs((f.get("width") or 0) - 1920))
            chosen = mp4_files[0]
            link = chosen.get("link")
            if not link or link in used_urls:
                continue
            # Download
            dl = requests.get(link, stream=True, timeout=60)
            if dl.status_code != 200:
                continue
            with dest_path.open("wb") as out:
                for chunk in dl.iter_content(chunk_size=1024 * 256):
                    if chunk:
                        out.write(chunk)
            used_urls.add(link)
            used_ids.add(vid)
            user_info = v.get("user") or {}
            return {
                "source": "Pexels",
                "asset_id": vid,
                "url": v.get("url") or link,
                "download_url": link,
                "author": user_info.get("name", "Unknown"),
                "author_url": user_info.get("url", ""),
                "license": "Pexels License (Free for commercial use, no attribution required)",
                "width": chosen.get("width"),
                "height": chosen.get("height"),
                "local_path": str(dest_path),
            }
    return None


def fetch_distinct_pixabay_video(
    query: str,
    dest_path: Path,
    used_urls: Set[str],
    used_ids: Set[str],
    api_key: str,
) -> Optional[Dict[str, Any]]:
    """Fallback secundário: busca um vídeo distinto no Pixabay."""
    for page in (1, 2):
        resp = requests.get(
            "https://pixabay.com/api/videos/",
            params={"key": api_key, "q": query, "per_page": 15, "page": page},
            timeout=20,
        )
        if resp.status_code != 200:
            continue
        hits = resp.json().get("hits", [])
        for h in hits:
            vid = f"pixabay:{h.get('id')}"
            if vid in used_ids:
                continue
            videos = h.get("videos", {})
            chosen = videos.get("large") or videos.get("medium") or {}
            link = chosen.get("url")
            if not link or link in used_urls:
                continue
            dl = requests.get(link, stream=True, timeout=60)
            if dl.status_code != 200:
                continue
            with dest_path.open("wb") as out:
                for chunk in dl.iter_content(chunk_size=1024 * 256):
                    if chunk:
                        out.write(chunk)
            used_urls.add(link)
            used_ids.add(vid)
            return {
                "source": "Pixabay",
                "asset_id": vid,
                "url": h.get("pageURL") or link,
                "download_url": link,
                "author": h.get("user", "Unknown"),
                "author_url": "",
                "license": "Pixabay Content License (Free for commercial use)",
                "width": chosen.get("width"),
                "height": chosen.get("height"),
                "local_path": str(dest_path),
            }
    return None


def extract_frames_and_contact_sheet(
    video_path: Path,
    frames_dir: Path,
    contact_sheet_path: Path,
    num_frames: int = 36,
    duration_s: float = 720.0,
) -> List[str]:
    frames_dir.mkdir(parents=True, exist_ok=True)
    extracted: List[str] = []
    step = duration_s / max(num_frames, 1)
    for i in range(num_frames):
        ts = min(max(i * step + 1.0, 0.5), max(duration_s - 0.5, 0.5))
        out_frame = frames_dir / f"frame_{i+1:02d}.jpg"
        cmd = [
            "ffmpeg",
            "-y",
            "-ss",
            f"{ts:.2f}",
            "-i",
            str(video_path),
            "-frames:v",
            "1",
            "-q:v",
            "2",
            str(out_frame),
        ]
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        if out_frame.exists():
            extracted.append(str(out_frame))

    # Build 6x6 contact sheet
    if extracted:
        cols, rows = 6, 6
        thumb_w, thumb_h = 320, 180
        sheet = Image.new("RGB", (cols * thumb_w, rows * thumb_h), (10, 10, 10))
        for idx, fp in enumerate(extracted[: cols * rows]):
            try:
                img = Image.open(fp).convert("RGB").resize((thumb_w, thumb_h))
                x = (idx % cols) * thumb_w
                y = (idx // cols) * thumb_h
                sheet.paste(img, (x, y))
            except Exception:
                pass
        sheet.save(contact_sheet_path, quality=90)
    return extracted


def main() -> None:
    load_dotenv()
    pexels_key = os.getenv("PEXELS_API_KEY", "").strip()
    pixabay_key = os.getenv("PIXABAY_API_KEY", "").strip()

    t_start = time.perf_counter()
    base_dir = Path("PHASE_3_FULL")
    project_dir = base_dir / "project"
    output_dir = base_dir / "output"
    reports_dir = base_dir / "reports"
    assets_dir = base_dir / "assets"
    frames_dir = base_dir / "frames"
    for d in [project_dir, output_dir, reports_dir, assets_dir, frames_dir]:
        d.mkdir(parents=True, exist_ok=True)

    job_uuid = uuid.uuid5(uuid.NAMESPACE_DNS, "dcf-phase3-full-12min-v1")

    # 1. Roteiro & SceneContracts
    t_script_start = time.perf_counter()
    engine = SceneIntelligenceEngine()
    identity, _ = engine.build_scenes_for_topic(TOPIC, target_duration_s=720.0)

    script_lines = [f"# {TOPIC}\n"]
    contracts: List[SceneContract] = []
    scenes: List[Dict[str, Any]] = []
    prev_tpl: Optional[str] = None
    total_words = 0

    for idx, sc in enumerate(SCENES_DATA, start=1):
        tpl = sc["template"]
        if tpl == prev_tpl:
            tpl = infer_visual_template(
                sc["narration"], sc["visual_description"], "ai_workplace", previous_template=prev_tpl
            )
        prev_tpl = tpl
        total_words += len(sc["narration"].split())

        script_lines.append(f"## {sc['scene_id']} — {sc['block']} ({tpl})\n{sc['narration']}\n")
        contract = SceneContract(
            scene_id=sc["scene_id"],
            narration_text=sc["narration"],
            narration_start=0.0,
            narration_end=8.0,
            visual_description=sc["visual_description"],
            visual_prompt=sc["visual_description"],
            visual_category="ai_workplace",
            required_visual_elements=[tpl],
            forbidden_visual_elements=["formula_1", "f1", "monaco", "racing", "quiz"],
            duration_seconds=8.0,
            transition=sc["transition"],
            camera_motion=sc["camera_motion"],
            subtitle_text=sc["narration"],
            visual_template=tpl,
        )
        contracts.append(contract)
        d = contract.to_dict()
        d["id"] = idx
        d["narration"] = sc["narration"]
        d["text"] = sc["narration"]
        scenes.append(d)

    (project_dir / "script.md").write_text("\n".join(script_lines), encoding="utf-8")
    (project_dir / "storyboard.json").write_text(
        json.dumps({"project_title": TOPIC, "total_words": total_words, "scenes": SCENES_DATA}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    t_script_end = time.perf_counter()

    # 2. Narração TTS (Piper neural local)
    t_tts_start = time.perf_counter()
    audio_paths, used_real_tts, used_fallback_tts = _generate_narration_with_fallback(
        scenes=scenes,
        job_uuid=job_uuid,
        language="pt-BR",
    )
    audio_durations = [get_audio_duration(p) for p in audio_paths]
    cursor = 0.0
    for i, dur in enumerate(audio_durations):
        if i < len(scenes) and dur > 0:
            scenes[i]["duration_s"] = dur
            contracts[i].duration_seconds = dur
            contracts[i].narration_start = round(cursor, 2)
            contracts[i].narration_end = round(cursor + dur, 2)
            cursor += dur
    t_tts_end = time.perf_counter()

    # 3. Busca e Download de 90 Vídeos Distintos (Pexels -> Pixabay)
    t_media_start = time.perf_counter()
    used_urls: Set[str] = set()
    used_ids: Set[str] = set()
    broll_paths: Dict[int, Optional[str]] = {}
    assets_manifest: List[Dict[str, Any]] = []
    scenes_without_broll: List[str] = []

    for idx, (sc, contract) in enumerate(zip(SCENES_DATA, contracts), start=1):
        dest_file = assets_dir / f"{sc['scene_id']}.mp4"
        meta = None
        if dest_file.exists() and dest_file.stat().st_size > 10000:
            # Reuse already downloaded file from this run if resuming
            meta = {
                "source": "Pexels (cached)",
                "asset_id": f"cached:{sc['scene_id']}",
                "url": "",
                "download_url": "",
                "author": "Cached",
                "license": "Pexels License",
                "local_path": str(dest_file),
            }
        else:
            if pexels_key:
                meta = fetch_distinct_pexels_video(sc["pexels_query"], dest_file, used_urls, used_ids, pexels_key)
            if meta is None and pixabay_key:
                meta = fetch_distinct_pixabay_video(sc["pexels_query"], dest_file, used_urls, used_ids, pixabay_key)
            if meta is None and pexels_key:
                # Broader fallback query
                meta = fetch_distinct_pexels_video("office technology work", dest_file, used_urls, used_ids, pexels_key)

        if meta is not None:
            broll_paths[idx] = str(dest_file)
            contract.asset_path = str(dest_file)
            contract.asset_source = meta["source"]
            meta["scene_id"] = sc["scene_id"]
            meta["query"] = sc["pexels_query"]
            meta["narration"] = sc["narration"]
            assets_manifest.append(meta)
        else:
            broll_paths[idx] = None
            scenes_without_broll.append(sc["scene_id"])

        scenes[idx - 1] = contract.to_dict()
        scenes[idx - 1]["id"] = idx
        scenes[idx - 1]["narration"] = contract.narration_text
        scenes[idx - 1]["text"] = contract.narration_text

    (project_dir / "assets_manifest.json").write_text(
        json.dumps(assets_manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (project_dir / "scene_plan.json").write_text(
        json.dumps(scenes, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    t_media_end = time.perf_counter()

    # 4. Legendas
    t_sub_start = time.perf_counter()
    subtitle_path = str(job_audio_path(job_uuid) / "subtitles.srt")
    generate_hormozi_subtitles(
        scenes=scenes,
        audio_durations=audio_durations,
        output_path=subtitle_path,
    )
    t_sub_end = time.perf_counter()

    # 5. Montagem e Renderização FFmpeg
    t_render_start = time.perf_counter()
    rendered_path = assemble_video(
        scenes=scenes,
        audio_paths=audio_paths,
        broll_paths=broll_paths,
        subtitle_path=subtitle_path,
        job_id=job_uuid,
        output_filename="dcf_ia_trabalho_12min.mp4",
    )
    final_mp4 = output_dir / "dcf_ia_trabalho_12min.mp4"
    shutil.copy2(rendered_path, final_mp4)
    t_render_end = time.perf_counter()

    # 6. Probe & Quality Gate
    ffprobe_info = probe_video_ffprobe(final_mp4)
    qg = AudiovisualQualityGate(min_score=85.0)
    qg_report = qg.evaluate(
        contracts=contracts,
        identity=identity,
        video_path=final_mp4,
        ffprobe_info=ffprobe_info,
        subtitle_font_size=SUBTITLE_FONT_SIZE,
    )

    # 7. Extração de 36+ frames e Contact Sheet
    extracted_frames = extract_frames_and_contact_sheet(
        video_path=final_mp4,
        frames_dir=frames_dir,
        contact_sheet_path=reports_dir / "contact_sheet.jpg",
        num_frames=36,
        duration_s=float(ffprobe_info.get("duration_s") or cursor),
    )
    t_end = time.perf_counter()

    mp4_sha256 = sha256_file(final_mp4)
    coverage_pct = round(100.0 * (len(contracts) - len(scenes_without_broll)) / max(len(contracts), 1), 2)

    manifest = {
        "topic": TOPIC,
        "final_mp4": str(final_mp4),
        "mp4_sha256": mp4_sha256,
        "total_words": total_words,
        "total_duration_s": round(cursor, 2),
        "total_duration_min": round(cursor / 60.0, 2),
        "scenes_count": len(contracts),
        "real_videos_count": len(assets_manifest),
        "audiovisual_coverage_pct": coverage_pct,
        "scenes_without_external_broll": scenes_without_broll,
        "used_real_tts": used_real_tts,
        "used_fallback_tts": used_fallback_tts,
        "ffprobe": ffprobe_info,
        "quality_gate_overall": qg_report.overall_score,
        "quality_gate_approved": qg_report.approved,
        "frames_extracted_count": len(extracted_frames),
        "timings_s": {
            "script": round(t_script_end - t_script_start, 2),
            "tts": round(t_tts_end - t_tts_start, 2),
            "media_fetch": round(t_media_end - t_media_start, 2),
            "subtitles": round(t_sub_end - t_sub_start, 2),
            "render_ffmpeg": round(t_render_end - t_render_start, 2),
            "total": round(t_end - t_start, 2),
        },
        "external_cost_usd": 0.0,
    }
    (reports_dir / "project_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
