"""Playbook queue — pontos 6, 7 e 9 (módulo isolado, funções puras).

Sem I/O, sem relógio próprio, sem rede, sem publicação. Nada aqui
inventa data, link, retenção, CTR ou venda: dado ausente vira
``None`` + motivo explícito, nunca um número plausível.

6. ``prioritize_queue(items, now)``
   Lançamento/update a <=72h do ``now`` primeiro (janela inclusiva,
   passado recente ou lançamento iminente); evergreen preenche em
   seguida; depois datados fora da janela; por último sem data
   (data NÃO é inventada). Empate = ordem original (estável).

7. ``bofu_checklist(plan)``
   Valida um dict de plano BoFu: mesmos critérios para todas as
   ferramentas, vale/não vale por ferramenta, custo com fonte+data,
   link de afiliado só da ferramenta mostrada, disclosure localizada,
   QR só na cena CTA e nenhuma promessa de renda garantida.

9. ``video_metrics_report(data)``
   Retenção esperada por segmento só a partir de retenções declaradas
   por segmento (rotulada como estimativa; sem dados -> ``None``);
   CTR estimado só com inputs declarados e calibrados (score de
   título/thumb sozinho não vira CTR); métrica final é venda/vídeo;
   sucesso técnico é reportado à parte e nunca vira "sucesso".
"""
from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlparse

URGENT_WINDOW_HOURS = 72.0

_LAUNCH_KINDS = {"launch", "lancamento", "release", "estreia"}
_UPDATE_KINDS = {"update", "atualizacao", "upgrade", "nova_versao"}
_EVERGREEN_KINDS = {"evergreen", "perene", "atemporal"}
_EVENT_FIELDS = ("event_at", "launched_at", "launch_at", "updated_at",
                 "update_at", "published_at", "release_at", "date",
                 "data", "event_date")
_BOFU_FORMATS = {"comparison", "review", "alternative",
                 "comparacao", "alternativa"}
_FORBIDDEN = re.compile(
    r"(?i)guaranteed\s+(income|profit|returns?|money)|"
    r"renda\s+garantida|lucro\s+garantido|retorno\s+garantido|"
    r"ingresos\s+garantizados|ganancias\s+garantizadas|"
    r"revenu\s+garanti|gains?\s+garantis|"
    r"garantiertes\s+einkommen|garantierter\s+gewinn|"
    r"get\s+rich|fique\s+rico|hazte\s+rico|secret\s+trick")
_PLACEHOLDER = re.compile(r"(?i)SEU_LINK|YOUR_LINK|placeholder|example\.")
# Marcadores mínimos de disclosure por idioma (validação de presença
# localizada, não tradução automática).
_DISCLOSURE_MARKERS = {
    # Frases distintivas (alinhadas aos defaults do bofu_engine):
    # "affiliate" solto não prova localização — aparece em en e de.
    "en": ("affiliate disclosure", "affiliate links", "commission"),
    "es": ("aviso de afiliados", "enlaces de afiliado", "comisión"),
    "fr": ("transparence affiliation", "liens d'affiliation",
           "liens d’affiliation"),
    "de": ("transparenzhinweis", "affiliate-links", "provision"),
    "pt": ("links de afiliado", "divulgação de afiliado", "comissão"),
}


def _norm(value: Any) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[\s\-]+", "_", text.strip().lower())


def _text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _parse_datetime(value: Any) -> Optional[datetime]:
    """Datetime aware em UTC, ou None. Nunca inventa uma data."""
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        parsed = datetime(value.year, value.month, value.day)
    elif isinstance(value, str) and value.strip():
        raw = value.strip().replace("Z", "+00:00")
        try:
            parsed = datetime.fromisoformat(raw)
        except ValueError:
            try:
                only = date.fromisoformat(raw[:10])
            except ValueError:
                return None
            parsed = datetime(only.year, only.month, only.day)
    else:
        return None
    if parsed.tzinfo is None:  # convenção documentada: naive = UTC
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        raw = value.strip().replace("%", "").replace(",", ".")
        try:
            return float(raw)
        except ValueError:
            return None
    return None


def _rate(value: Any) -> Optional[float]:
    """Taxa 0..1; aceita percentual declarado >1 e <=100."""
    number = _number(value)
    if number is None or number < 0 or number > 100:
        return None
    return number / 100.0 if number > 1 else number


# ---------------------------------------------------------------- 6
def _item_kind(item: Dict[str, Any]) -> str:
    kind = _norm(item.get("kind") or item.get("type")
                 or item.get("category") or item.get("tipo"))
    if kind in _LAUNCH_KINDS or item.get("is_launch") is True:
        return "launch"
    if kind in _UPDATE_KINDS or item.get("is_update") is True:
        return "update"
    if kind in _EVERGREEN_KINDS or item.get("evergreen") is True:
        return "evergreen"
    return kind or "unknown"


def _item_event(item: Dict[str, Any]) -> Tuple[Optional[datetime], bool]:
    """(evento, campo_presente_mas_invalido)."""
    for field in _EVENT_FIELDS:
        if item.get(field) not in (None, ""):
            parsed = _parse_datetime(item.get(field))
            return parsed, parsed is None
    return None, False


def prioritize_queue(items: Iterable[Dict[str, Any]],
                     now: Any) -> List[Dict[str, Any]]:
    """Ordena a fila sem mutar a entrada e sem inventar datas.

    Tiers: 0 lançamento/update a <=72h de ``now`` (mais antigo da
    janela primeiro — é o que expira antes); 1 evergreen (preenche,
    com ou sem data); 2 datado fora da janela/desconhecido;
    3 sem data válida (``event_age_hours=None``).
    Cada cópia ganha ``queue_tier``, ``queue_reason``,
    ``event_at_normalized`` e ``event_age_hours``.
    """
    moment = _parse_datetime(now)
    if moment is None:
        raise ValueError("now invalido: informe datetime ou ISO 8601")
    decorated = []
    for index, raw in enumerate(items or []):
        if not isinstance(raw, dict):
            raise TypeError("cada item da fila deve ser um dict")
        item = dict(raw)
        kind = _item_kind(item)
        event, invalid = _item_event(item)
        age_hours = ((moment - event).total_seconds() / 3600.0
                     if event else None)
        if (kind in ("launch", "update") and age_hours is not None
                and abs(age_hours) <= URGENT_WINDOW_HOURS):
            tier, reason = 0, f"{kind}_dentro_de_72h"
        elif kind == "evergreen":
            tier, reason = 1, "evergreen_preenche"
        elif event is not None:
            tier = 2
            reason = (f"{kind}_fora_da_janela_72h"
                      if kind in ("launch", "update")
                      else "datado_sem_urgencia")
        else:
            tier = 3
            reason = ("data_invalida_nao_inventada" if invalid
                      else "sem_data_nao_inventada")
        item.update({
            "queue_tier": tier,
            "queue_reason": reason,
            "event_at_normalized": event.isoformat() if event else None,
            "event_age_hours": (round(age_hours, 4)
                                if age_hours is not None else None),
        })
        # Tier 0: evento mais antigo primeiro. Demais: ordem original.
        sort_event = event.timestamp() if tier == 0 and event else 0.0
        decorated.append(((tier, sort_event, index), item))
    decorated.sort(key=lambda pair: pair[0])
    return [item for _, item in decorated]


# ---------------------------------------------------------------- 7
def _products(plan: Dict[str, Any]) -> List[Dict[str, Any]]:
    raw = plan.get("products") or plan.get("ferramentas") or []
    return [p for p in raw if isinstance(p, dict)] \
        if isinstance(raw, list) else []


def _product_key(product: Dict[str, Any]) -> str:
    return _norm(product.get("key") or product.get("id")
                 or product.get("name") or product.get("nome"))


def _product_criteria(product: Dict[str, Any]) -> Dict[str, Any]:
    for field in ("criteria", "criterios", "evaluation", "avaliacao",
                  "scores"):
        value = product.get(field)
        if isinstance(value, dict):
            return {_norm(k): v for k, v in value.items()}
    return {}


def _cost_evidence(product: Dict[str, Any]) -> Dict[str, Any]:
    for field in ("cost", "custo", "price_evidence", "preco",
                  "price"):
        value = product.get(field)
        if isinstance(value, dict):
            return value
    return {}


def _all_strings(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _all_strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _all_strings(item)


def bofu_checklist(plan: Any) -> Dict[str, Any]:
    """Valida o dict BoFu. Retorna ok/errors/warnings/checks.

    Schema aceito (aliases PT/EN): ``format``, ``region``/``locale``,
    ``criteria`` [..], ``products`` [{key, shown, criteria{..},
    worth_if/vale_se, skip_if/nao_vale_se,
    cost|price_evidence {amount, source, checked_at}}],
    ``affiliate`` {product_key, url} (ou ``affiliate_product`` +
    ``affiliate_url``), ``disclosure`` (str ou {locale: str}) e
    ``beats``/``scenes`` [{beat/scene, qr_on_screen}].
    Custo sem fonte+data reprova aqui mesmo que outro módulo aceite
    linguagem condicional — este checklist é o gate do playbook.
    """
    errors: List[str] = []
    warnings: List[str] = []
    checks = {
        "format_valid": False, "same_criteria": False,
        "worth_and_skip": False, "cost_source_and_date": False,
        "affiliate_link_only_shown": False,
        "localized_disclosure": False, "qr_only_in_cta": False,
        "no_guaranteed_income": False,
    }
    if not isinstance(plan, dict):
        return {"ok": False, "errors": ["plano_nao_e_dict"],
                "warnings": warnings, "checks": checks}

    fmt = _norm(plan.get("format") or plan.get("formato"))
    products = _products(plan)
    checks["format_valid"] = fmt in _BOFU_FORMATS and bool(products) \
        and (fmt not in ("comparison", "comparacao")
             or len(products) >= 2)
    if not checks["format_valid"]:
        errors.append("formato_invalido_ou_ferramentas_insuficientes")

    declared = [_norm(c) for c in (plan.get("criteria")
                or plan.get("criterios") or []) if _text(c)]
    per_product = [_product_criteria(p) for p in products]
    reference = declared or (sorted(per_product[0])
                             if per_product else [])
    checks["same_criteria"] = bool(reference) and bool(products) \
        and all(sorted(c) == sorted(reference)
                and all(_text(v) or _number(v) is not None
                        for v in c.values())
                for c in per_product)
    if not checks["same_criteria"]:
        errors.append("criterios_nao_sao_os_mesmos_para_todas")

    checks["worth_and_skip"] = bool(products) and all(
        _text(p.get("worth_if") or p.get("vale_se")
              or p.get("vale_a_pena_se"))
        and _text(p.get("skip_if") or p.get("nao_vale_se")
                  or p.get("evite_se"))
        for p in products)
    if not checks["worth_and_skip"]:
        errors.append("falta_vale_ou_nao_vale_em_alguma_ferramenta")

    def cost_ok(product: Dict[str, Any]) -> bool:
        evidence = _cost_evidence(product)
        amount = evidence.get("amount", evidence.get("valor"))
        source = _text(evidence.get("source")
                       or evidence.get("fonte"))
        checked = _text(evidence.get("checked_at")
                        or evidence.get("date")
                        or evidence.get("data"))
        amount_ok = (_number(amount) is not None
                     and _number(amount) > 0) or bool(_text(amount))
        return bool(amount_ok and source
                    and _parse_datetime(checked) is not None
                    and re.match(r"^\d{4}-\d{2}-\d{2}", checked))

    checks["cost_source_and_date"] = bool(products) \
        and all(cost_ok(p) for p in products)
    if not checks["cost_source_and_date"]:
        errors.append("custo_sem_valor_fonte_e_data")

    shown = {_product_key(p) for p in products
             if p.get("shown") is not False
             and p.get("mostrada") is not False}
    affiliate = plan.get("affiliate") \
        if isinstance(plan.get("affiliate"), dict) else {}
    aff_key = _norm(affiliate.get("product_key")
                    or plan.get("affiliate_product"))
    aff_url = _text(affiliate.get("url")
                    or plan.get("affiliate_url")
                    or plan.get("affiliate_link"))
    if not aff_url:
        checks["affiliate_link_only_shown"] = True  # sem link, sem abuso
        warnings.append("sem_link_de_afiliado_pending")
    else:
        parsed = urlparse(aff_url)
        checks["affiliate_link_only_shown"] = bool(
            aff_key and aff_key in shown
            and parsed.scheme == "https" and parsed.hostname
            and not parsed.username and not parsed.password
            and not _PLACEHOLDER.search(aff_url))
        if not checks["affiliate_link_only_shown"]:
            errors.append("link_afiliado_fora_da_ferramenta_mostrada"
                          "_ou_invalido")

    locale = _text(plan.get("region") or plan.get("locale")
                   or plan.get("idioma"))
    language = locale.split("-")[0].lower() if locale else ""
    disclosure = plan.get("disclosure") or plan.get("divulgacao")
    if isinstance(disclosure, dict):
        disclosure_text = _text(disclosure.get(locale)
                                or disclosure.get(language))
    else:
        disclosure_text = _text(disclosure)
    markers = _DISCLOSURE_MARKERS.get(language, ())
    checks["localized_disclosure"] = bool(
        disclosure_text and markers
        and any(m in disclosure_text.lower() for m in markers))
    if not checks["localized_disclosure"]:
        errors.append("disclosure_ausente_ou_nao_localizada")

    scenes = plan.get("beats") or plan.get("scenes") \
        or plan.get("cenas") or []
    qr_ok = True
    if plan.get("qr_on_screen") is True and not scenes:
        qr_ok = False  # QR solto, sem cena CTA que o contenha
    for scene in scenes if isinstance(scenes, list) else []:
        if not isinstance(scene, dict):
            continue
        has_qr = scene.get("qr_on_screen") is True \
            or scene.get("qr") is True
        label = _norm(scene.get("beat") or scene.get("scene")
                      or scene.get("cena"))
        if has_qr and "cta" not in label:
            qr_ok = False
    checks["qr_only_in_cta"] = qr_ok
    if not qr_ok:
        errors.append("qr_fora_da_cena_cta")

    checks["no_guaranteed_income"] = not any(
        _FORBIDDEN.search(text) for text in _all_strings(plan))
    if not checks["no_guaranteed_income"]:
        errors.append("promessa_de_renda_garantida")

    return {"ok": not errors, "errors": errors,
            "warnings": warnings, "checks": checks}


# ---------------------------------------------------------------- 9
def _segments(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    raw = data.get("segments") or data.get("segmentos") \
        or data.get("retention_by_segment") \
        or data.get("retencao_por_segmento")
    if isinstance(raw, dict):
        return [{"name": name, "retention": value}
                for name, value in raw.items()]
    return [s for s in raw if isinstance(s, dict)] \
        if isinstance(raw, list) else []


def video_metrics_report(data: Optional[Dict[str, Any]] = None,
                         **kwargs: Any) -> Dict[str, Any]:
    """Relatório de métricas sem inventar número.

    Retenção: média (ponderada por ``weight``/``duration_seconds``/
    ``viewers`` declarados, senão simples) das retenções declaradas
    por segmento, rotulada estimativa; sem retenção declarada ->
    ``expected_retention=None``. CTR estimado: só de
    ``ctr_estimate`` declarado, ou de ``base_ctr`` x
    ``title_factor`` x ``thumbnail_factor`` todos declarados;
    ``title_score``/``thumbnail_score`` sem calibração -> ``None``.
    Cliques/impressões geram CTR observado, à parte. Sucesso só por
    venda/vídeo (meta declarada, se houver); técnico nunca promove.
    """
    payload: Dict[str, Any] = dict(data or {})
    payload.update(kwargs)
    warnings: List[str] = []

    # Retenção esperada por segmento.
    usable = []
    for segment in _segments(payload):
        retention = _rate(segment.get("retention",
                          segment.get("retencao",
                          segment.get("expected_retention"))))
        if retention is None:
            continue
        weight = _number(segment.get("weight")
                         or segment.get("duration_seconds")
                         or segment.get("viewers"))
        usable.append({
            "name": _text(segment.get("name")
                          or segment.get("nome")) or None,
            "retention": retention,
            "weight": weight if weight and weight > 0 else None,
        })
    if usable:
        if all(s["weight"] for s in usable):
            total = sum(s["weight"] for s in usable)
            value = sum(s["retention"] * s["weight"]
                        for s in usable) / total
            basis = "segmentos_declarados_ponderados"
        else:
            value = sum(s["retention"] for s in usable) / len(usable)
            basis = "segmentos_declarados_media_simples"
        expected_retention: Optional[Dict[str, Any]] = {
            "value": round(value, 6), "is_estimate": True,
            "label": "estimativa", "basis": basis,
            "segments": usable,
        }
    else:
        expected_retention = None
        warnings.append("retencao_sem_dados_por_segmento_none")

    # CTR estimado (só inputs declarados e calibrados).
    declared_ctr = _rate(payload.get("ctr_estimate",
                         payload.get("estimated_ctr")))
    base_ctr = _rate(payload.get("base_ctr"))
    title_factor = _number(payload.get("title_factor"))
    thumb_factor = _number(payload.get("thumbnail_factor",
                           payload.get("thumb_factor")))
    if declared_ctr is not None:
        estimated_ctr: Optional[Dict[str, Any]] = {
            "value": round(declared_ctr, 6), "is_estimate": True,
            "label": "estimativa",
            "basis": _text(payload.get("ctr_estimate_basis"))
                     or "ctr_declarado_sem_base_registrada",
            "inputs": {"ctr_estimate": declared_ctr},
        }
        if not _text(payload.get("ctr_estimate_basis")):
            warnings.append("ctr_estimado_sem_base_declarada")
    elif (base_ctr is not None and title_factor is not None
          and thumb_factor is not None
          and title_factor > 0 and thumb_factor > 0):
        estimated_ctr = {
            "value": round(min(1.0, base_ctr * title_factor
                               * thumb_factor), 6),
            "is_estimate": True, "label": "estimativa",
            "basis": "base_ctr_x_title_factor_x_thumbnail_factor",
            "inputs": {"base_ctr": base_ctr,
                       "title_factor": title_factor,
                       "thumbnail_factor": thumb_factor},
        }
    else:
        estimated_ctr = None
        warnings.append(
            "ctr_sem_inputs_calibrados_declarados_none")

    clicks = _number(payload.get("clicks"))
    impressions = _number(payload.get("impressions"))
    observed_ctr = (round(clicks / impressions, 6)
                    if clicks is not None and impressions
                    and impressions > 0 and 0 <= clicks <= impressions
                    else None)

    # Métrica final: venda/vídeo.
    sales = _number(payload.get("sales", payload.get("vendas")))
    videos = _number(payload.get("videos_count",
                     payload.get("video_count",
                     payload.get("videos"))))
    if sales is None or sales < 0:
        sales_per_video = None
        warnings.append("venda_sem_dados_none")
        denominator_basis = None
    else:
        denominator = videos if videos and videos > 0 else 1.0
        denominator_basis = ("videos_declarados" if videos
                             and videos > 0
                             else "video_unico_do_relatorio")
        sales_per_video = round(sales / denominator, 6)

    technical = payload.get("technical_success",
                payload.get("sucesso_tecnico"))
    if technical is None and isinstance(payload.get("technical"),
                                         dict):
        flags = [v for v in payload["technical"].values()
                 if isinstance(v, bool)]
        technical = all(flags) if flags else None
    technical_success = technical if isinstance(technical, bool) \
        else None

    target = _number(payload.get("sales_target_per_video",
                     payload.get("meta_venda_por_video")))
    if sales_per_video is None:
        success: Optional[bool] = None  # desconhecido, não sucesso
    elif target is not None:
        success = sales_per_video >= target
    else:
        success = sales_per_video > 0

    return {
        "expected_retention": expected_retention,
        "estimated_ctr": estimated_ctr,
        "observed_ctr": observed_ctr,
        "sales_per_video": sales_per_video,
        "final_metric": {
            "name": "venda_por_video", "value": sales_per_video,
            "denominator_basis": denominator_basis,
        },
        "technical_success": technical_success,
        "success": success,
        "success_basis": "venda_por_video_apenas",
        "warnings": warnings,
    }
