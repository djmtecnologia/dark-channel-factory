"""Registra demos reais de production/demos/ em demo-assets.json.

Uso:
  python scripts/register_demo_assets.py <production_dir> --tool ChamaLead \
      --rights-declared --sanitized \
      --before "manual copy" --after "reviewed output" \
      --steps "trigger,map fields,review output"

Nao captura tela/login nem inventa demo/direitos/passos: so arquivos
colocados pelo Derik, com declaracao explicita de direitos e
sanitizacao e evidencia before/after (imagem) ou passos reais
(video). Calcula sha256 dos bytes e path relativo. Sem arquivos,
arquivo vazio, placeholder ou declaracao faltante: exit 2.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

EXTS = {".mp4", ".mov", ".webm", ".png", ".jpg", ".jpeg", ".webp"}
VIDEO_EXTS = {".mp4", ".mov", ".webm"}


def _clean_tool(tool: str) -> str:
    name = " ".join(str(tool or "").split())
    if (not name or "://" in name or name.lower().startswith("www.")
            or re.search(r"(?i)seu_link|placeholder|\btodo\b", name)):
        raise ValueError("--tool invalido/placeholder (sem inventar)")
    return name


def register(production_dir: Path, tool: str, *,
             rights_declared: bool = False,
             sanitized: bool = False,
             before: str = "", after: str = "",
             steps=None) -> dict:
    production_dir = Path(production_dir)
    demos = production_dir / "demos"
    if production_dir.is_symlink() or demos.is_symlink():
        raise ValueError("symlink recusado")
    tool = _clean_tool(tool)
    if rights_declared is not True or sanitized is not True:
        raise ValueError(
            "declare --rights-declared e --sanitized explicitamente")
    files = sorted(p for p in demos.glob("*")
                   if p.is_file() and not p.is_symlink()
                   and p.suffix.lower() in EXTS) if demos.is_dir() else []
    if not files:
        raise FileNotFoundError(
            f"nenhuma demo real em {demos}; coloque workflow/"
            "antes-depois sanitizado e rode de novo")
    clean_steps = [" ".join(str(s).split()) for s in (steps or [])
                   if str(s).strip()]
    has_video = any(p.suffix.lower() in VIDEO_EXTS for p in files)
    has_image = any(p.suffix.lower() not in VIDEO_EXTS for p in files)
    if has_video and len(set(clean_steps)) < 2:
        raise ValueError("video exige --steps com 2+ passos reais")
    if has_image and (not before.strip() or not after.strip()
                      or before.strip().lower() == after.strip().lower()):
        raise ValueError("imagem exige --before/--after distintos")
    scene_ids = []
    request = production_dir / "demo-request.json"
    if request.is_file() and not request.is_symlink():
        try:
            data = json.loads(request.read_text(encoding="utf-8"))
            scene_ids = [r.get("scene_id") for r in
                         data.get("requests") or []
                         if isinstance(r, dict) and r.get("scene_id")]
        except ValueError:
            scene_ids = []
    assets, used_ids = [], set()
    for i, path in enumerate(files, 1):
        data = path.read_bytes()
        if not data:
            raise ValueError(f"demo vazia recusada: {path.name}")
        scene_id = (scene_ids[i - 1] if i - 1 < len(scene_ids)
                    else f"way_4_demo_{i}")
        suffix = 1
        while scene_id in used_ids:
            suffix += 1
            scene_id = f"way_4_demo_{i}_{suffix}"
        used_ids.add(scene_id)
        kind = ("workflow" if path.suffix.lower() in VIDEO_EXTS
                else "before_after")
        asset = {
            "scene_id": scene_id,
            "scene_ids": scene_ids or [scene_id],
            "applies_to_tool_scenes": True,
            "tool": tool,
            "path": path.relative_to(production_dir).as_posix(),
            "sha256": hashlib.sha256(data).hexdigest(),
            "rights_declared": True,
            "provenance": "provided",
            "demo_kind": kind,
            "sanitized": True,
        }
        if kind == "workflow":
            asset["workflow_steps"] = clean_steps
        else:
            asset["before"] = before.strip()
            asset["after"] = after.strip()
        assets.append(asset)
    manifest = production_dir / "demo-assets.json"
    if manifest.is_symlink():
        raise ValueError("manifesto symlink recusado")
    manifest.write_text(json.dumps({"assets": assets},
                                   ensure_ascii=False, indent=2),
                        encoding="utf-8")
    return {"manifest": str(manifest), "assets": assets}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("production_dir")
    parser.add_argument("--tool", required=True)
    parser.add_argument("--rights-declared", action="store_true")
    parser.add_argument("--sanitized", action="store_true")
    parser.add_argument("--before", default="")
    parser.add_argument("--after", default="")
    parser.add_argument("--steps", default="",
                        help="passos reais separados por virgula")
    args = parser.parse_args(argv)
    try:
        result = register(
            Path(args.production_dir), args.tool,
            rights_declared=args.rights_declared,
            sanitized=args.sanitized, before=args.before,
            after=args.after,
            steps=[s for s in args.steps.split(",") if s.strip()])
    except (OSError, ValueError) as exc:
        print(f"missing_demo: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
