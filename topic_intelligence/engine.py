"""Topic Intelligence Engine — Orquestrador de seleção autônoma de temas."""
from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
import os
from typing import Any, Dict, List, Optional

from topic_intelligence.clustering import cluster_videos_by_topic, semantic_similarity
from topic_intelligence.history_store import TopicHistoryStore
from topic_intelligence.models import (
    ChannelEditorialProfile,
    ConfidenceLevel,
    GoogleTrendsEvidence,
    ScriptBrief,
    SourceStatus,
    TopicCandidateReport,
    TopicCluster,
    TopicScoreBreakdown,
    TopicSelectionReport,
)
from topic_intelligence.scoring import build_score_breakdown
from topic_intelligence.trends_client import GoogleTrendsClient
from topic_intelligence.youtube_client import YouTubeResearchClient


class TopicIntelligenceEngine:
    """
    Mecanismo editorial autônomo do Dark Channel Factory.
    Independente de nicho; transparente quando fontes/credenciais estão indisponíveis.
    """

    def __init__(
        self,
        youtube_client: Optional[YouTubeResearchClient] = None,
        trends_client: Optional[GoogleTrendsClient] = None,
        history_store: Optional[TopicHistoryStore] = None,
    ) -> None:
        self.youtube_client = youtube_client or YouTubeResearchClient()
        self.trends_client = trends_client or GoogleTrendsClient()
        self.history_store = history_store

    def _is_forbidden(self, topic: str, profile: ChannelEditorialProfile) -> bool:
        topic_lower = topic.lower()
        for forbidden in profile.forbidden_topics:
            f = forbidden.strip().lower()
            if not f:
                continue
            if f in topic_lower or semantic_similarity(topic, f) >= 0.5:
                return True
        return False

    def _compute_confidence(
        self,
        yt_status: SourceStatus,
        tr_status: SourceStatus,
        video_count: int,
    ) -> ConfidenceLevel:
        if yt_status.available and tr_status.available and video_count >= 2:
            return ConfidenceLevel.HIGH
        if yt_status.available or tr_status.available:
            return ConfidenceLevel.MEDIUM
        return ConfidenceLevel.LOW

    def select_best_topic(
        self,
        profile: ChannelEditorialProfile,
        reference_time: Optional[datetime] = None,
        allow_revisit_on_new_trend: bool = False,
        persist_selection: bool = True,
        allow_degraded_mode: Optional[bool] = None,
    ) -> TopicSelectionReport:
        now = reference_time or datetime.now(timezone.utc)
        if allow_degraded_mode is None:
            allow_degraded_mode = os.getenv("TOPIC_ALLOW_DEGRADED_MODE", "false").strip().lower() in {
                "1", "true", "yes", "on"
            }
        videos, yt_status = self.youtube_client.search_niche_videos(profile)

        if not yt_status.available or not videos:
            tr_status = self.trends_client.check_availability()
            reason = (
                yt_status.reason
                if not yt_status.available
                else "Nenhum vídeo válido retornado pela pesquisa do YouTube."
            )
            return TopicSelectionReport(
                channel_name=profile.channel_name,
                niche=profile.primary_niche,
                chosen_topic=None,
                youtube_score=None,
                google_trends_score=None,
                final_topic_score=None,
                classification=None,
                youtube_evidences=[],
                trends_evidences={},
                editorial_angle="",
                justification=(
                    "Seleção autônoma não executada: fonte de dados indisponível ou sem dados atuais. "
                    f"Motivo: {reason}"
                ),
                research_timestamp=now.isoformat(),
                confidence=ConfidenceLevel.LOW,
                top_5_ranking=[],
                source_statuses=[yt_status, tr_status],
                script_brief=None,
                blocked_reason=reason,
                selection_mode="BLOCKED",
                youtube_status=getattr(yt_status, "status_code", "UNAVAILABLE") or "UNAVAILABLE",
                google_trends_status=getattr(tr_status, "status_code", "UNKNOWN") or "UNKNOWN",
            )

        clusters = cluster_videos_by_topic(videos, profile)
        candidates_found = len(clusters)
        candidates_blocked_by_history = 0
        scored_candidates: List[tuple[TopicCluster, TopicScoreBreakdown, Optional[GoogleTrendsEvidence], SourceStatus]] = []

        last_tr_status = self.trends_client.check_availability()
        for cluster in clusters:
            if self._is_forbidden(cluster.central_topic, profile):
                continue

            trends_ev, tr_status = self.trends_client.fetch_topic_trends(
                cluster.central_topic, profile
            )
            last_tr_status = tr_status
            cluster.trends_evidence = trends_ev

            breakdown = build_score_breakdown(cluster.videos, trends_ev, reference_time=now)

            if self.history_store is not None and self.history_store.is_duplicate_topic(
                channel_id=profile.channel_id,
                candidate_topic=cluster.central_topic,
                candidate_angle=cluster.editorial_angle,
                extra_produced_topics=profile.produced_topics,
                allow_revisit_on_new_trend=allow_revisit_on_new_trend,
                current_final_score=breakdown.final_topic_score,
            ):
                candidates_blocked_by_history += 1
                continue

            scored_candidates.append((cluster, breakdown, trends_ev, tr_status))

            if getattr(tr_status, "status_code", "") == "RATE_LIMITED":
                break

        if not scored_candidates:
            return TopicSelectionReport(
                channel_name=profile.channel_name,
                niche=profile.primary_niche,
                chosen_topic=None,
                youtube_score=None,
                google_trends_score=None,
                final_topic_score=None,
                classification=None,
                youtube_evidences=[],
                trends_evidences={},
                editorial_angle="",
                justification="Todos os temas encontrados foram filtrados (proibidos ou já produzidos no histórico).",
                research_timestamp=now.isoformat(),
                confidence=ConfidenceLevel.LOW,
                top_5_ranking=[],
                source_statuses=[yt_status, last_tr_status],
                script_brief=None,
                blocked_reason="NO_FRESH_CANDIDATE",
                selection_mode="BLOCKED",
                youtube_status="AVAILABLE",
                google_trends_status=getattr(last_tr_status, "status_code", "UNKNOWN") or "UNKNOWN",
                candidates_found=candidates_found,
                candidates_blocked_by_history=candidates_blocked_by_history,
            )

        # Seleção oficial exige dados válidos das duas fontes (YouTube Data API + Google Trends)
        valid_both = [item for item in scored_candidates if item[2] is not None and item[3].available]
        if not valid_both:
            non_avail = [
                item[3] for item in scored_candidates
                if not item[3].available or getattr(item[3], "status_code", "") in ("RATE_LIMITED", "UNAVAILABLE", "ERROR")
            ]
            rate_limited = [st for st in non_avail if getattr(st, "status_code", "") == "RATE_LIMITED"]
            effective_tr_status = rate_limited[0] if rate_limited else (non_avail[-1] if non_avail else last_tr_status)
            tr_code = getattr(effective_tr_status, "status_code", "UNAVAILABLE") or "UNAVAILABLE"
            if tr_code == "AVAILABLE":
                tr_code = "UNAVAILABLE"
            reason = (
                effective_tr_status.reason
                if not effective_tr_status.available
                else "Google Trends não retornou dados válidos."
            )
            if not allow_degraded_mode:
                preliminary_yt = [
                    {
                        "topic": cl.central_topic,
                        "youtube_viral_score": br.youtube_viral_score,
                        "video_count": len(cl.videos),
                        "preliminary_only": True,
                    }
                    for cl, br, _, _ in scored_candidates[:5]
                ]
                return TopicSelectionReport(
                    channel_name=profile.channel_name,
                    niche=profile.primary_niche,
                    chosen_topic=None,
                    youtube_score=None,
                    google_trends_score=None,
                    final_topic_score=None,
                    classification=None,
                    youtube_evidences=[],
                    trends_evidences={
                        "status": tr_code,
                        "reason": reason,
                        "preliminary_youtube_candidates": preliminary_yt,
                    },
                    editorial_angle="",
                    justification=(
                        "Seleção oficial bloqueada: Google Trends indisponível ou sem dados válidos. "
                        f"Motivo: {reason}"
                    ),
                    research_timestamp=now.isoformat(),
                    confidence=ConfidenceLevel.LOW,
                    top_5_ranking=[],
                    source_statuses=[yt_status, last_tr_status],
                    script_brief=None,
                    blocked_reason=reason,
                    selection_mode="BLOCKED",
                    youtube_status="AVAILABLE",
                    google_trends_status=tr_code,
                    candidates_found=candidates_found,
                    candidates_blocked_by_history=candidates_blocked_by_history,
                )

            # Modo DEGRADED (PROVISIONAL_YOUTUBE_ONLY): ranqueia apenas pelos sinais do YouTube
            scored_candidates.sort(key=lambda item: item[1].youtube_viral_score, reverse=True)
            winner_cluster, winner_score, _, _ = scored_candidates[0]
            yt_ref_dicts = [
                {
                    "video_id": v.video_id,
                    "title": v.title,
                    "channel": v.channel_title,
                    "views": v.views,
                    "likes": v.likes,
                    "comments": v.comments,
                    "url": v.url,
                    "published_at": v.published_at.isoformat(),
                }
                for v in winner_cluster.videos
            ]
            trends_evidences = {"status": tr_code, "reason": reason, "provisional": True}
            brief = ScriptBrief(
                chosen_topic=winner_cluster.central_topic,
                final_score=winner_score.youtube_viral_score,
                youtube_score=winner_score.youtube_viral_score,
                trends_score=None,
                reference_videos=yt_ref_dicts,
                trends_evidences=trends_evidences,
                target_audience=profile.target_audience,
                recommended_angle=winner_cluster.editorial_angle,
                differentiation=winner_cluster.differentiation_potential,
                content_objective=(
                    f"Explicar '{winner_cluster.central_topic}' com profundidade original "
                    f"para {profile.target_audience}, respondendo: {winner_cluster.main_question}"
                ),
            )
            if self.history_store is not None and persist_selection:
                self.history_store.record_topic(
                    channel_id=profile.channel_id,
                    topic=winner_cluster.central_topic,
                    editorial_angle=winner_cluster.editorial_angle,
                    youtube_score=winner_score.youtube_viral_score,
                    trends_score=None,
                    final_score=winner_score.youtube_viral_score,
                    reference_videos=yt_ref_dicts,
                    trends_data=trends_evidences,
                    status="provisional_youtube_only",
                    selected=True,
                    produced=False,
                )
            return TopicSelectionReport(
                channel_name=profile.channel_name,
                niche=profile.primary_niche,
                chosen_topic=winner_cluster.central_topic,
                youtube_score=winner_score.youtube_viral_score,
                google_trends_score=None,
                final_topic_score=winner_score.youtube_viral_score,
                classification=winner_score.classification.value,
                youtube_evidences=yt_ref_dicts,
                trends_evidences=trends_evidences,
                editorial_angle=winner_cluster.editorial_angle,
                justification=(
                    f"Seleção PROVISIONAL_YOUTUBE_ONLY (modo DEGRADED): Google Trends em {tr_code} ({reason}). "
                    f"Tema selecionado apenas com base no YouTube Viral Score={winner_score.youtube_viral_score}."
                ),
                research_timestamp=now.isoformat(),
                confidence=ConfidenceLevel.MEDIUM,
                top_5_ranking=[],
                source_statuses=[yt_status, effective_tr_status],
                script_brief=brief,
                blocked_reason=None,
                selection_mode="DEGRADED",
                selection_label="PROVISIONAL_YOUTUBE_ONLY",
                youtube_status="AVAILABLE",
                google_trends_status=tr_code,
                candidates_found=candidates_found,
                candidates_blocked_by_history=candidates_blocked_by_history,
                sources_used=["youtube"],
                is_provisional=True,
            )

        scored_candidates = valid_both
        scored_candidates.sort(key=lambda item: item[1].final_topic_score, reverse=True)

        top_5: List[TopicCandidateReport] = []
        for idx, (cl, br, tr_ev, _) in enumerate(scored_candidates[:5], start=1):
            yt_evs = [f"{v.title} ({v.views} views) - {v.url}" for v in cl.videos[:3]]
            tr_evs = (
                [
                    f"Trajetória: {tr_ev.trajectory.value}",
                    f"Crescimento: {tr_ev.growth_pct}%" if tr_ev.growth_pct is not None else "Crescimento: indisponível",
                ]
                if tr_ev
                else ["Google Trends indisponível"]
            )
            top_5.append(
                TopicCandidateReport(
                    rank=idx,
                    topic=cl.central_topic,
                    editorial_angle=cl.editorial_angle,
                    scores=br,
                    youtube_evidences=yt_evs,
                    trends_evidences=tr_evs,
                    justification=(
                        f"Final Score {br.final_topic_score} ({br.classification.value}): "
                        f"YouTube={br.youtube_viral_score}, Trends={br.google_trends_score}."
                    ),
                )
            )

        winner_cluster, winner_score, winner_trends, winner_tr_status = scored_candidates[0]
        yt_ref_dicts = [
            {
                "video_id": v.video_id,
                "title": v.title,
                "channel": v.channel_title,
                "views": v.views,
                "likes": v.likes,
                "comments": v.comments,
                "url": v.url,
                "published_at": v.published_at.isoformat(),
            }
            for v in winner_cluster.videos
        ]
        trends_dict: Dict[str, Any] = (
            {
                "query": winner_trends.query,
                "country": winner_trends.country,
                "language": winner_trends.language,
                "interest_7d": winner_trends.interest_7d,
                "interest_30d": winner_trends.interest_30d,
                "interest_90d": winner_trends.interest_90d,
                "interest_12m": winner_trends.interest_12m,
                "growth_pct": winner_trends.growth_pct,
                "trajectory": winner_trends.trajectory.value,
                "rising_queries": winner_trends.rising_queries,
                "related_queries": winner_trends.related_queries,
                "unavailable_metrics": winner_trends.unavailable_metrics,
            }
            if winner_trends
            else {"status": "unavailable", "reason": winner_tr_status.reason}
        )

        if self.history_store is not None and persist_selection:
            self.history_store.record_topic(
                channel_id=profile.channel_id,
                topic=winner_cluster.central_topic,
                editorial_angle=winner_cluster.editorial_angle,
                youtube_score=winner_score.youtube_viral_score,
                trends_score=winner_score.google_trends_score,
                final_score=winner_score.final_topic_score,
                reference_videos=yt_ref_dicts,
                trends_data=trends_dict,
                status="selected",
                selected=True,
                produced=False,
            )

        brief = ScriptBrief(
            chosen_topic=winner_cluster.central_topic,
            final_score=winner_score.final_topic_score,
            youtube_score=winner_score.youtube_viral_score,
            trends_score=winner_score.google_trends_score,
            reference_videos=yt_ref_dicts,
            trends_evidences=trends_dict,
            target_audience=profile.target_audience,
            recommended_angle=winner_cluster.editorial_angle,
            differentiation=winner_cluster.differentiation_potential,
            content_objective=(
                f"Explicar '{winner_cluster.central_topic}' com profundidade original "
                f"para {profile.target_audience}, respondendo: {winner_cluster.main_question}"
            ),
        )

        confidence = self._compute_confidence(yt_status, winner_tr_status, len(winner_cluster.videos))
        justification = (
            f"Tema '{winner_cluster.central_topic}' selecionado autonomamente com Final Score "
            f"{winner_score.final_topic_score}/100 ({winner_score.classification.value}). "
            f"YouTube Viral Score={winner_score.youtube_viral_score}, "
            f"Google Trends Score={winner_score.google_trends_score}."
        )

        return TopicSelectionReport(
            channel_name=profile.channel_name,
            niche=profile.primary_niche,
            chosen_topic=winner_cluster.central_topic,
            youtube_score=winner_score.youtube_viral_score,
            google_trends_score=winner_score.google_trends_score,
            final_topic_score=winner_score.final_topic_score,
            classification=winner_score.classification.value,
            youtube_evidences=yt_ref_dicts,
            trends_evidences=trends_dict,
            editorial_angle=winner_cluster.editorial_angle,
            justification=justification,
            research_timestamp=now.isoformat(),
            confidence=confidence,
            top_5_ranking=top_5,
            source_statuses=[yt_status, winner_tr_status],
            script_brief=brief,
            blocked_reason=None,
            selection_mode="FULL",
            selection_label="OFFICIAL_FULL",
            youtube_status="AVAILABLE",
            google_trends_status="AVAILABLE",
            candidates_found=candidates_found,
            candidates_blocked_by_history=candidates_blocked_by_history,
            sources_used=["youtube", "google_trends"],
            is_provisional=False,
        )
