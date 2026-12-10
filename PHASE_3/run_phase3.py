"""Runner da Fase 3 — Produção Audiovisual Experimental usando o pipeline homologado P1.1."""
from __future__ import annotations

import json
import shutil
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from agents.video_director.asset_matcher import select_best_asset_for_scene
from agents.video_director.quality_gate import AudiovisualQualityGate
from agents.video_director.scene_intelligence import SceneContract, SceneIntelligenceEngine
from agents.video_editor.subtitle_generator import (
    generate_hormozi_subtitles,
    get_audio_duration,
)
from agents.video_editor.video_assembler import SUBTITLE_FONT_SIZE, assemble_video
from personal_mode.pipeline import _generate_narration_with_fallback, probe_video_ffprobe
from shared.storage import job_audio_path


def main() -> None:
    t_start = time.perf_counter()
    phase3_dir = Path("PHASE_3")
    project_dir = phase3_dir / "project"
    output_dir = phase3_dir / "output"
    composed_dir = project_dir / "composed_assets"
    output_dir.mkdir(parents=True, exist_ok=True)
    composed_dir.mkdir(parents=True, exist_ok=True)

    storyboard = json.loads((project_dir / "storyboard.json").read_text(encoding="utf-8"))
    raw_scenes: List[Dict[str, Any]] = storyboard["scenes"]
    topic = storyboard["project_title"]

    job_uuid = uuid.uuid5(uuid.NAMESPACE_DNS, "dcf-phase3-pilot-ai-work")

    # 1. Scene Intelligence: VisualIdentity + SceneContracts
    t_script_start = time.perf_counter()
    engine = SceneIntelligenceEngine()
    identity, _ = engine.build_scenes_for_topic(topic, target_duration_s=storyboard["target_duration_s"])

    contracts: List[SceneContract] = []
    scenes: List[Dict[str, Any]] = []
    for idx, sc in enumerate(raw_scenes, start=1):
        contract = SceneContract(
            scene_id=sc["scene_id"],
            narration_text=sc["narration"],
            narration_start=0.0,
            narration_end=float(sc["duration_s"]),
            visual_description=sc["visual_description"],
            visual_prompt=sc["b_roll_query"],
            visual_category=sc["visual_type"],
            required_visual_elements=[],
            forbidden_visual_elements=[],
            duration_seconds=float(sc["duration_s"]),
            transition=sc["transition_out"],
            subtitle_text=sc["subtitle_preview"],
        )
        contracts.append(contract)
        d = contract.to_dict()
        d["id"] = idx
        d["narration"] = sc["narration"]
        d["text"] = sc["narration"]
        scenes.append(d)
    t_script_end = time.perf_counter()

    # 2. Narração TTS (edge-tts -> fallback SAPI5 pt-BR)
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

    # 3. Inteligência Visual (Semantic Asset Matcher + LocalVisualComposer)
    t_media_start = time.perf_counter()
    assets_dir = Path("test_assets")
    candidate_paths = [p for p in assets_dir.glob("*") if p.is_file()] if assets_dir.exists() else []
    broll_paths: Dict[int, Optional[str]] = {}
    asset_sources: List[Dict[str, Any]] = []
    for idx, contract in enumerate(contracts, start=1):
        match_res = select_best_asset_for_scene(
            scene=contract,
            identity=identity,
            candidate_paths=candidate_paths,
            fallback_dir=composed_dir,
        )
        broll_paths[idx] = match_res.asset_path
        scenes[idx - 1] = contract.to_dict()
        scenes[idx - 1]["id"] = idx
        scenes[idx - 1]["narration"] = contract.narration_text
        scenes[idx - 1]["text"] = contract.narration_text
        asset_sources.append({
            "scene_id": contract.scene_id,
            "asset_path": match_res.asset_path,
            "source": getattr(match_res, "source", "unknown"),
            "score": getattr(match_res, "score", None),
        })
    t_media_end = time.perf_counter()

    # Salvar scene_plan.json
    (project_dir / "scene_plan.json").write_text(
        json.dumps(scenes, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    # 4. Legendas
    t_sub_start = time.perf_counter()
    subtitle_path = str(job_audio_path(job_uuid) / "subtitles.srt")
    generate_hormozi_subtitles(
        scenes=scenes,
        audio_durations=audio_durations,
        output_path=subtitle_path,
    )
    t_sub_end = time.perf_counter()

    # 5. Montagem e Renderização MP4
    t_render_start = time.perf_counter()
    output_filename = "dark_channel_factory_pilot.mp4"
    final_video_path = assemble_video(
        scenes=scenes,
        audio_paths=audio_paths,
        broll_paths=broll_paths,
        subtitle_path=subtitle_path,
        job_id=job_uuid,
        output_filename=output_filename,
    )
    target_mp4 = output_dir / output_filename
    if Path(final_video_path).resolve() != target_mp4.resolve():
        shutil.copy2(final_video_path, target_mp4)
    t_render_end = time.perf_counter()

    # 6. Validação ffprobe & Quality Gate
    ffprobe_info = probe_video_ffprobe(str(target_mp4))
    qgate = AudiovisualQualityGate(min_score=80.0)
    qreport = qgate.evaluate(
        scenes=contracts,
        identity=identity,
        ffprobe_info=ffprobe_info,
        subtitle_path=subtitle_path,
        subtitle_font_size=SUBTITLE_FONT_SIZE,
        require_audio=True,
    )

    t_total = time.perf_counter() - t_start

    manifest = {
        "project_id": "dcf-phase3-pilot-ai-work",
        "topic": topic,
        "language": "pt-BR",
        "tts_engine": "edge_tts" if used_real_tts else "sapi5_pt_br",
        "used_real_tts": used_real_tts,
        "used_fallback_tts": used_fallback_tts,
        "video_path": str(target_mp4),
        "subtitle_path": subtitle_path,
        "ffprobe_info": ffprobe_info,
        "quality_gate": qreport.to_dict(),
        "asset_sources": asset_sources,
        "timings_s": {
            "script_and_intelligence": round(t_script_end - t_script_start, 2),
            "tts_narration": round(t_tts_end - t_tts_start, 2),
            "visual_matching_and_composition": round(t_media_end - t_media_start, 2),
            "subtitles": round(t_sub_end - t_sub_start, 2),
            "render_and_assembly": round(t_render_end - t_render_start, 2),
            "total": round(t_total, 2),
        },
        "external_cost_usd": 0.0,
    }
    (project_dir / "project_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps({
        "status": "OK",
        "duration_s": ffprobe_info["duration_s"],
        "size_mb": round(ffprobe_info["size_bytes"] / (1024 * 1024), 2),
        "quality_score": qreport.overall_score,
        "approved": qreport.approved,
        "tts": manifest["tts_engine"],
        "total_time_s": manifest["timings_s"]["total"],
    }, indent=2))


if __name__ == "__main__":
    main()
