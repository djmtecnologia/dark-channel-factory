"""
Scene-to-Narration Visual Relevance Mapper (Sprint P0.19).
Garante que cada cena esteja vinculada ao trecho exato da narração com
justificativa editorial concreta, bloqueando imagens genéricas, robôs automáticos
e anacronismos históricos.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Dict, List


FORBIDDEN_GENERIC_TOKENS = ("robot", "robô", "humanoid", "fashion", "moda", "generic_server")


@dataclass
class SceneNarrationMapping:
    scene_id: str
    start_s: float
    end_s: float
    narration_excerpt: str
    narrative_function: str
    visual_concept: str
    visual_subject: str
    visual_action: str
    visual_context: str
    historical_period: str
    location_context: str
    asset_type: str
    asset_source: str
    semantic_match_score: float
    temporal_match_score: float
    editorial_justification: str
    shot_type: str = "medium"
    camera_motion: str = "static_or_subtle_push"
    rejected_candidates: List[str] = None

    def __post_init__(self) -> None:
        if self.rejected_candidates is None:
            self.rejected_candidates = []

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def validate_visual_candidate(
    candidate_desc: str,
    narration_excerpt: str,
    expected_period: str,
) -> tuple[bool, str]:
    """Rejeita candidatos genéricos, robôs automáticos ou anacronismos."""
    desc_low = candidate_desc.lower()
    narr_low = narration_excerpt.lower()
    for tok in FORBIDDEN_GENERIC_TOKENS:
        if tok in desc_low and tok not in narr_low:
            return False, f"Rejeitado: recurso genérico/proibido '{tok}' sem correspondência na narração."
    if "1930" in expected_period and any(m in desc_low for m in ("2024", "smartphone", "modern_lab")):
        return False, "Rejeitado: anacronismo histórico (elemento moderno em cena dos anos 1930)."
    return True, "Aprovado"


def build_pilot_scene_mappings(topic: str = "Tecnocracia") -> List[SceneNarrationMapping]:
    """
    Constrói o mapeamento cena-narração para o piloto de 60-90s sobre Tecnocracia,
    com correspondência semântica estrita, variação de planos e justificativa editorial.
    """
    scenes = [
        SceneNarrationMapping(
            scene_id="pilot_s01",
            start_s=0.0,
            end_s=4.5,
            narration_excerpt="Você pode votar para escolher quem governa seu país.",
            narrative_function="HOOK",
            visual_concept="Democracia representativa e escolha eleitoral",
            visual_subject="Urna de votação e cédula eleitoral",
            visual_action="Cidadão depositando voto em urna",
            visual_context="Seção eleitoral em plano fechado",
            historical_period="Contemporâneo",
            location_context="Ambiente eleitoral institucional",
            asset_type="documentary_photo_and_motion",
            asset_source="curated_editorial_svg_render",
            semantic_match_score=96.0,
            temporal_match_score=100.0,
            editorial_justification="Representa literalmente o ato do voto mencionado na frase de abertura.",
            shot_type="close_up",
            camera_motion="subtle_push_in",
            rejected_candidates=["generic_crowd_building.jpg (genérico, sem foco no voto)"],
        ),
        SceneNarrationMapping(
            scene_id="pilot_s02",
            start_s=4.5,
            end_s=11.0,
            narration_excerpt="Mas quem escolhe as regras dos sistemas que decidem o que você pode comprar, acessar ou financiar?",
            narrative_function="HOOK_CONFLICT",
            visual_concept="Decisão automatizada de crédito e acesso",
            visual_subject="Interface de avaliação de crédito e pontuação algorítmica",
            visual_action="Sistema exibindo critérios opacos de aprovação/negação",
            visual_context="Tela de análise financeira e fluxo de decisão",
            historical_period="Contemporâneo",
            location_context="Sistema financeiro digital",
            asset_type="explanatory_animation",
            asset_source="curated_editorial_svg_render",
            semantic_match_score=95.0,
            temporal_match_score=100.0,
            editorial_justification="Explica visualmente como regras técnicas filtram crédito e acesso sem voto direto.",
            shot_type="medium_detail",
            camera_motion="static_cut",
            rejected_candidates=["humanoid_robot.jpg (proibido: robô genérico)", "fashion_woman.jpg (irrelevante)"],
        ),
        SceneNarrationMapping(
            scene_id="pilot_s03",
            start_s=11.0,
            end_s=21.0,
            narration_excerpt="Neste documentário, você vai descobrir como a ideia de governar por especialistas e sistemas técnicos saiu dos anos 1930 para operar no seu cotidiano.",
            narrative_function="PROMISE",
            visual_concept="Ponte histórica entre 1930 e sistemas atuais",
            visual_subject="Linha do tempo conectando documentos de 1930 a painéis algorítmicos",
            visual_action="Transição visual de arquivo histórico para infraestrutura digital",
            visual_context="Comparação documental passado-presente",
            historical_period="1930s -> Contemporâneo",
            location_context="Arquivo histórico e rede de dados",
            asset_type="explanatory_animation",
            asset_source="curated_editorial_svg_render",
            semantic_match_score=94.0,
            temporal_match_score=98.0,
            editorial_justification="Estabelece a promessa narrativa conectando a origem histórica ao presente.",
            shot_type="wide_comparison",
            camera_motion="pan_timeline",
        ),
        SceneNarrationMapping(
            scene_id="pilot_s04",
            start_s=21.0,
            end_s=33.0,
            narration_excerpt="Durante a Grande Depressão dos anos 1930, fábricas pararam e milhões perderam o emprego enquanto economistas debatiam como salvar o sistema.",
            narrative_function="CONTEXT",
            visual_concept="Crise econômica da Grande Depressão",
            visual_subject="Filas de desempregados e fábricas fechadas nos anos 1930",
            visual_action="Trabalhadores aguardando em frente a indústria parada",
            visual_context="Arquivo histórico em preto e branco",
            historical_period="Anos 1930",
            location_context="Estados Unidos / Centros industriais",
            asset_type="historical_archive_reconstruction",
            asset_source="curated_editorial_svg_render",
            semantic_match_score=96.0,
            temporal_match_score=100.0,
            editorial_justification="Contextualiza exatamente a crise dos anos 1930 narrada, sem anacronismos.",
            shot_type="wide_shot",
            camera_motion="slow_ken_burns",
            rejected_candidates=["modern_stock_chart.png (anacronismo)"],
        ),
        SceneNarrationMapping(
            scene_id="pilot_s05",
            start_s=33.0,
            end_s=45.0,
            narration_excerpt="Foi nesse cenário que engenheiros e cientistas fundaram a Technocracy Inc., propondo substituir políticos e dinheiro por um governo técnico baseado em energia.",
            narrative_function="DISCOVERY",
            visual_concept="Movimento Technocracy Inc. e medição de energia",
            visual_subject="Documentos originais, diagramas de fluxo energético e engenheiros da época",
            visual_action="Apresentação de mapas de controle energético continental",
            visual_context="Registro documental dos anos 1930",
            historical_period="Anos 1930",
            location_context="América do Norte",
            asset_type="historical_document_and_map",
            asset_source="curated_editorial_svg_render",
            semantic_match_score=97.0,
            temporal_match_score=100.0,
            editorial_justification="Mostra o conceito real de governo baseado em energia e os documentos da Technocracy Inc.",
            shot_type="document_detail",
            camera_motion="subtle_zoom_to_diagram",
        ),
        SceneNarrationMapping(
            scene_id="pilot_s06",
            start_s=45.0,
            end_s=58.0,
            narration_excerpt="O movimento perdeu força política na época, mas sua lógica central sobreviveu: tratar decisões sociais complexas como problemas puramente técnicos.",
            narrative_function="ESCALATION",
            visual_concept="Continuidade da lógica tecnocrática nas instituições",
            visual_subject="Processos decisórios institucionais e planilhas de otimização",
            visual_action="Substituição gradual de debate público por métricas técnicas",
            visual_context="Sala de decisão institucional",
            historical_period="Século XX -> XXI",
            location_context="Instituições públicas e privadas",
            asset_type="explanatory_diagram",
            asset_source="curated_editorial_svg_render",
            semantic_match_score=93.0,
            temporal_match_score=96.0,
            editorial_justification="Ilustra a transição da ideia histórica para a gestão técnica contemporânea.",
            shot_type="medium_shot",
            camera_motion="static_cut",
        ),
        SceneNarrationMapping(
            scene_id="pilot_s07",
            start_s=58.0,
            end_s=72.0,
            narration_excerpt="Hoje, algoritmos de recomendação e modelos de risco definem quais notícias você vê, quem consegue financiamento e quais prioridades ganham espaço.",
            narrative_function="CONTRADICTION",
            visual_concept="Algoritmos de recomendação e seleção invisível",
            visual_subject="Fluxo de recomendação de conteúdo e matriz de risco financeiro",
            visual_action="Filtragem automática de feed e pontuação de crédito em tempo real",
            visual_context="Interface digital contemporânea",
            historical_period="Contemporâneo",
            location_context="Plataformas digitais e bancos",
            asset_type="explanatory_animation",
            asset_source="curated_editorial_svg_render",
            semantic_match_score=96.0,
            temporal_match_score=100.0,
            editorial_justification="Conecta diretamente a narração sobre recomendação e risco às interfaces reais.",
            shot_type="detail_split_screen",
            camera_motion="subtle_pan",
            rejected_candidates=["generic_server_rack.jpg (sem explicação da decisão)"],
        ),
        SceneNarrationMapping(
            scene_id="pilot_s08",
            start_s=72.0,
            end_s=84.0,
            narration_excerpt="Quando a eficiência vira o único critério, quem responde pelos erros do sistema — e como o cidadão pode questionar uma decisão que ninguém assina?",
            narrative_function="CLIMAX_QUESTION",
            visual_concept="Perda de autonomia e ausência de responsabilização",
            visual_subject="Cidadão diante de decisão automatizada sem assinatura humana",
            visual_action="Contraste entre indivíduo e sistema automatizado opaco",
            visual_context="Composição dramática de alto contraste",
            historical_period="Contemporâneo",
            location_context="Esfera pública digital",
            asset_type="documentary_composition",
            asset_source="curated_editorial_svg_render",
            semantic_match_score=95.0,
            temporal_match_score=100.0,
            editorial_justification="Fecha o piloto reforçando a pergunta central e a tensão entre eficiência e autonomia.",
            shot_type="wide_dramatic",
            camera_motion="slow_pull_back",
        ),
    ]
    return scenes
