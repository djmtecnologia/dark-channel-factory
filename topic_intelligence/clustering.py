"""Agrupamento semântico de vídeos em oportunidades temáticas."""
from __future__ import annotations

import re
import unicodedata
from typing import Dict, List, Set

from topic_intelligence.models import (
    ChannelEditorialProfile,
    TopicCluster,
    YouTubeVideoRecord,
)

_STOPWORDS: Set[str] = {
    "a", "o", "as", "os", "um", "uma", "de", "da", "do", "das", "dos", "em", "no", "na",
    "nos", "nas", "para", "por", "com", "como", "que", "e", "ou", "se", "ao", "aos",
    "the", "an", "and", "or", "of", "in", "on", "at", "to", "for", "with", "how", "why",
    "what", "is", "are", "was", "were", "be", "this", "that", "from", "by", "about",
    "el", "la", "los", "las", "un", "una", "del", "en", "por", "para", "con", "como",
}

_SYNONYMS: Dict[str, str] = {
    "ia": "inteligencia artificial",
    "ai": "artificial intelligence",
    "empregos": "trabalho",
    "emprego": "trabalho",
    "profissoes": "trabalho",
    "profissao": "trabalho",
    "mercado": "trabalho",
    "jobs": "work",
    "careers": "work",
}


def normalize_tokens(text: str) -> Set[str]:
    """Normaliza texto removendo acentos, pontuação e stopwords."""
    nfkd = unicodedata.normalize("NFKD", text.lower())
    ascii_text = "".join(c for c in nfkd if not unicodedata.combining(c))
    words = re.findall(r"[a-z0-9]+", ascii_text)
    tokens: Set[str] = set()
    for w in words:
        if len(w) <= 1 or w in _STOPWORDS:
            continue
        mapped = _SYNONYMS.get(w, w)
        for part in mapped.split():
            if part not in _STOPWORDS:
                tokens.add(part)
    return tokens


def lexical_jaccard_similarity(text_a: str, text_b: str) -> float:
    """Similaridade lexical Jaccard sobre tokens normalizados e sinônimos básicos (0.0 a 1.0).
    Nota: Não é similaridade semântica por embeddings.
    """
    ta = normalize_tokens(text_a)
    tb = normalize_tokens(text_b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def semantic_similarity(text_a: str, text_b: str) -> float:
    """Alias retrocompatível para lexical_jaccard_similarity (similaridade lexical Jaccard)."""
    return lexical_jaccard_similarity(text_a, text_b)


def cluster_videos_by_topic(
    videos: List[YouTubeVideoRecord],
    profile: ChannelEditorialProfile,
    similarity_threshold: float = 0.25,
) -> List[TopicCluster]:
    """Agrupa vídeos que tratam do mesmo assunto central em TopicClusters."""
    groups: List[List[YouTubeVideoRecord]] = []

    for video in videos:
        placed = False
        for group in groups:
            anchor = group[0]
            if semantic_similarity(video.title, anchor.title) >= similarity_threshold:
                group.append(video)
                placed = True
                break
        if not placed:
            groups.append([video])

    clusters: List[TopicCluster] = []
    for group in groups:
        top_video = max(group, key=lambda v: v.views)
        central_topic = top_video.title
        clusters.append(
            TopicCluster(
                central_topic=central_topic,
                editorial_angle=(
                    f"Análise aprofundada e prática sobre '{central_topic}' "
                    f"adaptada para {profile.target_audience} ({profile.editorial_style})"
                ),
                main_question=f"O que realmente está por trás de {central_topic} e qual o impacto real?",
                content_gap=(
                    "Os vídeos analisados focam no fenômeno geral; há espaço para "
                    "evidências concretas, exemplos práticos e implicações futuras."
                ),
                differentiation_potential=(
                    f"Abordagem original no estilo '{profile.editorial_style}' "
                    f"sem reproduzir títulos ou estruturas existentes."
                ),
                videos=group,
            )
        )
    return clusters
