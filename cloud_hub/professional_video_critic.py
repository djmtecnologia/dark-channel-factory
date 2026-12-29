"""Professional Video Critic (PVC) — ultimo gate editorial.

Auditoria externa 29/12: Quality Gate tecnico aprovado nao e
aprovacao editorial. O PVC avalia frames/relatorio (planos,
titulo, thumbnail, hook, duracoes, vetagem) e emite GO/NO-GO
independente: hook 5s, thumbnail-titulo-conteudo, teto de
slides graficos, demo cedo, diversidade, narracao-imagem,
texto legivel/safe area, CTA contextual, duracao real vs
planejada, pattern interrupts e vetagem completa.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Sequence

GRAPHIC_MAX_RATIO = 0.40
GRAPHIC_MAX_RUN_SECONDS = 20.0
SAFE_AREA_RATIO = 0.10
LANDING_URL = "chamalead.shop/us"

# Pronuncia: legenda mantem grafia; so o texto do TTS muda.
_TTS = {
    "en": [("chamalead.shop/us", "Chama-Lead dot shop slash U S"),
           ("ChamaLead", "Chama-Lead"), ("chamalead", "Chama-Lead")],
    "es": [("chamalead.shop/us", "Chama-Lid punto shop barra U S"),
           ("ChamaLead", "Chama-Lid"), ("chamalead", "Chama-Lid")],
    "fr": [("chamalead.shop/us", "Chama-Lide point shop slash U S"),
           ("ChamaLead", "Chama-Lide"), ("chamalead", "Chama-Lide")],
    "de": [("chamalead.shop/us", "Tschama-Lied Punkt shop Schrägstrich U S"),
           ("ChamaLead", "Tschama-Lied"), ("chamalead", "Tschama-Lied")],
    "pt": [("chamalead.shop/us", "Chama-Lidi ponto shop barra U S"),
           ("ChamaLead", "Chama-Lidi"), ("chamalead", "Chama-Lidi")],
}


def tts_phonetic_text(text: str, language_code: str = "en") -> str:
    lang = str(language_code or "en")[:2].lower()
    out = str(text or "")
    for src, dst in _TTS.get(lang, _TTS["en"]):
        out = re.sub(re.escape(src), dst, out, flags=re.I)
    return out


_STOP = set("the a an and or of to in on for with your you is are "
            "that this it as at by from be will can every".split())


def card_keywords(text: str, limit: int = 4) -> str:
    """Card mostra so palavras-chave; nunca a frase narrada
    (duplicava a legenda amarela, auditoria 29/12)."""
    words = [w.strip(".,;:!?()\"'") for w in str(text or "").split()]
    keys = [w for w in words if w.lower() not in _STOP and len(w) > 2]
    return " · ".join(keys[:limit]).upper()


def fix_title_grammar(title: str) -> str:
    out = str(title or "")
    out = re.sub(r"\b(Leads\b[^:]*?)\s+Is Costing\b", r"\1 Are Costing", out)
    out = re.sub(r"\b(Customers\b[^:]*?)\s+Is Costing\b", r"\1 Are Costing", out)
    return out


_THUMB_THEME = {
    "en": "LOST LEADS = LOST SALES",
    "es": "LEADS PERDIDOS = VENTAS PERDIDAS",
    "fr": "LEADS PERDUS = VENTES PERDUES",
    "de": "VERLORENE LEADS = VERLORENE UMSÄTZE",
    "pt": "LEADS PERDIDOS = VENDAS PERDIDAS",
}
_LEAD_WORDS = ("lead", "leads", "reply", "customer", "client",
               "whatsapp", "follow")
_STALE_THUMB = ("stop wasting", "7 ways", "real cost")


def thumbnail_alignment(title: str, theme: str, thumb_text: str,
                        language_code: str = "en") -> Dict[str, Any]:
    """Thumbnail precisa comunicar a promessa do titulo/hook.
    Arte antiga de outro tema (STOP WASTING $$$ cartao) e
    invalidada e o request pede a arte alinhada ao tema."""
    lang = str(language_code or "en")[:2].lower()
    hay = f"{title} {theme}".lower()
    lead_theme = any(w in hay for w in _LEAD_WORDS)
    thumb_low = str(thumb_text or "").lower()
    stale = lead_theme and any(s in thumb_low for s in _STALE_THUMB)
    _consequence = ("lost", "perdid", "perdu", "verloren",
                    "ignored", "sales", "venda", "venta", "vente",
                    "umsatz", "reply", "resposta")
    aligned = bool(thumb_text) and not stale and (
        not lead_theme or (any(w in thumb_low for w in _LEAD_WORDS)
                           and any(w in thumb_low
                                   for w in _consequence)))
    return {
        "aligned": aligned,
        "stale_thumbnail_invalidated": stale,
        "requested_text": (_THUMB_THEME.get(lang, _THUMB_THEME["en"])
                           if lead_theme else thumb_text),
        "reason": ("thumbnail de tema antigo incompativel com "
                   "titulo/hook de leads" if stale else
                   "" if aligned else "thumbnail sem relacao "
                   "com titulo/tema"),
    }


def build_metadata_text(*, title: str, description: str,
                        chapters: Sequence[str] = (),
                        tags: Sequence[str] = (),
                        landing_url: str = LANDING_URL,
                        pinned_comment: str = "") -> str:
    lines = [f"TITLE: {fix_title_grammar(title)}", "",
             "DESCRIPTION:", str(description or "").strip(), "",
             f"ChamaLead: https://{landing_url}"]
    if chapters:
        lines += ["", "CHAPTERS:"] + [str(c) for c in chapters]
    if tags:
        lines += ["", "TAGS: " + ", ".join(str(t) for t in tags)]
    if pinned_comment:
        lines += ["", "PINNED COMMENT:", str(pinned_comment)]
    lines += ["", "Disclosure: AI-assisted production; "
              "illustrative fictional data; no income promise."]
    return "\n".join(lines) + "\n"


def _dur(shot: Dict[str, Any]) -> float:
    try:
        return max(0.0, float(shot.get("duration_seconds") or 0))
    except (TypeError, ValueError):
        return 0.0


def _is_graphic(shot: Dict[str, Any]) -> bool:
    return (shot.get("kind") == "graphic"
            or bool(shot.get("graphic_style")))


def _is_demo(shot: Dict[str, Any]) -> bool:
    # kind=demo declarado nao prova demo real (auto-aprovacao):
    # exige proveniencia demo_real do asset selecionado.
    return (shot.get("selected_asset") or {}).get("source") \
        == "demo_real"


def evaluate_pvc(*, shots: Sequence[Dict[str, Any]],
                 title: str = "", theme: str = "",
                 thumbnail_text: str = "", hook_text: str = "",
                 language_code: str = "en",
                 planned_seconds: float = 0.0,
                 actual_seconds: float = 0.0,
                 proof: bool = False,
                 vision_vetting_status: str = "",
                 pattern_interrupts: Any = None,
                 cta_text: str = "") -> Dict[str, Any]:
    """GO/NO-GO editorial independente do Quality Gate tecnico."""
    shots = [s for s in shots or [] if isinstance(s, dict)]
    total = sum(_dur(s) for s in shots) or float(actual_seconds or 0)
    reasons: List[str] = []
    checks: Dict[str, Any] = {}

    # 1. Hook 5s: concreto, dor/stakes, sem intro institucional.
    hook = str(hook_text or (shots[0].get("narration_excerpt")
                             if shots else "") or "")
    _stakes = ("missed", "lost", "cost", "customer", "lead",
               "reply", "sales", "perdid", "cliente", "custo",
               "perdu", "verloren", "umsatz", "venta", "vente")
    hook_ok = (len(hook.split()) >= 6
               and any(w in hook.lower() for w in _stakes)
               and not re.search(
        r"(?i)welcome back|in today'?s video|no vídeo de hoje|"
        r"resultado financeiro|paying monthly and still", hook))
    checks["hook_5s"] = hook_ok
    if not hook_ok:
        reasons.append("hook inicial fraco/generico ou com "
                       "resquicio de outro tema/idioma")

    # 2. Thumbnail x titulo x conteudo.
    align = thumbnail_alignment(title, theme, thumbnail_text,
                                language_code)
    checks["thumbnail_alignment"] = align
    if not align["aligned"]:
        reasons.append("thumbnail incompativel com titulo/conteudo: "
                       + align["reason"]
                       + f"; pedir '{align['requested_text']}'")

    # 3. Teto de slides graficos + sequencia longa.
    if not shots or any(_dur(s) <= 0 for s in shots):
        reasons.append("planos sem duracao medida "
                       "(sem evidencia de ritmo/slides)")
    graphic_seconds = sum(_dur(s) for s in shots if _is_graphic(s))
    ratio = graphic_seconds / total if total else 1.0
    run = longest_run = 0.0
    for s in shots:
        run = run + _dur(s) if _is_graphic(s) else 0.0
        longest_run = max(longest_run, run)
    checks["graphic_ratio"] = round(ratio, 3)
    checks["graphic_longest_run_seconds"] = round(longest_run, 1)
    if ratio > GRAPHIC_MAX_RATIO:
        reasons.append(f"slides graficos {ratio:.0%} acima do teto "
                       f"{GRAPHIC_MAX_RATIO:.0%} (apresentacao, "
                       "nao documentario)")
    if longest_run > GRAPHIC_MAX_RUN_SECONDS:
        reasons.append(f"sequencia grafica de {longest_run:.0f}s "
                       "sem cena real/demo")

    # 4. Demo real presente e cedo (prova proporcional).
    cursor = 0.0
    first_demo_at = None
    for s in shots:
        if _is_demo(s):
            first_demo_at = cursor
            break
        cursor += _dur(s)
    deadline = min(40.0, total * 0.66) if proof else 120.0
    checks["first_demo_at_seconds"] = (
        None if first_demo_at is None else round(first_demo_at, 1))
    if first_demo_at is None:
        reasons.append("sem demonstracao real da ferramenta")
    elif first_demo_at > deadline:
        reasons.append(f"demo so aos {first_demo_at:.0f}s "
                       f"(evidencia cedo: ate {deadline:.0f}s)")

    # 5. Diversidade de cenas.
    kinds = {str(s.get("kind") or s.get("graphic_style") or "?")
             for s in shots}
    styles = {str(s.get("graphic_style")) for s in shots
              if s.get("graphic_style")}
    assets = {(s.get("selected_asset") or {}).get("source_asset_id")
              or s.get("local_asset_path") for s in shots}
    checks["scene_kinds"] = sorted(kinds)
    checks["unique_assets"] = len([a for a in assets if a])
    if len(kinds) < 3 or (shots and len(assets) < len(shots) * 0.6):
        reasons.append("diversidade visual insuficiente "
                       "(mesmo asset/layout repetido)")

    # 6/7. Narracao-imagem + texto legivel/safe area: card nao
    # duplica legenda; texto dentro da margem de 10%.
    dup = [s for s in shots if s.get("card_body_duplicates_subtitle")
           or (s.get("card_body") and s.get("narration_excerpt")
               and str(s["card_body"]).strip().lower()
               == str(s["narration_excerpt"]).strip().lower())]
    checks["card_duplicates_subtitle"] = len(dup)
    if dup:
        reasons.append("texto do card duplica a legenda narrada")
    unsafe = [s for s in shots
              if s.get("text_outside_safe_area")
              or (s.get("camera_motion") in ("ken_burns_strong",
                                             "zoom_in")
                  and _is_graphic(s))]
    checks["text_outside_safe_area"] = len(unsafe)
    if unsafe:
        reasons.append("texto sob zoom/fora da safe area de 10%")

    # 8. CTA contextual (mid-roll rapido + QR final landing).
    cta = f"{cta_text} " + " ".join(
        str(s.get("narration_excerpt") or "") for s in shots)
    cta_ok = LANDING_URL in cta
    checks["cta_contextual"] = cta_ok
    if not cta_ok:
        reasons.append("CTA sem contexto/destino ChamaLead")

    # 9. Duracao real vs planejada (prova != longo).
    checks["planned_seconds"] = planned_seconds
    checks["actual_seconds"] = actual_seconds or round(total, 1)
    if not planned_seconds or not actual_seconds:
        reasons.append("duracao planejada/real ausente "
                       "(gate nao aprova sem evidencia)")
    elif planned_seconds and actual_seconds:
        drift = abs(actual_seconds - planned_seconds) / planned_seconds
        checks["duration_drift"] = round(drift, 3)
        if drift > 0.15:
            reasons.append(
                f"duracao real {actual_seconds:.0f}s diverge da "
                f"planejada {planned_seconds:.0f}s "
                f"({'prova' if proof else 'longo'})")

    # 10. Pattern interrupts contabilizados (nao so planejados).
    counted = pattern_interrupts
    if counted is None:
        counted = sum(1 for s in shots if s.get("pattern_interrupt"))
    try:
        counted = int(counted or 0)
    except (TypeError, ValueError):
        counted = 0
    checks["pattern_interrupts_counted"] = counted
    if total >= 45 and counted < 2:
        reasons.append("zero pattern interrupts contabilizados")

    # 11. Vetagem parcial nao aprova editorial.
    checks["vision_vetting_status"] = vision_vetting_status or "unknown"
    if vision_vetting_status != "ok":
        reasons.append(f"vetagem visual '{vision_vetting_status}' "
                       "nao aprova editorial (fail-closed)")

    score = max(0, 100 - 12 * len(reasons))
    return {"ok": not reasons, "decision": "GO" if not reasons
            else "NO-GO", "score": score, "reasons": reasons,
            "checks": checks, "gate": "professional_video_critic",
            "editorial_approval_independent": True}
