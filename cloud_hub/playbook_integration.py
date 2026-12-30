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

import hashlib
import json
import math
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from cloud_hub.demo_contract import (
    DEMO_RECORDING_CHECKLIST, expected_demo_steps,
    validate_demo_assets)
from cloud_hub.playbook_editorial import (
    channel_formats, hook_plan, rhythm_plan, title_options,
    validate_channel_formats, validate_hook_plan,
    validate_rhythm_plan)
from cloud_hub.retention_engine import retention_report
from cloud_hub.playbook_queue import (
    bofu_checklist, prioritize_queue, video_metrics_report)

_CHANNEL_BY_LANGUAGE = {"en": "US", "de": "DE", "es": "ES",
                        "fr": "FR"}
_QUEUE_FIELDS = ("is_launch", "is_update", "evergreen",
                 "launch_at", "launched_at", "release_at",
                 "released_at", "update_at", "event_at")
_QUEUE_KINDS = {"launch", "lancamento", "release", "estreia",
                "update", "atualizacao", "upgrade", "nova_versao",
                "evergreen", "perene", "atemporal"}
_QR_LABELS = {"en": "TOOL IN DESCRIPTION",
              "es": "HERRAMIENTA EN LA DESCRIPCION",
              "fr": "OUTIL EN DESCRIPTION",
              "de": "TOOL IN DER BESCHREIBUNG"}


_TOOL_FIELDS = ("product_name", "product", "tool", "tool_name",
                "affiliate_product")
# "name" so vale dentro de afiliado/produto BoFu: no topo da
# oportunidade/brief e titulo/nome generico, nao ferramenta.
_TOOL_NAME_FIELDS = _TOOL_FIELDS + ("name",)
_TOOL_PLACEHOLDERS = {"", "null", "none", "pending", "todo", "tbd",
                      "placeholder", "affiliate_pending",
                      "not_configured", "(não configurada)",
                      "(nao configurada)", "your_link", "seu_link",
                      "link_aqui", "link aqui"}


def _clean_tool(value):
    if not isinstance(value, str):
        return ""
    text = " ".join(value.split()).strip()
    upper = text.upper()
    if text.casefold() in _TOOL_PLACEHOLDERS or \
            "SEU_LINK" in upper or "YOUR_LINK" in upper or \
            upper.startswith(("HTTP://", "HTTPS://", "WWW.")):
        return ""
    return text


def _normalize_demo_tool(tool, legacy_make=True):
    # Legado Make nunca volta como ferramenta de demo (Derik
    # 28/12: so ChamaLead); Chamalead ganha a grafia oficial.
    # Afiliado explicito opt-in (BoFu) mantem o produto real.
    if tool.casefold() == "chamalead" or (
            legacy_make and tool.casefold() in ("make", "make.com")):
        return "ChamaLead"
    return tool


def derive_demo_tool(affiliate=None, opp=None, brief=None,
                     bofu_plan=None, default="ChamaLead",
                     legacy_make=True):
    """Ferramenta da demo a partir da config real, sem inventar.

    O pipeline usa ``product_name`` (``_affiliate``/config de
    afiliados), enquanto JSON manual usa ``product``; aceitar os
    dois e os campos equivalentes da oportunidade/brief/BoFu.
    Sem fonte declarada (afiliado desligado/sem env), o padrao
    do caminho architect e ChamaLead -- nunca None (prova 28/12
    bloqueou com ferramenta None).
    """
    for source, fields in ((affiliate, _TOOL_NAME_FIELDS),
                           (opp, _TOOL_FIELDS),
                           (brief, _TOOL_FIELDS)):
        if isinstance(source, dict):
            for field in fields:
                tool = _clean_tool(source.get(field))
                if tool:
                    return _normalize_demo_tool(tool, legacy_make)
            nested = source.get("affiliate")
            if isinstance(nested, dict):
                for field in _TOOL_NAME_FIELDS:
                    tool = _clean_tool(nested.get(field))
                    if tool:
                        return _normalize_demo_tool(tool, legacy_make)
    if isinstance(bofu_plan, dict):
        for product in bofu_plan.get("products") or []:
            if isinstance(product, dict) and \
                    product.get("shown") is True:
                for field in _TOOL_NAME_FIELDS:
                    tool = _clean_tool(product.get(field))
                    if tool:
                        return _normalize_demo_tool(tool, legacy_make)
    return default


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
    """Marca planos da demo da ferramenta p/ o contrato.

    Valor primeiro (28/12): a unica tela ChamaLead e o mid-roll
    curto (section/visual_kind/kind demo); way_4 virou diagrama
    grafico. Anotar so way_4 deixava os planos reais do mid-roll
    sem ferramenta (missing_tool_on_scene) mesmo com o VSL em
    afiliado/ registrado e satisfeito na cena sintetica.
    """
    out = []
    for pos, shot in enumerate(shots or []):
        item = dict(shot)
        section = str(item.get("section") or item.get("beat") or "")
        is_demo = (
            section == "midroll_chamalead"
            or item.get("architect_beat") == "midroll_chamalead"
            or item.get("kind") == "demo"
            or item.get("visual_kind") == "demo"
            or (item.get("kind") != "graphic" and (
                section == "way_4"
                or item.get("way_number") == 4)))
        if is_demo:
            # Review #85: nunca reetiquetar demo de outra ferramenta
            # (plano Make viraria ChamaLead e o VSL satisfaria o
            # gate errado) nem apagar scene_id existente/colidir
            # quando index falta.
            item.update({
                "scene_id": item.get("scene_id") or (
                    f"{section or 'demo'}_demo_"
                    f"{item.get('index', pos)}"),
                "scene_kind": "tool_demo",
                "requires_demo": True,
                "tool": item.get("tool") or tool or "",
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


AFILIADO_VSL_LANGUAGES = ("en", "es", "fr", "de")


def afiliado_vsl_path(language="en", production_dir=None,
                      root=None):
    """Caminho exato do VSL ChamaLead do idioma (Derik 28/12).

    Videos demonstrativos por pais ficam em ``afiliado/`` na raiz
    do dark channel: vsl-chamalead-en/es/fr/de.mp4. Raiz vem de
    ``root``/env ``OPP_AFILIADO_DIR``/``DARK_CHANNEL_ROOT``, de um
    ancestral de production_dir com pasta afiliado/, ou do cwd.
    """
    lang = str(language or "en")[:2].lower()
    if lang not in AFILIADO_VSL_LANGUAGES:
        lang = "en"
    name = f"vsl-chamalead-{lang}.mp4"
    env_dir = os.environ.get("OPP_AFILIADO_DIR", "").strip()
    if root:
        base = Path(root)
        return (base if base.name == "afiliado"
                else base / "afiliado") / name
    if env_dir:
        base = Path(env_dir)
        return (base if base.name == "afiliado"
                else base / "afiliado") / name
    env_root = os.environ.get("DARK_CHANNEL_ROOT", "").strip()
    if env_root:
        return Path(env_root) / "afiliado" / name
    candidates = []
    if production_dir:
        candidates.extend(Path(production_dir).resolve().parents)
    candidates.append(Path.cwd())
    for cand in candidates:
        if (cand / "afiliado" / name).is_file():
            return cand / "afiliado" / name
    for cand in candidates:
        if (cand / "afiliado").is_dir():
            return cand / "afiliado" / name
    # production: <raiz>/opportunities/<slug>/production
    if production_dir:
        parents = Path(production_dir).resolve().parents
        if len(parents) >= 3:
            return parents[2] / "afiliado" / name
    return Path.cwd() / "afiliado" / name


def _register_afiliado_vsl(production_dir, language):
    """Registra/reusa afiliado/vsl-chamalead-<lang>.mp4 como demo.

    Copia p/ production/demos/ (contrato exige asset sob
    asset_root), grava manifesto com proveniencia provided,
    direitos do proprio Derik e sha256 dos bytes. Retorna
    (info, erro); arquivo ausente = missing_demo c/ caminho exato.
    """
    lang = str(language or "en")[:2].lower()
    if lang not in AFILIADO_VSL_LANGUAGES:
        lang = "en"
    src = afiliado_vsl_path(lang, production_dir)
    info = {"language": lang, "expected_path": str(src),
            "source": "afiliado_vsl"}
    if src.is_symlink() or not src.is_file() or src.stat().st_size == 0:
        return info, f"missing_demo: coloque o video em {src}"
    production_dir = Path(production_dir)
    dest_rel = f"demos/vsl-chamalead-{lang}.mp4"
    dest = production_dir / dest_rel
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.is_symlink():
            return info, "missing_demo: destino demo e symlink"
        digest = hashlib.sha256(src.read_bytes()).hexdigest()
        if not dest.is_file() or hashlib.sha256(
                dest.read_bytes()).hexdigest() != digest:
            shutil.copyfile(src, dest)
        asset = {
            "scene_id": "way_4_demo_afiliado_vsl",
            "scene_ids": ["way_4_demo_afiliado_vsl"],
            "tool": "ChamaLead", "demo_kind": "workflow",
            "kind": "workflow", "path": dest_rel,
            "sha256": digest, "provenance": "provided",
            "status": "provided", "rights_declared": True,
            "sanitized": True, "applies_to_tool_scenes": True,
            "language": lang, "source_path": str(src),
            "workflow_steps": expected_demo_steps("ChamaLead"),
            "steps": expected_demo_steps("ChamaLead"),
        }
        manifest = production_dir / "demo-assets.json"
        existing = load_demo_assets(production_dir)
        if any(isinstance(a, dict)
               and a.get("provenance") == "invalid_manifest"
               for a in existing):
            return info, ("missing_demo: demo-assets.json "
                          "invalido; nao sobrescrito")
        kept = [a for a in existing if not (
            isinstance(a, dict) and a.get("path") == dest_rel)]
        payload = {"assets": kept + [asset]}
        if manifest.is_file() and not manifest.is_symlink():
            try:
                _old = json.loads(
                    manifest.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                _old = None
            if isinstance(_old, dict):
                payload = {**_old, **payload}
        manifest.write_text(json.dumps(
            payload, ensure_ascii=False, indent=2),
            encoding="utf-8")
    except OSError as exc:
        return info, f"missing_demo: {type(exc).__name__}: {exc}"
    info.update({"registered_path": str(dest), "sha256": digest,
                 "asset": asset})
    return info, None


def demo_gate(shots: Sequence[Dict[str, Any]], tool: str,
              production_dir: Path, *,
              proof_seconds: Optional[float] = None,
              write_request: bool = True,
              language: str = "en") -> Dict[str, Any]:
    """Valida demo e grava request da Pipa quando falta.

    ``asset_root`` é o diretório de produção; paths do manifesto são
    relativos a ele (ex.: ``demo-assets/make-workflow.mp4``).
    Prova truncada sem way_4 não renderiza demo, mas o relatório
    declara ``missing_demo`` do vídeo cheio — sem B-roll substituto.
    """
    production_dir = Path(production_dir)
    tool = _normalize_demo_tool(_clean_tool(tool) or "ChamaLead")
    annotated = annotate_demo_shots(shots, tool)
    if not any(s.get("requires_demo") for s in annotated):
        # Sem cena way_4 licenciada (ou sem ferramenta) nao ha demo
        # a validar: fail-closed, nunca ok por checked=0.
        annotated = annotated + [{
            "index": 0, "section": "way_4", "way_number": 4,
            "scene_id": "way_4_demo_missing",
            "scene_kind": "tool_demo", "requires_demo": True,
            "tool": tool or ""}]
    afiliado_info = None
    afiliado_error = None
    if tool == "ChamaLead":
        _lang = str(language or "")[:2].lower()
        if _lang not in AFILIADO_VSL_LANGUAGES:
            # Idioma sem VSL proprio nunca cai no ingles.
            afiliado_info = {"language": _lang,
                             "expected_path": None,
                             "source": "afiliado_vsl"}
            afiliado_error = (
                f"missing_demo: sem VSL ChamaLead p/ idioma "
                f"{_lang or '?'} (en/es/fr/de)")
        else:
            afiliado_info, afiliado_error = \
                _register_afiliado_vsl(production_dir, language)
    assets = load_demo_assets(production_dir)
    if tool == "ChamaLead":
        # VSL de outro pais nunca cobre este idioma.
        lang = str(language or "en")[:2].lower()
        assets = [a for a in assets if not (
            isinstance(a, dict)
            and str(a.get("path") or "").startswith(
                "demos/vsl-chamalead-")
            and (a.get("language") != lang
                 or afiliado_error))]
    report = validate_demo_assets(
        annotated, assets, asset_root=production_dir)
    report = dict(report)
    report["asset_root"] = str(production_dir)
    report["manifest"] = str(production_dir / "demo-assets.json")
    report["tool"] = tool
    if afiliado_info is not None:
        report["afiliado_vsl"] = afiliado_info
        if afiliado_error and not report.get("ok"):
            report["afiliado_vsl_error"] = afiliado_error
    if not report.get("ok"):
        _reasons = []
        for _m in report.get("missing") or []:
            if isinstance(_m, dict):
                _r = _m.get("reasons") or []
                if isinstance(_r, str):
                    _r = [_r]
                _reasons.append(
                    f"cena {_m.get('scene_id') or '?'}: "
                    + ",".join(str(x) for x in _r))
        _expected = (afiliado_info or {}).get("expected_path")
        report["error"] = (
            (afiliado_error + "; ") if afiliado_error else ""
        ) + ("motivo: " + ("; ".join(_reasons) or "sem cena demo")
             + (f"; caminho procurado: {_expected}"
                if _expected else ""))
    report["proof_diagnostic_only"] = bool(proof_seconds)
    report["blocks_long_render"] = not report.get("ok")
    if not report.get("ok"):
        requests = [m.get("request") for m in report.get("missing")
                    or [] if isinstance(m, dict)]
        payload = {
            "type": "pipa_demo_asset_requests",
            "status": "missing_demo",
            "tool": tool,
            "asset_root": str(production_dir),
            "manifest_expected": str(
                production_dir / "demo-assets.json"),
            "requests": requests,
            "expected_demo_steps": expected_demo_steps(tool),
            "error": report.get("error"),
            "afiliado_vsl_error": afiliado_error,
            "afiliado_vsl_expected_path": (
                (afiliado_info or {}).get("expected_path")
                if tool == "ChamaLead" else None),
            "recording_checklist": list(DEMO_RECORDING_CHECKLIST),
            "screens": (("telas ChamaLead Web/VSL com dados "
                         "ficticios rotulados")
                        if tool == "ChamaLead" else
                        f"telas reais de {tool} com dados "
                        "ficticios rotulados"),
            "register_command": (
                "python scripts/register_demo_assets.py "
                f'"{production_dir}" --tool {tool} '
                "--rights-declared --sanitized "
                '--steps "' + ",".join(
                    expected_demo_steps(tool)) + '"'),
            "reuse_existing_assets": (
                "assets ja registrados em demo-assets.json com "
                f"tool={tool} sao reutilizados; coloque videos "
                "novos em production/demos/ e rode o comando"),
            "note": ("Fornecer demo real (antes/depois ou workflow), "
                     "direitos declarados, path relativo + sha256. "
                     "Sem captura de tela/login, sem B-roll "
                     "genérico, stock, narração ou UI gerada."),
        }
        written = []
        write_error = None
        if write_request:
            try:
                if production_dir.is_symlink():
                    raise OSError("production_dir e symlink")
                production_dir.mkdir(parents=True, exist_ok=True)
                for name, text in (
                        ("demo-request.json",
                         json.dumps(payload, ensure_ascii=False,
                                    indent=2)),
                        ("demo-request.md",
                         "# Demo real faltante\n\n"
                         f"Ferramenta: {tool}\n\n"
                         + payload["note"] + "\n\n"
                         "Passos esperados:\n"
                         + "\n".join(
                             f"- {x}" for x in
                             payload["expected_demo_steps"])
                         + "\n\nRegistrar assets:\n`"
                         + payload["register_command"] + "`\n\n"
                         f"Manifesto esperado: "
                         f"`{payload['manifest_expected']}`\n"
                         f"Asset root: `{payload['asset_root']}`\n")):
                    target = production_dir / name
                    if target.is_symlink():
                        raise OSError(f"{name} e symlink")
                    target.write_text(text, encoding="utf-8")
                    written.append(name)
            except OSError as exc:
                write_error = f"{type(exc).__name__}: {exc}"
        report["pipa_request"] = {
            "status": ("pending_pipa" if len(written) == 2 else
                       "write_failed" if write_request else
                       "not_written_dry_run"),
            "request_json": (str(production_dir / "demo-request.json")
                             if "demo-request.json" in written
                             else None),
            "request_md": (str(production_dir / "demo-request.md")
                           if "demo-request.md" in written else None),
            "write_error": write_error,
            "requests": requests}
    return report


def apply_demo_assets(shots, demo_report, production_dir):
    """Injeta demo validada nos planos way_4 renderizaveis.

    Retorna {index: asset} p/ o materializador usar como
    pre-aprovado (prioridade sobre B-roll/Pipa generica); sem
    isto o gate passaria e o render seguiria com stock.
    """
    satisfied = {}
    for item in (demo_report or {}).get("satisfied") or []:
        if isinstance(item, dict) and item.get("scene_id"):
            satisfied[str(item["scene_id"])] = item
    out = {}
    root = Path(production_dir)
    for shot in shots or []:
        if not isinstance(shot, dict):
            continue
        _is_midroll = (
            shot.get("section") == "midroll_chamalead"
            or shot.get("beat") == "midroll_chamalead"
            or shot.get("architect_beat") == "midroll_chamalead"
            or shot.get("visual_kind") == "demo")
        if not (_is_midroll
                or shot.get("demo_first")
                or shot.get("kind") == "demo"):
            # way_4 licenciado/diagrama nao recebe demo por
            # coincidencia de indice da prova (indices da prova
            # sao reatribuidos; demo real e so o mid-roll).
            continue
        item = (satisfied.get(
                    f"midroll_chamalead_demo_{shot.get('index')}")
                or satisfied.get(
                    f"way_4_demo_{shot.get('index')}"))
        if not item and (_is_midroll or shot.get("demo_first")
                         or shot.get("kind") == "demo"):
            # Demo-first: reusa o workflow validado (video vence
            # imagem) com segmento/zoom proprios por plano.
            workflow = [v for v in satisfied.values()
                        if v.get("demo_kind") == "workflow"]
            item = (workflow or list(satisfied.values()) or [None])[0]
        if not item or not item.get("path"):
            continue
        if _is_midroll and shot.get("kind") in ("graphic", "licensed"):
            # Mid-roll classificado grafico/diagrama nao pode
            # engolir a demo: plano vira demo de verdade.
            shot["kind"] = "demo"
            shot["visual_kind"] = "demo"
            shot.pop("graphic_style", None)
        path = root / str(item["path"])
        suffix = path.suffix.lower()
        out[int(shot.get("index") or 0)] = {
            "source": "demo_real",
            "source_asset_id": f"demo-{item['scene_id']}",
            "asset_type": ("video" if suffix in
                           (".mp4", ".mov", ".webm") else "image"),
            "page_url": None, "download_url": None,
            "license": "rights_declared_demo",
            "license_url": None, "author": None,
            "attribution": None, "attribution_required": False,
            "width": None, "height": None,
            "local_path": str(path),
            "sha256": item.get("sha256"), "hash_basis": "bytes",
            "demo_provenance": item.get("provenance"),
            "demo_kind": item.get("demo_kind"),
            "crop_top_ratio": item.get("crop_top_ratio"),
            "demo_segment_offset_seconds": shot.get(
                "demo_segment_offset_seconds"),
            "demo_zoom": shot.get("demo_zoom"),
        }
        shot["demo_asset"] = out[int(shot.get("index") or 0)]
    return out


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
        # kind/type/category do brief so contam se forem tipo de
        # fila explicito; categoria editorial nao vira lancamento.
        if not item.get("kind"):
            for field in ("kind", "type", "category"):
                value = brief.get(field)
                if isinstance(value, str) and \
                        value.strip().lower() in _QUEUE_KINDS:
                    item["kind"] = value
                    break
        items.append(item)
    return prioritize_queue(items, moment)


def _bofu_report(affiliate: Dict[str, Any], bofu_plan: Any,
                 language: str, now: datetime,
                 shown: bool = False) -> Dict[str, Any]:
    if isinstance(bofu_plan, dict) and bofu_plan.get("products"):
        report = bofu_checklist(bofu_plan, now=now)
        report["cost_status"] = (
            "evidenced" if report.get("checks", {}).get(
                "cost_source_and_date") else "pending_evidence")
        return report
    # Review #82: padrao ChamaLead e da demo, nao afiliado --
    # sem afiliado explicito o BoFu segue affiliate_pending.
    product = (None if (affiliate or {}).get("status") in
               ("disabled", "affiliate_disabled") else
               derive_demo_tool(affiliate, default="",
                                legacy_make=False) or None)
    if not product:
        return {"ok": False, "status": "affiliate_pending",
                "errors": ["sem ferramenta/afiliado configurado"],
                "publishes": False}
    criteria = ["setup", "workflow_result", "limits", "cost"]
    cost = (affiliate or {}).get("cost_evidence") or {}
    if not cost:
        try:
            _cfg = json.loads((Path(__file__).resolve().parent.parent
                               / "config" / "affiliates.json")
                              .read_text(encoding="utf-8"))
            for _prod in (_cfg.get("products") or {}).values():
                if isinstance(_prod, dict) and str(
                        _prod.get("name") or "").casefold() == \
                        product.casefold():
                    cost = _prod.get("cost_evidence") or {}
                    break
        except (OSError, ValueError):
            cost = {}
    disclosures = {
        "en": "Affiliate disclosure: link in description; AI-assisted production.",
        "es": "Aviso de afiliados: enlaces de afiliado en la descripción; producción asistida por IA.",
        "fr": "Transparence affiliation : liens d'affiliation en description ; production assistée par IA.",
        "de": "Affiliate-Offenlegung: Link in der Beschreibung; KI-unterstützte Produktion."}
    plan = {
        "format": "review", "region": language,
        "criteria": criteria,
        "products": [{
            "name": product, "key": product, "shown": bool(shown),
            "criteria": {c: "pending_evidence"
                         for c in criteria},
            "worth_if": "the task repeats weekly and demo output is usable",
            "skip_if": "the task is rare, unstable, or needs no automation",
            "cost_evidence": cost,
        }],
        "affiliate": {"product_key": product,
                      "url": (affiliate or {}).get("url")},
        "disclosure": disclosures.get(language, disclosures["en"]),
        "disclosure_surfaces": ["on_screen", "description",
                                "pinned_comment"],
        "qr_label": _QR_LABELS.get(language, _QR_LABELS["en"]),
        "qr_window": "cta",
        "beats": [{"beat": "cta", "qr_on_screen": True}],
    }
    report = bofu_checklist(plan, now=now)
    report["note"] = ("BoFu uma ferramenta; custo pending "
                      "sem valor+fonte+data reais")
    report["cost_status"] = ("evidenced" if report.get("checks", {}).get("cost_source_and_date") else "pending_evidence")
    return report


def playbook_report(*, opp: Dict[str, Any], brief: Dict[str, Any],
                    profile_key: str, language: str, handle: str,
                    title: str, affiliate: Dict[str, Any],
                    shots: Sequence[Dict[str, Any]],
                    production_dir: Path,
                    proof_seconds: Optional[float] = None,
                    bofu_plan: Any = None,
                    write_demo_request: bool = True,
                    script: Any = None,
                    thumbnail_text: str = "",
                    now: Optional[datetime] = None
                    ) -> Dict[str, Any]:
    moment = now or datetime.now(timezone.utc)
    if getattr(moment, "tzinfo", None) is None:
        moment = moment.replace(tzinfo=timezone.utc)
    lang = (language or "en")[:2].lower()
    if lang not in _CHANNEL_BY_LANGUAGE:
        lang = "en"
    channel = channel_key(profile_key, lang, handle)
    formats = channel_formats()
    brief = brief if isinstance(brief, dict) else {}
    opp = opp if isinstance(opp, dict) else {}
    affiliate = affiliate if isinstance(affiliate, dict) else {}
    def _clean(value):
        return value.strip() if isinstance(value, str) else ""
    tool = derive_demo_tool(affiliate, opp, brief, bofu_plan)
    if tool and affiliate.get("status") not in (
            "disabled", "affiliate_disabled") and (
            affiliate.get("url") or affiliate.get("product") or
            affiliate.get("product_name")):
        affiliate = {**affiliate, "product": tool,
                     "product_name": tool}
    rival = _clean(brief.get("rival")) or _clean(
        brief.get("competitor"))
    titles: List[Dict[str, Any]] = []
    title_note = None
    if tool and rival and tool.casefold() != rival.casefold():
        try:
            titles = title_options(tool, rival, 7, moment.year, lang)
        except (ValueError, TypeError) as exc:
            title_note = f"titulos recusados: {exc}"
    else:
        title_note = ("sem ferramenta+rival declarados distintos; "
                      "titulo aprovado preservado, nenhum rival "
                      "inventado")
    def _seconds(value):
        if isinstance(value, bool):
            return 0.0
        try:
            number = float(value or 0)
        except (TypeError, ValueError):
            return 0.0
        return number if math.isfinite(number) and number > 0 else 0.0
    # Duracao do video cheio (prova truncada nao vira duracao do
    # hook/ritmo); sem planos validos, hook/ritmo indisponiveis.
    duration = sum(_seconds(s.get("duration_seconds"))
                   for s in shots or [] if isinstance(s, dict))
    hook = None
    hook_error = None
    contradiction = _clean(brief.get("hook_contradiction")) or \
        _clean(brief.get("pain")) or \
        "Every missed lead could be costing your business a customer"
    result = _clean(brief.get("hook_result")) or _clean(
        brief.get("promise")) or \
        (f"Watch {tool} run one workflow end to end"
         if tool else "")
    if duration >= 30 and contradiction and result:
        try:
            hook = hook_plan(contradiction, result,
                             duration_seconds=duration, language=lang)
        except (ValueError, TypeError) as exc:
            hook_error = str(exc)
    else:
        hook_error = ("sem contradicao/resultado curtos declarados "
                      "ou duracao <30s; hook nao inventado")
    rhythm = None
    rhythm_error = None
    if duration >= 30:
        try:
            rhythm = rhythm_plan(duration, duration)
        except (ValueError, TypeError) as exc:
            rhythm_error = str(exc)
    else:
        rhythm_error = "duracao <30s; ritmo nao inventado"
    demo = demo_gate(shots, tool, production_dir,
                     proof_seconds=proof_seconds,
                     write_request=write_demo_request,
                     language=lang)
    queue = queue_order([opp], moment)
    metrics_data = opp.get("metrics") if isinstance(
        opp.get("metrics"), dict) else {}
    proof_limit = _seconds(proof_seconds) if proof_seconds else None
    shown = bool(demo.get("ok")) or any(
        isinstance(s, dict) and s.get("kind") != "graphic" and
        (s.get("section") == "way_4" or s.get("way_number") == 4)
        and (proof_limit is None or
             _seconds(s.get("start_seconds")) < proof_limit)
        for s in shots or [])
    return {
        "version": "playbook-integration-v1",
        "channel": channel,
        "channel_format": formats.get(channel),
        "channel_formats_valid": validate_channel_formats(formats),
        "title_final_preserved": title,
        "title_options": titles,
        "title_options_note": title_note,
        "hook": hook,
        "hook_valid": (validate_hook_plan(hook) if hook else
                       {"ok": False, "errors": [hook_error]}),
        "rhythm": rhythm,
        "pattern_interrupts": (rhythm or {}).get("pattern_interrupts_seconds", []),
        "rhythm_valid": (validate_rhythm_plan(rhythm) if rhythm else
                         {"ok": False, "errors": [rhythm_error]}),
        "demo": demo,
        "retention": retention_report(
            script or {}, shots, demo_expected=bool(tool),
            hook_valid=(validate_hook_plan(hook) if hook else
                        {"ok": False, "errors": [hook_error]}),
            title=title, thumbnail_text=thumbnail_text,
            diagnostic=bool(proof_seconds)),
        "queue": queue[0] if queue else None,
        "bofu_checklist": _bofu_report(
            affiliate, bofu_plan, lang, moment, shown=shown),
        "metrics": video_metrics_report(metrics_data),
        "upload_enabled": False,
        "publishes": False,
    }
