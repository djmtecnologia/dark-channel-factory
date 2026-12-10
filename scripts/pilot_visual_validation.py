"""Piloto de validação visual P0.19.6 (novo piloto, sem publicar nada).

Uso:
  GEMINI_API_KEY=... python scripts/pilot_visual_validation.py \
      --mp4 piloto.mp4 --scenes scenes.json --out relatorio.json
  python scripts/pilot_visual_validation.py --self-test   # sem rede/chave

scenes.json: [{"scene_id","start_s","end_s","narration_excerpt",
               "historical_period"}]
Sem chave de visão o piloto roda fail-closed e reporta rejeitado —
isso é o comportamento correto, não erro do script.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agents.video_director.quality_gate_p019 import (  # noqa: E402
    build_audio_report, evaluate_post_render_scene_integrity,
)
from agents.video_director.vision_classifier import (  # noqa: E402
    get_default_frame_classifier,
)


def self_test() -> int:
    """MP4 sintético + classificador fake: prova veto por cena e áudio final."""
    tmp = Path(tempfile.mkdtemp(prefix="dcf_pilot_"))
    mp4 = tmp / "pilot.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "quiet", "-f", "lavfi",
                    "-i", "color=c=blue:s=320x180:r=30:d=2",
                    "-f", "lavfi", "-i", "sine=frequency=440:d=2",
                    "-shortest", "-c:v", "libx264", "-c:a", "aac", str(mp4)],
                   check=True)
    scenes = [
        {"scene_id": "ok", "start_s": 0, "end_s": 1,
         "narration_excerpt": "empréstimo negado, negativa de crédito",
         "historical_period": "Contemporâneo"},
        {"scene_id": "anacronica", "start_s": 1, "end_s": 2,
         "narration_excerpt": "Howard Scott Technocracy Inc anos 1930",
         "historical_period": "anos 1930"},
    ]

    def fake(frame, ctx):
        if ctx["scene_id"] == "anacronica":
            return {"labels": ["modern wind turbine"], "confianca": 0.95}
        return {"labels": ["receber negativa automatizada interface crédito"],
                "confianca": 0.95}

    report = evaluate_post_render_scene_integrity(
        mp4_path=mp4, scenes=scenes, frame_classifier=fake,
        evidence_dir=tmp / "evidencia")
    audio = build_audio_report(mp4)
    print(json.dumps({"approved": report["approved"],
                      "vetoed_scenes": report["vetoed_scenes"],
                      "audio_source": audio["source"]}, indent=2))
    ok = report["vetoed_scenes"] == ["anacronica"] and audio["source"] == "final_mp4"
    print("PILOT SELF-TEST:", "OK" if ok else "FALHOU")
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mp4")
    ap.add_argument("--scenes")
    ap.add_argument("--out", default="pilot_visual_report.json")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        return self_test()
    if not args.mp4 or not args.scenes:
        ap.error("--mp4 e --scenes são obrigatórios (ou --self-test)")
    scenes = json.loads(Path(args.scenes).read_text(encoding="utf-8"))
    classifier = get_default_frame_classifier()
    report = evaluate_post_render_scene_integrity(
        mp4_path=Path(args.mp4), scenes=scenes, frame_classifier=classifier)
    report["vision_classifier"] = type(classifier).__name__ if classifier else None
    report["audio"] = build_audio_report(Path(args.mp4))
    Path(args.out).write_text(json.dumps(report, indent=2, ensure_ascii=False),
                              encoding="utf-8")
    print(f"approved={report['approved']} vetoed={report['vetoed_scenes']} "
          f"classifier={report['vision_classifier']} -> {args.out}")
    return 0 if report["approved"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
