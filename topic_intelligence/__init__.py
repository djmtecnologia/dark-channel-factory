"""
Topic Intelligence Engine — Dark Channel Factory (DCF)
Seleção autônoma de temas baseada em YouTube Viral Score + Google Trends.
"""
from topic_intelligence.models import (
    ChannelEditorialProfile,
    ConfidenceLevel,
    GoogleTrendsEvidence,
    OpportunityClassification,
    ScriptBrief,
    SourceStatus,
    TopicCandidateReport,
    TopicCluster,
    TopicScoreBreakdown,
    TopicSelectionReport,
    TrendTrajectory,
    YouTubeVideoRecord,
)
from topic_intelligence.engine import TopicIntelligenceEngine
from topic_intelligence.history_store import TopicHistoryStore

__all__ = [
    "ChannelEditorialProfile",
    "ConfidenceLevel",
    "GoogleTrendsEvidence",
    "OpportunityClassification",
    "ScriptBrief",
    "SourceStatus",
    "TopicCandidateReport",
    "TopicCluster",
    "TopicHistoryStore",
    "TopicIntelligenceEngine",
    "TopicScoreBreakdown",
    "TopicSelectionReport",
    "TrendTrajectory",
    "YouTubeVideoRecord",
]
