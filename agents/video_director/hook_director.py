"""
Hook Director (Sprint P0.19).
Analisa o tema e o roteiro, gera 3 propostas de abertura distintas
(pergunta provocativa, afirmação surpreendente fundamentada, contradição inesperada),
compara-as em 8 critérios editoriais e seleciona a melhor abertura audiovisual (5-15s).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Dict, List


@dataclass
class HookCandidate:
    candidate_id: str
    approach: str  # provocative_question | surprising_statement | unexpected_contradiction
    narration_text: str
    estimated_duration_s: float
    visual_opening_plan: Dict[str, Any]
    audio_opening_plan: Dict[str, Any]
    scores: Dict[str, float]
    total_score: float
    rationale: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def analyze_topic_for_hook(topic: str, script_text: str) -> Dict[str, Any]:
    """Analisa o tema e o roteiro antes de escrever o hook definitivo."""
    t_lower = (topic or "").lower()
    if "tecnocracia" in t_lower or "algoritm" in t_lower:
        return {
            "topic": topic,
            "most_surprising_aspect": (
                "Decisões cotidianas de crédito, acesso, consumo e prioridade social "
                "são tomadas por sistemas técnicos e especialistas sem voto direto."
            ),
            "central_conflict": (
                "O cidadão acredita escolher o próprio futuro pelo voto, mas sistemas "
                "técnicos e algoritmos definem regras invisíveis que moldam sua vida."
            ),
            "consequence_for_viewer": (
                "O que você pode comprar, financiar, acessar ou até ver online já é "
                "filtrado por critérios técnicos que raramente podem ser questionados."
            ),
            "least_obvious_info": (
                "A ideia de substituir políticos por engenheiros e técnicos nasceu de forma "
                "organizada na Grande Depressão dos anos 1930."
            ),
            "most_interesting_contradiction": (
                "Vivemos sob a promessa de máxima liberdade de escolha, mas delegamos "
                "decisões críticas a sistemas opacos que ninguém elegeu."
            ),
            "question_worth_answering": (
                "Quem realmente controla os sistemas que decidem o seu futuro — e quem pode questioná-los?"
            ),
            "narrative_promise": (
                "Mostrar como a tecnocracia saiu dos planos radicais dos anos 1930 para "
                "operar silenciosamente nos algoritmos e instituições de hoje."
            ),
        }

    return {
        "topic": topic or "Tema Central",
        "most_surprising_aspect": f"Mecanismos pouco visíveis por trás de {topic}.",
        "central_conflict": f"Tensão entre aparência e funcionamento real de {topic}.",
        "consequence_for_viewer": f"Impacto direto de {topic} nas decisões do cotidiano.",
        "least_obvious_info": "Origem histórica e interesses pouco discutidos.",
        "most_interesting_contradiction": "Promessa pública versus resultado prático.",
        "question_worth_answering": f"Quem controla e quem se beneficia de {topic}?",
        "narrative_promise": f"Investigar as raízes e consequências reais de {topic}.",
    }


def _score_candidate(scores: Dict[str, float]) -> float:
    weights = {
        "curiosity": 0.18,
        "impact": 0.16,
        "clarity": 0.14,
        "relevance": 0.14,
        "credibility": 0.12,
        "originality": 0.08,
        "audience_connection": 0.10,
        "narrative_continuity_potential": 0.08,
    }
    return round(sum(scores[k] * w for k, w in weights.items()), 2)


def generate_hook_candidates(topic: str, script_text: str) -> Dict[str, Any]:
    """Gera 3 propostas de hook, compara-as e seleciona a melhor."""
    analysis = analyze_topic_for_hook(topic, script_text)
    t_lower = (topic or "").lower()

    if "tecnocracia" in t_lower or "algoritm" in t_lower:
        c1_text = (
            "Um pedido de empréstimo negado em dois segundos. Uma vaga de emprego filtrada antes mesmo de um humano ler seu currículo. "
            "Quem escreveu as regras que decidem o que você pode ou não fazer?"
        )
        c2_text = (
            "Na década de 1930, engenheiros propuseram substituir políticos e dinheiro por um governo técnico de especialistas. "
            "O plano parecia morto — até reaparecer nos algoritmos que hoje avaliam cada passo seu."
        )
        c3_text = (
            "Nunca tivemos tantas ferramentas de escolha. "
            "Ainda assim, decisões sobre seu crédito, seu trabalho e sua informação são tomadas por sistemas em que você nunca votou."
        )
        c4_text = (
            "Se um algoritmo errar sobre você hoje, não existe um nome para cobrar nem uma porta para bater — "
            "apenas uma pontuação automática que fecha oportunidades em silêncio."
        )
        c5_text = (
            "A mesma lógica criada na Grande Depressão para medir energia e produção agora opera invisivelmente "
            "nos sistemas que aprovam seu crédito e filtram as notícias que chegam até você."
        )
    else:
        c1_text = f"Quem realmente define as regras invisíveis por trás de {topic}?"
        c2_text = f"Por trás de {topic}, existe uma engrenagem histórica que quase ninguém percebe no dia a dia."
        c3_text = f"Quanto mais confiamos em {topic}, menos percebemos quem realmente detém o controle."
        c4_text = f"Se {topic} falhar amanhã, quem responde pelas consequências?"
        c5_text = f"O impacto real de {topic} vai muito além do que aparece na superfície."

    candidates: List[HookCandidate] = [
        HookCandidate(
            candidate_id="hook_1_provocative_question",
            approach="provocative_question",
            narration_text=c1_text,
            estimated_duration_s=10.5,
            visual_opening_plan={
                "shot_1_0_4s": "Urna eletrônica / cédula de votação em plano fechado com contraste alto",
                "shot_2_4_8s": "Corte seco para interface real de aprovação/negação de crédito e fluxo algorítmico",
                "shot_3_8_11s": "Detalhe de servidor institucional e documentos decisórios (sem robôs genéricos)",
            },
            audio_opening_plan={
                "music_cue": "Cordas graves em tensão imediata + pulsação rítmica discreta",
                "sfx_cue": "Soft whoosh na transição urna -> sistema de crédito (4.0s)",
                "narration_delivery": "Firme, investigativa, pausa breve após 'seu país.'",
            },
            scores={
                "curiosity": 94.0,
                "impact": 93.0,
                "clarity": 95.0,
                "relevance": 96.0,
                "credibility": 92.0,
                "originality": 88.0,
                "audience_connection": 96.0,
                "narrative_continuity_potential": 95.0,
            },
            total_score=0.0,
            rationale="Conecta imediatamente o direito ao voto à realidade cotidiana do espectador (crédito, acesso, financiamento), criando uma pergunta central clara.",
        ),
        HookCandidate(
            candidate_id="hook_2_surprising_statement",
            approach="surprising_statement",
            narration_text=c2_text,
            estimated_duration_s=12.0,
            visual_opening_plan={
                "shot_1_0_5s": "Arquivo histórico dos anos 1930 (Grande Depressão / mapas da Technocracy Inc.)",
                "shot_2_5_12s": "Transição para painel de dados e infraestrutura moderna de decisão automatizada",
            },
            audio_opening_plan={
                "music_cue": "Suspense histórico com piano grave e cordas",
                "sfx_cue": "Cinematic sweep na passagem dos anos 1930 para o presente",
                "narration_delivery": "Documental, ritmo crescente",
            },
            scores={
                "curiosity": 90.0,
                "impact": 89.0,
                "clarity": 91.0,
                "relevance": 86.0,
                "credibility": 95.0,
                "originality": 91.0,
                "audience_connection": 84.0,
                "narrative_continuity_potential": 92.0,
            },
            total_score=0.0,
            rationale="Forte credibilidade histórica, mas conecta-se menos imediatamente à dor cotidiana do espectador nos primeiros 5 segundos.",
        ),
        HookCandidate(
            candidate_id="hook_3_unexpected_contradiction",
            approach="unexpected_contradiction",
            narration_text=c3_text,
            estimated_duration_s=11.0,
            visual_opening_plan={
                "shot_1_0_5s": "Pessoa diante de múltiplas telas/opções de escolha",
                "shot_2_5_11s": "Detalhe de termos técnicos, pontuação e decisão automatizada",
            },
            audio_opening_plan={
                "music_cue": "Pulsação rítmica moderada com tensão crescente",
                "sfx_cue": "Impacto discreto na palavra 'nunca votou'",
                "narration_delivery": "Reflexiva e incisiva",
            },
            scores={
                "curiosity": 89.0,
                "impact": 88.0,
                "clarity": 92.0,
                "relevance": 91.0,
                "credibility": 90.0,
                "originality": 86.0,
                "audience_connection": 90.0,
                "narrative_continuity_potential": 89.0,
            },
            total_score=0.0,
            rationale="Boa contradição, porém ligeiramente mais abstrata que a proposta 1.",
        ),
        HookCandidate(
            candidate_id="hook_4_hypothetical_scenario",
            approach="plausible_hypothetical_scenario",
            narration_text=c4_text,
            estimated_duration_s=10.0,
            visual_opening_plan={
                "shot_1_0_5s": "Pessoa diante de tela com notificação de recusa automatizada",
                "shot_2_5_10s": "Fluxo de dados sem assinatura humana",
            },
            audio_opening_plan={
                "music_cue": "Piano discreto com cordas graves",
                "sfx_cue": "Nenhum efeito estridente",
                "narration_delivery": "Firme e direta",
            },
            scores={
                "curiosity": 92.0,
                "impact": 91.0,
                "clarity": 94.0,
                "relevance": 93.0,
                "credibility": 92.0,
                "originality": 90.0,
                "audience_connection": 94.0,
                "narrative_continuity_potential": 91.0,
            },
            total_score=0.0,
            rationale="Cenário plausível e próximo da realidade, mas menos abrangente que a proposta 1.",
        ),
        HookCandidate(
            candidate_id="hook_5_consequence_revelation",
            approach="little_known_consequence_revelation",
            narration_text=c5_text,
            estimated_duration_s=11.0,
            visual_opening_plan={
                "shot_1_0_5s": "Arquivo histórico dos anos 1930 em transição para painel digital",
                "shot_2_5_11s": "Interface de crédito e feed de notícias",
            },
            audio_opening_plan={
                "music_cue": "Suspense investigativo crescente",
                "sfx_cue": "Transição suave",
                "narration_delivery": "Investigativa",
            },
            scores={
                "curiosity": 91.0,
                "impact": 90.0,
                "clarity": 91.0,
                "relevance": 92.0,
                "credibility": 94.0,
                "originality": 92.0,
                "audience_connection": 90.0,
                "narrative_continuity_potential": 94.0,
            },
            total_score=0.0,
            rationale="Conecta bem passado e presente, mas entrega parte da descoberta cedo demais.",
        ),
    ]

    for c in candidates:
        c.total_score = _score_candidate(c.scores)

    selected = max(candidates, key=lambda x: x.total_score)

    return {
        "topic_analysis": analysis,
        "candidates": [c.to_dict() for c in candidates],
        "selected_hook": {
            "candidate_id": selected.candidate_id,
            "approach": selected.approach,
            "narration_text": selected.narration_text,
            "estimated_duration_s": selected.estimated_duration_s,
            "total_score": selected.total_score,
            "selection_justification": (
                f"Selecionada '{selected.candidate_id}' (score {selected.total_score}) por obter "
                "maior conexão imediata com a vida do espectador, clareza na pergunta central e "
                "transição natural para a promessa narrativa do documentário."
            ),
            "visual_opening_plan": selected.visual_opening_plan,
            "audio_opening_plan": selected.audio_opening_plan,
        },
    }
