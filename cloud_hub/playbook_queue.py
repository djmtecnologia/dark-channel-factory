"""Playbook queue — pontos 6, 7 e 9 (módulo isolado, funções puras).

Sem I/O, sem relógio próprio, sem rede, sem publicação. Nada aqui
inventa data, link, retenção, CTR ou venda: dado ausente vira
``None`` + motivo explícito, nunca um número plausível.

6. ``prioritize_queue(items, now)``
   Lançamento/update já ocorrido a <=72h do ``now`` primeiro (janela
   inclusiva; evento futuro NÃO é promovido a urgente); evergreen
   preenche em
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

import math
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
# Regex sobre texto normalizado (sem acento, minúsculo).
_FORBIDDEN = re.compile(
    r"guaranteed\s+(income|profit|returns?|money|sales|earnings)|"
    r"(renda|lucro|retorno|ganho|ganhos)\s+garantid[oa]s?|"
    r"garantia\s+de\s+(renda|lucro|retorno|ganho)|"
    r"(ingresos?|ganancias?)\s+garantizad[oa]s?|"
    r"revenus?\s+garantis?|gains?\s+garantis?|"
    r"garantiert(e|es|er)?\s+(einkommen|einnahmen|gewinn|gewinne)|"
    r"get\s+rich|fique\s+rico|hazte\s+rico|secret\s+trick")
_PLACEHOLDER = re.compile(
    r"(?i)SEU[-_]LINK|YOUR[-_]LINK|LINK[-_]AQUI|placeholder|"
    r"example\.(com|org|net)|TODO[-_]LINK|lorem\s+ipsum")
# Marcadores mínimos de disclosure por idioma (validação de presença
# localizada, não tradução automática).
_DISCLOSURE_MARKERS = {
    # Frases distintivas (alinhadas aos defaults do bofu_engine):
    # "affiliate" solto não prova localização — aparece em en e de.
    # Só frases distintivas do idioma: palavra solta compartilhada
    # ("commission"/"affiliate-links") não prova localização.
    "en": ("affiliate disclosure", "affiliate links"),
    "es": ("aviso de afiliados", "enlaces de afiliado"),
    "fr": ("transparence affiliation", "liens d'affiliation",
           "liens d’affiliation"),
    "de": ("transparenzhinweis", "keine zusätzlichen kosten"),
    "pt": ("links de afiliado", "divulgação de afiliado"),
}


def _norm(value: Any) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[\s\-]+", "_", text.strip().lower())


def _text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _parse_datetime(value: Any) -> Optional[datetime]:
    """Datetime aware em UTC, ou None. Nunca inventa data/hora/fuso.

    Naive, só-data e string com hora inválida são recusados: assumir
    UTC ou meia-noite inventaria timezone/horário não declarados.
    """
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value.strip():
        raw = value.strip()
        if raw.endswith(("Z", "z")):
            raw = raw[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(raw)
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(timezone.utc)


def _parse_date(value: Any) -> Optional[date]:
    """Data de calendário exata YYYY-MM-DD (evidência de custo)."""
    if isinstance(value, datetime):
        return None
    if isinstance(value, date):
        return value
    if isinstance(value, str) and re.fullmatch(
            r"\d{4}-\d{2}-\d{2}", value.strip()):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            return None
    return None


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        raw = value.strip().replace("%", "").replace(",", ".")
        try:
            number = float(raw)
        except ValueError:
            return None
    else:
        return None
    return number if math.isfinite(number) else None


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
    present = [item[field] for field in _EVENT_FIELDS
               if item.get(field) not in (None, "")]
    if not present:
        return None, False
    parsed = [_parse_datetime(value) for value in present]
    if any(value is None for value in parsed):
        return None, True  # evidência conflitante/inválida: fail-closed
    return parsed[0], False


def prioritize_queue(items: Iterable[Dict[str, Any]],
                     now: Any) -> List[Dict[str, Any]]:
    """Ordena a fila sem mutar a entrada e sem inventar datas.

    Tiers: 0 lançamento/update já ocorrido a <=72h de ``now`` (mais
    antigo da janela primeiro — é o que expira antes; futuro não é
    urgente); 1 evergreen (preenche, com ou sem data); 2 datado fora
    da janela/futuro/desconhecido;
    3 sem data válida (``event_age_hours=None``).
    Cada cópia ganha ``queue_tier``, ``queue_reason``,
    ``event_at_normalized`` e ``event_age_hours``.
    """
    moment = _parse_datetime(now)
    if moment is None:
        raise ValueError("now invalido: informe datetime aware ou "
                         "ISO 8601 com timezone")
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
                and 0 <= age_hours <= URGENT_WINDOW_HOURS):
            tier, reason = 0, f"{kind}_dentro_de_72h"
        elif kind == "evergreen":
            tier, reason = 1, "evergreen_preenche"
        elif event is not None:
            tier = 2
            if kind in ("launch", "update") and age_hours < 0:
                reason = f"{kind}_futuro_nao_promovido"
            elif kind in ("launch", "update"):
                reason = f"{kind}_fora_da_janela_72h"
            else:
                reason = "datado_sem_urgencia"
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
    raw = plan.get("products", plan.get("ferramentas", []))
    if not isinstance(raw, list) or not all(
            isinstance(p, dict) for p in raw):
        return []  # item não-dict não é descartado em silêncio
    return raw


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
    for field in ("cost_evidence", "cost", "custo",
                  "price_evidence", "preco", "price"):
        value = product.get(field)
        if isinstance(value, dict):
            return value
    return {}


def _all_strings(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _all_strings(key)
            yield from _all_strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _all_strings(item)


def _truthy(value: Any) -> bool:
    return value is True or value == 1 and not isinstance(value, bool) \
        or (isinstance(value, str)
            and _norm(value) in ("true", "sim", "yes", "1"))


def bofu_checklist(plan: Any, now: Any = None) -> Dict[str, Any]:
    """Valida o dict BoFu. Retorna ok/errors/warnings/checks.

    Schema aceito (aliases PT/EN): ``format``, ``region``/``locale``,
    ``criteria`` [..], ``products`` [{key, shown, criteria{..},
    worth_if/vale_se, skip_if/nao_vale_se,
    cost|price_evidence {amount, source, checked_at}}],
    ``affiliate`` {product_key, url} (ou ``affiliate_product`` +
    ``affiliate_url``; ``affiliate_links`` extras também são
    validados), ``disclosure`` (str ou {locale: str}) e
    ``beats``/``scenes`` [{beat/scene, qr_on_screen}]. Ferramenta
    mostrada exige ``shown: true`` explícito (ou chave em
    ``presented_products``); placeholder em qualquer campo reprova.
    Custo sem valor/fonte/data reprova aqui mesmo que outro módulo
    aceite linguagem condicional — este checklist é o gate do
    playbook. ``now`` aware opcional reprova custo com data futura.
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
    keys = [_product_key(p) for p in products]
    checks["format_valid"] = fmt in _BOFU_FORMATS and bool(products) \
        and all(keys) and len(set(keys)) == len(keys) \
        and (fmt not in ("comparison", "comparacao")
             or len(products) >= 2)
    if not checks["format_valid"]:
        errors.append("formato_invalido_ou_ferramentas_insuficientes")

    raw_declared = plan.get("criteria", plan.get("criterios", []))
    declared = [_norm(c) for c in raw_declared
                if isinstance(c, str) and _text(c)] \
        if isinstance(raw_declared, (list, tuple)) else []
    if isinstance(raw_declared, (list, tuple)) and (
            len(declared) != len(raw_declared)
            or len(set(declared)) != len(declared)):
        declared = []  # critério inválido/duplicado: fail-closed
    per_product = [_product_criteria(p) for p in products]
    reference = declared or (sorted(per_product[0])
                             if per_product else [])
    checks["same_criteria"] = bool(reference) and bool(products) \
        and all(sorted(c) == sorted(reference)
                and all((isinstance(v, str) and bool(_text(v)))
                        or _number(v) is not None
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

    moment = _parse_datetime(now) if now is not None else None

    def cost_ok(product: Dict[str, Any]) -> bool:
        evidence = _cost_evidence(product)
        amount = _number(evidence.get("amount",
                                      evidence.get("valor")))
        source = _text(evidence.get("source")
                       or evidence.get("fonte"))
        checked = _parse_date(evidence.get("checked_at")
                              or evidence.get("date")
                              or evidence.get("data"))
        if now is not None and moment is None:
            return False  # referência temporal inválida: fail-closed
        region = _text(evidence.get("region")
                       or evidence.get("regiao")
                       or evidence.get("country"))
        return bool(amount is not None and amount >= 0 and source
                    and region
                    and not _PLACEHOLDER.search(source)
                    and checked is not None
                    and (moment is None
                         or checked <= moment.date()))

    checks["cost_source_and_date"] = bool(products) \
        and all(cost_ok(p) for p in products)
    if not checks["cost_source_and_date"]:
        errors.append("custo_sem_valor_fonte_e_data")

    presented = set()
    raw_presented = plan.get("presented_products") or []
    if isinstance(raw_presented, list):
        for entry in raw_presented:
            presented.add(_norm(entry.get("key") or entry.get("id")
                                or entry.get("name"))
                          if isinstance(entry, dict)
                          else _norm(entry))
    shown = {_product_key(p) for p in products
             if p.get("shown") is not False
             and p.get("mostrada") is not False
             and (p.get("shown") is True
                  or p.get("mostrada") is True
                  or _product_key(p) in presented)}
    affiliate = plan.get("affiliate") \
        if isinstance(plan.get("affiliate"), dict) else {}
    links = []
    main_key = _norm(affiliate.get("product_key")
                     or plan.get("affiliate_product"))
    main_url = _text(affiliate.get("url")
                     or plan.get("affiliate_url")
                     or plan.get("affiliate_link"))
    if main_url:
        links.append((main_key, main_url))
    for field in ("affiliate_links", "links_afiliado"):
        raw_links = plan.get(field)
        if raw_links is None:
            continue
        if not isinstance(raw_links, list):
            links.append(("", "invalido"))
            continue
        for entry in raw_links:
            if isinstance(entry, dict):
                links.append((_norm(entry.get("product_key")
                                    or entry.get("product")),
                              _text(entry.get("url")
                                    or entry.get("link"))))
            else:
                links.append(("", _text(entry)))
    placeholder_anywhere = any(
        _PLACEHOLDER.search(text) for text in _all_strings(plan))
    by_key = {_product_key(p): p for p in products}

    def link_ok(key: str, url: str) -> bool:
        parsed = urlparse(url)
        if not (key and key in shown and parsed.scheme == "https"
                and parsed.hostname and not parsed.username
                and not parsed.password
                and not _PLACEHOLDER.search(url)
                and not any(c.isspace() for c in url)):
            return False
        # Se a ferramenta declara domínio, o link tem de ser dela.
        product = by_key.get(key) or {}
        domain = _text(product.get("domain")
                       or product.get("host")).lower()
        return not domain or parsed.hostname == domain \
            or parsed.hostname.endswith("." + domain)

    if not links and not placeholder_anywhere:
        checks["affiliate_link_only_shown"] = True  # sem link, sem abuso
        warnings.append("sem_link_de_afiliado_pending")
    else:
        checks["affiliate_link_only_shown"] = bool(links) and all(
            link_ok(key, url) for key, url in links) \
            and not placeholder_anywhere
        if not checks["affiliate_link_only_shown"]:
            errors.append("link_afiliado_fora_da_ferramenta_mostrada"
                          "_placeholder_ou_invalido")

    locale = _text(plan.get("region") or plan.get("locale")
                   or plan.get("idioma")).replace("_", "-").lower()
    language = locale.split("-")[0] if locale else ""
    disclosure = plan.get("disclosure") or plan.get("divulgacao")
    if isinstance(disclosure, dict):
        normalized = {_text(k).replace("_", "-").lower(): v
                      for k, v in disclosure.items()}
        disclosure_text = _text(normalized.get(locale)
                                or normalized.get(language))
    else:
        disclosure_text = _text(disclosure)
    markers = _DISCLOSURE_MARKERS.get(language, ())
    checks["localized_disclosure"] = bool(
        disclosure_text and markers
        and any(m in disclosure_text.lower() for m in markers))
    if not checks["localized_disclosure"]:
        errors.append("disclosure_ausente_ou_nao_localizada")

    scenes = plan.get("beats", plan.get("scenes",
                                         plan.get("cenas", [])))
    qr_ok = True
    if _truthy(plan.get("qr_on_screen")):
        qr_ok = False  # QR global, sem cena CTA que o contenha
    if scenes is None:
        scenes = []
    if not isinstance(scenes, list):
        qr_ok = False
        scenes = []
    for scene in scenes:
        if not isinstance(scene, dict):
            qr_ok = False
            continue
        has_qr = any(_truthy(scene.get(field)) for field in
                     ("qr_on_screen", "qr", "qr_visible",
                      "show_qr", "has_qr"))
        if not has_qr:
            continue
        labels = [_norm(scene.get(field)) for field in
                  ("beat", "scene", "cena") if scene.get(field)]

        def is_cta(label: str) -> bool:
            tokens = label.split("_")
            return "cta" in tokens and not set(tokens) & {
                "not", "nao", "sem", "pre", "antes", "hook"}

        if not labels or not all(is_cta(label) for label in labels):
            qr_ok = False
    checks["qr_only_in_cta"] = qr_ok
    if not qr_ok:
        errors.append("qr_fora_da_cena_cta")

    checks["no_guaranteed_income"] = not any(
        _FORBIDDEN.search(_norm(text).replace("_", " "))
        for text in _all_strings(plan))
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

    Retenção: média (ponderada por peso da mesma fonte declarado em
    todos os segmentos, senão simples) só se TODOS os segmentos
    declararem retenção válida, rotulada estimativa; segmento sem
    dado -> ``expected_retention=None`` (não média do subconjunto).
    CTR estimado: só com base de calibração declarada
    (``ctr_estimate_basis``/``ctr_basis``) e inputs declarados;
    ``title_score``/``thumbnail_score`` ou estimativa sem base ->
    ``None``; produto >1 não é truncado, vira ``None``.
    Cliques/impressões geram CTR observado, à parte. Sucesso só por
    venda/vídeo (meta declarada válida, se houver; denominador
    declarado inválido -> ``None``, nunca 1 inventado); técnico
    nunca promove.
    """
    payload: Dict[str, Any] = dict(data or {})
    payload.update(kwargs)
    warnings: List[str] = []

    # Retenção esperada por segmento.
    segments = _segments(payload)
    usable = []
    weight_sources = set()
    for segment in segments:
        retention = _rate(segment.get("retention",
                          segment.get("retencao",
                          segment.get("expected_retention"))))
        if retention is None:
            usable = []
            break  # segmento sem dado: não estima pelo subconjunto
        weight = None
        for field in ("weight", "duration_seconds", "viewers"):
            if segment.get(field) is not None:
                candidate = _number(segment.get(field))
                weight = candidate if candidate and candidate > 0 \
                    else None
                weight_sources.add(field if weight else "invalido")
                break
        usable.append({
            "name": _text(segment.get("name")
                          or segment.get("nome")) or None,
            "retention": retention,
            "weight": weight,
        })
    if usable:
        if all(s["weight"] for s in usable) \
                and len(weight_sources) == 1:
            total = sum(s["weight"] for s in usable)
            value = sum(s["retention"] * s["weight"]
                        for s in usable) / total
            basis = "segmentos_declarados_ponderados"
        else:
            value = sum(s["retention"] for s in usable) / len(usable)
            basis = "segmentos_declarados_media_simples"
            if weight_sources:
                warnings.append("pesos_parciais_ou_misturados_ignorados")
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
    ctr_basis = _text(payload.get("ctr_estimate_basis")
                      or payload.get("ctr_basis")
                      or payload.get("calibration_basis"))
    if declared_ctr is not None and ctr_basis:
        estimated_ctr: Optional[Dict[str, Any]] = {
            "value": round(declared_ctr, 6), "is_estimate": True,
            "label": "estimativa", "basis": ctr_basis,
            "inputs": {"ctr_estimate": declared_ctr},
        }
    elif (base_ctr is not None and title_factor is not None
          and thumb_factor is not None and ctr_basis
          and title_factor > 0 and thumb_factor > 0
          and base_ctr * title_factor * thumb_factor <= 1):
        estimated_ctr = {
            "value": round(base_ctr * title_factor * thumb_factor, 6),
            "is_estimate": True, "label": "estimativa",
            "basis": ctr_basis,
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
                    and clicks == int(clicks)
                    and impressions == int(impressions)
                    else None)

    # Métrica final: venda/vídeo.
    sales = _number(payload.get("sales", payload.get("vendas")))
    raw_videos = payload.get("videos_count",
                 payload.get("video_count", payload.get("videos")))
    videos = _number(raw_videos)
    sales_valid = sales is not None and sales >= 0 \
        and sales == int(sales)
    if not sales_valid:
        sales_per_video = None
        warnings.append("venda_sem_dados_none")
        denominator_basis = None
    elif raw_videos is not None and not (
            videos is not None and videos > 0
            and videos == int(videos)):
        # Denominador declarado inválido não vira 1 inventado.
        sales_per_video = None
        warnings.append("videos_declarados_invalidos_none")
        denominator_basis = None
    else:
        denominator = videos if raw_videos is not None else 1.0
        denominator_basis = ("videos_declarados"
                             if raw_videos is not None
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

    raw_target = payload.get("sales_target_per_video",
                 payload.get("meta_venda_por_video"))
    target = _number(raw_target)
    if sales_per_video is None:
        success: Optional[bool] = None  # desconhecido, não sucesso
    elif raw_target is not None and not (target is not None
                                         and target > 0):
        success = None  # meta inválida não promove nem reprova
        warnings.append("meta_venda_invalida_none")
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
