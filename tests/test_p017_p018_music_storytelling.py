"""
Testes automatizados para P0.17 (Music Intelligence & Sound Design)
e P0.18 (Intelligent Storytelling & Retention Director).
"""
import subprocess
from pathlib import Path

from agents.video_director.audiovisual_director import build_audiovisual_plan
from agents.video_director.quality_gate import QualityGateReport
from agents.video_director.storytelling_director import build_storytelling_direction_brief
from agents.video_editor.music_intelligence import analyze_script_for_music
from agents.video_editor.sound_design_engine import build_adaptive_sound_design


def test_music_direction_changes_with_script_profile():
    tec = analyze_script_for_music(
        "Quem realmente toma as decisões? Na década de 1930, Howard Scott propôs a tecnocracia.",
        topic="Tecnocracia",
    )
    bio = analyze_script_for_music(
        "Ele nasceu em uma pequena vila, superou a pobreza na infância e deixou um legado histórico.",
        topic="Biografia",
    )
    sci = analyze_script_for_music(
        "Cada átomo do universo guarda um experimento natural e uma descoberta científica.",
        topic="Ciência",
    )
    eco = analyze_script_for_music(
        "A inflação, o banco central e a dívida pública moldam o mercado e o PIB.",
        topic="Economia",
    )
    sup = analyze_script_for_music(
        "Com coragem e resiliência, ela venceu cada obstáculo em uma história de superação.",
        topic="Superação",
    )

    assert tec.music_genre == "cinematic_investigative_suspense"
    assert bio.music_genre == "emotional_progressive_score"
    assert sci.music_genre == "ambient_cinematic_discovery"
    assert eco.music_genre == "analytical_moderate_tension"
    assert sup.music_genre == "uplifting_cinematic_crescendo"
    assert len({tec.music_genre, bio.music_genre, sci.music_genre, eco.music_genre, sup.music_genre}) == 5
    assert tec.vocal_policy == "strictly_instrumental_no_vocals"
    assert len(tec.tension_curve) == 6


def test_storytelling_direction_brief_extracts_all_fields():
    script = (
        "Quem realmente toma as decisões que afetam nossas vidas? "
        "Na década de 1930, um grupo de engenheiros propôs substituir políticos por especialistas. "
        "Mas havia uma consequência que poucos consideravam. "
        "Com o tempo, algoritmos passaram a decidir crédito, trabalho e informação. "
        "Entender essa origem revela o limite entre eficiência e liberdade."
    )
    brief = build_storytelling_direction_brief(script, topic="Tecnocracia")
    d = brief.to_dict()
    required = [
        "central_question", "narrative_promise", "opening_hook", "curiosity_gaps",
        "open_loops", "narrative_conflicts", "discovery_points", "pattern_interrupts",
        "escalation_points", "mini_cliffhangers", "delayed_payoffs",
        "emotional_progression", "final_payoff", "closing_question", "cta_strategy",
    ]
    for k in required:
        assert k in d and d[k], f"Campo obrigatório ausente: {k}"


def test_quality_gate_separates_editorial_from_real_retention():
    rep = QualityGateReport(
        approved=True,
        overall_score=90.0,
        min_required_score=80.0,
        blocking_issues=[],
        warnings=[],
        scene_scores=[],
        ffprobe_info={},
    )
    assert rep.real_retention_status == "NOT_PUBLISHED_YET"
    assert hasattr(rep, "music_direction_brief_generated")
    assert hasattr(rep, "opening_hook_strength")


def test_sound_design_engine_produces_multilayer_score_and_sfx(tmp_path: Path):
    narration = tmp_path / "narration.aac"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "aevalsrc='0.15*sin(2*PI*220*t)':s=44100:d=8.0", "-c:a", "aac", str(narration)],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    script = "Quem decide o futuro? Na década de 1930, a tecnocracia surgiu como resposta à crise."
    plans = build_audiovisual_plan(script, total_duration_s=8.0, topic="Tecnocracia", target_scene_duration_s=4.0)
    report = build_adaptive_sound_design(tmp_path, narration, plans, total_duration_s=8.0, script_text=script, topic="Tecnocracia")

    assert report["music_hum_artifact_detected"] is False
    assert report["audible_music_verified"] is True
    assert report["sfx_events_count"] >= 1
    assert report["final_mix_true_peak"] <= 0.0
    assert (tmp_path / "music_direction_brief.json").exists()
    assert Path(report["mixed_audio_path"]).exists()
