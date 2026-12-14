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
import secrets
import sys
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
    # lexists: symlink quebrado também é arquivo do operador — nunca
    # substituir em silêncio sem --overwrite-output.
    if os.path.lexists(target) and not overwrite:
        return (f"--output-file já existe e não será sobrescrito: "
                f"{path} (use --overwrite-output para substituir)")
    parent = target.parent
    if str(parent) and parent.exists() and not parent.is_dir():
        return f"diretório pai de --output-file não é diretório: {parent}"
    # Descobrir ANTES de gastar horas/quota que o destino não é
    # gravável: ancestral existente mais próximo precisa ser diretório
    # com permissão de escrita.
    ancestor = parent if str(parent) else Path(".")
    while not ancestor.exists() and str(ancestor.parent) not in ("", "."):
        ancestor = ancestor.parent
    if ancestor.exists() and not os.access(ancestor, os.W_OK):
        return f"sem permissão de escrita para --output-file: {path}"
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
    # Temporário com nome imprevisível criado com O_EXCL: nome
    # previsível (pid) permitia symlink pré-plantado no diretório
    # desviar a escrita e sobrescrever arquivo alheio (review PR #22).
    tmp = None
    fd = None
    for _ in range(10):
        candidate = target.with_name(
            f".{target.name}.tmp-{secrets.token_hex(8)}")
        try:
            fd = os.open(candidate, os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                         0o600)
            tmp = candidate
            break
        except FileExistsError:
            continue
    if tmp is None or fd is None:
        raise OSError(f"não foi possível criar temporário p/ {path}")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
        # os.replace sobre symlink substitui o link, não o alvo.
        os.replace(tmp, target)
    finally:
        try:
            if tmp.exists() or os.path.lexists(tmp):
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
    # Decisão individual (approve/reject/adjust): título final e
    # status no resumo curto, sem despejar brief/evidência.
    if result.get("title_suggested") and result.get("status") in (
            "approved", "rejected", "adjust_requested"):
        selected = ((result.get("brief") or {})
                    .get("title_selected") or {})
        final_title = result.get("title_final") or \
            selected.get("title") or result["title_suggested"]
        rank = result.get("rank")
        label = "título final" if result["status"] == "approved" \
            else "título"
        lines.append(
            (f"#{rank} " if rank else "") +
            f"{label}: {final_title}")
        scenes = (result.get("visual_plan") or {}).get("scenes") or []
        if scenes:
            resolved = sum(
                1 for sc in scenes
                if sc.get("resolution_status") == "resolved")
            lines.append(
                f"score {result.get('score')} · cenas resolvidas "
                f"{resolved}/{len(scenes)}")
        if result.get("idempotent"):
            lines.append("idempotente: aprovação/título já "
                         "registrados, nada alterado")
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
    # Produção piloto: título/status/job/QC no resumo curto.
    if result.get("pilot_version"):
        if result.get("title_final"):
            lines.append(f"título final: {result['title_final']}")
        if result.get("video_job_id"):
            lines.append(f"VideoJob: {result['video_job_id']} "
                         f"db={result.get('db_status')} "
                         f"review={result.get('review_status')}")
        if result.get("scenes_resolved") is not None:
            lines.append(
                f"cenas licenciadas {result['scenes_resolved']}/"
                f"{result.get('scenes_total')} · afiliado "
                f"{(result.get('affiliate') or {}).get('status')} · "
                f"thumbnail "
                f"{(result.get('thumbnail') or {}).get('status')}")
        render = result.get("render") or {}
        if render.get("estimated_range_minutes"):
            lo, hi = render["estimated_range_minutes"]
            lines.append(f"render estimado: ~{lo}-{hi} min "
                         "(1080p30 local; sem publicar)")
        if result.get("qc_report_path"):
            lines.append(f"relatório QC: {result['qc_report_path']}")
        if result.get("video_path"):
            lines.append(f"vídeo: {result['video_path']}")
        lines.append("upload/publicação: desligados neste caminho")
    calls = result.get("provider_calls")
    if isinstance(calls, dict) and isinstance(calls.get("used"), dict):
        used = {k: v for k, v in calls["used"].items() if v}
        lines.append(f"provider_calls usados: {used or 'nenhum'}")
    if result.get("env_warning"):
        lines.append(f"aviso: {result['env_warning']}")
    return lines


def emit_result(result: Any, output_file: Optional[str] = None,
                overwrite: bool = False) -> bool:
    """Com --output-file: arquivo + resumo. Sem: JSON completo (legado).

    Falha ao gravar (ex.: arquivo criado por outro processo entre a
    validação inicial e o fim de uma execução longa) NUNCA perde o
    resultado: erro no stderr + JSON completo no stdout, retorno
    False p/ o CLI sair com código de erro."""
    if not output_file:
        print(json.dumps(result, ensure_ascii=False, indent=2,
                         default=str))
        return True
    try:
        written = write_result_file(result, output_file, overwrite)
    except (ValueError, OSError) as exc:
        print(f"erro ao gravar --output-file: {exc}; "
              "resultado completo abaixo", file=sys.stderr, flush=True)
        print(json.dumps(result, ensure_ascii=False, indent=2,
                         default=str), flush=True)
        return False
    for line in summarize_result(result, written):
        print(line, flush=True)
    return True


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
