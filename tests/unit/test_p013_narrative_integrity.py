"""
Testes unitários para DCF P0.13 — Bloqueio de Roteiros Incompletos e Integridade Narrativa.
"""
from __future__ import annotations

import pytest

from agents.video_director.quality_gate import QualityGateReport, apply_narrative_integrity_gate
from shared.script_validator import (
    check_ending_integrity,
    validate_5min_script,
    validate_narration_duration,
    validate_scene_narration_mapping,
)


def _make_full_5min_script(topic: str = "Inteligência Artificial") -> str:
    intro = (
        f"Você já imaginou como a {topic} está transformando silenciosamente cada decisão "
        "que tomamos todos os dias, desde o celular no seu bolso até a economia global? "
        "Nos próximos cinco minutos, você vai descobrir o mecanismo oculto por trás dessa mudança "
        "e por que os próximos anos serão decisivos para quem trabalha com tecnologia."
    )
    dev_block = (
        f"Quando analisamos a evolução da {topic}, percebemos que o salto recente não aconteceu por acaso. "
        "Pesquisadores combinaram arquiteturas de atenção com volumes massivos de dados estruturados, "
        "permitindo que sistemas reconheçam padrões complexos em milissegundos. "
        "Na prática, isso reduz custos operacionais em setores inteiros, acelera diagnósticos médicos "
        "e automatiza tarefas repetitivas que antes exigiam equipes inteiras dedicadas. "
        "Mas há um detalhe pouco discutido sobre infraestrutura, consumo energético e governança de dados "
        "que define quem realmente captura valor nessa transição tecnológica."
    )
    # 7 blocos de desenvolvimento para atingir ~680 palavras
    body = "\n\n".join([dev_block] * 7)
    conclusion = (
        f"Portanto, compreender a {topic} hoje não é apenas uma vantagem competitiva, mas uma necessidade "
        "para navegar um mercado em transformação acelerada. Conectando tudo o que vimos desde o início, "
        "quem domina os fundamentos dessa tecnologia consegue antecipar tendências e tomar decisões melhores."
    )
    cta = (
        "Se você gostou desta análise, inscreva-se no canal, deixe o seu like e comente abaixo "
        "a sua opinião sobre esse tema. Até o próximo vídeo!"
    )
    return f"{intro}\n\n{body}\n\n{conclusion}\n\n{cta}"


def test_1_complete_5min_script_passes():
    script = _make_full_5min_script("Inteligência Artificial")
    report = validate_5min_script(script, topic="Inteligência Artificial", lang="pt-BR")
    assert report.passed is True
    assert report.script_word_count >= 600
    assert report.script_completeness is True
    assert report.script_ending_integrity is True
    assert report.has_intro is True
    assert report.has_development is True
    assert report.has_conclusion is True
    assert report.has_cta is True
    assert report.topic_coherence is True


def test_2_short_script_140_words_blocked():
    words = ["palavra"] * 139 + ["final."]
    short_script = " ".join(words)
    report = validate_5min_script(short_script, topic="Inteligência Artificial", lang="pt-BR")
    assert report.passed is False
    assert report.script_word_count == 140
    assert any("muito curto" in r.lower() for r in report.reasons)


def test_3_truncated_ending_sentence_blocked():
    truncated = "Estamos testemunhando o fim da era dos humanos na"
    ok, err = check_ending_integrity(truncated)
    assert ok is False
    assert "incompleta" in err.lower() or "truncada" in err.lower()

    # Mesmo que tenha muitas palavras, se terminar truncado em 'na', deve bloquear
    base = _make_full_5min_script("Inteligência Artificial")
    base_truncated = base.rsplit(".", 2)[0] + ". Estamos testemunhando o fim da era dos humanos na"
    report = validate_5min_script(base_truncated, topic="Inteligência Artificial", lang="pt-BR")
    assert report.passed is False
    assert report.script_ending_integrity is False


def test_4_cta_without_development_blocked():
    script = (
        "Você já se perguntou como a Inteligência Artificial funciona na prática hoje em dia?\n\n"
        "Se você gostou desta análise, inscreva-se no canal, deixe o seu like e comente abaixo!"
    )
    report = validate_5min_script(script, topic="Inteligência Artificial", lang="pt-BR")
    assert report.passed is False
    assert report.has_cta is True
    assert report.has_development is False
    assert report.script_completeness is False


def test_5_generation_timeout_empty_or_partial_blocked():
    for empty_or_partial in ["", "   ", "Erro de timeout [TRUNCATED]"]:
        report = validate_5min_script(empty_or_partial, topic="Inteligência Artificial", lang="pt-BR")
        assert report.passed is False
        assert report.script_ending_integrity is False


def test_6_tts_insufficient_duration_blocked():
    passed, coverage, reasons = validate_narration_duration(
        audio_duration_s=62.0,
        script_duration_estimate_s=280.0,
        target_duration_s=300.0,
    )
    assert passed is False
    assert coverage < 0.70
    assert any("insuficiente" in r.lower() for r in reasons)


def test_7_segments_without_narration_blocked():
    segments = [
        {
            "segment_id": "seg_000",
            "narration_text": "Introdução sobre inteligência artificial.",
            "entity_or_concept": "Inteligência Artificial",
            "media_source": "pexels",
            "duration": 8.0,
            "relevance_score": 0.9,
        },
        {
            "segment_id": "seg_001",
            "narration_text": "",  # Sem trecho narrado!
            "entity_or_concept": "Servidor",
            "media_source": "pexels",
            "duration": 8.0,
            "relevance_score": 0.7,
        },
    ]
    res = validate_scene_narration_mapping(segments, expected_narration_count=3)
    assert res["passed"] is False
    assert res["unmapped_scene_count"] == 1
    assert res["orphaned_narration_count"] == 1
    assert res["scene_narration_coverage"] == 0.5


def test_8_complete_script_and_valid_render_approved_by_quality_gate():
    report = QualityGateReport(
        approved=True,
        overall_score=90.0,
        min_required_score=70.0,
        blocking_issues=[],
        warnings=[],
        scene_scores=[],
        ffprobe_info={"duration": 298.0},
    )
    apply_narrative_integrity_gate(
        report,
        script_word_count=650,
        script_completeness=True,
        script_ending_integrity=True,
        script_duration_estimate=270.8,
        tts_duration=295.0,
        narration_script_coverage=0.918,
        scene_narration_coverage=1.0,
        unmapped_scene_count=0,
        orphaned_narration_count=0,
        target_duration_s=300.0,
        duration_artificially_padded=False,
    )
    assert report.approved is True
    assert report.blocking_issues == []
    d = report.to_dict()
    assert d["script_word_count"] == 650
    assert d["script_completeness"] is True
    assert d["script_ending_integrity"] is True
    assert d["unmapped_scene_count"] == 0
    assert d["orphaned_narration_count"] == 0
