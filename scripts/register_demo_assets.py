"""Registra demos reais de production/demos/ em demo-assets.json.

Uso:
  python scripts/register_demo_assets.py <production_dir> --tool Make

Nao captura tela/login nem inventa demo: so arquivos colocados pelo
Derik (antes/depois ou workflow, dados sensiveis ocultados).
Calcula sha256 dos bytes, path relativo, rights_declared e
provenance=provided. Sem arquivos: exit 2, manifesto nao criado.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

EXTS = {".mp4", ".mov", ".webm", ".png", ".jpg", ".jpeg", ".webp"}


def register(production_dir: Path, tool: str) -> dict:
    production_dir = Path(production_dir)
    demos = production_dir / "demos"
    if production_dir.is_symlink() or demos.is_symlink():
        raise ValueError("symlink recusado")
    files = sorted(p for p in demos.glob("*")
                   if p.is_file() and not p.is_symlink()
                   and p.suffix.lower() in EXTS) if demos.is_dir() else []
    if not files:
        raise FileNotFoundError(
            f"nenhuma demo real em {demos}; coloque workflow/"
            "antes-depois sanitizado e rode de novo")
    if not tool.strip():
        raise ValueError("--tool obrigatorio (sem inventar)")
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
    assets = []
    for i, path in enumerate(files, 1):
        kind = ("workflow" if path.suffix.lower() in
                (".mp4", ".mov", ".webm") else "before_after")
        assets.append({
            "scene_id": (scene_ids[i-1] if i-1 < len(scene_ids)
                         else f"way_4_demo_{i}"),
            "tool": tool.strip(),
            "path": path.relative_to(production_dir).as_posix(),
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "rights_declared": True,
            "provenance": "provided",
            "demo_kind": kind,
            "sanitized": True,
            "workflow_steps": ["before", "run", "after"],
        })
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
    args = parser.parse_args(argv)
    try:
        result = register(Path(args.production_dir), args.tool)
    except (OSError, ValueError) as exc:
        print(f"missing_demo: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
