"""
Asset Visual Validator & Deduplicator (Sprint P0.19.3).
Valida identidade visual, contexto histórico e deduplicação por hash SHA256.
Bloqueia carros modernos (ex: Tesla) em cenas dos anos 1930 e duplicações.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Dict, Set, Tuple


MODERN_CAR_TOKENS = ("tesla", "model s", "electric car", "modern car", "sedan", "suv", "automobile")
SOCIAL_APP_TOKENS = ("instagram", "tiktok", "facebook_app")

CREDIT_CARD_TOKENS = ("credit card", "cartão de crédito", "cartoes", "debit card", "cash", "banknote")
JOB_INTERVIEW_TOKENS = ("job interview", "interviewing", "entrevista", "handshake")
PHOTO_GEAR_TOKENS = ("camera", "walsh 1940", "patent art", "photographic", "equipamento fotográfico", "lens")
GENERIC_CODE_TOKENS = ("programming code", "software developer", "code on computer", "código", "syntax")


def extract_narration_action_profile(
    narration_excerpt: str,
    historical_period: str = "",
) -> Dict[str, Any]:
    """Extrai entidade, ação, objeto, ambiente, período histórico e contexto narrativo."""
    narr = (narration_excerpt or "").lower()
    entity = "pessoa"
    action = "contextualizar"
    obj = "documento"
    environment = "institucional"
    context = "documentario"

    if any(k in narr for k in ("empréstimo negado", "negativa de crédito", "loan denied", "crédito negado")):
        entity, action, obj, environment, context = (
            "solicitante", "receber negativa automatizada", "interface de crédito", "digital", "hook_credito"
        )
    elif any(k in narr for k in ("currículo", "vaga de emprego", "filtrada", "resume")):
        entity, action, obj, environment, context = (
            "sistema de recrutamento", "filtrar candidatos automaticamente", "lista de currículos", "interface_rh", "hook_emprego"
        )
    elif "technocracy inc" in narr or "howard scott" in narr or "hubbert" in narr:
        entity, action, obj, environment, context = (
            "engenheiros e economistas", "propor contabilidade energética", "arquivo histórico", "anos 1930", "historia_technocracy"
        )
    elif any(k in narr for k in ("birôs de crédito", "classificar pessoas", "modelos opacos", "score")):
        entity, action, obj, environment, context = (
            "sistema privado", "classificar cidadãos por score", "painel de risco/decisão", "corporativo", "comparacao_atual"
        )

    return {
        "entity": entity,
        "action": action,
        "object": obj,
        "environment": environment,
        "historical_period": historical_period or "Contemporâneo",
        "narrative_context": context,
    }


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def validate_asset_for_scene(
    *,
    scene_id: str,
    asset_path: Path,
    asset_description: str,
    narration_excerpt: str,
    historical_period: str,
    seen_hashes: Set[str],
) -> Tuple[bool, Dict[str, Any]]:
    """Valida um ativo real contra anacronismos, irrelevância e duplicação."""
    desc_low = (asset_description or "").lower()
    narr_low = (narration_excerpt or "").lower()
    period_low = (historical_period or "").lower()

    sha = file_sha256(asset_path) if asset_path.exists() else ""
    if sha and sha in seen_hashes:
        return False, {
            "scene_id": scene_id,
            "approved": False,
            "reason": "duplicate_asset_hash",
            "sha256": sha,
        }

    if "1930" in period_low or "depress" in narr_low or "technocracy" in narr_low:
        for tok in MODERN_CAR_TOKENS:
            if tok in desc_low and tok not in narr_low:
                return False, {
                    "scene_id": scene_id,
                    "approved": False,
                    "reason": f"anachronism_modern_vehicle:{tok}",
                    "sha256": sha,
                }

    for tok in SOCIAL_APP_TOKENS:
        if tok in desc_low and tok not in narr_low:
            return False, {
                "scene_id": scene_id,
                "approved": False,
                "reason": f"irrelevant_social_app:{tok}",
                "sha256": sha,
            }

    # P0.19.5: Rejeição semântica baseada na ação narrada (não apenas palavras-chave)
    profile = extract_narration_action_profile(narration_excerpt, historical_period)
    ctx = profile["narrative_context"]

    if ctx == "hook_credito":
        for tok in CREDIT_CARD_TOKENS:
            if tok in desc_low:
                return False, {
                    "scene_id": scene_id,
                    "approved": False,
                    "reason": f"action_mismatch_credit_card_for_loan_denial:{tok}",
                    "sha256": sha,
                    "action_profile": profile,
                }

    if ctx == "hook_emprego":
        for tok in JOB_INTERVIEW_TOKENS:
            if tok in desc_low:
                return False, {
                    "scene_id": scene_id,
                    "approved": False,
                    "reason": f"action_mismatch_interview_for_automated_filter:{tok}",
                    "sha256": sha,
                    "action_profile": profile,
                }

    if ctx == "historia_technocracy":
        for tok in PHOTO_GEAR_TOKENS:
            if tok in desc_low:
                return False, {
                    "scene_id": scene_id,
                    "approved": False,
                    "reason": f"action_mismatch_generic_gear_for_technocracy:{tok}",
                    "sha256": sha,
                    "action_profile": profile,
                }

    if ctx == "comparacao_atual":
        for tok in GENERIC_CODE_TOKENS:
            if tok in desc_low:
                return False, {
                    "scene_id": scene_id,
                    "approved": False,
                    "reason": f"action_mismatch_generic_code_for_scoring:{tok}",
                    "sha256": sha,
                    "action_profile": profile,
                }

    if sha:
        seen_hashes.add(sha)

    return True, {
        "scene_id": scene_id,
        "approved": True,
        "reason": "verified",
        "sha256": sha,
        "action_profile": profile,
        "historical_context_verified": True,
        "asset_visual_identity_verified": True,
    }


# ---------------------------------------------------------------------------
# Sprint P0.19.6 — Integridade visual e histórica
# Validação semântica do CONTEÚDO REAL do frame (não descrição/keyword),
# regras de anacronismo por período e evidência de ação narrada.
# O classificador de visão é injetado (callable) para não acoplar o validador
# a um provedor: recebe (frame_path, contexto) e devolve dict com
# {"labels": [...], "periodo_estimado": str, "confianca": float}.
# Sem classificador, NUNCA aprova como histórico comprovado (fail-closed):
# veredito "ilustrativo" (exige selo) ou "rejeitado".
# ---------------------------------------------------------------------------
import re as _re
import subprocess as _subprocess
import tempfile as _tempfile
from typing import Callable, Iterable, List, Optional, Sequence

# Elemento visual -> ano aproximado em que passa a ser plausível em cena.
ANACHRONISM_INTRODUCTION_YEAR = {
    "wind turbine": 1980, "turbina eólica": 1980, "turbina eolica": 1980,
    "solar panel": 1970, "painel solar": 1970,
    "smartphone": 2007, "iphone": 2007, "celular moderno": 2007,
    "led screen": 2000, "tela led": 2000, "flat screen": 2000,
    "tesla": 2008, "electric car modern": 2010, "carro elétrico moderno": 2010,
    "modern car": 1990, "carro moderno": 1990, "suv": 1990,
    "laptop": 1990, "notebook": 1990, "computer screen": 1985,
    "credit card terminal": 1990, "maquininha": 1990,
    "modern skyscraper glass": 1970, "arranha-céu de vidro moderno": 1970,
    "cctv camera": 1990, "câmera de segurança": 1990,
    "drone": 2010, "qr code": 2010,
}

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
VIDEO_SUFFIXES = {".mp4", ".mov", ".mkv", ".webm", ".avi"}


def parse_period_end_year(historical_period: str) -> Optional[int]:
    """Extrai o ano final do período narrado ('anos 1930' -> 1939)."""
    text = (historical_period or "").lower()
    if any(k in text for k in ("contempor", "atual", "presente", "hoje")):
        return None
    years = [int(y) for y in _re.findall(r"\b(1[5-9]\d{2}|20\d{2})\b", text)]
    if not years:
        return None
    year = max(years)
    # "anos 1930" / "década de 1930" cobre a década inteira.
    if _re.search(r"(anos|década|decada)\s+(de\s+)?" + str(year), text) and year % 10 == 0:
        return year + 9
    return year


def detect_anachronisms(labels: Iterable[str], historical_period: str) -> List[Dict[str, Any]]:
    """Cruza elementos detectados no frame com o período narrado."""
    end_year = parse_period_end_year(historical_period)
    if end_year is None:
        return []
    found: List[Dict[str, Any]] = []
    for label in labels or []:
        low = str(label).lower()
        for token, intro_year in ANACHRONISM_INTRODUCTION_YEAR.items():
            if token in low and intro_year > end_year:
                found.append({
                    "elemento": token, "label": str(label),
                    "ano_introducao": intro_year, "periodo_fim": end_year,
                })
    return found


def sample_asset_frames(asset_path: Path, out_dir: Optional[Path] = None,
                        max_frames: int = 3) -> List[Path]:
    """Amostra frames reais do ativo (imagem = ela mesma; vídeo = ffmpeg)."""
    suffix = asset_path.suffix.lower()
    if suffix in IMAGE_SUFFIXES:
        return [asset_path] if asset_path.exists() else []
    if suffix not in VIDEO_SUFFIXES or not asset_path.exists():
        return []
    target = out_dir or Path(_tempfile.mkdtemp(prefix="dcf_frames_"))
    target.mkdir(parents=True, exist_ok=True)
    frames: List[Path] = []
    for idx, frac in enumerate((0.1, 0.5, 0.9)[:max_frames]):
        out = target / f"{asset_path.stem}_frame{idx}.jpg"
        # duration via ffprobe para posicionar a amostra
        probe = _subprocess.run(
            ["ffprobe", "-v", "quiet", "-show_entries", "format=duration",
             "-of", "csv=p=0", str(asset_path)],
            capture_output=True, text=True, check=False)
        try:
            duration = float(probe.stdout.strip())
        except (TypeError, ValueError):
            duration = 0.0
        ts = max(0.0, duration * frac)
        proc = _subprocess.run(
            ["ffmpeg", "-y", "-v", "quiet", "-ss", f"{ts:.2f}", "-i", str(asset_path),
             "-frames:v", "1", "-q:v", "3", str(out)],
            capture_output=True, text=True, check=False)
        if proc.returncode == 0 and out.exists():
            frames.append(out)
    return frames


def score_action_match(action_profile: Dict[str, Any],
                       frame_labels: Iterable[str]) -> Dict[str, Any]:
    """Exige evidência visual da AÇÃO narrada, não só do tema/objeto."""
    labels_text = " ".join(str(l).lower() for l in (frame_labels or []))
    action = str(action_profile.get("action", "")).lower()
    obj = str(action_profile.get("object", "")).lower()
    stop = {"de", "da", "do", "e", "a", "o", "em", "por", "para", "com"}
    action_tokens = [t for t in _re.findall(r"[a-zà-ÿ]{4,}", action) if t not in stop]
    object_tokens = [t for t in _re.findall(r"[a-zà-ÿ]{4,}", obj) if t not in stop]
    action_hits = [t for t in action_tokens if t in labels_text]
    object_hits = [t for t in object_tokens if t in labels_text]
    # Sem token de ação no frame, tema/objeto sozinho não aprova (genérico).
    score = 0.0
    if action_tokens:
        score += 70.0 * len(action_hits) / len(action_tokens)
    if object_tokens:
        score += 30.0 * len(object_hits) / len(object_tokens)
    return {
        "score": round(score, 1), "action_hits": action_hits,
        "object_hits": object_hits,
        "action_evidence": bool(action_hits),
    }


def validate_asset_frames_semantic(
    *,
    scene_id: str,
    asset_path: Path,
    narration_excerpt: str,
    historical_period: str,
    frame_classifier: Optional[Callable[[Path, Dict[str, Any]], Dict[str, Any]]] = None,
    allow_illustrative: bool = False,
    min_action_score: float = 40.0,
    min_confidence: float = 0.5,
    frames_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """P0.19.6: veredito por conteúdo real do frame.

    Retorna periodo_estimado, anacronismos[], confianca e veredito
    (aprovado | ilustrativo | rejeitado) com evidência por frame.
    """
    profile = extract_narration_action_profile(narration_excerpt, historical_period)
    frames = sample_asset_frames(asset_path, frames_dir)
    base: Dict[str, Any] = {
        "scene_id": scene_id, "asset_path": str(asset_path),
        "action_profile": profile, "frames": [str(f) for f in frames],
        "periodo_estimado": None, "anacronismos": [], "confianca": 0.0,
    }
    if not frames:
        return {**base, "veredito": "rejeitado", "approved": False,
                "reason": "sem_frame_amostravel_do_ativo"}
    if frame_classifier is None:
        # Fail-closed: descrição/keyword não comprova época nem ação.
        veredito = "ilustrativo" if allow_illustrative else "rejeitado"
        return {**base, "veredito": veredito, "approved": veredito == "ilustrativo",
                "requires_illustrative_label": veredito == "ilustrativo",
                "reason": "sem_classificador_visual_conteudo_nao_comprovado"}

    evidence: List[Dict[str, Any]] = []
    all_labels: List[str] = []
    confidences: List[float] = []
    periodos: List[str] = []
    for frame in frames:
        result = frame_classifier(frame, {
            "scene_id": scene_id, "narration_excerpt": narration_excerpt,
            "historical_period": historical_period, "action_profile": profile,
        }) or {}
        labels = [str(l) for l in result.get("labels", [])]
        all_labels.extend(labels)
        confidences.append(float(result.get("confianca", result.get("confidence", 0.0)) or 0.0))
        if result.get("periodo_estimado"):
            periodos.append(str(result["periodo_estimado"]))
        evidence.append({"frame": str(frame), "labels": labels,
                         "periodo_estimado": result.get("periodo_estimado"),
                         "confianca": confidences[-1]})
    confianca = round(min(confidences) if confidences else 0.0, 3)
    anacronismos = detect_anachronisms(all_labels, historical_period)
    action = score_action_match(profile, all_labels)
    base.update({"periodo_estimado": periodos[0] if periodos else None,
                 "anacronismos": anacronismos, "confianca": confianca,
                 "action_match": action, "evidence": evidence})
    if anacronismos:
        return {**base, "veredito": "rejeitado", "approved": False,
                "reason": "anacronismo_detectado_no_frame"}
    if confianca < min_confidence:
        veredito = "ilustrativo" if allow_illustrative else "rejeitado"
        return {**base, "veredito": veredito, "approved": veredito == "ilustrativo",
                "requires_illustrative_label": veredito == "ilustrativo",
                "reason": "confianca_visual_insuficiente"}
    if not action["action_evidence"] or action["score"] < min_action_score:
        return {**base, "veredito": "rejeitado", "approved": False,
                "reason": "sem_evidencia_visual_da_acao_narrada"}
    return {**base, "veredito": "aprovado", "approved": True, "reason": "verified_frame_content"}
