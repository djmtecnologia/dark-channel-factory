"""Contrato fail-closed de asset de demonstração real (Pontos 1+8).

Uma cena que apresenta/demonstra uma ferramenta só é considerada
coberta quando existe um asset de demo *real* vinculado explicitamente
àquela cena e àquela ferramenta, com:

- provenance ``provided`` (fornecido) ou ``pipa_request`` já
  ``fulfilled`` (pedido da Pipa atendido, com ``request_id``);
- conteúdo ``before_after`` (antes/depois distintos) ou ``workflow``
  (pelo menos dois passos reais);
- direitos declarados (``rights_declared=True`` ou declaração);
- ``path`` local de mídia + ``sha256`` válido (64 hex).

Sem isso, o relatório é ``missing_demo`` por cena/ferramenta — nunca
um passe silencioso. B-roll genérico (mãos/teclado/escritório),
narração, query de banco licenciado, stock e UI gerada/fake NÃO
satisfazem o contrato. Capturar tela ou login também não é um meio
aceito de cumprir o pedido: o asset tem de ser fornecido.

Funções puras, sem rede e sem I/O: este módulo valida o *contrato*
(declarado). Existência do arquivo e conferência do hash contra os
bytes continuam obrigatórias na materialização/render.

Esquema mínimo de um asset válido::

    {
        "scene_id": "way_1_demo",          # ou "scene_ids": [...]
        "tool": "Make",
        "provenance": "provided",          # ou pipa_request/fulfilled
        "demo_kind": "before_after",       # ou "workflow"
        "before": "planilha copiada à mão",
        "after": "saída pronta p/ revisão",
        # workflow: "workflow_steps": ["...", "..."]
        "rights_declared": True,
        "path": "assets/make_demo.mp4",
        "sha256": "<64 hex>",
    }

Cena de ferramenta: ``requires_demo=True``, ``kind`` de demo
(``tool_demo``/``demo``/``product_demo``/``affiliate_demo``/``tool``)
ou qualquer cena que nomeie ``tool``/``tool_name``/``product``.
Uma cena de mera menção/CTA que nomeia a ferramenta pode declarar
``requires_demo=False`` explicitamente; cena de demo não tem opt-out.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, Iterable, List, Optional, Sequence

DEMO_CONTRACT_VERSION = "demo_contract_v1"

ALLOWED_PROVENANCE = ("provided", "pipa_request")
ACCEPTED_DEMO_KINDS = ("before_after", "workflow")
FULFILLED_STATUSES = frozenset(
    {"fulfilled", "delivered", "completed", "complete", "supplied",
     "provided"})
PENDING_STATUSES = frozenset(
    {"pending", "requested", "open", "awaiting", "in_progress",
     "rejected", "cancelled", "canceled", "failed"})

_DEMO_SCENE_KINDS = frozenset(
    {"tool_demo", "demo", "product_demo", "affiliate_demo", "tool",
     "tool_scene", "demonstration"})
_MEDIA_EXTENSIONS = frozenset(
    {".mp4", ".mov", ".webm", ".m4v", ".png", ".jpg", ".jpeg",
     ".webp", ".gif"})
_GENERIC_CLASSIFICATIONS = frozenset(
    {"b_roll", "broll", "generic_b_roll", "generic_broll",
     "generic", "stock", "licensed_stock", "licensed", "narration",
     "script", "text", "query", "generated", "generated_scene",
     "ai_generated", "fake_ui"})
_GENERIC_TERMS = frozenset(
    {"hands", "hand", "keyboard", "office", "desk", "typing",
     "maos", "mao", "teclado", "escritorio", "mesa", "digitando",
     "b_roll", "broll", "generic"})
_FORBIDDEN_CAPTURE = frozenset(
    {"screen_capture", "screenshot", "screen_recording_by_agent",
     "login_capture", "login", "credential_capture", "capture"})
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_URL_RE = re.compile(r"^(?:[a-z][a-z0-9+.-]*://|data:)", re.I)


def _norm(value: Any) -> str:
    """Normaliza p/ comparação: sem acento, minúsculo, ``_``."""
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.strip().casefold()
    text = re.sub(r"[\s\-/]+", "_", text)
    return re.sub(r"_+", "_", text).strip("_")


def _text(value: Any) -> str:
    return str(value).strip() if isinstance(value, (str, int)) else ""


def _first(mapping: Dict[str, Any], keys: Sequence[str]) -> Any:
    for key in keys:
        if mapping.get(key) not in (None, ""):
            return mapping.get(key)
    return None


def shot_scene_id(shot: Any, position: int = 0) -> str:
    if isinstance(shot, dict):
        value = _first(shot, ("scene_id", "shot_id", "id", "index"))
        if value is not None:
            return str(value)
    return "shot-%d" % position


def shot_tool(shot: Any) -> str:
    if isinstance(shot, dict):
        return _text(_first(
            shot, ("tool", "tool_name", "product", "product_name",
                   "affiliate_product")))
    return ""


def is_tool_scene(shot: Any) -> bool:
    """True se a cena exige asset de demo real (fail-closed)."""
    if not isinstance(shot, dict):
        return True  # malformada nunca passa silenciosa
    kind = _norm(_first(shot, ("kind", "scene_kind", "beat_type")))
    if kind in _DEMO_SCENE_KINDS:
        return True
    explicit = _first(
        shot, ("requires_demo", "demo_required",
               "requires_demo_asset"))
    if explicit is True:
        return True
    if explicit is False:
        return False  # menção/CTA declarada, não demonstração
    return bool(shot_tool(shot))


def _provenance(asset: Dict[str, Any]):
    raw = _first(asset, ("provenance", "source_provenance", "origin"))
    status = _norm(_first(
        asset, ("provenance_status", "request_status",
                "fulfillment_status", "status")))
    request_id = _text(_first(asset, ("request_id", "pipa_request_id")))
    if isinstance(raw, dict):
        kind = _norm(_first(raw, ("type", "kind", "source", "name")))
        status = status or _norm(_first(
            raw, ("status", "fulfillment_status", "request_status")))
        request_id = request_id or _text(
            _first(raw, ("request_id", "id")))
    else:
        kind = _norm(raw)
    if kind in ("supplied", "user_provided", "provider_provided",
                "derik_provided", "fornecido"):
        kind = "provided"
    if kind in ("pipa_requested", "pipa", "requested_by_pipa"):
        kind = "pipa_request"
    return kind, status, request_id


def _demo_kind(asset: Dict[str, Any]) -> str:
    kind = _norm(_first(
        asset, ("demo_kind", "demonstration_kind", "content_kind",
                "kind", "asset_kind")))
    aliases = {
        "before_and_after": "before_after",
        "antes_depois": "before_after",
        "workflow_demo": "workflow",
        "real_workflow": "workflow",
        "fluxo": "workflow",
    }
    return aliases.get(kind, kind)


def _rights_declared(asset: Dict[str, Any]) -> bool:
    if asset.get("rights_declared") is True:
        return True
    if _text(asset.get("rights_declaration")):
        return True
    rights = asset.get("rights")
    if isinstance(rights, dict):
        return bool(rights.get("declared") is True
                    or _text(rights.get("declaration")))
    return False


def _generic_broll(asset: Dict[str, Any], demo_kind: str) -> bool:
    """B-roll genérico explícito nunca satisfaz, mesmo rotulado demo."""
    for key in ("kind", "asset_kind", "category", "visual_theme",
                "source_kind", "media_kind", "classification"):
        if _norm(asset.get(key)) in _GENERIC_CLASSIFICATIONS:
            # kind=before_after/workflow já resolvido em demo_kind;
            # classificação genérica em outro campo continua veto.
            if key in ("kind", "asset_kind") and \
                    demo_kind in ACCEPTED_DEMO_KINDS and \
                    _norm(asset.get(key)) == demo_kind:
                continue
            return True
    if asset.get("b_roll") is True or asset.get("generic_broll") is True:
        return True
    return False


def _generic_terms_only(asset: Dict[str, Any]) -> bool:
    """Tags/query só de mãos/teclado/escritório, sem evidência real."""
    words = set()
    tags = asset.get("tags")
    if isinstance(tags, (list, tuple)):
        for tag in tags:
            words.update(_norm(tag).split("_"))
    for key in ("query", "description", "visual_query"):
        words.update(_norm(asset.get(key)).split("_"))
    return bool(words & _GENERIC_TERMS)


def _capture_forbidden(asset: Dict[str, Any]) -> bool:
    if asset.get("requires_login") is True:
        return True
    if asset.get("contains_credentials") is True:
        return True
    for key in ("capture_method", "fulfillment_method", "method"):
        if _norm(asset.get(key)) in _FORBIDDEN_CAPTURE:
            return True
    return False


def _evidence_reasons(asset: Dict[str, Any],
                      demo_kind: str) -> List[str]:
    if demo_kind == "before_after":
        before = _text(_first(asset, ("before", "before_state")))
        after = _text(_first(asset, ("after", "after_state")))
        pair = asset.get("before_after")
        if isinstance(pair, dict):
            before = before or _text(pair.get("before"))
            after = after or _text(pair.get("after"))
        if not before or not after or _norm(before) == _norm(after):
            return ["missing_before_after_evidence"]
        return []
    if demo_kind == "workflow":
        steps = _first(asset, ("workflow_steps", "steps"))
        workflow = asset.get("workflow")
        if steps is None and isinstance(workflow, dict):
            steps = workflow.get("steps")
        clean = []
        if isinstance(steps, (list, tuple)):
            clean = [_text(s) for s in steps if _text(s)]
        if len(clean) < 2 or len({_norm(s) for s in clean}) < 2:
            return ["missing_workflow_steps"]
        return []
    return ["demo_kind_not_before_after_or_workflow"]


def asset_rejection_reasons(asset: Any, scene_id: str,
                            tool: str) -> List[str]:
    """Motivos (códigos estáveis) pelos quais o asset não cobre a cena.

    Lista vazia = asset válido para aquela cena/ferramenta.
    """
    if not isinstance(asset, dict):
        return ["invalid_asset"]
    reasons: List[str] = []

    linked = asset_scene_ids(asset)
    if _norm(scene_id) not in {_norm(s) for s in linked}:
        reasons.append("scene_mismatch")
    asset_tool = _text(_first(
        asset, ("tool", "tool_name", "product", "product_name")))
    if not asset_tool:
        reasons.append("missing_tool")
    elif tool and _norm(asset_tool) != _norm(tool):
        reasons.append("tool_mismatch")

    provenance, status, request_id = _provenance(asset)
    if provenance not in ALLOWED_PROVENANCE:
        reasons.append("provenance_not_allowed")
    elif provenance == "pipa_request":
        if status not in FULFILLED_STATUSES:
            reasons.append("pipa_request_not_fulfilled")
        if not request_id:
            reasons.append("missing_pipa_request_id")
    elif status and status not in FULFILLED_STATUSES:
        reasons.append("provided_asset_not_delivered")

    demo_kind = _demo_kind(asset)
    if _generic_broll(asset, demo_kind):
        reasons.append("generic_broll_not_demo")
    reasons.extend(_evidence_reasons(asset, demo_kind))
    if _generic_terms_only(asset) and \
            "generic_broll_not_demo" not in reasons and \
            any(r.startswith("missing_") for r in reasons):
        # Mãos/teclado/escritório sem antes/depois nem passos reais
        # é exatamente o substituto proibido.
        reasons.append("generic_broll_not_demo")

    if not _rights_declared(asset):
        reasons.append("rights_not_declared")

    path = _text(_first(
        asset, ("path", "file_path", "local_path", "asset_path")))
    if not path:
        reasons.append("missing_path")
    elif _URL_RE.match(path):
        reasons.append("path_must_be_local_file")
    elif not any(path.casefold().endswith(ext)
                 for ext in _MEDIA_EXTENSIONS):
        reasons.append("path_not_media_file")

    sha = _text(_first(asset, ("sha256", "hash", "content_sha256")))
    if not _SHA256_RE.match(sha):
        reasons.append("missing_or_invalid_sha256")

    if _capture_forbidden(asset):
        reasons.append("screen_or_login_capture_forbidden")
    return reasons


def asset_scene_ids(asset: Any) -> List[str]:
    if not isinstance(asset, dict):
        return []
    ids: List[str] = []
    for key in ("scene_ids", "shot_ids", "applies_to_scene_ids"):
        value = asset.get(key)
        if isinstance(value, (list, tuple)):
            ids.extend(str(v) for v in value if str(v).strip())
    single = _first(asset, ("scene_id", "shot_id", "scene", "index"))
    if single is not None and str(single).strip():
        ids.append(str(single))
    return ids


def demo_request_payload(scene: Any, tool: Optional[str] = None,
                         reasons: Optional[Iterable[str]] = None
                         ) -> Dict[str, Any]:
    """Pedido estruturado do asset que falta (p/ Derik/fornecedor).

    Aceita a cena (dict), um ``scene_id`` (str) ou um item
    ``missing_demo`` do relatório. Não pede captura de tela/login e
    não aceita substituto genérico/licenciado/gerado.
    """
    if isinstance(scene, dict):
        scene_id = shot_scene_id(scene)
        tool = tool or shot_tool(scene) or _text(scene.get("tool"))
        if reasons is None:
            reasons = scene.get("reasons")
    else:
        scene_id = str(scene or "")
    return {
        "type": "demo_asset_request",
        "contract": DEMO_CONTRACT_VERSION,
        "status": "missing_demo",
        "scene_id": scene_id,
        "tool": tool or "",
        "reasons": list(reasons or ["missing_demo_asset"]),
        "requested_provenance": list(ALLOWED_PROVENANCE),
        "fulfillment_status_required": "fulfilled",
        "accepted_demo_kinds": list(ACCEPTED_DEMO_KINDS),
        "required_fields": [
            "scene_id", "tool", "provenance", "demo_kind",
            "before+after|workflow_steps", "rights_declared",
            "path", "sha256",
        ],
        "capture_screen_or_login": False,
        "forbidden_substitutes": [
            "generic_b_roll_hands_keyboard_office",
            "licensed_stock_query",
            "narration_only",
            "generated_fake_ui",
            "screen_capture",
            "login_capture",
        ],
        "instructions": (
            "Fornecer arquivo de demo real da ferramenta nesta cena: "
            "antes/depois distintos ou workflow com pelo menos dois "
            "passos, direitos declarados, path local e sha256. "
            "Não capturar tela/login e não substituir por B-roll "
            "genérico (mãos/teclado/escritório), query licenciada, "
            "narração ou UI gerada."),
    }


def validate_demo_assets(shots: Any, assets: Any) -> Dict[str, Any]:
    """Valida cobertura de demo real das cenas de ferramenta.

    Retorna relatório ``ok``/``missing`` (``missing_demo`` é o mesmo
    conteúdo, nome explícito do gate). Fail-closed: entrada malformada,
    asset inválido ou cena sem asset válido => ``ok=False`` com um
    item ``missing_demo`` por cena/ferramenta, incluindo o
    ``demo_request_payload`` correspondente.
    """
    if not isinstance(shots, (list, tuple)):
        missing = [{
            "scene_id": "", "tool": "",
            "reasons": ["invalid_shots_input"],
            "candidate_rejections": [],
            "request": demo_request_payload(
                "", "", ["invalid_shots_input"]),
        }]
        return {"ok": False, "status": "missing_demo",
                "contract": DEMO_CONTRACT_VERSION,
                "checked_tool_scenes": 0, "satisfied": [],
                "missing": missing, "missing_demo": missing}
    asset_list = list(assets) if isinstance(assets, (list, tuple)) \
        else []
    assets_malformed = assets is not None and not isinstance(
        assets, (list, tuple))

    satisfied: List[Dict[str, Any]] = []
    missing: List[Dict[str, Any]] = []
    checked = 0
    for position, shot in enumerate(shots):
        if not is_tool_scene(shot):
            continue
        checked += 1
        scene_id = shot_scene_id(shot, position)
        tool = shot_tool(shot)
        if not isinstance(shot, dict):
            reasons = ["invalid_shot"]
            missing.append({
                "scene_id": scene_id, "tool": tool,
                "reasons": reasons, "candidate_rejections": [],
                "request": demo_request_payload(
                    scene_id, tool, reasons)})
            continue
        if not tool:
            reasons = ["missing_tool_on_scene"]
            missing.append({
                "scene_id": scene_id, "tool": tool,
                "reasons": reasons, "candidate_rejections": [],
                "request": demo_request_payload(
                    scene_id, tool, reasons)})
            continue

        winner = None
        rejections = []
        linked_any = False
        for asset in asset_list:
            if not isinstance(asset, dict) or _norm(scene_id) not in {
                    _norm(s) for s in asset_scene_ids(asset)}:
                continue
            linked_any = True
            reasons = asset_rejection_reasons(asset, scene_id, tool)
            if not reasons:
                winner = asset
                break
            rejections.append({
                "path": _text(_first(
                    asset, ("path", "file_path", "local_path",
                            "asset_path"))),
                "reasons": reasons,
            })
        if winner is not None:
            provenance, _, request_id = _provenance(winner)
            satisfied.append({
                "scene_id": scene_id, "tool": tool,
                "provenance": provenance,
                "request_id": request_id or None,
                "demo_kind": _demo_kind(winner),
                "path": _text(_first(
                    winner, ("path", "file_path", "local_path",
                             "asset_path"))),
                "sha256": _text(_first(
                    winner, ("sha256", "hash",
                             "content_sha256"))).casefold(),
            })
            continue
        if assets_malformed:
            reasons = ["invalid_assets_input"]
        elif not linked_any:
            reasons = ["missing_demo_asset"]
        else:
            reasons = sorted({r for item in rejections
                              for r in item["reasons"]})
        missing.append({
            "scene_id": scene_id, "tool": tool,
            "reasons": reasons,
            "candidate_rejections": rejections,
            "request": demo_request_payload(scene_id, tool, reasons),
        })

    ok = not missing
    return {
        "ok": ok,
        "status": "ok" if ok else "missing_demo",
        "contract": DEMO_CONTRACT_VERSION,
        "checked_tool_scenes": checked,
        "satisfied": satisfied,
        "missing": missing,
        "missing_demo": missing,
    }


__all__ = [
    "DEMO_CONTRACT_VERSION", "ALLOWED_PROVENANCE",
    "ACCEPTED_DEMO_KINDS", "is_tool_scene", "asset_scene_ids",
    "asset_rejection_reasons", "demo_request_payload",
    "validate_demo_assets",
]
