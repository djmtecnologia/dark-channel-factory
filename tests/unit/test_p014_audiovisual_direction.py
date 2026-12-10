"""
Testes unitários para DCF P0.14 — Intelligent Audiovisual Direction, Sound Design & Retention.
"""
from __future__ import annotations

from pathlib import Path

from agents.video_director.audiovisual_director import (
    build_audiovisual_plan,
    evaluate_retention_pacing,
)
from agents.video_director.quality_gate import QualityGateReport, apply_audiovisual_direction_gate


def test_audiovisual_plan_structure_and_diversity():
    script = (
        "Você já se perguntou quem realmente decide o futuro do seu salário? "
        "Nos próximos minutos vamos revelar como algoritmos e sistemas técnicos assumem decisões humanas. "
        "A tecnocracia nasceu durante a Grande Depressão de 1929 como uma proposta de engenharia social. "
        "Hoje, bancos centrais, sistemas de crédito e plataformas digitais operam por algoritmos invisíveis. "
        "O conflito central é claro: eficiência técnica versus liberdade individual. "
        "Se você gostou desta análise, inscreva-se no canal e deixe seu like!"
    )
    plans = build_audiovisual_plan(script, total_duration_s=60.0, topic="Tecnocracia", target_scene_duration_s=8.0)
    assert len(plans) >= 4
    first = plans[0]
    assert first.narrative_purpose == "hook"
    assert first.music_cue == "suspense"
    assert len(first.sound_effects) >= 1

    # Verifica campos mínimos obrigatórios
    d = first.to_dict()
    for key in (
        "scene_id", "narration_start", "narration_end", "narrative_purpose",
        "emotional_intent", "attention_level", "visual_direction", "camera_direction",
        "motion_graphics", "transition_type", "music_cue", "sound_effects",
        "ambience", "expected_duration", "retention_function",
    ):
        assert key in d

    retention = evaluate_retention_pacing(plans)
    assert retention["opening_hook_score"] == 100.0
    assert retention["unique_music_cues"] >= 2


def test_quality_gate_p014_metrics_and_verification_breakdown():
    report = QualityGateReport(
        approved=True,
        overall_score=88.0,
        min_required_score=70.0,
        blocking_issues=[],
        warnings=[],
        scene_scores=[],
        ffprobe_info={"duration": 320.04},
    )
    apply_audiovisual_direction_gate(
        report,
        background_music_coverage=1.0,
        music_emotional_alignment=90.0,
        sound_effect_coverage=0.35,
        sound_effect_sync=95.0,
        audio_mix_quality=88.0,
        visual_storytelling_score=85.0,
        motion_graphics_coverage=0.25,
        visual_diversity_score=84.0,
        scene_repetition_score=92.0,
        narration_visual_alignment=86.0,
        retention_pacing_score=90.0,
        opening_hook_score=100.0,
        narrative_progression_score=88.0,
        cinematic_transition_score=85.0,
        subtitle_integrity=True,
        render_integrity=True,
    )
    d = report.to_dict()
    assert d["approved"] is True
    assert d["voice_intelligibility"] == "NOT_VERIFIED"
    assert "automated" in d["verification_breakdown"]
    assert "human_perceptual" in d["verification_breakdown"]
    assert d["background_music_coverage"] == 1.0
