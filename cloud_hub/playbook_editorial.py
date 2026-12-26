"""Playbook editorial (pontos 2-5) — funções puras, sem I/O.

Isolado de propósito: nada aqui importa o restante do ``cloud_hub``,
chama rede/LLM ou publica qualquer coisa. São apenas regras
determinísticas e validáveis para título, thumbnail, hook, ritmo e
formato dos 4 canais, para serem ligadas ao pipeline depois, com
aprovação separada.

Regras codificadas:
- 2. Título: 5 opções, 3 padrões (ameaça / número / vs), localizado
  básico en/es/fr/de, sem promessa garantida de renda/resultado.
- 3. Thumbnail: no máximo 3 elementos no total (o texto conta como
  um), texto de 3-5 palavras, legível no preview 160x90.
- 4. Hook: contradição + resultado em 0-3s, sem intro e sem logo;
  segmentos setup -> regra -> escalada -> payoff, cada um fechando
  com um open loop para o próximo.
- 5. Ritmo/formato: cortes de 2-4s na fase de hook, pattern
  interrupt a cada 30-45s, legenda e trilha desde 0s, sem
  enchimento (duração tem de casar com o conteúdo); os 4 canais
  (US/DE/ES/FR) têm promessa de 1 frase e estrutura/visual idênticos
  — só idioma/handle/promessa mudam.
"""
from __future__ import annotations

import copy
import math
import re
from typing import Any, Dict, List, Sequence

__all__ = [
    "title_options",
    "thumbnail_spec",
    "validate_thumbnail_spec",
    "hook_plan",
    "validate_hook_plan",
    "rhythm_plan",
    "validate_rhythm_plan",
    "channel_formats",
    "validate_channel_formats",
]

_LANGUAGES = ("en", "es", "fr", "de")

# Promessa garantida nunca entra em título/hook (regra editorial da
# casa: valor real, sem garantia de renda/resultado).
_GUARANTEE_RE = re.compile(
    r"(?i)\b(guaranteed|guarantee|get rich|make money|earn money|"
    r"passive income|risk[- ]free|secret trick|"
    r"ingresos garantizados|gana dinero|hazte rico|dinero f[áa]cil|"
    r"revenu garanti|gagne de l'argent|deviens riche|argent facile|"
    r"garantiertes einkommen|geld verdienen|reich werden)\b")

# Preço/grátis nunca é inventado: sem fonte verificada no módulo,
# qualquer menção a preço, moeda, desconto ou gratuidade em
# título/thumb/hook/promessa é recusada (en/es/fr/de).
_PRICE_FREE_RE = re.compile(
    r"(?i)([$€£]\s?\d|\d\s?[$€£]|\d+\s?%\s?off|"
    r"\b\d+(?:[.,]\d+)?\s?(?:dollars?|euros?|usd|eur|d[óo]lares)\b|"
    r"\b(?:free|gratis|gratuito|gratuita|gratuit|gratuite|kostenlos|"
    r"discount|descuento|r[ée]duction|rabatt)\b)")


def _has_forbidden_claim(text: str) -> bool:
    return bool(_GUARANTEE_RE.search(text)
                or _PRICE_FREE_RE.search(text))

# Abertura de intro clássica: o hook 0-3s não pode começar assim.
_INTRO_RE = re.compile(
    r"(?i)^\s*(hello|hi guys|welcome|in this video|"
    r"hola|bienvenidos|en este video|"
    r"bonjour|bienvenue|dans cette vid[ée]o|"
    r"hallo|willkommen|in diesem video)\b")


def _language(language: str) -> str:
    if not isinstance(language, str):
        raise ValueError(f"language inválido: {language!r}")
    lang = language.strip().lower().replace("_", "-")
    lang = lang.split("-")[0]
    if lang not in _LANGUAGES:
        raise ValueError(
            f"language inválido: {language!r} "
            f"(esperado um de {_LANGUAGES}, ex. 'en' ou 'en-US')")
    return lang


def _clean_label(name: str, value: Any, *, max_len: int = 40) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name} deve ser texto: {value!r}")
    text = re.sub(r"\s+", " ", value).strip()
    if not text:
        raise ValueError(f"{name} vazio")
    if len(text) > max_len:
        raise ValueError(f"{name} longo demais ({len(text)} > {max_len})")
    if re.search(r"https?://|www\.|<[^>]+>|[{}]", text, re.I):
        raise ValueError(f"{name} contém link/HTML/chaves: {text!r}")
    if _has_forbidden_claim(text):
        raise ValueError(
            f"{name} com promessa/preço/grátis não verificado: "
            f"{text!r}")
    return text


def _is_number(value: Any) -> bool:
    return (isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value))


def _normalized(text: str) -> str:
    return re.sub(r"[^0-9a-z]+", "", text.casefold())


def _words(text: str) -> List[str]:
    return re.findall(r"[^\s]+", text or "")


# ---------------------------------------------------------------------------
# 2. Títulos: 5 opções, 3 padrões (ameaça / número / vs)
# ---------------------------------------------------------------------------

_TITLE_TEMPLATES: Dict[str, List[Any]] = {
    # (padrão, template) — 2 ameaça, 2 número, 1 vs = 5 opções.
    "en": [
        ("threat",
         "Don't Renew {rival} Until You Test {tool} ({year})"),
        ("threat",
         "Stop Paying for {rival} Before You Compare {tool} ({year})"),
        ("number",
         "{n} Things to Check Before Choosing {tool} ({year})"),
        ("number",
         "{n} {tool} Mistakes to Avoid in {year}"),
        ("vs",
         "{tool} vs {rival}: Which One Is Worth It in {year}?"),
    ],
    "es": [
        ("threat",
         "No renueves {rival} sin probar {tool} ({year})"),
        ("threat",
         "Deja de pagar por {rival} antes de comparar {tool} ({year})"),
        ("number",
         "{n} cosas que revisar antes de elegir {tool} ({year})"),
        ("number",
         "{n} errores con {tool} que debes evitar en {year}"),
        ("vs",
         "{tool} vs {rival}: ¿cuál conviene en {year}?"),
    ],
    "fr": [
        ("threat",
         "Ne renouvelle pas {rival} avant de tester {tool} ({year})"),
        ("threat",
         "Arrête de payer {rival} avant de comparer {tool} ({year})"),
        ("number",
         "{n} choses à vérifier avant de choisir {tool} ({year})"),
        ("number",
         "{n} erreurs avec {tool} à éviter en {year}"),
        ("vs",
         "{tool} vs {rival} : lequel vaut le coup en {year} ?"),
    ],
    "de": [
        ("threat",
         "Verlängere {rival} nicht, bevor du {tool} testest ({year})"),
        ("threat",
         "Zahle nicht weiter für {rival}, bevor du {tool} "
         "vergleichst ({year})"),
        ("number",
         "{n} Dinge, die du vor der Wahl von {tool} prüfen solltest ({year})"),
        ("number",
         "{n} Fehler mit {tool}, die du im Jahr {year} vermeiden solltest"),
        ("vs",
         "{tool} vs {rival}: Was lohnt sich {year}?"),
    ],
}

TITLE_PATTERNS = ("threat", "number", "vs")


def title_options(tool: str, rival: str, n: int, year: int,
                  language: str = "en") -> List[Dict[str, str]]:
    """5 opções de título nos 3 padrões, no idioma pedido.

    ``n`` é o número do padrão "número" (ex. 7 maneiras / 5 erros).
    Retorna ``[{"title": ..., "pattern": ..., "language": ...}]``
    com exatamente 5 itens únicos cobrindo threat/number/vs.
    Levanta ``ValueError`` para entrada inválida — nunca inventa
    ferramenta, rival, número ou ano.
    """
    lang = _language(language)
    tool = _clean_label("tool", tool)
    rival = _clean_label("rival", rival)
    if _normalized(tool) == _normalized(rival):
        raise ValueError("tool e rival iguais: padrão vs sem sentido")
    if isinstance(n, bool) or not isinstance(n, int) or not 2 <= n <= 30:
        raise ValueError(f"n inválido: {n!r} (esperado inteiro 2..30)")
    if (isinstance(year, bool) or not isinstance(year, int)
            or not 2020 <= year <= 2100):
        raise ValueError(
            f"year inválido: {year!r} (esperado inteiro 2020..2100)")

    out: List[Dict[str, str]] = []
    for pattern, template in _TITLE_TEMPLATES[lang]:
        title = template.format(tool=tool, rival=rival, n=n, year=year)
        if _has_forbidden_claim(title):
            raise ValueError(
                f"título com promessa/preço/grátis: {title!r}")
        if len(title) > 100:
            raise ValueError(f"título longo demais ({len(title)}): "
                             f"{title!r}")
        out.append({"title": title, "pattern": pattern,
                    "language": lang})
    titles = [o["title"] for o in out]
    if len(out) != 5 or len(set(titles)) != 5:
        raise ValueError("title_options deve gerar 5 títulos únicos")
    if {o["pattern"] for o in out} != set(TITLE_PATTERNS):
        raise ValueError("title_options deve cobrir threat/number/vs")
    return out


# ---------------------------------------------------------------------------
# 3. Thumbnail: máx. 3 elementos, texto 3-5 palavras, legível 160x90
# ---------------------------------------------------------------------------

THUMBNAIL_CANVAS = (1280, 720)
THUMBNAIL_PREVIEW = (160, 90)
THUMBNAIL_MAX_ELEMENTS = 3
THUMBNAIL_TEXT_WORDS = (3, 5)
# Heurística pura de legibilidade no preview: zona de texto ~60% da
# largura (96px em 160px); fonte mínima legível ~14px no preview;
# largura média de glifo ~0.62em. Palavra mais longa que ~11 letras
# não cabe legível nessa zona.
_PREVIEW_TEXT_ZONE_PX = 96
_MIN_PREVIEW_FONT_PX = 14.0
_GLYPH_WIDTH_EM = 0.62


def _thumbnail_errors(text: Any, elements: Any) -> List[str]:
    errors: List[str] = []
    if not isinstance(text, str):
        return ["texto da thumbnail deve ser texto"]
    if not isinstance(elements, (list, tuple)):
        return ["elements deve ser uma lista de textos"]
    if any(not isinstance(e, str) for e in elements):
        return ["elements deve ser uma lista de textos"]
    words = _words(text)
    if not THUMBNAIL_TEXT_WORDS[0] <= len(words) <= THUMBNAIL_TEXT_WORDS[1]:
        errors.append(
            f"texto com {len(words)} palavras "
            f"(esperado {THUMBNAIL_TEXT_WORDS[0]}-"
            f"{THUMBNAIL_TEXT_WORDS[1]})")
    if _has_forbidden_claim(text):
        errors.append("texto com promessa/preço/grátis não verificado")
    if re.search(r"https?://|www\.|<[^>]+>|[{}]", text, re.I):
        errors.append("texto contém link/HTML/chaves")
    longest = max((len(w.strip("?!.,:")) for w in words), default=0)
    if longest:
        font_px = _PREVIEW_TEXT_ZONE_PX / (_GLYPH_WIDTH_EM * longest)
        if font_px < _MIN_PREVIEW_FONT_PX:
            errors.append(
                f"ilegível em 160x90: palavra de {longest} letras "
                f"forçaria fonte ~{font_px:.1f}px no preview "
                f"(mínimo {_MIN_PREVIEW_FONT_PX:.0f}px)")
    clean_elements = [re.sub(r"\s+", " ", e).strip() for e in elements]
    if any(not e for e in clean_elements):
        errors.append("elemento visual vazio")
    if any(re.search(r"https?://|www\.|<[^>]+>|[{}]", e, re.I)
           or _has_forbidden_claim(e) for e in clean_elements):
        errors.append("elemento visual com link/HTML/preço/grátis")
    if len({e.casefold() for e in clean_elements}) != len(clean_elements):
        errors.append("elementos visuais duplicados")
    # O texto conta como um elemento: total <= 3.
    total = len(clean_elements) + 1
    if total > THUMBNAIL_MAX_ELEMENTS:
        errors.append(
            f"{total} elementos no total (texto + "
            f"{len(clean_elements)} visuais; máximo "
            f"{THUMBNAIL_MAX_ELEMENTS})")
    if not clean_elements:
        errors.append("sem elemento visual (só texto não é thumbnail)")
    return errors


def thumbnail_spec(text: str,
                   elements: Sequence[str]) -> Dict[str, Any]:
    """Especificação validada de thumbnail.

    ``elements`` são os elementos visuais (ex. ``["presenter",
    "credit card"]``); o texto conta como um elemento, logo no
    máximo 2 visuais + texto = 3. Texto de 3-5 palavras, legível
    no preview 160x90. Entrada inválida levanta ``ValueError``
    listando todos os problemas.
    """
    if not isinstance(text, str):
        raise ValueError("thumbnail inválida: texto deve ser texto")
    if not isinstance(elements, (list, tuple)) or \
            any(not isinstance(e, str) for e in elements):
        raise ValueError(
            "thumbnail inválida: elements deve ser lista de textos")
    clean_text = re.sub(r"\s+", " ", text).strip().upper()
    clean_elements = [re.sub(r"\s+", " ", e).strip() for e in elements]
    errors = _thumbnail_errors(clean_text, clean_elements)
    if errors:
        raise ValueError("thumbnail inválida: " + "; ".join(errors))
    words = _words(clean_text)
    longest = max(len(w.strip("?!.,:")) for w in words)
    font_px = _PREVIEW_TEXT_ZONE_PX / (_GLYPH_WIDTH_EM * longest)
    return {
        "text": clean_text,
        "word_count": len(words),
        "elements": clean_elements,
        "element_count": len(clean_elements) + 1,  # texto conta
        "max_elements": THUMBNAIL_MAX_ELEMENTS,
        "canvas": THUMBNAIL_CANVAS,
        "preview_size": THUMBNAIL_PREVIEW,
        "readable_at_preview": font_px >= _MIN_PREVIEW_FONT_PX,
        "estimated_preview_font_px": round(font_px, 1),
        "min_preview_font_px": _MIN_PREVIEW_FONT_PX,
        "high_contrast_required": True,
        "single_focal_point": True,
    }


def validate_thumbnail_spec(spec: Dict[str, Any]) -> Dict[str, Any]:
    """Revalida uma spec (ex. vinda de JSON/editada à mão)."""
    if not isinstance(spec, dict):
        return {"ok": False, "errors": ["spec não é um dict"]}
    errors = _thumbnail_errors(spec.get("text"), spec.get("elements"))
    elements = spec.get("elements")
    n_elements = len(elements) if isinstance(elements, (list, tuple)) else -1
    for field, expected in (("preview_size", THUMBNAIL_PREVIEW),
                            ("canvas", THUMBNAIL_CANVAS)):
        value = spec.get(field)
        if not isinstance(value, (list, tuple)) or \
                tuple(value) != expected:
            errors.append(f"{field} != {expected}")
    if spec.get("element_count") != n_elements + 1 or \
            isinstance(spec.get("element_count"), bool):
        errors.append("element_count inconsistente com elements+texto")
    text = spec.get("text")
    if isinstance(text, str) and \
            spec.get("word_count") != len(_words(text)):
        errors.append("word_count inconsistente com o texto")
    if spec.get("max_elements") != THUMBNAIL_MAX_ELEMENTS:
        errors.append(f"max_elements != {THUMBNAIL_MAX_ELEMENTS}")
    if spec.get("readable_at_preview") is not True:
        errors.append("readable_at_preview não é True")
    return {"ok": not errors, "errors": errors}


# ---------------------------------------------------------------------------
# 4. Hook: contradição + resultado em 0-3s, sem intro/logo, open loops
# ---------------------------------------------------------------------------

HOOK_OPENING_SECONDS = 3.0
HOOK_MAX_OPENING_WORDS = 10  # ~3,3 palavras/s em 0-3s, sem atropelar
HOOK_SEGMENTS = ("setup", "rule", "escalation", "payoff")

_OPEN_LOOPS: Dict[str, Dict[str, str]] = {
    "en": {
        "setup": "But the rule behind this is the part nobody "
                 "checks — next.",
        "rule": "Knowing the rule is not enough: the cost "
                "escalates from here.",
        "escalation": "So what actually pays off? The verdict "
                      "comes now.",
        "payoff": "Next video: the same test on the rival tool.",
    },
    "es": {
        "setup": "Pero la regla detrás de esto es lo que nadie "
                 "revisa — sigue.",
        "rule": "Conocer la regla no basta: el costo escala "
                "desde aquí.",
        "escalation": "¿Y qué conviene de verdad? El veredicto "
                      "viene ahora.",
        "payoff": "Próximo video: la misma prueba con la "
                  "herramienta rival.",
    },
    "fr": {
        "setup": "Mais la règle derrière tout ça, personne ne la "
                 "vérifie — la suite.",
        "rule": "Connaître la règle ne suffit pas : le coût "
                "grimpe à partir d'ici.",
        "escalation": "Alors, qu'est-ce qui vaut vraiment le "
                      "coup ? Le verdict arrive.",
        "payoff": "Prochaine vidéo : le même test sur l'outil "
                  "rival.",
    },
    "de": {
        "setup": "Aber die Regel dahinter prüft niemand — "
                 "gleich geht es weiter.",
        "rule": "Die Regel zu kennen reicht nicht: Ab hier "
                "steigen die Kosten.",
        "escalation": "Was lohnt sich also wirklich? Jetzt "
                      "kommt das Urteil.",
        "payoff": "Nächstes Video: derselbe Test mit dem "
                  "Rivalen-Tool.",
    },
}

_SEGMENT_PURPOSE = {
    "setup": "contexto concreto do problema, sem intro/logo",
    "rule": "a regra/critério de decisão, com prova na tela",
    "escalation": "custo/consequência crescendo, exemplo real",
    "payoff": "veredito + checklist aplicável hoje + CTA",
}
# Frações do tempo pós-abertura (3s..fim) por segmento.
_SEGMENT_SHARES = {"setup": 0.25, "rule": 0.30,
                   "escalation": 0.25, "payoff": 0.20}


def hook_plan(contradiction: str, result: str, *,
              duration_seconds: float = 60.0,
              language: str = "en") -> Dict[str, Any]:
    """Plano de hook: 0-3s contradição+resultado, depois segmentos.

    ``contradiction`` + ``result`` juntos têm de caber em ~3s de
    fala (máx. 10 palavras), sem saudação/intro e sem promessa/
    preço/grátis não verificado. Segmentos setup/regra/escalada/payoff são contíguos
    de 3s até ``duration_seconds`` e cada um fecha com ``open_loop``
    (o payoff abre o próximo vídeo).
    """
    lang = _language(language)
    contradiction = _clean_label("contradiction", contradiction,
                                 max_len=90)
    result = _clean_label("result", result, max_len=90)
    if _normalized(contradiction) == _normalized(result):
        raise ValueError("contradiction e result iguais")
    opening_text = f"{contradiction} — {result}"
    if _INTRO_RE.search(contradiction) or _INTRO_RE.search(result):
        raise ValueError("hook não pode começar com intro/saudação")
    if _has_forbidden_claim(opening_text):
        raise ValueError("hook com promessa/preço/grátis")
    n_words = len(_words(contradiction)) + len(_words(result))
    if n_words > HOOK_MAX_OPENING_WORDS:
        raise ValueError(
            f"abertura com {n_words} palavras não cabe em 0-3s "
            f"(máximo {HOOK_MAX_OPENING_WORDS})")
    if not _is_number(duration_seconds) or duration_seconds < 30:
        raise ValueError(
            f"duration_seconds inválido: {duration_seconds!r} "
            "(esperado >= 30 para caber setup/regra/escalada/payoff)")

    rest = float(duration_seconds) - HOOK_OPENING_SECONDS
    segments: List[Dict[str, Any]] = []
    cursor = HOOK_OPENING_SECONDS
    for i, name in enumerate(HOOK_SEGMENTS):
        end = (float(duration_seconds) if i == len(HOOK_SEGMENTS) - 1
               else round(cursor + rest * _SEGMENT_SHARES[name], 2))
        segments.append({
            "name": name,
            "start_seconds": round(cursor, 2),
            "end_seconds": end,
            "purpose": _SEGMENT_PURPOSE[name],
            "open_loop": _OPEN_LOOPS[lang][name],
        })
        cursor = end
    return {
        "language": lang,
        "duration_seconds": float(duration_seconds),
        "opening": {
            "start_seconds": 0.0,
            "end_seconds": HOOK_OPENING_SECONDS,
            "contradiction": contradiction,
            "result": result,
            "script": opening_text,
            "intro": False,
            "logo": False,
        },
        "segments": segments,
    }


def validate_hook_plan(plan: Dict[str, Any]) -> Dict[str, Any]:
    """Revalida um plano de hook (ex. editado à mão)."""
    errors: List[str] = []
    if not isinstance(plan, dict):
        return {"ok": False, "errors": ["plan não é um dict"]}
    try:
        lang = _language(plan.get("language"))
    except ValueError:
        lang = None
        errors.append("language inválido")
    duration = plan.get("duration_seconds")
    if not _is_number(duration) or duration < 30:
        errors.append("duration_seconds inválido")
        duration = None
    opening = plan.get("opening")
    if not isinstance(opening, dict):
        errors.append("opening não é um dict")
        opening = {}
    if opening.get("start_seconds") != 0.0:
        errors.append("abertura não começa em 0s")
    if opening.get("end_seconds") != HOOK_OPENING_SECONDS:
        errors.append("abertura não termina em 3s")
    if opening.get("intro") or opening.get("logo"):
        errors.append("abertura com intro/logo")
    contradiction = opening.get("contradiction")
    result = opening.get("result")
    if not isinstance(contradiction, str) or not contradiction.strip() \
            or not isinstance(result, str) or not result.strip():
        errors.append("abertura sem contradição+resultado")
    else:
        script = f"{contradiction} — {result}"
        if opening.get("script") != script:
            errors.append("script inconsistente com contradição+resultado")
        if _INTRO_RE.search(contradiction) or _INTRO_RE.search(result):
            errors.append("abertura começa com intro/saudação")
        if _has_forbidden_claim(script):
            errors.append("abertura com promessa/preço/grátis")
        if len(_words(contradiction)) + len(_words(result)) > \
                HOOK_MAX_OPENING_WORDS:
            errors.append("abertura não cabe em 0-3s")
    segments = plan.get("segments")
    if not isinstance(segments, list) or \
            any(not isinstance(seg, dict) for seg in segments):
        errors.append("segments deve ser lista de dicts")
        segments = []
    if [seg.get("name") for seg in segments] != list(HOOK_SEGMENTS):
        errors.append(f"segmentos != {list(HOOK_SEGMENTS)}")
    cursor: Any = HOOK_OPENING_SECONDS
    for seg in segments:
        start, end = seg.get("start_seconds"), seg.get("end_seconds")
        if not _is_number(start) or not _is_number(end) or end <= start:
            errors.append(f"segmento {seg.get('name')} com tempos inválidos")
            continue
        if start != cursor:
            errors.append(f"segmento {seg.get('name')} não é contíguo")
        loop = seg.get("open_loop")
        if not isinstance(loop, str) or not loop.strip():
            errors.append(f"segmento {seg.get('name')} sem open_loop")
        elif lang is not None and seg.get("name") in HOOK_SEGMENTS \
                and loop != _OPEN_LOOPS[lang][seg["name"]]:
            errors.append(
                f"open_loop de {seg.get('name')} fora do idioma {lang}")
        cursor = end
    if segments and duration is not None and cursor != duration:
        errors.append("payoff não termina na duração do vídeo")
    return {"ok": not errors, "errors": errors}


# ---------------------------------------------------------------------------
# 5a. Ritmo: hook 2-4s, pattern interrupt 30-45s, legenda/trilha 0s
# ---------------------------------------------------------------------------

HOOK_CUT_INTERVAL = (2.0, 4.0)
BODY_CUT_INTERVAL = (4.0, 8.0)  # alinhado ao ritmo 5-8s existente
PATTERN_INTERRUPT_INTERVAL = (30.0, 45.0)
# Sem enchimento: conteúdo e duração têm de casar dentro de 10%.
CONTENT_DURATION_TOLERANCE = 0.10


def _partition(start: float, end: float, lo: float, hi: float,
               pattern: Sequence[float]) -> List[float]:
    """Pontos de corte em (start, end] com intervalos em [lo, hi]."""
    cuts: List[float] = []
    cursor, i = start, 0
    while end - cursor > hi:
        step = pattern[i % len(pattern)]
        i += 1
        # Não deixar resto menor que lo depois deste corte.
        if end - (cursor + step) < lo:
            step = (end - cursor) / 2.0
        cursor = round(cursor + step, 2)
        cuts.append(cursor)
    if end > cursor:
        cuts.append(round(end, 2))
    return cuts


def rhythm_plan(duration_seconds: float, content_seconds: float, *,
                hook_seconds: float = 12.0,
                narration_words: Any = None) -> Dict[str, Any]:
    """Plano de ritmo sem enchimento.

    ``content_seconds`` é quanto conteúdo real existe (narração/
    prova). Se ele não casa com ``duration_seconds`` (±10%), o
    plano é recusado: encurta-se o vídeo ou corta-se conteúdo —
    nunca se preenche com enchimento. Cortes de 2-4s na fase de
    hook (``hook_seconds``, padrão 12s; a abertura falada é 0-3s),
    4-8s no corpo, pattern interrupt a cada 30-45s, legenda e
    trilha desde 0s.
    """
    for name, value in (("duration_seconds", duration_seconds),
                        ("content_seconds", content_seconds),
                        ("hook_seconds", hook_seconds)):
        if not _is_number(value) or value <= 0:
            raise ValueError(f"{name} inválido: {value!r}")
    duration = float(duration_seconds)
    content = float(content_seconds)
    if duration < 30:
        raise ValueError("duration_seconds < 30: sem espaço para "
                         "hook + pattern interrupt")
    if not HOOK_OPENING_SECONDS <= hook_seconds < duration:
        raise ValueError(
            f"hook_seconds inválido: {hook_seconds!r} "
            f"(esperado {HOOK_OPENING_SECONDS}..duration, "
            "exclusivo: precisa sobrar corpo)")
    ratio = content / duration
    if ratio < 1 - CONTENT_DURATION_TOLERANCE:
        raise ValueError(
            f"sem enchimento: conteúdo {content:.0f}s para vídeo de "
            f"{duration:.0f}s ({ratio:.0%}) — encurte a duração "
            f"para ~{content:.0f}s")
    if ratio > 1 + CONTENT_DURATION_TOLERANCE:
        raise ValueError(
            f"conteúdo {content:.0f}s não cabe em {duration:.0f}s "
            f"({ratio:.0%}) — corte conteúdo ou alongue o vídeo")
    if narration_words is not None:
        if (isinstance(narration_words, bool)
                or not isinstance(narration_words, int)
                or narration_words <= 0):
            raise ValueError(
                f"narration_words inválido: {narration_words!r}")
        wps = narration_words / duration
        if not 2.2 <= wps <= 3.4:
            raise ValueError(
                f"narração a {wps:.2f} palavras/s fora de "
                "2.2-3.4 (duração não casa com o texto)")

    hook_cuts = _partition(0.0, float(hook_seconds),
                           *HOOK_CUT_INTERVAL, (3.0, 2.0, 4.0, 3.0))
    body_cuts = _partition(float(hook_seconds), duration,
                           *BODY_CUT_INTERVAL, (6.0, 5.0, 7.0, 8.0))
    interrupts: List[float] = []
    t = PATTERN_INTERRUPT_INTERVAL[0]
    while t < duration - 5:  # interrupt colado no fim não interrompe
        interrupts.append(round(t, 2))
        t += 37.5  # meio da faixa 30-45s
    return {
        "duration_seconds": duration,
        "content_seconds": content,
        "content_ratio": round(ratio, 3),
        "filler_allowed": False,
        "hook_seconds": float(hook_seconds),
        "hook_cut_interval_seconds": HOOK_CUT_INTERVAL,
        "body_cut_interval_seconds": BODY_CUT_INTERVAL,
        "cut_points_seconds": hook_cuts + body_cuts,
        "pattern_interrupt_every_seconds":
            PATTERN_INTERRUPT_INTERVAL,
        "pattern_interrupts_seconds": interrupts,
        "captions_start_seconds": 0.0,
        "soundtrack_start_seconds": 0.0,
        "intro": False,
        "logo": False,
    }


def validate_rhythm_plan(plan: Dict[str, Any]) -> Dict[str, Any]:
    """Revalida um plano de ritmo (ex. editado à mão)."""
    errors: List[str] = []
    if not isinstance(plan, dict):
        return {"ok": False, "errors": ["plan não é um dict"]}
    if plan.get("captions_start_seconds") != 0.0:
        errors.append("legenda não começa em 0s")
    if plan.get("soundtrack_start_seconds") != 0.0:
        errors.append("trilha não começa em 0s")
    if plan.get("filler_allowed") is not False:
        errors.append("enchimento permitido/não declarado")
    if plan.get("intro") or plan.get("logo"):
        errors.append("plano com intro/logo")
    duration = plan.get("duration_seconds")
    content = plan.get("content_seconds")
    hook_end = plan.get("hook_seconds")
    if not _is_number(duration) or duration < 30:
        errors.append("duration_seconds inválido")
        duration = None
    if not _is_number(content) or content <= 0:
        errors.append("content_seconds inválido")
        content = None
    if duration is not None and content is not None and \
            abs(content / duration - 1) > CONTENT_DURATION_TOLERANCE:
        errors.append("duração não casa com o conteúdo (enchimento "
                      "ou corte necessário)")
    if not _is_number(hook_end) or duration is None or \
            not HOOK_OPENING_SECONDS <= hook_end < duration:
        errors.append("hook_seconds inválido")
        hook_end = None
    cuts = plan.get("cut_points_seconds")
    if not isinstance(cuts, list) or not cuts or \
            any(not _is_number(c) for c in cuts):
        errors.append("cut_points_seconds deve ser lista de números")
        cuts = []
    if cuts:
        if any(cur <= prev for prev, cur in zip([0.0] + cuts, cuts)):
            errors.append("cortes não são estritamente crescentes")
        if duration is not None and cuts[-1] != duration:
            errors.append("último corte não é o fim do vídeo")
        if hook_end is not None and hook_end not in cuts:
            errors.append("fim do hook não é um ponto de corte")
        points = [0.0] + cuts
        for prev, cur in zip(points, points[1:]):
            gap = cur - prev
            if hook_end is not None and cur <= hook_end and not \
                    HOOK_CUT_INTERVAL[0] - 0.01 <= gap <= \
                    HOOK_CUT_INTERVAL[1] + 0.01:
                errors.append(
                    f"corte de hook de {gap:.1f}s fora de 2-4s "
                    f"(em {cur:.1f}s)")
            if hook_end is not None and prev >= hook_end and \
                    gap > BODY_CUT_INTERVAL[1] + 0.01:
                errors.append(
                    f"plano de corpo de {gap:.1f}s acima de "
                    f"{BODY_CUT_INTERVAL[1]:.0f}s (em {cur:.1f}s)")
    interrupts = plan.get("pattern_interrupts_seconds")
    if not isinstance(interrupts, list) or \
            any(not _is_number(t) for t in interrupts):
        errors.append("pattern_interrupts_seconds deve ser lista "
                      "de números")
        interrupts = []
    if duration is not None:
        if any(t <= 0 or t >= duration for t in interrupts):
            errors.append("pattern interrupt fora do vídeo")
        if any(cur <= prev for prev, cur in
               zip([0.0] + interrupts, interrupts)):
            errors.append("pattern interrupts não crescentes")
        marks = [0.0] + interrupts + [duration]
        for prev, cur in zip(marks, marks[1:]):
            # Nenhum trecho passa de 45s sem interrupt; o primeiro
            # interrupt e os intervalos entre eles respeitam 30-45s
            # (só o trecho final, até o fim, pode ser menor).
            if cur - prev > PATTERN_INTERRUPT_INTERVAL[1] + 0.01:
                errors.append(
                    f"{cur - prev:.1f}s sem pattern interrupt "
                    f"(máximo {PATTERN_INTERRUPT_INTERVAL[1]:.0f}s)")
            if cur != duration and \
                    cur - prev < PATTERN_INTERRUPT_INTERVAL[0] - 0.01:
                errors.append("pattern interrupt antes de 30s")
    return {"ok": not errors, "errors": errors}


# ---------------------------------------------------------------------------
# 5b. Formato dos 4 canais: promessa 1 frase, estrutura/visual iguais
# ---------------------------------------------------------------------------

_CHANNEL_STRUCTURE = [
    "hook_contradiction_result_0_3s",
    "setup",
    "rule",
    "escalation",
    "payoff",
    "checklist",
    "cta_next_video",
]

_CHANNEL_VISUAL: Dict[str, Any] = {
    "thumbnail_max_elements": THUMBNAIL_MAX_ELEMENTS,
    "thumbnail_text_words": THUMBNAIL_TEXT_WORDS,
    "thumbnail_preview_size": THUMBNAIL_PREVIEW,
    "hook_cut_interval_seconds": HOOK_CUT_INTERVAL,
    "pattern_interrupt_every_seconds": PATTERN_INTERRUPT_INTERVAL,
    "captions_start_seconds": 0.0,
    "soundtrack_start_seconds": 0.0,
    "intro": False,
    "logo": False,
    "filler_allowed": False,
}

_CHANNELS = {
    "US": {
        "handle": "@AIBusinessUS", "language": "en",
        "promise": "One AI tool tested honestly in every video: "
                   "real cost, real limits, no income promises.",
    },
    "DE": {
        "handle": "@KIBusiness-AL", "language": "de",
        "promise": "Ein KI-Tool pro Video ehrlich getestet: "
                   "echte Kosten, echte Grenzen, keine "
                   "Einkommensversprechen.",
    },
    "ES": {
        "handle": "@NegociosconIA-ES", "language": "es",
        "promise": "Una herramienta de IA probada con honestidad "
                   "en cada video: costo real, límites reales, "
                   "sin promesas de ingresos.",
    },
    "FR": {
        "handle": "@SecretsArgentIA", "language": "fr",
        "promise": "Un outil d'IA testé honnêtement dans chaque "
                   "vidéo : coût réel, limites réelles, aucune "
                   "promesse de revenus.",
    },
}


def channel_formats() -> Dict[str, Dict[str, Any]]:
    """Formato dos 4 canais: só handle/idioma/promessa mudam.

    ``structure`` e ``visual`` são idênticos (cópias profundas
    iguais) em US/DE/ES/FR; cada ``promise`` é uma única frase.
    """
    out: Dict[str, Dict[str, Any]] = {}
    for code, channel in _CHANNELS.items():
        out[code] = {
            "channel": code,
            "handle": channel["handle"],
            "language": channel["language"],
            "promise": channel["promise"],
            "structure": copy.deepcopy(_CHANNEL_STRUCTURE),
            "visual": copy.deepcopy(_CHANNEL_VISUAL),
        }
    return out


def _sentence_count(text: str) -> int:
    return len(re.findall(r"[.!?]+(?=\s|$)", text.strip()))


def _jsonable(value: Any) -> Any:
    if isinstance(value, tuple):
        return [_jsonable(v) for v in value]
    if isinstance(value, list):
        return [_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    return value


def validate_channel_formats(
        formats: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Revalida: 4 canais, promessa 1 frase, estrutura/visual iguais.

    Handle e idioma são os canônicos de cada canal (US=en, DE=de,
    ES=es, FR=fr) e estrutura/visual têm de ser os canônicos — não
    basta os 4 estarem iguais entre si com um valor errado.
    """
    errors: List[str] = []
    if not isinstance(formats, dict) or \
            set(formats) != {"US", "DE", "ES", "FR"}:
        return {"ok": False,
                "errors": ["canais != US/DE/ES/FR"]}
    for code, fmt in formats.items():
        if not isinstance(fmt, dict):
            errors.append(f"{code}: formato não é um dict")
            continue
        canonical = _CHANNELS[code]
        if fmt.get("channel") != code:
            errors.append(f"{code}: channel inconsistente")
        if fmt.get("handle") != canonical["handle"]:
            errors.append(f"{code}: handle != {canonical['handle']}")
        if fmt.get("language") != canonical["language"]:
            errors.append(
                f"{code}: idioma != {canonical['language']}")
        promise = fmt.get("promise")
        if not isinstance(promise, str) or \
                _sentence_count(promise) != 1:
            errors.append(f"{code}: promessa não é 1 frase")
        elif _has_forbidden_claim(promise):
            errors.append(f"{code}: promessa/preço/grátis")
        if _jsonable(fmt.get("structure")) != \
                _jsonable(_CHANNEL_STRUCTURE):
            errors.append(f"{code}: estrutura fora do formato")
        if _jsonable(fmt.get("visual")) != _jsonable(_CHANNEL_VISUAL):
            errors.append(f"{code}: visual fora do formato")
    return {"ok": not errors, "errors": errors}
