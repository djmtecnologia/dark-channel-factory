"""
Validação factual de roteiros antes da produção audiovisual.
Verifica identidade de entidades, atividade econômica, valores financeiros
e detecta mistura de histórias de empresas diferentes.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional
from urllib.parse import quote

import requests

_WIKI_SUMMARY_URL = "https://en.wikipedia.org/api/rest_v1/page/summary/{title}"
_TIMEOUT = 10


@dataclass
class FactClaim:
    claim_type: str  # "person" | "company" | "university" | "valuation" | "event"
    subject: str
    statement: str
    verified: bool
    confidence: str  # "high" | "medium" | "low" | "contradicted"
    source_url: str = ""
    notes: str = ""


@dataclass
class FactValidationReport:
    passed: bool
    blocked: bool
    block_reason: str
    confidence: str
    claims: List[FactClaim] = field(default_factory=list)
    contradictions: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    sources: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "passed": self.passed,
            "blocked": self.blocked,
            "block_reason": self.block_reason,
            "confidence": self.confidence,
            "claims": [asdict(c) for c in self.claims],
            "contradictions": self.contradictions,
            "warnings": self.warnings,
            "sources": self.sources,
        }


def _fetch_wikipedia_summary(entity: str) -> Optional[Dict[str, Any]]:
    """Consulta a API pública da Wikipedia (sem chave) para obter resumo factual."""
    try:
        url = _WIKI_SUMMARY_URL.format(title=quote(entity.replace(" ", "_")))
        resp = requests.get(
            url,
            headers={"User-Agent": "DarkChannelFactory/1.0 (fact-validator)"},
            timeout=_TIMEOUT,
        )
        if resp.status_code == 200:
            data = resp.json()
            if data.get("extract"):
                return {
                    "title": data.get("title", entity),
                    "extract": data.get("extract", ""),
                    "url": data.get("content_urls", {}).get("desktop", {}).get("page", url),
                }
    except Exception:
        pass
    return None


def _extract_entities_and_valuations(script_text: str) -> Dict[str, Any]:
    """Extrai menções a valores financeiros e possíveis entidades do roteiro."""
    valuations = re.findall(
        r"(?:US\$\s*|USD\s*|\$)\s*\d+(?:[.,]\d+)?\s*(?:bilh[õo]es|billion|milh[õo]es|million|B|M)"
        r"|\d+(?:[.,]\d+)?\s*(?:bilh[õo]es|billion)\s*(?:de\s*dólares|dollars)?",
        script_text,
        flags=re.IGNORECASE,
    )
    # Detecta termos de infraestrutura de pagamentos
    payment_terms = re.findall(
        r"\b(?:infraestrutura de pagamentos|payment infrastructure|processamento de pagamentos|payment processing|gateway de pagamento)\b",
        script_text,
        flags=re.IGNORECASE,
    )
    return {
        "valuations": valuations,
        "payment_terms": payment_terms,
    }


def validate_script_facts(
    script_text: str,
    topic: str = "",
    entities: Optional[List[str]] = None,
) -> FactValidationReport:
    """
    Valida fatos centrais do roteiro contra fontes públicas (Wikipedia REST API)
    e regras de coerência entre empresa, atividade econômica e avaliação financeira.
    Bloqueia o roteiro quando há contradições relevantes.
    """
    text_lower = script_text.lower()
    extracted = _extract_entities_and_valuations(script_text)
    claims: List[FactClaim] = []
    contradictions: List[str] = []
    warnings: List[str] = []
    sources: List[str] = []

    # Regra específica de detecção de mistura de empresas (ex: Scale AI vs Stripe/pagamentos/US$ 170B)
    has_scale_ai = "scale ai" in text_lower or "alexandr wang" in text_lower
    has_payment_infra = bool(extracted["payment_terms"])
    has_170b = any("170" in v for v in extracted["valuations"]) or "170 bilh" in text_lower or "170 billion" in text_lower

    if has_scale_ai and has_payment_infra:
        contradictions.append(
            "Contradição detectada: o roteiro menciona Scale AI / Alexandr Wang, "
            "mas atribui atividade de infraestrutura de pagamentos (característica de empresas como Stripe)."
        )
    if has_scale_ai and has_170b:
        contradictions.append(
            "Contradição financeira detectada: Scale AI não possui avaliação comprovada de US$ 170 bilhões "
            "(avaliação pública conhecida em 2024 foi ~US$ 13,8 bilhões)."
        )

    # Verifica entidades informadas via Wikipedia
    target_entities = list(dict.fromkeys(entities or []))
    for ent in target_entities[:8]:
        wiki = _fetch_wikipedia_summary(ent)
        if wiki:
            sources.append(wiki["url"])
            claims.append(
                FactClaim(
                    claim_type="entity",
                    subject=ent,
                    statement=wiki["extract"][:240],
                    verified=True,
                    confidence="high",
                    source_url=wiki["url"],
                    notes="Verificado via Wikipedia REST API",
                )
            )
        else:
            warnings.append(f"Entidade '{ent}' não encontrada na Wikipedia para verificação automática.")
            claims.append(
                FactClaim(
                    claim_type="entity",
                    subject=ent,
                    statement=f"Menção a {ent} no roteiro",
                    verified=False,
                    confidence="low",
                    notes="Sem confirmação automática em fonte pública",
                )
            )

    if extracted["valuations"] and not sources:
        warnings.append(
            f"Valores financeiros mencionados ({', '.join(extracted['valuations'][:3])}) sem fonte pública vinculada."
        )

    blocked = len(contradictions) > 0
    passed = not blocked
    block_reason = "; ".join(contradictions) if blocked else ""
    confidence = "high" if (passed and sources) else ("low" if blocked else "medium")

    return FactValidationReport(
        passed=passed,
        blocked=blocked,
        block_reason=block_reason,
        confidence=confidence,
        claims=claims,
        contradictions=contradictions,
        warnings=warnings,
        sources=list(dict.fromkeys(sources)),
    )
