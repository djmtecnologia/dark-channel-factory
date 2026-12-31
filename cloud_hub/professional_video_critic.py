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

import json
import re
import subprocess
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



# --- PVC Hardening & Visual Intelligence V2 (29/12) -------------
# Limites por formato editorial: tutorial legitimo e grafico-
# pesado; documentario nao. Nenhum teto universal de 40%.
FORMAT_LIMITS = {
    "documentary": {"graphic_max_ratio": 0.40,
                    "graphic_max_run_seconds": 20.0,
                    "demo_deadline_ratio": 0.35,
                    "min_real_ratio": 0.35,
                    "interrupts_per_minute": 2.0,
                    "hook_max_words": 15,
                    "first30_graphic_max_ratio": 0.40,
                    "max_shot_seconds": 15.0},
    "tutorial": {"graphic_max_ratio": 0.75,
                 "graphic_max_run_seconds": 45.0,
                 "demo_deadline_ratio": 0.25,
                 "min_real_ratio": 0.10,
                 "interrupts_per_minute": 1.0,
                 "hook_max_words": 15,
                 "first30_graphic_max_ratio": 0.75,
                 "max_shot_seconds": 20.0},
    "proof": {"graphic_max_ratio": 0.40,
              "graphic_max_run_seconds": 20.0,
              "demo_deadline_ratio": 0.66,
              "min_real_ratio": 0.30,
              "interrupts_per_minute": 2.0,
              "hook_max_words": 15,
              "first30_graphic_max_ratio": 0.40,
              "max_shot_seconds": 15.0},
    "short": {"graphic_max_ratio": 0.50,
              "graphic_max_run_seconds": 12.0,
              "demo_deadline_ratio": 0.50,
              "min_real_ratio": 0.25,
              "interrupts_per_minute": 3.0,
              "hook_max_words": 12,
              "first30_graphic_max_ratio": 0.50,
              "max_shot_seconds": 8.0},
}
DURATION_TOLERANCE = 0.15
SYNC_TOLERANCE_SECONDS = 0.5


def _issue(code, severity, gate, evidence, criterion, correction,
           timestamp=None):
    return {"code": code, "severity": severity, "gate": gate,
            "timestamp_seconds": timestamp, "evidence": evidence,
            "criterion": criterion, "correction": correction}


def probe_media_durations(path, runner=None):
    """ffprobe = fonte de verdade do MP4 renderizado.

    Retorna video/audio/format durations separadas; falha de
    probe e evidencia ausente (None), nunca zero aprovado."""
    cmd = ["ffprobe", "-v", "error", "-show_entries",
           "stream=codec_type,duration:format=duration",
           "-of", "json", str(path)]
    try:
        if runner is not None:
            raw = runner(cmd)
            out = raw.stdout if hasattr(raw, "stdout") else raw
        else:
            out = subprocess.run(cmd, capture_output=True,
                                 text=True, timeout=60).stdout
        data = json.loads(out or "{}")
    except Exception as exc:
        return {"video_seconds": None, "audio_seconds": None,
                "format_seconds": None,
                "error": f"{type(exc).__name__}: {exc}"[:200]}
    result = {"video_seconds": None, "audio_seconds": None,
              "format_seconds": None, "error": None}
    for stream in data.get("streams") or []:
        try:
            dur = float(stream.get("duration"))
        except (TypeError, ValueError):
            continue
        key = {"video": "video_seconds",
               "audio": "audio_seconds"}.get(
                   stream.get("codec_type"))
        if key and dur > 0:
            result[key] = dur
    try:
        fmt = float((data.get("format") or {}).get("duration"))
        result["format_seconds"] = fmt if fmt > 0 else None
    except (TypeError, ValueError):
        pass
    return result


def frame_dhash(pixels):
    """dHash 64-bit de matriz grayscale (linhas de numeros).

    Similaridade visual real entre frames: SHA diferente nao
    prova cena diferente (mesmo layout, bytes distintos)."""
    rows = [list(r) for r in pixels or [] if r]
    if len(rows) < 2 or min(len(r) for r in rows) < 2:
        return None
    # Reduz p/ 9x8 por amostragem de bloco (media).
    small = []
    for y in range(8):
        row = []
        for x in range(9):
            vals = [rows[min(len(rows) - 1, y * len(rows) // 8)]
                    [min(len(rows[0]) - 1, x * len(rows[0]) // 9)]]
            row.append(float(vals[0]))
        small.append(row)
    bits = 0
    for y in range(8):
        for x in range(8):
            bits = (bits << 1) | (1 if small[y][x] > small[y][x + 1]
                                  else 0)
    return bits


def hash_similarity(a, b):
    """0..1; None se hash ausente (sem evidencia)."""
    if a is None or b is None:
        return None
    try:
        dist = bin(int(a) ^ int(b)).count("1")
    except (TypeError, ValueError):
        return None
    return round(1.0 - dist / 64.0, 3)


def _shot_hash(shot):
    if shot.get("frame_pixels"):
        return frame_dhash(shot["frame_pixels"])
    if shot.get("frame_hash") is not None:
        return shot.get("frame_hash")
    return None


def frame_hash_for_asset(path, offset_seconds=0.0):
    """dHash do asset materializado (imagem via PIL, video via
    ffmpeg 9x8 gray). Sem isto nenhum plano de producao tinha
    frame_hash e a similaridade visual nunca rodava no real."""
    import os
    if not path or not os.path.isfile(str(path)):
        return None
    ext = os.path.splitext(str(path))[1].lower()
    try:
        if ext in (".jpg", ".jpeg", ".png", ".webp", ".bmp"):
            from PIL import Image
            with Image.open(str(path)) as img:
                small = img.convert("L").resize((9, 8))
                px = list(small.getdata())
            rows = [px[y * 9:(y + 1) * 9] for y in range(8)]
            return frame_dhash(rows)
        out = subprocess.run(
            ["ffmpeg", "-v", "error", "-ss",
             f"{max(0.0, float(offset_seconds or 0)) + 0.5:.2f}",
             "-i", str(path), "-frames:v", "1", "-vf",
             "scale=9:8,format=gray", "-f", "rawvideo", "-"],
            capture_output=True, timeout=30).stdout
        if len(out) < 72:
            return None
        rows = [list(out[y * 9:(y + 1) * 9]) for y in range(8)]
        return frame_dhash(rows)
    except Exception:
        return None


def _dur(shot):
    try:
        return max(0.0, float(shot.get("duration_seconds") or 0))
    except (TypeError, ValueError):
        return 0.0


def _is_graphic(shot):
    return (shot.get("kind") == "graphic"
            or bool(shot.get("graphic_style")))


def _is_demo(shot):
    # Proveniencia demo_real pode chegar em selected_asset,
    # demo_asset, asset_origin ou provenance conforme a etapa
    # (materializacao/scene-request); kind=demo sozinho, sem
    # proveniencia, continua nao contando (fail-closed).
    if (shot.get("selected_asset") or {}).get("source") \
            == "demo_real":
        return True
    if (shot.get("demo_asset") or {}).get("source") \
            == "demo_real":
        return True
    return shot.get("asset_origin") == "demo_real" or \
        shot.get("provenance") == "demo_real"


_REAL_SOURCES = ("pexels", "pixabay", "coverr", "pipa_scene",
                 "generated_pipa_gemini_web", "licensed",
                 "demo_real")


def _is_real(shot):
    # Grafico nunca conta como real ao mesmo tempo (dupla
    # contagem inflava real_ratio) e rotulo "licensed" sem
    # asset nao e evidencia de cena real (review PR #89).
    if _is_demo(shot):
        return True
    if _is_graphic(shot):
        return False
    source = (shot.get("selected_asset") or {}).get("source")
    if source in _REAL_SOURCES:
        return True
    return bool(shot.get("local_asset_path")) and shot.get(
        "kind") in ("licensed", "real", "broll", "documentary")


def detect_pattern_interrupts(shots):
    """Interrupcoes reais no render: mudanca de natureza visual
    (real<->grafico<->demo), layout, enquadramento ou movimento.
    Corte grafico->grafico semelhante NAO conta."""
    found, cursor = [], 0.0
    prev = None
    for shot in shots:
        if prev is not None:
            kind = ("demo" if _is_demo(shot) else
                    "graphic" if _is_graphic(shot) else "real")
            pkind = ("demo" if _is_demo(prev) else
                     "graphic" if _is_graphic(prev) else "real")
            sim = hash_similarity(_shot_hash(prev), _shot_hash(shot))
            layout_change = (
                shot.get("graphic_style") != prev.get("graphic_style")
                and kind == pkind == "graphic"
                and sim is not None and sim < 0.85)
            framing_change = (
                shot.get("framing") and prev.get("framing")
                and shot["framing"] != prev["framing"]
                and sim is not None and sim < 0.90)
            motion_change = (
                shot.get("camera_motion") in (
                    "ken_burns_zoom_in", "ken_burns_pan_left",
                    "ken_burns_pan_right", "demo_fit")
                and prev.get("camera_motion") == "static_text"
                and kind != pkind)
            if kind != pkind or layout_change or framing_change \
                    or motion_change:
                found.append({
                    "timestamp_seconds": round(cursor, 2),
                    "type": (f"{pkind}->{kind}" if kind != pkind
                             else "layout_change" if layout_change
                             else "motion_change" if motion_change
                             else "framing_change"),
                    "evidence": (
                        f"shot {prev.get('index')}->{shot.get('index')}"
                        f" similarity={sim}")})
        cursor += _dur(shot)
        prev = shot
    return found


def evaluate_pvc(*, shots, title="", theme="",
                 thumbnail_text="", hook_text="",
                 language_code="en", planned_seconds=0.0,
                 actual_seconds=0.0, proof=False,
                 vision_vetting_status="",
                 pattern_interrupts=None, cta_text="",
                 editorial_format=None, limits=None,
                 rendered_video_seconds=None,
                 rendered_audio_seconds=None,
                 video_path=None, probe_runner=None,
                 qr_status="", qr_present=None,
                 black_frame_samples=0, sync_ok=None,
                 subtitle_legible=None, chapters=None):
    """GO / CONDITIONAL GO / NO-GO. Critico nunca e compensado
    por nota alta em outro gate."""
    shots = [dict(s) for s in shots or [] if isinstance(s, dict)]
    _hash_cache = {}
    for _s in shots:
        if _shot_hash(_s) is None and _s.get("local_asset_path"):
            _off = _s.get("demo_segment_offset_seconds") or (
                (_s.get("selected_asset") or {}).get(
                    "demo_segment_offset_seconds") or 0)
            _key = (str(_s["local_asset_path"]), float(_off or 0))
            if _key not in _hash_cache:
                _hash_cache[_key] = frame_hash_for_asset(
                    _key[0], _key[1])
            if _hash_cache[_key] is not None:
                _s["frame_hash"] = _hash_cache[_key]
    fmt = editorial_format or ("proof" if proof else "documentary")
    lim = {**FORMAT_LIMITS.get(fmt, FORMAT_LIMITS["documentary"]),
           **(limits or {})}
    total = sum(_dur(s) for s in shots)
    issues = []
    checks = {"editorial_format": fmt, "limits": lim}

    # Duracoes: planejada != video renderizado != audio.
    probe = {}
    if video_path:
        probe = probe_media_durations(video_path, probe_runner)
        if rendered_video_seconds is None:
            rendered_video_seconds = probe.get("video_seconds") \
                or probe.get("format_seconds")
        if rendered_audio_seconds is None:
            rendered_audio_seconds = probe.get("audio_seconds")
    rendered = rendered_video_seconds or actual_seconds or None
    if video_path and (probe.get("error")
                       or not probe.get("video_seconds")
                       or not probe.get("audio_seconds")):
        # ffprobe e a fonte de verdade: duracao declarada nao
        # resgata probe falho/sem stream (review PR #89).
        issues.append(_issue(
            "DURATION_EVIDENCE_MISSING", "critical", "technical",
            f"ffprobe video={probe.get('video_seconds')} "
            f"audio={probe.get('audio_seconds')} "
            f"error={probe.get('error')}",
            "ffprobe com video+audio do MP4 renderizado",
            "renderizar MP4 valido e sondar com ffprobe"))
        rendered = probe.get("video_seconds")
    checks["durations"] = {
        "planned_seconds": planned_seconds or None,
        "rendered_video_seconds": rendered,
        "rendered_audio_seconds": rendered_audio_seconds,
        "shots_total_seconds": round(total, 2),
        "probe": probe or None,
        "tolerance": DURATION_TOLERANCE}
    if not planned_seconds or not rendered:
        issues.append(_issue(
            "DURATION_EVIDENCE_MISSING", "critical", "technical",
            f"planned={planned_seconds} rendered={rendered}",
            "planned e rendered (ffprobe) presentes",
            "passar planned_seconds da prova/longo e duracao "
            "real do MP4 via ffprobe"))
    else:
        drift = abs(rendered - planned_seconds) / planned_seconds
        checks["durations"]["drift"] = round(drift, 3)
        if drift > DURATION_TOLERANCE:
            issues.append(_issue(
                "DURATION_DRIFT", "critical", "technical",
                f"rendered {rendered:.1f}s vs planned "
                f"{planned_seconds:.1f}s drift {drift:.0%}",
                f"drift <= {DURATION_TOLERANCE:.0%}",
                "planejar prova e longo separadamente; "
                "renderizar na duracao planejada"))
    if rendered and rendered_audio_seconds:
        skew = abs(rendered - rendered_audio_seconds)
        checks["durations"]["av_skew_seconds"] = round(skew, 3)
        if skew > SYNC_TOLERANCE_SECONDS:
            issues.append(_issue(
                "AV_SYNC_SKEW", "critical", "technical",
                f"video-audio skew {skew:.2f}s",
                f"skew <= {SYNC_TOLERANCE_SECONDS}s",
                "re-sincronizar audio/video antes do burn"))
    if sync_ok is False:
        issues.append(_issue(
            "SYNC_GATE_FAILED", "critical", "technical",
            "sync gate reprovou", "sync ok",
            "corrigir sincronizacao roteiro-TTS-legenda"))
    if black_frame_samples:
        issues.append(_issue(
            "BLACK_FRAMES", "critical", "technical",
            f"{black_frame_samples} amostras pretas",
            "zero frames pretos", "corrigir transicoes/cenas"))
    if qr_present is False or str(qr_status).startswith(
            ("fallback_no_qr", "no_qr", "qr_empty", "qr_white")):
        issues.append(_issue(
            "QR_EMPTY_OR_MISSING", "major", "technical",
            f"qr_status={qr_status!r} qr_present={qr_present}",
            "QR legivel no end-card final",
            "gerar affiliate_qr.png e queimar so no end-card",
            timestamp=round(total - 8, 2) if total > 8 else 0))

    # Hook: textual separado do visual dos primeiros 5s.
    hook = str(hook_text or (shots[0].get("narration_excerpt")
                             if shots else "") or "")
    stakes = ("missed", "lost", "cost", "customer", "lead",
              "reply", "sales", "perdid", "cliente", "custo",
              "perdu", "verloren", "umsatz", "venta", "vente")
    # hook_text recebido e a narracao da 1a cena (pode passar de
    # 5s); o teto e da frase de abertura (primeiros 5s), nao da
    # cena inteira (prova 31/12: 32 palavras na cena).
    _opening = hook.split(". ")[0].strip().rstrip(".")
    words = _opening.split()
    hook_text_ok = (len(words) >= 6
                    and any(w in hook.lower() for w in stakes)
                    and not re.search(
                        r"(?i)welcome back|in today'?s video|"
                        r"no vídeo de hoje|resultado financeiro|"
                        r"paying monthly and still", hook))
    first = shots[0] if shots else {}
    hook_visual_ok = bool(shots) and (
        _is_real(first) or _is_demo(first)
        or first.get("hook_visual") in ("real", "demo",
                                        "notifications"))
    checks["hook"] = {"text_ok": hook_text_ok,
                      "visual_ok": hook_visual_ok,
                      "words": len(words),
                      "speech_seconds_estimate": round(
                          len(words) / 2.6, 1)}
    if not hook_text_ok:
        issues.append(_issue(
            "HOOK_TEXT_WEAK", "critical", "editorial",
            hook[:120], "frase concreta com dor/stakes >=6 palavras",
            "hook problema+resultado nos primeiros 5s", 0))
    if not hook_visual_ok:
        issues.append(_issue(
            "HOOK_VISUAL_SLIDE", "major", "visual",
            f"primeiro plano kind={first.get('kind')}",
            "cena real/demo nos primeiros 5s, nao slide",
            "abrir com notificacoes/cliente esperando/cena real",
            0))

    if len(words) > lim.get("hook_max_words", 15):
        issues.append(_issue(
            "HOOK_TOO_LONG", "major", "editorial",
            f"hook {len(words)} palavras "
            f"(~{len(words) / 5:.1f} palavras/s em 5s)",
            f"<= {lim.get('hook_max_words', 15)} palavras/5s",
            "encurtar hook p/ problema+resultado em 5s", 0))
    checks["hook"]["max_words"] = lim.get("hook_max_words", 15)
    checks["hook"]["opening"] = _opening
    checks["hook"]["visual_evidence"] = {
        "first_shot_kind": first.get("kind"),
        "first_shot_graphic_style": first.get("graphic_style"),
        "hook_visual": first.get("hook_visual")}

    align = thumbnail_alignment(title, theme, thumbnail_text,
                                language_code)
    checks["thumbnail_alignment"] = align
    if not align["aligned"]:
        issues.append(_issue(
            "THUMBNAIL_MISMATCH", "critical", "editorial",
            f"thumb={thumbnail_text!r} title={title!r}",
            "thumbnail = promessa do titulo/hook",
            f"nova thumbnail '{align['requested_text']}' "
            "(invalidar arte antiga)"))

    if not shots or any(_dur(s) <= 0 for s in shots):
        issues.append(_issue(
            "SHOT_DURATION_MISSING", "critical", "visual",
            "planos sem duracao medida",
            "duracao por plano", "medir planos antes do PVC"))
    graphic_s = sum(_dur(s) for s in shots if _is_graphic(s))
    real_s = sum(_dur(s) for s in shots if _is_real(s))
    demo_s = sum(_dur(s) for s in shots if _is_demo(s))
    ratio = graphic_s / total if total else 1.0
    run = longest = 0.0
    cursor = 0.0
    longest_at = 0.0
    for s in shots:
        if _is_graphic(s):
            if run == 0:
                run_start = cursor
            run += _dur(s)
            if run > longest:
                longest, longest_at = run, run_start
        else:
            run = 0.0
        cursor += _dur(s)
    checks["visual_mix"] = {
        "graphic_ratio": round(ratio, 3),
        "real_ratio": round(real_s / total, 3) if total else 0,
        "demo_ratio": round(demo_s / total, 3) if total else 0,
        "graphic_longest_run_seconds": round(longest, 1)}
    if ratio > lim["graphic_max_ratio"]:
        issues.append(_issue(
            "GRAPHIC_EXCESS", "critical", "visual",
            f"slides graficos {ratio:.0%}",
            f"<= {lim['graphic_max_ratio']:.0%} p/ {fmt}",
            "cenas reais licenciadas/demo ou missing_scene "
            "antes do render"))
    if longest > lim["graphic_max_run_seconds"]:
        issues.append(_issue(
            "GRAPHIC_RUN_LONG", "major", "visual",
            f"sequencia grafica de {longest:.0f}s",
            f"<= {lim['graphic_max_run_seconds']:.0f}s",
            "intercalar cena real/demo", round(longest_at, 2)))
    if total and real_s / total < lim["min_real_ratio"]:
        issues.append(_issue(
            "REAL_SCENES_INSUFFICIENT", "critical", "visual",
            f"cenas reais/demo {real_s / total:.0%}",
            f">= {lim['min_real_ratio']:.0%} p/ {fmt}",
            "buscar licenciado relevante ou pedir cena "
            "(missing_scene), nunca slide substituto"))

    # Visual Intelligence: primeiros 30s, framing, ritmo,
    # legenda/safe area e coerencia narracao-imagem (evidencia
    # explicita; ausencia de flag nao vira aprovacao inventada,
    # fica registrada em checks).
    _c, _g30, _t30 = 0.0, 0.0, 0.0
    for _s in shots:
        _take = min(_dur(_s), max(0.0, 30.0 - _c))
        if _take > 0:
            _t30 += _take
            if _is_graphic(_s):
                _g30 += _take
        _c += _dur(_s)
    _first30 = _g30 / _t30 if _t30 else 0.0
    checks["first30_graphic_ratio"] = round(_first30, 3)
    if total >= 45 and _first30 > lim.get(
            "first30_graphic_max_ratio", 0.40):
        issues.append(_issue(
            "FIRST30_GRAPHIC_EXCESS", "major", "visual",
            f"graficos {_first30:.0%} nos primeiros 30s",
            f"<= {lim.get('first30_graphic_max_ratio', 0.40):.0%}"
            f" p/ {fmt}",
            "abrir com cena real/demo, nao slides", 0))
    _framings = [str(_s["framing"]) for _s in shots
                 if _s.get("framing")]
    checks["framing_variety"] = sorted(set(_framings))
    if len(_framings) >= 8 and len(set(_framings)) < 2:
        issues.append(_issue(
            "FRAMING_DIVERSITY_LOW", "major", "visual",
            f"enquadramento unico {_framings[0]!r} em "
            f"{len(_framings)} planos",
            ">=2 enquadramentos quando medidos",
            "variar close/medio/detalhe/demo"))
    _long_shots = [(_i, _dur(_s)) for _i, _s in enumerate(shots)
                   if _dur(_s) > lim.get("max_shot_seconds", 15.0)]
    checks["longest_shot_seconds"] = round(
        max((_dur(_s) for _s in shots), default=0.0), 1)
    if _long_shots:
        issues.append(_issue(
            "SHOT_TOO_LONG", "major", "editorial",
            f"plano de {_long_shots[0][1]:.0f}s sem corte",
            f"<= {lim.get('max_shot_seconds', 15.0):.0f}s p/ {fmt}",
            "cortar p/ novo enquadramento/demo",
            round(sum(_dur(_s) for _s in shots[:_long_shots[0][0]]), 2)))
    _sub_bad = subtitle_legible is False or any(
        _s.get("subtitle_legible") is False
        or _s.get("subtitle_outside_safe_area") for _s in shots)
    checks["subtitle_legible"] = (
        False if _sub_bad else subtitle_legible)
    if _sub_bad:
        issues.append(_issue(
            "SUBTITLE_ILLEGIBLE", "major", "visual",
            "legenda ilegivel/fora da safe area (evidencia)",
            "legenda legivel dentro da safe area 10%",
            "reposicionar legenda acima do QR/card"))
    # Escala real do plano (manual_dynamic): relevance_score e
    # score de metadados/evidencia normalizado, piso
    # MIN_RELEVANCE_SCORE=1.0, tipico 1.8-6.0 (prova 31/12:
    # 1.8-6.0 nos 9 planos acusados). NAO e 0-100: esse e o
    # score bruto da evidencia llava, normalizado p/ 1+score/100
    # antes de virar relevance_score do plano. Comparar com 50
    # reprovava todo plano licenciado. Valor >10 so pode ser
    # escala bruta 0-100 (legado/teste): ai o piso e 50.
    def _low_relevance(_v):
        if isinstance(_v, bool) or not isinstance(
                _v, (int, float)):
            return False
        return _v < 50 if _v > 10 else _v < 1.0
    _low_rel = [_s for _s in shots
                if _low_relevance(_s.get("relevance_score"))]
    checks["low_relevance_shots"] = len(_low_rel)
    checks["relevance_scale"] = (
        "plano: metadados/evidencia normalizado, piso 1.0; "
        ">10 tratado como bruto 0-100, piso 50")
    if _low_rel:
        issues.append(_issue(
            "NARRATION_IMAGE_INCOHERENT", "major", "visual",
            f"{len(_low_rel)} plano(s) abaixo do piso de "
            "relevancia (1.0 normalizado / 50 bruto)",
            "imagem coerente com a narracao "
            "(>=1.0 normalizado, >=50 bruto)",
            "trocar cena ou reescrever narracao do plano"))
    _asset_ids = [(_s.get("selected_asset") or {}).get(
        "source_asset_id") or _s.get("local_asset_path")
        for _s in shots if not _is_demo(_s)]
    _asset_ids = [_a for _a in _asset_ids if _a]
    _repeated_asset = max((_asset_ids.count(_a)
                           for _a in set(_asset_ids)), default=0)
    checks["repeated_asset_max"] = _repeated_asset
    if _repeated_asset > 2:
        issues.append(_issue(
            "ASSET_REPEATED", "major", "visual",
            f"mesmo asset em {_repeated_asset} planos",
            "<=2 usos do mesmo asset (demo isenta)",
            "buscar cena licenciada distinta"))

    # Similaridade visual alem do SHA.
    pairs, cursor = [], 0.0
    stamps = []
    for s in shots:
        stamps.append(cursor)
        cursor += _dur(s)
    for i in range(len(shots)):
        for j in range(i + 1, len(shots)):
            sim = hash_similarity(_shot_hash(shots[i]),
                                  _shot_hash(shots[j]))
            if sim is not None and sim >= 0.90:
                pairs.append({"a": shots[i].get("index"),
                              "b": shots[j].get("index"),
                              "similarity": sim,
                              "timestamp_seconds": round(stamps[j], 2)})
    checks["visual_similarity_pairs"] = pairs[:20]
    _hashed = sum(1 for s in shots if _shot_hash(s) is not None)
    checks["frame_hash_coverage"] = f"{_hashed}/{len(shots)}"
    if total >= 45 and shots and _hashed < len(shots) * 0.5:
        issues.append(_issue(
            "VISUAL_SIMILARITY_EVIDENCE_MISSING", "major",
            "visual", f"frame_hash em {_hashed}/{len(shots)} planos",
            "similaridade visual medida nos frames reais",
            "materializar assets locais p/ dHash dos frames"))
    layouts = [s.get("graphic_style") for s in shots
               if _is_graphic(s)]
    repeated_layout = max(
        (layouts.count(x) for x in set(layouts)), default=0)
    checks["repeated_layout_max"] = repeated_layout
    if pairs and len(pairs) >= max(2, len(shots) // 4):
        issues.append(_issue(
            "VISUAL_SIMILARITY_HIGH", "major", "visual",
            f"{len(pairs)} pares >=0.90 (hash diferente nao "
            "prova diversidade)",
            "composicoes visualmente distintas",
            "variar enquadramento/layout/cena",
            pairs[0]["timestamp_seconds"]))
    kinds = {str(s.get("kind") or s.get("graphic_style") or "?")
             for s in shots}
    assets = {(s.get("selected_asset") or {}).get("source_asset_id")
              or s.get("local_asset_path") for s in shots}
    checks["scene_kinds"] = sorted(kinds)
    checks["unique_assets"] = len([a for a in assets if a])
    if len(kinds) < 3 or (shots and len(assets) < len(shots) * 0.6):
        issues.append(_issue(
            "SCENE_DIVERSITY_LOW", "major", "visual",
            f"kinds={sorted(kinds)} assets={len(assets)}/{len(shots)}",
            ">=3 naturezas e assets unicos",
            "diversificar cenas/enquadramentos"))

    cursor, first_demo_at = 0.0, None
    for s in shots:
        if _is_demo(s):
            first_demo_at = cursor
            break
        cursor += _dur(s)
    deadline = total * lim["demo_deadline_ratio"] if total else 0
    checks["first_demo_at_seconds"] = (
        None if first_demo_at is None else round(first_demo_at, 1))
    if first_demo_at is None:
        issues.append(_issue(
            "DEMO_MISSING", "critical", "editorial",
            "sem demonstracao real (proveniencia demo_real)",
            "demo real presente", "registrar VSL/telas reais"))
    elif first_demo_at > deadline:
        issues.append(_issue(
            "DEMO_LATE", "major", "editorial",
            f"demo so aos {first_demo_at:.0f}s",
            f"evidencia ate {deadline:.0f}s",
            "mostrar problema/solucao cedo",
            round(first_demo_at, 2)))

    dup = [s for s in shots if s.get("card_body_duplicates_subtitle")
           or (s.get("card_body") and s.get("narration_excerpt")
               and str(s["card_body"]).strip().lower()
               == str(s["narration_excerpt"]).strip().lower())]
    if dup:
        issues.append(_issue(
            "CARD_DUPLICATES_SUBTITLE", "major", "visual",
            f"{len(dup)} cards duplicam a legenda narrada",
            "card so palavras-chave",
            "remover narration_excerpt do card"))
    unsafe = [s for s in shots
              if s.get("text_outside_safe_area")
              or (s.get("camera_motion") in ("ken_burns_strong",
                                             "zoom_in")
                  and _is_graphic(s))]
    if unsafe:
        issues.append(_issue(
            "TEXT_OUTSIDE_SAFE_AREA", "major", "visual",
            f"{len(unsafe)} planos texto sob zoom/fora safe area",
            "safe area 10%, sem zoom sobre texto",
            "static_text/demo_fit no render"))

    _promise_hay = f"{title} {cta_text} " + " ".join(
        str(_s.get("narration_excerpt") or "") for _s in shots)
    if re.search(r"(?i)guaranteed (income|money|results)|"
                 r"renda garantida|lucro garantido|"
                 r"get rich quick|fique rico rapido",
                 _promise_hay):
        issues.append(_issue(
            "UNPROVEN_PROMISE", "critical", "editorial",
            "promessa de renda/resultado garantido no texto",
            "sem promessa sem comprovacao",
            "remover promessa; valor ilustrativo rotulado"))
    if chapters:
        _ch = [str(c).strip().lower() for c in chapters if str(c).strip()]
        checks["chapters"] = _ch
        if len(_ch) != len(set(_ch)):
            issues.append(_issue(
                "CHAPTER_PROGRESSION_REPEATED", "major",
                "editorial", f"capitulos repetidos: {_ch}",
                "progressao narrativa sem capitulo duplicado",
                "fundir capitulos repetidos"))

    cta = f"{cta_text} " + " ".join(
        str(s.get("narration_excerpt") or "") for s in shots)
    if LANDING_URL not in cta:
        issues.append(_issue(
            "CTA_WITHOUT_DESTINATION", "major", "editorial",
            "CTA sem chamalead.shop/us",
            "CTA contextual com destino",
            "mid-roll rapido + QR final landing"))

    detected = detect_pattern_interrupts(shots)
    declared = pattern_interrupts
    if declared is None:
        declared = sum(1 for s in shots if s.get("pattern_interrupt"))
    if isinstance(declared, (list, tuple)):
        declared = len(declared)
    try:
        declared = int(declared or 0)
    except (TypeError, ValueError):
        declared = 0
    counted = len(detected)
    checks["pattern_interrupts"] = {
        "detected": detected, "counted": counted,
        "declared": declared}
    needed = max(2, int(total / 60 * lim["interrupts_per_minute"]))
    if total >= 45 and counted < needed:
        issues.append(_issue(
            "PATTERN_INTERRUPTS_LOW", "major", "editorial",
            f"{counted} interrupcoes reais detectadas "
            f"(declaradas {declared} nao contam sem evidencia)",
            f">= {needed} em {total:.0f}s",
            "mudanca real de cena/enquadramento/demo"))

    checks["vision_vetting_status"] = vision_vetting_status or "unknown"
    if vision_vetting_status != "ok":
        issues.append(_issue(
            "VISION_VETTING_NOT_OK", "critical", "visual",
            f"vetagem visual '{vision_vetting_status}'",
            "vetagem ok (fail-closed)",
            "completar vetagem ou override auditavel"))

    checks["retention_potential"] = {
        "pattern_interrupts_counted": counted,
        "graphic_ratio": round(ratio, 3),
        "first_demo_at_seconds": checks.get(
            "first_demo_at_seconds"),
        "note": "indicador, nao compensa issue critica/major"}
    gates = {}
    for gate in ("technical", "visual", "editorial"):
        gate_issues = [i for i in issues if i["gate"] == gate]
        gates[gate] = {
            "decision": ("NO-GO" if any(
                i["severity"] == "critical" for i in gate_issues)
                else "CONDITIONAL GO" if gate_issues else "GO"),
            "issues": gate_issues}
    if any(i["severity"] == "critical" for i in issues):
        decision = "NO-GO"
    elif issues:
        decision = "CONDITIONAL GO"
    else:
        decision = "GO"
    _labels = {"DURATION": "duracao", "HOOK": "hook",
               "THUMBNAIL": "thumbnail", "GRAPHIC": "slides",
               "DEMO": "demonstracao", "CTA": "CTA",
               "PATTERN": "pattern interrupts",
               "VISION": "vetagem", "QR": "QR",
               "REAL": "cenas reais", "VISUAL": "diversidade",
               "SCENE": "diversidade", "CARD": "card legenda",
               "TEXT": "safe area", "BLACK": "frames pretos",
               "AV": "sincronizacao", "SYNC": "sincronizacao",
               "SHOT": "planos", "FIRST30": "primeiros 30s",
               "FRAMING": "enquadramento",
               "SUBTITLE": "legenda", "NARRATION": "coerencia",
               "ASSET": "asset repetido",
               "UNPROVEN": "promessa", "CHAPTER": "capitulos"}
    reasons = []
    for i in issues:
        label = next((v for k, v in _labels.items()
                      if i["code"].startswith(k)), i["code"])
        reasons.append(f"{label}: {i['evidence']} [{i['code']}]")
    # Compat: relatorios/console antigos procuram estas palavras.
    score = max(0, 100 - 12 * len(issues))
    return {"ok": decision == "GO", "decision": decision,
            "score": score, "reasons": reasons, "issues": issues,
            "gates": gates, "checks": checks,
            "gate": "professional_video_critic",
            "editorial_approval_independent": True}
