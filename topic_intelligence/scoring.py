"""Cálculo de YouTube Viral Score, Google Trends Score e Final Topic Score (0-100)."""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import List, Optional, Tuple

from topic_intelligence.models import (
    GoogleTrendsEvidence,
    OpportunityClassification,
    TopicScoreBreakdown,
    TrendTrajectory,
    YouTubeVideoRecord,
)


def _clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


def classify_opportunity(score: float) -> OpportunityClassification:
    if score >= 90.0:
        return OpportunityClassification.EXCEPTIONAL
    if score >= 80.0:
        return OpportunityClassification.VERY_HIGH
    if score >= 70.0:
        return OpportunityClassification.GOOD
    if score >= 60.0:
        return OpportunityClassification.MODERATE
    return OpportunityClassification.LOW


def _video_age_hours(video: YouTubeVideoRecord, reference_time: datetime) -> float:
    pub = video.published_at
    if pub.tzinfo is None:
        pub = pub.replace(tzinfo=timezone.utc)
    ref = reference_time if reference_time.tzinfo else reference_time.replace(tzinfo=timezone.utc)
    return max(1.0, (ref - pub).total_seconds() / 3600.0)


def calculate_youtube_viral_score(
    videos: List[YouTubeVideoRecord],
    reference_time: Optional[datetime] = None,
) -> Tuple[float, float, float, float, float]:
    """
    Calcula YouTube Viral Score (0-100) e seus 4 sub-scores:
    - Velocidade de visualizações (30%)
    - Engajamento (25%) — curtidas/view e comentários/view tratados separadamente
    - Desempenho relativo vídeo/canal (25%)
    - Recência (20%) — sem penalizar evergreen com crescimento sustentado
    """
    if not videos:
        return 0.0, 0.0, 0.0, 0.0, 0.0

    ref = reference_time or datetime.now(timezone.utc)
    niche_median_vph = sorted(v.views / _video_age_hours(v, ref) for v in videos)[len(videos) // 2]
    niche_median_vph = max(1.0, niche_median_vph)

    vel_scores: List[float] = []
    eng_scores: List[float] = []
    rel_scores: List[float] = []
    rec_scores: List[float] = []

    for v in videos:
        age_h = _video_age_hours(v, ref)
        vph = v.views / age_h
        # Escala logarítmica para velocidade (1000 vph ~ 90 pts)
        vel = _clamp(math.log10(max(1.0, vph) + 1.0) / 3.3 * 100.0)
        vel_scores.append(vel)

        # Engajamento: comentários pesam mais que curtidas (não equivalentes)
        like_rate = (v.likes / v.views) if (v.likes is not None and v.views > 0) else 0.0
        comment_rate = (v.comments / v.views) if (v.comments is not None and v.views > 0) else 0.0
        like_component = _clamp((like_rate / 0.06) * 100.0)       # 6% likes/view = 100
        comment_component = _clamp((comment_rate / 0.008) * 100.0)  # 0.8% comments/view = 100
        if v.likes is None and v.comments is None:
            eng = 40.0  # Neutro quando métricas não estão disponíveis
        elif v.comments is None:
            eng = like_component
        elif v.likes is None:
            eng = comment_component
        else:
            eng = 0.45 * like_component + 0.55 * comment_component
        eng_scores.append(eng)

        # Desempenho relativo ao canal: exige baseline real (channel_avg_views >= 2 vídeos).
        # Nunca substitui silenciosamente pela mediana dos candidatos nem atribui nota neutra fictícia.
        if v.channel_avg_views is not None and v.channel_avg_views > 0:
            ratio = v.views / max(1.0, v.channel_avg_views)
            # ratio 1.0 -> 50 pts; ratio 3.0+ -> 100 pts
            rel = _clamp(50.0 * math.log2(max(0.25, ratio) + 1.0))
        else:
            rel = 0.0
        rel_scores.append(rel)

        # Recência: valoriza recentes sem penalizar evergreen em crescimento
        age_days = age_h / 24.0
        if age_days <= 3:
            rec = 100.0
        elif age_days <= 7:
            rec = 90.0
        elif age_days <= 14:
            rec = 78.0
        elif age_days <= 30:
            rec = 62.0
        elif v.is_evergreen and vph >= niche_median_vph:
            rec = 65.0
        else:
            rec = _clamp(60.0 * math.exp(-(age_days - 30.0) / 90.0), 10.0, 60.0)
        rec_scores.append(rec)

    avg_vel = sum(vel_scores) / len(vel_scores)
    avg_eng = sum(eng_scores) / len(eng_scores)
    avg_rel = sum(rel_scores) / len(rel_scores)
    avg_rec = sum(rec_scores) / len(rec_scores)

    total = _clamp(0.30 * avg_vel + 0.25 * avg_eng + 0.25 * avg_rel + 0.20 * avg_rec)
    return (
        round(total, 2),
        round(avg_vel, 2),
        round(avg_eng, 2),
        round(avg_rel, 2),
        round(avg_rec, 2),
    )


def calculate_google_trends_score(
    evidence: Optional[GoogleTrendsEvidence],
) -> Tuple[float, float, float, float, float]:
    """
    Calcula Google Trends Score (0-100):
    - Crescimento do interesse (50%)
    - Sustentação da tendência (25%)
    - Relevância geográfica (15%)
    - Sazonalidade e oportunidade (10%)
    """
    if evidence is None:
        return 0.0, 0.0, 0.0, 0.0, 0.0

    # 1. Crescimento do interesse (50%)
    growth = evidence.growth_pct if evidence.growth_pct is not None else 0.0
    if evidence.trajectory == TrendTrajectory.DECLINING:
        growth_score = _clamp(30.0 + growth * 0.5, 0.0, 35.0)
    else:
        # +100% growth -> 100 pts; 0% -> 50 pts; -50% -> 15 pts
        growth_score = _clamp(50.0 + growth * 0.5)

    # 2. Sustentação da tendência (25%)
    points = [p for p in (evidence.interest_7d, evidence.interest_30d, evidence.interest_90d) if p is not None]
    sustained_score = _clamp(sum(points) / len(points)) if points else 40.0
    if evidence.trajectory == TrendTrajectory.ACCELERATING:
        sustained_score = _clamp(sustained_score + 10.0)

    # 3. Relevância geográfica (15%) — somente com evidência geográfica real
    geo_score = _clamp(evidence.geo_relevance) if evidence.geo_relevance is not None else 0.0

    # 4. Sazonalidade e oportunidade (10%) — somente com score real de sazonalidade
    season_score = _clamp(evidence.seasonality_score) if evidence.seasonality_score is not None else 0.0

    total = _clamp(
        0.50 * growth_score
        + 0.25 * sustained_score
        + 0.15 * geo_score
        + 0.10 * season_score
    )
    return (
        round(total, 2),
        round(growth_score, 2),
        round(sustained_score, 2),
        round(geo_score, 2),
        round(season_score, 2),
    )


def build_score_breakdown(
    videos: List[YouTubeVideoRecord],
    trends: Optional[GoogleTrendsEvidence],
    reference_time: Optional[datetime] = None,
) -> TopicScoreBreakdown:
    yt_total, yt_vel, yt_eng, yt_rel, yt_rec = calculate_youtube_viral_score(videos, reference_time)
    tr_total, tr_growth, tr_sust, tr_geo, tr_seas = calculate_google_trends_score(trends)
    final_score = round(_clamp(yt_total * 0.60 + tr_total * 0.40), 2)
    return TopicScoreBreakdown(
        youtube_viral_score=yt_total,
        youtube_velocity_score=yt_vel,
        youtube_engagement_score=yt_eng,
        youtube_relative_perf_score=yt_rel,
        youtube_recency_score=yt_rec,
        google_trends_score=tr_total,
        trends_growth_score=tr_growth,
        trends_sustained_score=tr_sust,
        trends_geo_score=tr_geo,
        trends_seasonality_score=tr_seas,
        final_topic_score=final_score,
        classification=classify_opportunity(final_score),
    )
