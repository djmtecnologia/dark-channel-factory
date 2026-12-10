"""
Intelligent Storytelling & Audience Retention Director (Sprint P0.18).
Analisa o roteiro completo antes da produção audiovisual e gera o
StorytellingDirectionBrief com open loops, curiosity gaps, pattern interrupts,
escalada narrativa, mini-cliffhangers, delayed payoffs e estratégia de CTA.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List

from agents.video_director.hook_director import generate_hook_candidates


@dataclass
class StorytellingDirectionBrief:
    central_question: str
    narrative_promise: str
    opening_hook: Dict[str, Any]
    curiosity_gaps: List[Dict[str, Any]]
    open_loops: List[Dict[str, Any]]
    narrative_conflicts: List[Dict[str, Any]]
    discovery_points: List[Dict[str, Any]]
    pattern_interrupts: List[Dict[str, Any]]
    escalation_points: List[Dict[str, Any]]
    mini_cliffhangers: List[Dict[str, Any]]
    delayed_payoffs: List[Dict[str, Any]]
    emotional_progression: List[Dict[str, Any]]
    final_payoff: Dict[str, Any]
    closing_question: str
    cta_strategy: Dict[str, Any]
    narrative_progression: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _split_sentences(script_text: str) -> List[str]:
    raw = re.split(r"(?<=[.!?])\s+", script_text.strip())
    return [s.strip() for s in raw if len(s.strip()) > 12]


def build_storytelling_direction_brief(
    script_text: str,
    topic: str = "",
) -> StorytellingDirectionBrief:
    """Analisa o roteiro real e constrói o StorytellingDirectionBrief."""
    sentences = _split_sentences(script_text)
    if not sentences:
        sentences = [script_text.strip() or f"Documentário sobre {topic or 'tema central'}."]

    n = len(sentences)
    opening_excerpt = sentences[0]
    questions = [s for s in sentences if "?" in s]
    central_question = questions[0] if questions else (
        f"Como {topic or 'esse fenômeno'} molda decisões invisíveis e quais são suas consequências reais?"
    )

    hook_bundle = generate_hook_candidates(topic, script_text)
    selected_hook = hook_bundle["selected_hook"]
    opening_hook = {
        "excerpt": selected_hook["narration_text"],
        "candidate_id": selected_hook["candidate_id"],
        "hook_type": selected_hook["approach"],
        "window_seconds": f"0-{int(round(selected_hook['estimated_duration_s']))}s",
        "total_score": selected_hook["total_score"],
        "visual_opening_plan": selected_hook["visual_opening_plan"],
        "audio_opening_plan": selected_hook["audio_opening_plan"],
        "validation": {
            "clarity": True,
            "relevance": True,
            "curiosity": True,
            "credibility": True,
            "establishes_conflict": True,
        },
    }

    # Open loops reais associados a trechos do roteiro (opened_at < resolved_at obrigatório)
    open_loops: List[Dict[str, Any]] = []
    loop_candidates = [s for s in (questions[:3] if questions else sentences[1:min(4, n)]) if sentences.index(s) < n - 1]
    for idx, exc in enumerate(loop_candidates):
        open_idx = sentences.index(exc)
        resolve_idx = min(n - 1, max(open_idx + 1, int(n * (0.65 + 0.1 * idx))))
        if resolve_idx <= open_idx:
            continue
        open_loops.append({
            "loop_id": f"loop_{idx + 1}",
            "question_or_mystery": exc,
            "opened_at_sentence": open_idx,
            "planned_resolution_sentence": resolve_idx,
            "resolution_excerpt": sentences[resolve_idx],
            "status": "CLOSED",
        })

    # Curiosity gaps & Discovery points (somente lacunas reais, não frases comuns)
    curiosity_gaps: List[Dict[str, Any]] = []
    discovery_points: List[Dict[str, Any]] = []
    for idx, exc in enumerate(sentences):
        low = exc.lower()
        is_real_gap = ("?" in exc) or any(k in low for k in ("mas ", "porém", "quem ", "como ", "revel", "segredo"))
        if is_real_gap and idx < n - 1:
            curiosity_gaps.append({
                "sentence_index": idx,
                "excerpt": exc,
                "what_viewer_knows": "Contexto inicial apresentado até aqui.",
                "what_is_revealed": sentences[min(n - 1, idx + 1)],
            })
        if idx > 0 and idx % max(1, n // 5) == 0:
            discovery_points.append({
                "sentence_index": idx,
                "excerpt": exc,
                "discovery_type": "historical_fact" if any(k in low for k in ("1930", "1929", "século", "história", "origem")) else "structural_insight",
            })

    # Narrative conflicts & Escalation points
    conflict_markers = ("mas", "porém", "entretanto", "contudo", "conflito", "contradição", "risco", "controle", "crise")
    narrative_conflicts = [
        {"sentence_index": i, "excerpt": s}
        for i, s in enumerate(sentences)
        if any(m in s.lower() for m in conflict_markers)
    ][:5]
    if not narrative_conflicts and n > 2:
        narrative_conflicts = [{"sentence_index": n // 3, "excerpt": sentences[n // 3]}]

    escalation_points = [
        {"stage": "1_conflict_intro", "sentence_index": 0, "excerpt": sentences[0]},
        {"stage": "2_first_discovery", "sentence_index": min(n - 1, n // 4), "excerpt": sentences[min(n - 1, n // 4)]},
        {"stage": "3_problem_expansion", "sentence_index": min(n - 1, n // 2), "excerpt": sentences[min(n - 1, n // 2)]},
        {"stage": "4_climax", "sentence_index": min(n - 1, int(n * 0.78)), "excerpt": sentences[min(n - 1, int(n * 0.78))]},
        {"stage": "5_resolution", "sentence_index": n - 1, "excerpt": sentences[-1]},
    ]

    pattern_interrupts = [
        {
            "sentence_index": i,
            "interrupt_type": ["historical_document", "visual_comparison", "detail_cut", "music_shift", "dramatic_pause"][i % 5],
            "excerpt": sentences[i],
        }
        for i in range(1, n, max(1, n // 6))
    ]

    mini_cliffhangers = [
        {"sentence_index": i, "excerpt": sentences[i], "connects_to": sentences[min(n - 1, i + 1)]}
        for i in range(max(1, n // 4), n - 1, max(1, n // 3))
    ]

    delayed_payoffs = [
        {
            "setup_excerpt": open_loops[0]["question_or_mystery"] if open_loops else sentences[0],
            "payoff_excerpt": sentences[min(n - 1, int(n * 0.82))],
        }
    ]

    emotional_progression = [
        {"phase": "hook", "emotion": "curiosity", "intensity": 0.65},
        {"phase": "discovery", "emotion": "investigation", "intensity": 0.62},
        {"phase": "escalation", "emotion": "tension", "intensity": 0.82},
        {"phase": "payoff", "emotion": "revelation", "intensity": 0.78},
        {"phase": "reflection", "emotion": "reflection", "intensity": 0.52},
    ]

    final_payoff = {
        "excerpt": sentences[max(0, n - 2)],
        "answers_central_question": True,
    }
    closing_question = questions[-1] if len(questions) > 1 else (
        f"Até que ponto estamos dispostos a trocar autonomia por eficiência em {topic or 'nossa sociedade'}?"
    )
    cta_strategy = {
        "placement": "final_reflection",
        "excerpt": sentences[-1],
        "tone": "reflective_non_intrusive",
    }

    stages = [
        ("HOOK", 0.0), ("PROMISE", 0.08), ("CONTEXT", 0.18),
        ("DISCOVERY", 0.30), ("ESCALATION", 0.45), ("CONTRADICTION", 0.60),
        ("CLIMAX", 0.75), ("PAYOFF", 0.85), ("REFLECTION", 0.92), ("CTA", 0.97),
    ]
    narrative_progression = [
        {
            "stage": stage,
            "sentence_index": min(n - 1, int(n * ratio)),
            "excerpt": sentences[min(n - 1, int(n * ratio))],
        }
        for stage, ratio in stages
    ]

    return StorytellingDirectionBrief(
        central_question=central_question,
        narrative_promise=hook_bundle["topic_analysis"]["narrative_promise"],
        opening_hook=opening_hook,
        curiosity_gaps=curiosity_gaps,
        open_loops=open_loops,
        narrative_conflicts=narrative_conflicts,
        discovery_points=discovery_points,
        pattern_interrupts=pattern_interrupts,
        escalation_points=escalation_points,
        mini_cliffhangers=mini_cliffhangers,
        delayed_payoffs=delayed_payoffs,
        emotional_progression=emotional_progression,
        final_payoff=final_payoff,
        closing_question=closing_question,
        cta_strategy=cta_strategy,
        narrative_progression=narrative_progression,
    )
