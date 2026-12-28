"""Contrato fail-closed de asset de demonstração real (Pontos 1+8).

Uma cena que apresenta/demonstra uma ferramenta só é considerada
coberta quando existe um asset de demo *real* vinculado explicitamente
àquela cena e àquela ferramenta, com:

- provenance ``provided`` (fornecido) ou ``pipa_request`` já
  ``fulfilled`` (pedido da Pipa atendido, com ``request_id``);
- conteúdo ``before_after`` (antes/depois distintos) ou ``workflow``
  (pelo menos dois passos reais);
- direitos declarados (``rights_declared=True`` ou declaração);
- ``path`` relativo de mídia dentro de ``asset_root`` + ``sha256``
  conferido contra os bytes do arquivo.

A conferência de arquivo/hash é obrigatória, não uma etapa opcional
do render: sem ``asset_root``, com arquivo ausente/vazio, com hash
que não bate com os bytes ou com path que escapa da raiz (traversal,
absoluto, drive/UNC, symlink para fora), o resultado é
``missing_demo``. Declarar um hash com formato válido não satisfaz.

Sem isso, o relatório é ``missing_demo`` por cena/ferramenta — nunca
um passe silencioso. B-roll genérico (mãos/teclado/escritório),
narração, query de banco licenciado, stock e UI gerada/fake NÃO
satisfazem o contrato, mesmo rotulados como demo ou declarados em
campos alternativos/flags. Capturar tela ou login também não é um
meio aceito de cumprir o pedido: o asset tem de ser fornecido.
Campos malformados (tipos errados, aliases conflitantes,
``requires_demo`` não-booleano) falham fechado, nunca viram opt-out.

Esquema mínimo de um asset válido::

    {
        "scene_id": "way_1_demo",          # ou "scene_ids": [...]
        "tool": "ChamaLead",
        "provenance": "provided",          # ou pipa_request/fulfilled
        "demo_kind": "before_after",       # ou "workflow"
        "before": "planilha copiada à mão",
        "after": "saída pronta p/ revisão",
        # workflow: "workflow_steps": ["...", "..."]
        "rights_declared": True,
        "path": "assets/chamalead_demo.mp4",    # relativo a asset_root
        "sha256": "<sha256 dos bytes do arquivo>",
    }

Cena de ferramenta: ``requires_demo=True``, ``kind``/``type`` de demo
(``tool_demo``/``demo``/``product_demo``/``affiliate_demo``/``tool``)
ou qualquer cena que nomeie ``tool``/``tool_name``/``product``.
Uma cena de mera menção/CTA que nomeia a ferramenta pode declarar
``requires_demo=False`` explicitamente; cena de demo não tem opt-out.
"""
from __future__ import annotations

import hashlib
import os
import re
import unicodedata
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

DEMO_CONTRACT_VERSION = "demo_contract_v1"
# Banner/overlay de agente no topo da gravacao (prova 26/12: barrinha
# "Pipa" visivel): crop seguro padrao no workflow, configuravel no
# manifesto via crop_top_ratio (0..0.25); fora disso fail-closed.
# 0.08 nao removeu a barra do navegador na prova 21:26; 0.12
# remove barra+banner sem cortar modulos (canvas abaixo).
DEMO_DEFAULT_CROP_TOP_RATIO = 0.12
DEMO_MAX_CROP_TOP_RATIO = 0.25

# Passos esperados da demo ChamaLead Web/VSL (Derik 28/12):
# telas ChamaLead Web registradas, dados ficticios rotulados,
# sem e-mail/chat/banner; gravação Make nao satisfaz o padrao.
EXPECTED_DEMO_STEPS = {
    "chamalead": [
        "show_stopped_leads_panel_fictional_data",
        "import_fictional_customer_list",
        "turn_on_instant_reply_new_leads",
        "set_follow_up_unanswered_quotes",
        "turn_on_reactivation_past_customers",
        "set_review_request_after_finished_job",
        "show_fictional_conversation_answered_seconds",
        "show_results_panel_and_opt_out",
        "cta_chamalead_shop_us_qr",
    ],
}
DEMO_RECORDING_CHECKLIST = [
    "dados ficticios apenas, rotulados na tela",
    "sem e-mail/chat/banner visivel",
    "um trecho por capitulo, na ordem da dor -> solucao",
    "zoom em conversa/painel de resultados/CTA",
]


def expected_demo_steps(tool):
    return list(EXPECTED_DEMO_STEPS.get(
        str(tool or "").strip().lower(), []))



def demo_crop_top_ratio(asset):
    """Ratio de crop do topo validado ou None se invalido."""
    raw = (asset or {}).get("crop_top_ratio")
    if raw is None:
        return (DEMO_DEFAULT_CROP_TOP_RATIO
                if _demo_kind(asset or {}) == "workflow" else 0.0)
    if isinstance(raw, bool):
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    if not 0.0 <= value <= DEMO_MAX_CROP_TOP_RATIO:
        return None
    return value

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
_SCENE_KIND_KEYS = ("kind", "scene_kind", "scene_type", "type",
                    "category", "role", "beat_type", "beat_kind")
_TOOL_KEYS = ("tool", "tool_name", "product", "product_name",
              "affiliate_product")
_PATH_KEYS = ("path", "file_path", "local_path", "asset_path")
_SHA_KEYS = ("sha256", "hash", "content_sha256")
_STATUS_KEYS = ("provenance_status", "request_status",
                "fulfillment_status", "status")
_REQUEST_ID_KEYS = ("request_id", "pipa_request_id")
_MEDIA_EXTENSIONS = frozenset(
    {".mp4", ".mov", ".webm", ".m4v", ".png", ".jpg", ".jpeg",
     ".webp", ".gif"})
_GENERIC_CLASSIFICATIONS = frozenset(
    {"b_roll", "broll", "generic_b_roll", "generic_broll",
     "b_roll_video", "generic", "generic_video", "stock",
     "stock_video", "stock_footage", "licensed_stock", "licensed",
     "licensed_footage", "licensed_video", "media_library",
     "narration", "narration_only", "voiceover", "voice_over",
     "script", "script_only", "text", "text_only", "query",
     "query_only", "generated", "generated_scene", "generated_ui",
     "ai_generated", "ai_generated_ui", "fake_ui", "simulated_ui",
     "mockup", "mock_ui"})
_GENERIC_CLASSIFICATION_KEYS = (
    "kind", "asset_kind", "category", "visual_theme", "source_kind",
    "media_kind", "classification", "source", "media_source",
    "asset_type", "visual_kind", "content_type", "origin_kind",
    "visual_source", "media_type")
_GENERIC_FLAG_KEYS = (
    "b_roll", "broll", "generic_broll", "is_b_roll", "is_stock",
    "stock", "licensed_stock", "is_generated", "ai_generated",
    "generated", "fake_ui", "is_fake_ui", "narration_only",
    "generic", "is_generic", "simulated_ui")
_GENERIC_TERMS = frozenset(
    {"hands", "hand", "keyboard", "office", "desk", "typing",
     "maos", "mao", "teclado", "escritorio", "mesa", "digitando",
     "b_roll", "broll", "generic"})
_FORBIDDEN_CAPTURE = frozenset(
    {"screen_capture", "screenshot", "screen_recording",
     "screen_recording_by_agent", "screen_grab", "agent_capture",
     "agent_screen_capture", "login_capture", "login",
     "login_required", "manual_login", "logged_in_capture",
     "credential_capture", "credential", "credentials", "capture"})
_CAPTURE_KEYS = ("capture_method", "fulfillment_method", "method",
                 "acquisition_method", "fulfillment",
                 "delivery_method", "capture", "obtained_via",
                 "source_method", "acquisition")
_CAPTURE_FLAG_KEYS = (
    "requires_login", "contains_credentials", "requires_credentials",
    "login_required", "screen_capture", "login_capture",
    "captured_via_login")
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_URL_RE = re.compile(r"^(?:[a-z][a-z0-9+.-]*://|data:)", re.I)
_ENCODED_TRAVERSAL_RE = re.compile(r"%(?:2e|2f|5c)", re.I)
_EMPTY_SHA256 = ("e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca4"
                 "95991b7852b855")


def _norm(value: Any) -> str:
    """Normaliza p/ comparação; só ``str`` (outro tipo é malformado)."""
    if not isinstance(value, str):
        return ""
    text = unicodedata.normalize("NFKD", value)
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.strip().casefold()
    text = re.sub(r"[\s\-/]+", "_", text)
    return re.sub(r"_+", "_", text).strip("_")


def _text(value: Any) -> str:
    """Texto estrito: só ``str`` (bool/int não viram evidência)."""
    return value.strip() if isinstance(value, str) else ""


def _meaningful(value: Any) -> str:
    text = _text(value)
    return text if len(text) >= 3 else ""


def _id_text(value: Any) -> str:
    """Id aceita ``str`` não-vazia ou ``int`` (nunca bool/outros)."""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return ""


def _present(mapping: Dict[str, Any],
             keys: Sequence[str]) -> List[Tuple[str, Any]]:
    return [(key, mapping[key]) for key in keys
            if mapping.get(key) not in (None, "")]


def _first(mapping: Dict[str, Any], keys: Sequence[str]) -> Any:
    present = _present(mapping, keys)
    return present[0][1] if present else None


def _flag_set(mapping: Dict[str, Any], keys: Sequence[str]) -> bool:
    """Flag de veto: qualquer valor não explicitamente falso veta."""
    return any(mapping.get(key) not in (None, "", False, 0)
               for key in keys)


def _alias_conflict(mapping: Dict[str, Any], keys: Sequence[str],
                    normalize) -> bool:
    """Aliases presentes com valores distintos = campo malformado.

    Sem isso, ``path`` válido esconderia ``file_path`` com traversal
    (ou ``sha256`` válido esconderia ``hash`` falso) de quem lê o
    outro alias na materialização.
    """
    values = set()
    for _, value in _present(mapping, keys):
        normalized = normalize(value)
        if not normalized:
            return True
        values.add(normalized)
    return len(values) > 1


def shot_scene_id(shot: Any, position: int = 0) -> str:
    if isinstance(shot, dict):
        value = _first(shot, ("scene_id", "shot_id", "id", "index"))
        if _id_text(value):
            return _id_text(value)
    return "shot-%d" % position


def _shot_id_malformed(shot: Dict[str, Any]) -> bool:
    present = _present(shot, ("scene_id", "shot_id", "id", "index"))
    return bool(present) and not _id_text(present[0][1])


def shot_tool(shot: Any) -> str:
    if isinstance(shot, dict):
        return _text(_first(shot, _TOOL_KEYS))
    return ""


def is_tool_scene(shot: Any) -> bool:
    """True se a cena exige asset de demo real (fail-closed)."""
    if not isinstance(shot, dict):
        return True
    for key in _SCENE_KIND_KEYS:
        value = shot.get(key)
        if value in (None, ""):
            continue
        if not isinstance(value, str):
            return True
        kind = _norm(value)
        if kind.startswith(("non_demo", "no_demo", "sem_demo")):
            continue
        tokens = set(kind.split("_"))
        if kind in _DEMO_SCENE_KINDS or tokens & {
                "demo", "demonstration", "demonstracao"}:
            return True
    tool_present = _present(shot, _TOOL_KEYS)
    if any(not isinstance(value, str) for _, value in tool_present):
        return True
    explicit = _present(
        shot, ("requires_demo", "demo_required",
               "requires_demo_asset"))
    if explicit:
        if any(value is True for _, value in explicit):
            return True
        if any(not isinstance(value, bool)
               for _, value in explicit):
            return True
        return False
    return bool(shot_tool(shot))


def _provenance(asset: Dict[str, Any]):
    """(kind, status, request_id, conflict) da provenance declarada."""
    kinds, statuses, request_ids = set(), set(), set()
    conflict = False
    for _, raw in _present(
            asset, ("provenance", "source_provenance", "origin")):
        if isinstance(raw, dict):
            kind = _norm(_first(raw, ("type", "kind", "source",
                                      "name")))
            status = _norm(_first(
                raw, ("status", "fulfillment_status",
                      "request_status")))
            request_id = _id_text(_first(raw, ("request_id", "id")))
            if status:
                statuses.add(status)
            if request_id:
                request_ids.add(request_id)
        elif isinstance(raw, str):
            kind = _norm(raw)
        else:
            kind, conflict = "", True
        if kind in ("supplied", "user_provided", "provider_provided",
                    "derik_provided", "fornecido"):
            kind = "provided"
        if kind in ("pipa_requested", "pipa", "requested_by_pipa"):
            kind = "pipa_request"
        if kind:
            kinds.add(kind)
        else:
            conflict = True
    for _, value in _present(asset, _STATUS_KEYS):
        if _norm(value):
            statuses.add(_norm(value))
        else:
            conflict = True
    for _, value in _present(asset, _REQUEST_ID_KEYS):
        if _id_text(value):
            request_ids.add(_id_text(value))
        else:
            conflict = True
    if len(kinds) > 1 or len(statuses) > 1 or len(request_ids) > 1:
        conflict = True
    kind = next(iter(kinds)) if len(kinds) == 1 else ""
    status = next(iter(statuses)) if len(statuses) == 1 else ""
    request_id = (next(iter(request_ids))
                  if len(request_ids) == 1 else "")
    return kind, status, request_id, conflict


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


def _rights(asset: Dict[str, Any]) -> Tuple[bool, bool]:
    """(declarado, conflito) dos direitos de uso."""
    declared = asset.get("rights_declared") is True
    if _meaningful(asset.get("rights_declaration")):
        declared = True
    explicit_false = asset.get("rights_declared") is False
    rights = asset.get("rights")
    if isinstance(rights, dict):
        if rights.get("declared") is True or _meaningful(
                rights.get("declaration")):
            declared = True
        if rights.get("declared") is False:
            explicit_false = True
    elif rights not in (None, ""):
        explicit_false = explicit_false or declared
        declared = False
    conflict = bool(declared and explicit_false)
    return declared and not conflict, conflict


def _generic_broll(asset: Dict[str, Any], demo_kind: str) -> bool:
    """B-roll/stock/gerado/narração nunca satisfaz, mesmo rotulado."""
    for key in _GENERIC_CLASSIFICATION_KEYS:
        value = _norm(asset.get(key))
        if value in _GENERIC_CLASSIFICATIONS:
            if key in ("kind", "asset_kind") and \
                    demo_kind in ACCEPTED_DEMO_KINDS and \
                    value == demo_kind:
                continue
            return True
    return _flag_set(asset, _GENERIC_FLAG_KEYS)


def _generic_terms_only(asset: Dict[str, Any]) -> bool:
    words = set()
    tags = asset.get("tags")
    if isinstance(tags, str):
        words.update(_norm(tags).split("_"))
    elif isinstance(tags, (list, tuple)):
        for tag in tags:
            words.update(_norm(tag).split("_"))
    for key in ("query", "description", "visual_query"):
        words.update(_norm(asset.get(key)).split("_"))
    return bool(words & _GENERIC_TERMS)


def _capture_forbidden(asset: Dict[str, Any]) -> bool:
    if _flag_set(asset, _CAPTURE_FLAG_KEYS):
        return True
    return any(_norm(asset.get(key)) in _FORBIDDEN_CAPTURE
               for key in _CAPTURE_KEYS)


def _evidence_reasons(asset: Dict[str, Any],
                      demo_kind: str) -> List[str]:
    if demo_kind == "before_after":
        before = _meaningful(_first(asset, ("before", "before_state")))
        after = _meaningful(_first(asset, ("after", "after_state")))
        pair = asset.get("before_after")
        if isinstance(pair, dict):
            before = before or _meaningful(pair.get("before"))
            after = after or _meaningful(pair.get("after"))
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
            clean = [_meaningful(s) for s in steps if _meaningful(s)]
        if len(clean) < 2 or len({_norm(s) for s in clean}) < 2:
            return ["missing_workflow_steps"]
        return []
    return ["demo_kind_not_before_after_or_workflow"]


def _path_reasons(raw: Any) -> List[str]:
    """Path tem de ser relativo, contido e de mídia — sem exceção."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return ["missing_path"]
    if not isinstance(raw, str):
        return ["invalid_path"]
    if raw != raw.strip() or any(
            ord(c) < 32 or ord(c) == 127 for c in raw):
        return ["invalid_path"]
    if _URL_RE.match(raw) or raw.startswith(("/", "\\", "~")) or \
            re.match(r"^[a-zA-Z]:", raw):
        return ["path_must_be_local_file"]
    if _ENCODED_TRAVERSAL_RE.search(raw):
        return ["path_traversal_not_allowed"]
    if any(c in raw for c in "?:#"):
        return ["invalid_path"]
    parts = re.split(r"[/\\]", raw)
    if any(part == ".." for part in parts):
        return ["path_traversal_not_allowed"]
    if any(part in ("", ".") or part != part.strip()
           or part.endswith(".") for part in parts):
        return ["invalid_path"]
    stem, dot, ext = parts[-1].rpartition(".")
    if not dot or not stem or ("." + ext.casefold()) not in \
            _MEDIA_EXTENSIONS:
        return ["path_not_media_file"]
    return []


def _sha_reasons(raw: Any) -> List[str]:
    if not isinstance(raw, str) or raw != raw.strip() or \
            not _SHA256_RE.match(raw):
        return ["missing_or_invalid_sha256"]
    lowered = raw.casefold()
    if lowered == _EMPTY_SHA256 or len(set(lowered)) == 1:
        return ["placeholder_sha256_not_allowed"]
    return []


def _file_reasons(path: str, sha: str,
                  asset_root: Any) -> Tuple[List[str], Optional[int]]:
    """Confere existência, contenção e hash contra os bytes.

    Só é chamado com path relativo válido e sha com formato válido;
    path inválido nunca é resolvido nem lido.
    """
    if asset_root is None:
        return ["asset_root_required_for_file_verification"], None
    if not isinstance(asset_root, (str, os.PathLike)) or \
            not str(asset_root).strip():
        return ["invalid_asset_root"], None
    try:
        root = Path(asset_root).resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        return ["invalid_asset_root"], None
    if not root.is_dir():
        return ["invalid_asset_root"], None
    candidate = root.joinpath(*re.split(r"[/\\]", path))
    try:
        resolved = candidate.resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        return ["demo_file_unreadable"], None
    if not resolved.is_relative_to(root):
        return ["path_escapes_asset_root"], None
    if not resolved.is_file():
        return ["demo_file_missing"], None
    digest = hashlib.sha256()
    size = 0
    try:
        with resolved.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                size += len(chunk)
                digest.update(chunk)
    except OSError:
        return ["demo_file_unreadable"], None
    if size == 0:
        return ["demo_file_empty"], None
    if digest.hexdigest() != sha.casefold():
        return ["demo_file_sha256_mismatch"], None
    return [], size


def _asset_rejection(asset: Any, scene_id: str, tool: str,
                     asset_root: Any
                     ) -> Tuple[List[str], Optional[int]]:
    if not isinstance(asset, dict):
        return ["invalid_asset"], None
    reasons: List[str] = []

    linked = asset_scene_ids(asset)
    asset_tool = _text(_first(asset, _TOOL_KEYS))
    # Reuso auditavel por ferramenta (26/12): asset real registrado
    # p/ uma cena demo cobre as demais cenas demo da MESMA
    # ferramenta (mesmo arquivo/hash conferido abaixo); scene_id
    # divergente com ferramenta igual nao e missing_demo. Sem
    # ferramenta igual continua fail-closed.
    _reuse_ok = asset.get("applies_to_tool_scenes") is True or any(
        "_demo_" in _norm(s) for s in linked)
    if _norm(scene_id) not in {_norm(s) for s in linked} and not (
            _reuse_ok and asset_tool and tool
            and _norm(asset_tool) == _norm(tool)):
        reasons.append("scene_mismatch")
    if not asset_tool:
        reasons.append("missing_tool")
    elif tool and _norm(asset_tool) != _norm(tool):
        reasons.append("tool_mismatch")
    if _alias_conflict(asset, _TOOL_KEYS, _norm):
        reasons.append("conflicting_tool_aliases")
    if _alias_conflict(
            asset, _PATH_KEYS,
            lambda v: _text(v).replace("\\", "/")):
        reasons.append("conflicting_path_aliases")
    if _alias_conflict(asset, _SHA_KEYS,
                       lambda v: _text(v).casefold()):
        reasons.append("conflicting_sha256_aliases")

    provenance, status, request_id, prov_conflict = _provenance(asset)
    if prov_conflict:
        reasons.append("conflicting_provenance_fields")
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
    kind_value = _norm(asset.get("kind"))
    if kind_value in ACCEPTED_DEMO_KINDS and \
            kind_value != demo_kind:
        reasons.append("conflicting_demo_kind_aliases")
    if _generic_broll(asset, demo_kind):
        reasons.append("generic_broll_not_demo")
    reasons.extend(_evidence_reasons(asset, demo_kind))
    if demo_crop_top_ratio(asset) is None:
        reasons.append("invalid_crop_top_ratio")
    if _generic_terms_only(asset) and \
            "generic_broll_not_demo" not in reasons and \
            any(r.startswith("missing_") for r in reasons):
        reasons.append("generic_broll_not_demo")

    rights_declared, rights_conflict = _rights(asset)
    if rights_conflict:
        reasons.append("rights_declaration_conflict")
    if not rights_declared:
        reasons.append("rights_not_declared")

    path_raw = _first(asset, _PATH_KEYS)
    path_reasons = _path_reasons(path_raw)
    reasons.extend(path_reasons)
    sha_raw = _first(asset, _SHA_KEYS)
    sha_reasons = _sha_reasons(sha_raw)
    reasons.extend(sha_reasons)

    if _capture_forbidden(asset):
        reasons.append("screen_or_login_capture_forbidden")

    size = None
    if not path_reasons and not sha_reasons:
        file_reasons, size = _file_reasons(
            path_raw, sha_raw, asset_root)
        reasons.extend(file_reasons)
    return reasons, size


def asset_rejection_reasons(asset: Any, scene_id: str,
                            tool: str,
                            asset_root: Any = None) -> List[str]:
    """Motivos (códigos estáveis) pelos quais o asset não cobre a cena.

    Lista vazia = asset válido para aquela cena/ferramenta, com
    arquivo e hash conferidos sob ``asset_root``. Sem ``asset_root``
    nunca retorna vazio: hash só declarado não satisfaz.
    """
    reasons, _ = _asset_rejection(asset, scene_id, tool, asset_root)
    return reasons


def asset_scene_ids(asset: Any) -> List[str]:
    if not isinstance(asset, dict):
        return []
    ids: List[str] = []
    for key in ("scene_ids", "shot_ids", "applies_to_scene_ids"):
        value = asset.get(key)
        if isinstance(value, (list, tuple)):
            ids.extend(_id_text(v) for v in value if _id_text(v))
    single = _first(asset, ("scene_id", "shot_id", "scene", "index"))
    if _id_text(single):
        ids.append(_id_text(single))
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
        scene_id = _id_text(scene)
    if isinstance(reasons, str):
        reason_list = [reasons] if reasons else []
    elif isinstance(reasons, Iterable):
        reason_list = [r for r in reasons if isinstance(r, str) and r]
    else:
        reason_list = []
    return {
        "type": "demo_asset_request",
        "contract": DEMO_CONTRACT_VERSION,
        "status": "missing_demo",
        "scene_id": scene_id,
        "tool": _text(tool),
        "reasons": reason_list or ["missing_demo_asset"],
        "requested_provenance": list(ALLOWED_PROVENANCE),
        "fulfillment_status_required": "fulfilled",
        "accepted_demo_kinds": list(ACCEPTED_DEMO_KINDS),
        "required_fields": [
            "scene_id", "tool", "provenance", "demo_kind",
            "before+after|workflow_steps", "rights_declared",
            "path", "sha256",
        ],
        "verification_required":
            "file_bytes_sha256_under_asset_root",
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
            "Fornecer arquivo de demo real da ferramenta nesta cena, "
            "dentro do asset_root: antes/depois distintos ou "
            "workflow com pelo menos dois passos, direitos "
            "declarados, path relativo e sha256 dos bytes do "
            "arquivo. Não capturar tela/login e não substituir por "
            "B-roll genérico (mãos/teclado/escritório), query "
            "licenciada, narração ou UI gerada."),
    }


def validate_demo_assets(shots: Any, assets: Any,
                         asset_root: Any = None) -> Dict[str, Any]:
    """Valida cobertura de demo real das cenas de ferramenta.

    ``asset_root`` é a raiz local onde os arquivos de demo vivem;
    cada asset vencedor tem existência, contenção e ``sha256`` dos
    bytes conferidos nela. Sem ``asset_root`` nenhuma cena de
    ferramenta é satisfeita (hash declarado não basta).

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
                "checked_tool_scenes": 0, "file_verified": False,
                "satisfied": [], "missing": missing,
                "missing_demo": missing}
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
        invalid_reasons = []
        if not isinstance(shot, dict):
            invalid_reasons = ["invalid_shot"]
        elif _shot_id_malformed(shot):
            invalid_reasons = ["invalid_shot_id"]
        elif not tool:
            invalid_reasons = ["missing_tool_on_scene"]
        if invalid_reasons:
            missing.append({
                "scene_id": scene_id, "tool": tool,
                "reasons": invalid_reasons,
                "candidate_rejections": [],
                "request": demo_request_payload(
                    scene_id, tool, invalid_reasons)})
            continue

        winner = None
        winner_size = None
        rejections = []
        linked_any = False
        for asset in asset_list:
            if not isinstance(asset, dict):
                continue
            _linked = _norm(scene_id) in {
                _norm(s) for s in asset_scene_ids(asset)}
            _same_tool = bool(tool) and _norm(
                _text(_first(asset, _TOOL_KEYS))) == _norm(tool) and (
                asset.get("applies_to_tool_scenes") is True or any(
                    "_demo_" in _norm(x)
                    for x in asset_scene_ids(asset)))
            if not (_linked or _same_tool):
                continue
            linked_any = True
            reasons, size = _asset_rejection(
                asset, scene_id, tool, asset_root)
            if not reasons:
                # Workflow (video) vence before_after (imagem):
                # senao a ordem alfabetica do manifesto fazia a
                # prova mostrar JPG estatico e nunca o MP4 real.
                if winner is None or (
                        _demo_kind(winner) != "workflow"
                        and _demo_kind(asset) == "workflow"):
                    winner = asset
                    winner_size = size
                if _demo_kind(winner) == "workflow":
                    break
            rejections.append({
                "path": _text(_first(asset, _PATH_KEYS)),
                "reasons": reasons,
            })
        if winner is not None:
            provenance, _, request_id, _ = _provenance(winner)
            satisfied.append({
                "scene_id": scene_id, "tool": tool,
                "provenance": provenance,
                "request_id": request_id or None,
                "demo_kind": _demo_kind(winner),
                "path": _text(_first(winner, _PATH_KEYS)),
                "sha256": _text(_first(
                    winner, _SHA_KEYS)).casefold(),
                "file_verified": True,
                "crop_top_ratio": demo_crop_top_ratio(winner),
                "size_bytes": winner_size,
                "registered_scene_ids": asset_scene_ids(winner),
                "reused_for_scene": _norm(scene_id) not in {
                    _norm(s) for s in asset_scene_ids(winner)},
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
        "file_verified": bool(checked and ok),
        "satisfied": satisfied,
        "missing": missing,
        "missing_demo": missing,
    }


__all__ = [
    "DEMO_CONTRACT_VERSION", "ALLOWED_PROVENANCE",
    "ACCEPTED_DEMO_KINDS", "is_tool_scene", "asset_scene_ids",
    "asset_rejection_reasons", "demo_request_payload",
    "demo_crop_top_ratio", "DEMO_DEFAULT_CROP_TOP_RATIO",
    "validate_demo_assets",
]
