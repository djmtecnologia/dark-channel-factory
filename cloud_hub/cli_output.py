"""Saída de CLI em arquivo + resumo curto (compartilhado Scout/VCI/ACI/Opp).

Motivo (Derik, 2026-12-14): o JSON completo das execuções é grande e
quebra ao copiar do PowerShell. Com ``--output-file`` o JSON inteiro vai
para o arquivo (UTF-8, sem truncar) e o console mostra só um resumo
curto. Sem a opção, o comportamento antigo é preservado (JSON completo
no stdout) — nada muda para quem já consome a saída.

Arquivo existente nunca é sobrescrito em silêncio: sem
``--overwrite-output`` a execução é recusada ANTES de gastar
tempo/quota/provedor, com erro claro.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, List, Optional


def validate_output_path(path: Optional[str],
                         overwrite: bool = False) -> Optional[str]:
    """Erro claro se o destino não pode ser usado; None se ok/ausente.

    Chamado antes da execução para não gastar horas e só então
    descobrir que o arquivo não podia ser gravado."""
    if not path:
        return None
    target = Path(path)
    if target.is_dir():
        return f"--output-file aponta para um diretório: {path}"
    if target.exists() and not overwrite:
        return (f"--output-file já existe e não será sobrescrito: "
                f"{path} (use --overwrite-output para substituir)")
    parent = target.parent
    if str(parent) and parent.exists() and not parent.is_dir():
        return f"diretório pai de --output-file não é diretório: {parent}"
    return None


def write_result_file(result: Any, path: str,
                      overwrite: bool = False) -> str:
    """Grava o JSON completo em UTF-8 (pai criado se seguro).

    Escrita em arquivo temporário no mesmo diretório + replace, para
    interrupção no meio não deixar JSON truncado no destino."""
    error = validate_output_path(path, overwrite)
    if error:
        raise ValueError(error)
    target = Path(path)
    if str(target.parent):
        target.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(result, ensure_ascii=False, indent=2, default=str)
    tmp = target.with_name(f".{target.name}.tmp-{os.getpid()}")
    try:
        tmp.write_text(text + "\n", encoding="utf-8")
        os.replace(tmp, target)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
    return str(target)


def summarize_result(result: Any, output_path: str) -> List[str]:
    """Resumo curto p/ console; nunca despeja evidência/comentário."""
    lines = [f"resultado completo gravado em: {output_path}"]
    if not isinstance(result, dict):
        return lines
    if result.get("status"):
        lines.append(f"status: {result['status']}")
    if result.get("partial_reason"):
        lines.append(f"motivo parcial: {result['partial_reason']}")
    for key, label in (("opportunities_created", "oportunidades criadas"),
                       ("opportunities_reused", "oportunidades reutilizadas"),
                       ("visual_reresolved", "visuais re-resolvidos"),
                       ("quota_units", "quota YouTube (unidades)")):
        if key in result:
            lines.append(f"{label}: {result[key]}")
    opps = result.get("opportunities")
    if isinstance(opps, list) and opps:
        ranked = sorted(
            (o for o in opps if isinstance(o, dict)),
            key=lambda o: -(o.get("score") or 0))
        for rank, opp in enumerate(ranked[:5], start=1):
            scenes = (opp.get("visual_plan") or {}).get("scenes") or []
            if scenes:
                resolved = sum(1 for sc in scenes
                               if sc.get("resolution_status") == "resolved")
                lines.append(
                    f"#{rank} score {opp.get('score')} "
                    f"cenas resolvidas {resolved}/{len(scenes)} "
                    f"status {opp.get('status')}")
    calls = result.get("provider_calls")
    if isinstance(calls, dict) and isinstance(calls.get("used"), dict):
        used = {k: v for k, v in calls["used"].items() if v}
        lines.append(f"provider_calls usados: {used or 'nenhum'}")
    if result.get("env_warning"):
        lines.append(f"aviso: {result['env_warning']}")
    return lines


def emit_result(result: Any, output_file: Optional[str] = None,
                overwrite: bool = False) -> None:
    """Com --output-file: arquivo + resumo. Sem: JSON completo (legado)."""
    if not output_file:
        print(json.dumps(result, ensure_ascii=False, indent=2,
                         default=str))
        return
    written = write_result_file(result, output_file, overwrite)
    for line in summarize_result(result, written):
        print(line, flush=True)


def add_output_arguments(parser) -> None:
    parser.add_argument(
        "--output-file", default=None, metavar="CAMINHO",
        help="grava o JSON completo neste arquivo (UTF-8) e imprime "
             "só um resumo curto no console")
    parser.add_argument(
        "--overwrite-output", action="store_true",
        help="permite substituir o arquivo de --output-file se já "
             "existir (sem esta flag, arquivo existente recusa a "
             "execução antes de gastar tempo/quota)")
