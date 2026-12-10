"""Post-render: FFprobe, Quality Gate, 36 frames + contact sheet, ZIP + SHA-256."""
from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path
from typing import Any, Dict, List

from agents.video_director.quality_gate import AudiovisualQualityGate
from agents.video_director.scene_intelligence import SceneContract, SceneIntelligenceEngine
from agents.video_editor.video_assembler import SUBTITLE_FONT_SIZE
from personal_mode.pipeline import probe_video_ffprobe
from PHASE_3_FULL.run_phase3_full import extract_frames_and_contact_sheet, sha256_file
from PHASE_3_FULL.scenes_data import TOPIC


def main() -> None:
    base_dir = Path("PHASE_3_FULL")
    project_dir = base_dir / "project"
    output_dir = base_dir / "output"
    reports_dir = base_dir / "reports"
    frames_dir = base_dir / "frames"

    final_mp4 = output_dir / "dcf_ia_trabalho_12min.mp4"
    ffprobe_info = probe_video_ffprobe(final_mp4)
    duration_s = float(ffprobe_info.get("duration_s") or 616.9)

    scene_plan = json.loads((project_dir / "scene_plan.json").read_text(encoding="utf-8"))
    assets_manifest = json.loads((project_dir / "assets_manifest.json").read_text(encoding="utf-8"))

    engine = SceneIntelligenceEngine()
    identity, _ = engine.build_scenes_for_topic(TOPIC, target_duration_s=duration_s)

    contracts: List[SceneContract] = []
    for s in scene_plan:
        contracts.append(
            SceneContract(
                scene_id=s["scene_id"],
                narration_text=s["narration_text"],
                narration_start=s.get("narration_start", 0.0),
                narration_end=s.get("narration_end", 8.0),
                visual_description=s["visual_description"],
                visual_prompt=s["visual_prompt"],
                visual_category=s.get("visual_category", "ai_workplace"),
                required_visual_elements=s.get("required_visual_elements", []),
                forbidden_visual_elements=s.get("forbidden_visual_elements", []),
                duration_seconds=s.get("duration_seconds", 8.0),
                transition=s.get("transition", "crossfade"),
                camera_motion=s.get("camera_motion", "static_subtle"),
                subtitle_text=s.get("subtitle_text", s["narration_text"]),
                visual_template=s.get("visual_template", "technology_template"),
                asset_path=s.get("asset_path"),
                asset_source=s.get("asset_source"),
            )
        )

    qg = AudiovisualQualityGate(min_score=85.0)
    qg_report = qg.evaluate(
        scenes=contracts,
        identity=identity,
        ffprobe_info=ffprobe_info,
        subtitle_font_size=SUBTITLE_FONT_SIZE,
        require_cinematic_coverage=True,
    )

    contact_sheet_path = reports_dir / "contact_sheet.jpg"
    extracted_frames = extract_frames_and_contact_sheet(
        video_path=final_mp4,
        frames_dir=frames_dir,
        contact_sheet_path=contact_sheet_path,
        num_frames=36,
        duration_s=duration_s,
    )

    mp4_sha256 = sha256_file(final_mp4)
    manifest: Dict[str, Any] = {
        "topic": TOPIC,
        "final_mp4": str(final_mp4),
        "mp4_sha256": mp4_sha256,
        "duration_s": round(duration_s, 2),
        "duration_min": round(duration_s / 60.0, 2),
        "scenes_count": len(contracts),
        "real_videos_count": len(assets_manifest),
        "audiovisual_coverage_pct": round(100.0 * len(assets_manifest) / max(len(contracts), 1), 2),
        "ffprobe": ffprobe_info,
        "quality_gate_overall": qg_report.overall_score,
        "quality_gate_approved": qg_report.approved,
        "quality_gate_issues": getattr(qg_report, "reasons", getattr(qg_report, "warnings", [])),
        "frames_extracted_count": len(extracted_frames),
        "contact_sheet": str(contact_sheet_path),
        "external_cost_usd": 0.0,
    }
    (reports_dir / "project_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    # Create deliverables ZIP
    zip_path = base_dir / "PHASE_3_FULL_entregaveis.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for folder in (project_dir, reports_dir, frames_dir):
            for fp in folder.rglob("*"):
                if fp.is_file():
                    zf.write(fp, fp.relative_to(base_dir))
        zf.write(final_mp4, final_mp4.relative_to(base_dir))

    zip_sha256 = sha256_file(zip_path)
    manifest["zip_path"] = str(zip_path)
    manifest["zip_sha256"] = zip_sha256
    (reports_dir / "project_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
