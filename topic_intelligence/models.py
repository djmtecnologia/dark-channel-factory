"""Modelos de dados do Topic Intelligence Engine."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional


class OpportunityClassification(str, Enum):
    EXCEPTIONAL = "oportunidade excepcional"
    VERY_HIGH = "oportunidade muito alta"
    GOOD = "oportunidade boa"
    MODERATE = "oportunidade moderada"
    LOW = "não priorizar"


class TrendTrajectory(str, Enum):
    EMERGING = "tendência emergente"
    ACCELERATING = "em aceleração"
    SUSTAINED = "interesse sustentado"
    SEASONAL = "sazonal"
    DECLINING = "em declínio"
    UNKNOWN = "indisponível"


class ConfidenceLevel(str, Enum):
    HIGH = "alta"
    MEDIUM = "média"
    LOW = "baixa"


@dataclass
class ChannelEditorialProfile:
    """Perfil editorial do canal — totalmente independente de nicho."""
    channel_id: str
    channel_name: str
    primary_niche: str
    sub_niches: List[str] = field(default_factory=list)
    target_audience: str = "Público geral"
    language: str = "pt-BR"
    country: str = "BR"
    age_range: Optional[str] = None
    editorial_style: str = "informativo e envolvente"
    content_formats: List[str] = field(default_factory=lambda: ["long_form", "shorts"])
    forbidden_topics: List[str] = field(default_factory=list)
    published_videos_history: List[Dict[str, Any]] = field(default_factory=list)
    produced_topics: List[str] = field(default_factory=list)

    @property
    def search_keywords(self) -> List[str]:
        """Gera palavras-chave de busca a partir do nicho e subnichos."""
        kws = [self.primary_niche.strip()]
        for sub in self.sub_niches:
            s = sub.strip()
            if s and s.lower() not in [k.lower() for k in kws]:
                kws.append(s)
        return kws


@dataclass
class SourceStatus:
    """Transparência sobre disponibilidade de cada fonte de dados."""
    source_name: str
    available: bool
    reason: str = "ok"
    last_valid_collection: Optional[str] = None
    required_credentials: List[str] = field(default_factory=list)
    status_code: str = "AVAILABLE"


@dataclass
class YouTubeVideoRecord:
    """Registro padronizado de vídeo coletado do YouTube."""
    video_id: str
    channel_id: str
    channel_title: str
    title: str
    published_at: datetime
    views: int
    likes: Optional[int] = None
    comments: Optional[int] = None
    duration_seconds: Optional[int] = None
    identified_niche: str = ""
    main_topic: str = ""
    url: str = ""
    collected_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    channel_avg_views: Optional[float] = None
    is_evergreen: bool = False

    def __post_init__(self) -> None:
        if not self.url and self.video_id:
            self.url = f"https://www.youtube.com/watch?v={self.video_id}"


@dataclass
class GoogleTrendsEvidence:
    """Evidências coletadas do Google Trends (índice relativo 0-100, não volume absoluto)."""
    query: str
    country: str
    language: str
    collected_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    interest_7d: Optional[float] = None
    interest_30d: Optional[float] = None
    interest_90d: Optional[float] = None
    interest_12m: Optional[float] = None
    growth_pct: Optional[float] = None
    geo_relevance: Optional[float] = None
    seasonality_score: Optional[float] = None
    related_queries: List[str] = field(default_factory=list)
    rising_queries: List[str] = field(default_factory=list)
    trajectory: TrendTrajectory = TrendTrajectory.UNKNOWN
    unavailable_metrics: List[str] = field(default_factory=list)
    raw_series: List[Dict[str, Any]] = field(default_factory=list)
    metric_origins: Dict[str, str] = field(default_factory=dict)


@dataclass
class TopicScoreBreakdown:
    """Detalhamento dos scores YouTube (0-100), Google Trends (0-100) e Final (0-100)."""
    youtube_viral_score: float
    youtube_velocity_score: float
    youtube_engagement_score: float
    youtube_relative_perf_score: float
    youtube_recency_score: float

    google_trends_score: float
    trends_growth_score: float
    trends_sustained_score: float
    trends_geo_score: float
    trends_seasonality_score: float

    final_topic_score: float
    classification: OpportunityClassification


@dataclass
class TopicCluster:
    """Agrupamento de vídeos que tratam do mesmo assunto central."""
    central_topic: str
    editorial_angle: str
    main_question: str
    content_gap: str
    differentiation_potential: str
    videos: List[YouTubeVideoRecord] = field(default_factory=list)
    trends_evidence: Optional[GoogleTrendsEvidence] = None


@dataclass
class TopicCandidateReport:
    """Candidato ranqueado no Top 5."""
    rank: int
    topic: str
    editorial_angle: str
    scores: TopicScoreBreakdown
    youtube_evidences: List[str]
    trends_evidences: List[str]
    justification: str


@dataclass
class ScriptBrief:
    """Pacote entregue ao roteirista após seleção autônoma."""
    chosen_topic: str
    final_score: float
    youtube_score: float
    trends_score: Optional[float]
    reference_videos: List[Dict[str, Any]]
    trends_evidences: Dict[str, Any]
    target_audience: str
    recommended_angle: str
    differentiation: str
    content_objective: str
    mandatory_elements: List[str] = field(
        default_factory=lambda: [
            "Hook forte",
            "Progressão narrativa",
            "Open loops",
            "Microhooks",
            "Retenção",
            "Conclusão com payoff",
            "CTA universal obrigatório",
        ]
    )


@dataclass
class TopicSelectionReport:
    """Relatório completo da seleção autônoma de tema."""
    channel_name: str
    niche: str
    chosen_topic: Optional[str]
    youtube_score: Optional[float]
    google_trends_score: Optional[float]
    final_topic_score: Optional[float]
    classification: Optional[str]
    youtube_evidences: List[Dict[str, Any]]
    trends_evidences: Dict[str, Any]
    editorial_angle: str
    justification: str
    research_timestamp: str
    confidence: ConfidenceLevel
    top_5_ranking: List[TopicCandidateReport] = field(default_factory=list)
    source_statuses: List[SourceStatus] = field(default_factory=list)
    script_brief: Optional[ScriptBrief] = None
    blocked_reason: Optional[str] = None
    selection_mode: str = "FULL"
    selection_label: str = ""
    youtube_status: str = "UNKNOWN"
    google_trends_status: str = "UNKNOWN"
    candidates_found: int = 0
    candidates_blocked_by_history: int = 0
    sources_used: List[str] = field(default_factory=list)
    is_provisional: bool = False
