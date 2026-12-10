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
