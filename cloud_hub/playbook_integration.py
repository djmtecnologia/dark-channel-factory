"""Integração do playbook (#66-#68) ao pipeline de produção.

Liga os módulos puros ao fluxo real sem inventar dados:
- demo real: cena way_4/ferramenta exige asset válido sob
  ``asset_root``; sem demo, ``missing_demo`` + request p/ Pipa e o
  render longo é bloqueado (prova truncada segue diagnóstica,
  declarada, nunca aprovação);
- editorial: títulos/hook/ritmo/formato do canal no relatório;
- fila 72h: oportunidades com lançamento/update datado sobem;
- BoFu/métricas: checklist e relatório sem CTR/venda inventados.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from cloud_hub.demo_contract import validate_demo_assets
from cloud_hub.playbook_editorial import (
    channel_formats, hook_plan, rhythm_plan, title_options,
    validate_channel_formats, validate_hook_plan,
    validate_rhythm_plan)
from cloud_hub.playbook_queue import (
    bofu_checklist, prioritize_queue, video_metrics_report)

_CHANNEL_BY_LANGUAGE = {"en": "US", "de": "DE", "es": "ES",
                        "fr": "FR"}
_QUEUE_FIELDS = ("kind", "type", "category", "is_launch",
                 "is_update", "evergreen", "launch_at",
                 "launched_at", "release_at", "released_at",
                 "update_at", "updated_at", "event_at",
                 "published_at")


def channel_key(profile_key: str = "", language: str = "",
                handle: str = "") -> str:
    text = f"{profile_key} {handle}".lower()
    for key, needles in (
            ("DE", ("kibusiness", "_de", "deutsch")),
            ("ES", ("negociosconia", "_es", "espanol")),
            ("FR", ("secretsargentia", "_fr", "francais")),
            ("US", ("aibusinessus", "_us"))):
        if any(n in text for n in needles):
            return key
    return _CHANNEL_BY_LANGUAGE.get((language or "en")[:2].lower(),
                                    "US")


def annotate_demo_shots(shots: Sequence[Dict[str, Any]],
                        tool: str) -> List[Dict[str, Any]]:
    """Marca planos da demo da ferramenta (way_4) p/ o contrato."""
    out = []
    for shot in shots or []:
        item = dict(shot)
        if tool and (item.get("section") == "way_4"
                     or item.get("way_number") == 4):
            item.update({
                "scene_id": f"way_4_demo_{item.get('index')}",
                "scene_kind": "tool_demo",
                "requires_demo": True,
                "tool": tool,
            })
        out.append(item)
    return out


def load_demo_assets(production_dir: Path) -> List[Dict[str, Any]]:
    """Manifesto local ``demo-assets.json`` (lista ou {assets})."""
    path = Path(production_dir) / "demo-assets.json"
    if path.is_symlink() or not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return [{"scene_id": "", "tool": "",
                 "provenance": "invalid_manifest"}]
    assets = data.get("assets") if isinstance(data, dict) else data
    return assets if isinstance(assets, list) else [
        {"scene_id": "", "tool": "", "provenance": "invalid_manifest"}]


def demo_gate(shots: Sequence[Dict[str, Any]], tool: str,
              production_dir: Path, *,
              proof_seconds: Optional[float] = None,
              write_request: bool = True) -> Dict[str, Any]:
    """Valida demo e grava request da Pipa quando falta.

    ``asset_root`` é o diretório de produção; paths do manifesto são
    relativos a ele (ex.: ``demo-assets/make-workflow.mp4``).
    Prova truncada sem way_4 não renderiza demo, mas o relatório
    declara ``missing_demo`` do vídeo cheio — sem B-roll substituto.
    """
    production_dir = Path(production_dir)
    annotated = annotate_demo_shots(shots, tool)
    report = validate_demo_assets(
        annotated, load_demo_assets(production_dir),
        asset_root=production_dir)
    report = dict(report)
    report["asset_root"] = str(production_dir)
    report["manifest"] = str(production_dir / "demo-assets.json")
    report["tool"] = tool or None
    report["proof_diagnostic_only"] = bool(proof_seconds)
    report["blocks_long_render"] = not report.get("ok")
    if not report.get("ok"):
        requests = [m.get("request") for m in report.get("missing")
                    or [] if isinstance(m, dict)]
        payload = {
            "type": "pipa_demo_asset_requests",
            "status": "missing_demo",
            "tool": tool or None,
            "asset_root": str(production_dir),
            "manifest_expected": str(
                production_dir / "demo-assets.json"),
            "requests": requests,
            "note": ("Fornecer demo real (antes/depois ou workflow), "
                     "direitos declarados, path relativo + sha256. "
                     "Sem captura de tela/login, sem B-roll "
                     "genérico, stock, narração ou UI gerada."),
        }
        if write_request and not production_dir.is_symlink():
            production_dir.mkdir(parents=True, exist_ok=True)
            for name, text in (
                    ("demo-request.json",
                     json.dumps(payload, ensure_ascii=False,
                                indent=2)),
                    ("demo-request.md",
                     "# Demo real faltante\n\n"
                     f"Ferramenta: {tool or '(não configurada)'}\n\n"
                     + payload["note"] + "\n\n"
                     f"Manifesto esperado: "
                     f"`{payload['manifest_expected']}`\n"
                     f"Asset root: `{payload['asset_root']}`\n")):
                target = production_dir / name
                if not target.is_symlink():
                    target.write_text(text, encoding="utf-8")
        report["pipa_request"] = {
            "status": "pending_pipa",
            "request_json": str(production_dir / "demo-request.json"),
            "request_md": str(production_dir / "demo-request.md"),
            "requests": requests}
    return report


def queue_order(opportunities: Sequence[Dict[str, Any]],
                now: Optional[datetime] = None
                ) -> List[Dict[str, Any]]:
    """Fila 72h sobre oportunidades; sem data, ordem/score intactos."""
    moment = now or datetime.now(timezone.utc)
    items = []
    for opp in opportunities or []:
        item = dict(opp)
        brief = opp.get("brief") if isinstance(
            opp.get("brief"), dict) else {}
        for field in _QUEUE_FIELDS:
            if item.get(field) in (None, "") and \
                    brief.get(field) not in (None, ""):
                item[field] = brief[field]
        items.append(item)
    return prioritize_queue(items, moment)


def _bofu_report(affiliate: Dict[str, Any], bofu_plan: Any,
                 language: str, now: datetime) -> Dict[str, Any]:
    if isinstance(bofu_plan, dict) and bofu_plan.get("products"):
        return bofu_checklist(bofu_plan, now=now)
    product = (affiliate or {}).get("product")
    if not product:
        return {"ok": False, "status": "affiliate_pending",
                "errors": ["sem ferramenta/afiliado configurado"],
                "publishes": False}
    plan = {
        "language": language,
        "products": [{
            "name": product, "shown": True,
            "criteria": {}, "verdict": None,
            "affiliate_url": (affiliate or {}).get("url"),
        }],
        "disclosure": (affiliate or {}).get("disclosure"),
        "qr_label": "TOOL IN DESCRIPTION",
        "qr_window": "cta",
    }
    report = bofu_checklist(plan, now=now)
    report["note"] = ("checklist do afiliado único; critérios/"
                      "veredito/custo só com evidência declarada")
    return report


def playbook_report(*, opp: Dict[str, Any], brief: Dict[str, Any],
                    profile_key: str, language: str, handle: str,
                    title: str, affiliate: Dict[str, Any],
                    shots: Sequence[Dict[str, Any]],
                    production_dir: Path,
                    proof_seconds: Optional[float] = None,
                    bofu_plan: Any = None,
                    write_demo_request: bool = True,
                    now: Optional[datetime] = None
                    ) -> Dict[str, Any]:
    moment = now or datetime.now(timezone.utc)
    lang = (language or "en")[:2].lower()
    channel = channel_key(profile_key, lang, handle)
    formats = channel_formats()
    tool = str((affiliate or {}).get("product") or "")
    rival = str(brief.get("rival") or brief.get("competitor")
                or "")
    titles: List[Dict[str, Any]] = []
    title_note = None
    if tool and rival:
        titles = title_options(tool, rival, 7, moment.year, lang)
    else:
        title_note = ("sem ferramenta+rival declarados; título "
                      "aprovado preservado, nenhum rival inventado")
    duration = float(proof_seconds or sum(
        float(s.get("duration_seconds") or 0) for s in shots or [])
        or 60.0)
    hook = hook_plan(
        str(brief.get("pain") or brief.get("angle")
            or "paying for tools without finished results"),
        str(brief.get("promise") or title),
        duration_seconds=duration, language=lang)
    rhythm = rhythm_plan(duration, duration)
    demo = demo_gate(shots, tool, production_dir,
                     proof_seconds=proof_seconds,
                     write_request=write_demo_request)
    queue = queue_order([opp], moment)
    metrics_data = opp.get("metrics") if isinstance(
        opp.get("metrics"), dict) else {}
    return {
        "version": "playbook-integration-v1",
        "channel": channel,
        "channel_format": formats.get(channel),
        "channel_formats_valid": validate_channel_formats(formats),
        "title_final_preserved": title,
        "title_options": titles,
        "title_options_note": title_note,
        "hook": hook,
        "hook_valid": validate_hook_plan(hook),
        "rhythm": rhythm,
        "rhythm_valid": validate_rhythm_plan(rhythm),
        "demo": demo,
        "queue": queue[0] if queue else None,
        "bofu_checklist": _bofu_report(
            affiliate, bofu_plan, lang, moment),
        "metrics": video_metrics_report(metrics_data),
        "upload_enabled": False,
        "publishes": False,
    }
