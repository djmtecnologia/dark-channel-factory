"""
Scene Intelligence & Visual Direction — Dark Channel Factory.
Garante correspondência semântica entre roteiro, narração e direção visual,
mantendo identidade visual consistente em todas as cenas.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class VisualIdentity:
    """Identidade visual consistente definida pelo AI Video Director por projeto."""

    project_theme: str
    visual_category: str
    palette: Dict[str, str]  # bg_primary, bg_secondary, accent, text_primary, text_muted
    typography: Dict[str, Any]  # font_family, max_font_size, subtitle_color
    image_style: str
    contrast: str
    lighting: str
    composition: str
    camera_motions: List[str]
    transitions: List[str]
    subtitle_style: str
    recurring_elements: List[str]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class SceneContract:
    """Contrato estruturado obrigatório para cada cena do vídeo."""

    scene_id: str
    narration_text: str
    narration_start: float
    narration_end: float
    visual_description: str
    visual_prompt: str
    visual_category: str
    required_visual_elements: List[str]
    forbidden_visual_elements: List[str]
    asset_path: Optional[str] = None
    asset_source: str = "unassigned"
    asset_match_score: float = 0.0
    duration_seconds: float = 8.0
    transition: str = "crossfade"
    camera_motion: str = "slow_zoom_in"
    subtitle_text: str = ""
    visual_style: str = "modern_editorial_dark"
    visual_template: str = "auto"
    safe_area: tuple[int, int, int, int] = (80, 60, 1840, 1020)
    subtitle_region: tuple[int, int, int, int] = (192, 890, 1728, 1020)
    primary_visual_region: tuple[int, int, int, int] = (100, 120, 1820, 740)
    text_region: tuple[int, int, int, int] = (100, 760, 1820, 880)
    reserved_regions: Dict[str, tuple[int, int, int, int]] = field(default_factory=dict)
    composition_constraints: Dict[str, Any] = field(default_factory=dict)
    # Direção editorial e correspondência semântica (V2)
    main_concept: str = ""
    visual_subject: str = ""
    visual_action: str = ""
    environment: str = ""
    narrative_intent: str = ""
    camera_direction: str = "medium_shot"
    shot_type: str = "medium"
    semantic_match_score: float = 0.0
    asset_id: str = ""
    generation_prompt: str = ""
    fallback_reason: str = ""
    selection_reason: str = ""
    license_info: str = ""
    visual_validation: str = "pending"
    is_cta: bool = False
    # Entity-Based Visual Intelligence
    entities: List[str] = field(default_factory=list)
    entity_types: Dict[str, str] = field(default_factory=dict)
    is_conceptual_fallback: bool = False
    chronology_context: str = ""

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        # Compatibilidade com pipeline/assembler existente
        d["id"] = int(self.scene_id.split("_")[-1]) if "_" in self.scene_id and self.scene_id.split("_")[-1].isdigit() else 1
        d["narration"] = self.narration_text
        d["text"] = self.subtitle_text or self.narration_text
        d["duration_s"] = self.duration_seconds
        return d


_CATEGORY_KEYWORDS: Dict[str, List[str]] = {
    "ai_workplace": [
        "inteligência artificial", "ia", "trabalho", "empresas", "automação",
        "produtividade", "equipe", "escritório", "negócios", "corporativo",
        "artificial intelligence", "workplace", "automation", "business",
    ],
    "technology": [
        "tecnologia", "software", "sistema", "dados", "nuvem", "algoritmo",
        "digital", "inovação", "tech", "cloud", "data",
    ],
    "finance": [
        "finanças", "dinheiro", "investimento", "mercado", "economia",
        "banco", "renda", "lucro", "finance", "investment",
    ],
    "history": [
        "história", "século", "império", "guerra", "antigo", "civilização",
        "revolução", "history", "ancient",
    ],
}

_FORBIDDEN_BY_CATEGORY: Dict[str, List[str]] = {
    "ai_workplace": ["formula_1", "f1", "monaco", "racing", "quiz", "unrelated_code", "telemetry"],
    "technology": ["formula_1", "f1", "monaco", "racing", "quiz"],
    "finance": ["formula_1", "f1", "monaco", "racing", "quiz", "unrelated_code"],
    "history": ["formula_1", "f1", "monaco", "racing", "quiz", "unrelated_code", "modern_code"],
    "general": ["formula_1", "f1", "monaco", "quiz", "unrelated_code"],
}

_PALETTES_BY_CATEGORY: Dict[str, Dict[str, str]] = {
    "ai_workplace": {
        "bg_primary": "#0B132B",
        "bg_secondary": "#1C2541",
        "accent": "#00D4FF",
        "accent_secondary": "#5BC0BE",
        "text_primary": "#FFFFFF",
        "text_muted": "#A9BCD0",
    },
    "technology": {
        "bg_primary": "#0D1117",
        "bg_secondary": "#161B22",
        "accent": "#58A6FF",
        "accent_secondary": "#3FB950",
        "text_primary": "#F0F6FC",
        "text_muted": "#8B949E",
    },
    "finance": {
        "bg_primary": "#0A192F",
        "bg_secondary": "#112240",
        "accent": "#64FFDA",
        "accent_secondary": "#FFD166",
        "text_primary": "#E6F1FF",
        "text_muted": "#8892B0",
    },
    "history": {
        "bg_primary": "#1A1412",
        "bg_secondary": "#2C221E",
        "accent": "#D4A373",
        "accent_secondary": "#E9C46A",
        "text_primary": "#FEFAE0",
        "text_muted": "#CCD5AE",
    },
    "general": {
        "bg_primary": "#121629",
        "bg_secondary": "#232946",
        "accent": "#EEBBC3",
        "accent_secondary": "#B8C1EC",
        "text_primary": "#FFFFFE",
        "text_muted": "#B8C1EC",
    },
}

_CAMERA_MOTIONS = ["static", "slow_zoom_in", "slow_zoom_out", "static_subtle", "pan_up"]


def classify_visual_category(text: str) -> str:
    """Classifica a categoria visual principal a partir do tema/narração."""
    lower = text.lower()
    best_cat = "general"
    best_hits = 0
    for cat, keywords in _CATEGORY_KEYWORDS.items():
        hits = sum(1 for kw in keywords if kw in lower)
        if hits > best_hits:
            best_hits = hits
            best_cat = cat
    return best_cat


def extract_semantic_entities(text: str) -> List[str]:
    """Extrai conceitos e entidades-chave da narração para guiar a seleção visual."""
    stopwords = {
        "como", "para", "com", "que", "uma", "uns", "das", "dos", "nos", "nas",
        "por", "mais", "está", "estão", "são", "ser", "ter", "seu", "sua", "isso",
        "esse", "essa", "apenas", "sobre", "entre", "onde", "quando", "você",
        "já", "parou", "pensar", "nosso", "nossa", "dia", "real", "reais",
    }
    tokens = re.findall(r"[a-zA-ZÀ-ÿ0-9]+", text.lower())
    entities: List[str] = []
    for tok in tokens:
        if len(tok) >= 4 and tok not in stopwords and tok not in entities:
            entities.append(tok)
    return entities[:8]


class SceneIntelligenceEngine:
    """Motor de inteligência de cenas e direção visual para o DCF."""

    def define_visual_identity(self, topic: str) -> VisualIdentity:
        """Define a linguagem visual consistente para todo o projeto."""
        category = classify_visual_category(topic)
        palette = _PALETTES_BY_CATEGORY.get(category, _PALETTES_BY_CATEGORY["general"])
        return VisualIdentity(
            project_theme=topic,
            visual_category=category,
            palette=palette,
            typography={
                "font_family": "Arial",
                "max_font_size": 44,
                "subtitle_color": "#FFFFFF",
                "outline_color": "#000000",
            },
            image_style="clean_modern_editorial_16_9",
            contrast="high_legibility",
            lighting="balanced_studio_dark",
            composition="rule_of_thirds_16_9",
            camera_motions=list(_CAMERA_MOTIONS),
            transitions=["fade", "crossfade"],
            subtitle_style="clean_bottom_safe_margin",
            recurring_elements=["subtle_grid", "accent_bar", "progress_indicator"],
        )

    def build_scenes_for_topic(
        self,
        topic: str,
        target_duration_s: int = 50,
    ) -> tuple[VisualIdentity, List[SceneContract]]:
        """
        Gera cenas semanticamente estruturadas e dirigidas visualmente para o tema.
        """
        identity = self.define_visual_identity(topic)
        category = identity.visual_category

        if category == "ai_workplace":
            raw_scenes = [
                {
                    "narration": f"Você já percebeu como {topic.lower()} está mudando a rotina de equipes inteiras?",
                    "visual_description": "Abertura editorial com rede neural conectada a fluxo de trabalho corporativo",
                    "visual_prompt": "modern AI neural network connecting corporate workflow nodes, dark navy and cyan, 16:9",
                    "required": ["ai_network", "workflow", "modern_office"],
                    "transition": "fade",
                },
                {
                    "narration": "Tarefas repetitivas que antes levavam horas agora são automatizadas em segundos com apoio de inteligência artificial.",
                    "visual_description": "Diagrama de automação de processos mostrando ganho de tempo e eficiência operacional",
                    "visual_prompt": "clean automation pipeline illustration showing time reduction and efficiency, dark blue cyan",
                    "required": ["automation", "efficiency", "process_flow"],
                    "transition": "crossfade",
                },
                {
                    "narration": "Em vez de substituir pessoas, a tecnologia amplia a capacidade humana de análise, criação e tomada de decisão.",
                    "visual_description": "Colaboração entre inteligência humana e assistente de IA com indicadores de decisão",
                    "visual_prompt": "human and AI collaboration concept, strategic decision dashboard, clean editorial 16:9",
                    "required": ["human_ai_collaboration", "decision_making", "analytics"],
                    "transition": "crossfade",
                },
                {
                    "narration": "Empresas que integram IA aos seus processos ganham produtividade, reduzem erros e respondem mais rápido ao mercado.",
                    "visual_description": "Gráfico ascendente de produtividade empresarial e redução de falhas operacionais",
                    "visual_prompt": "business productivity growth chart and operational quality metrics, dark editorial",
                    "required": ["productivity_chart", "growth", "business_metrics"],
                    "transition": "crossfade",
                },
                {
                    "narration": "O futuro do trabalho pertence a quem aprende a dirigir ferramentas inteligentes com estratégia e propósito.",
                    "visual_description": "Encerramento minimalista com horizonte tecnológico e mensagem de liderança estratégica",
                    "visual_prompt": "minimalist dark horizon with glowing cyan geometric framing, executive closing",
                    "required": ["minimalist_closing", "leadership", "future_work"],
                    "transition": "fade",
                },
            ]
        else:
            raw_scenes = [
                {
                    "narration": f"Você já parou para pensar em como {topic} impacta decisões reais no dia a dia?",
                    "visual_description": f"Abertura visual temática sobre {topic} com composição equilibrada",
                    "visual_prompt": f"clean editorial visual introduction about {topic}, dark modern 16:9",
                    "required": extract_semantic_entities(topic) or ["editorial_intro"],
                    "transition": "fade",
                },
                {
                    "narration": f"Nos últimos anos, {topic} evoluiu rapidamente e trouxe novas formas de resolver problemas complexos.",
                    "visual_description": f"Contextualização visual de evolução e estrutura sobre {topic}",
                    "visual_prompt": f"structured visual context for {topic}, modern dark editorial",
                    "required": extract_semantic_entities(topic) or ["context"],
                    "transition": "crossfade",
                },
                {
                    "narration": "O ponto central está em unir método claro, execução consistente e validação contínua dos resultados.",
                    "visual_description": "Fluxo visual de método, execução e validação com hierarquia clara",
                    "visual_prompt": "clean 3-step method execution validation diagram, dark modern",
                    "required": ["method", "execution", "validation"],
                    "transition": "crossfade",
                },
                {
                    "narration": "Quando cada etapa conversa com a anterior, a qualidade final aparece de forma natural e mensurável.",
                    "visual_description": "Painel de métricas de qualidade e continuidade entre etapas",
                    "visual_prompt": "quality metrics and continuity dashboard, dark editorial 16:9",
                    "required": ["quality", "metrics", "continuity"],
                    "transition": "crossfade",
                },
                {
                    "narration": "Esse é o caminho para transformar ideias em entregas sólidas e profissionais.",
                    "visual_description": "Encerramento visual limpo com identidade consistente",
                    "visual_prompt": "clean minimalist dark closing frame with subtle accent",
                    "required": ["closing", "professional"],
                    "transition": "fade",
                },
            ]

        per_scene = max(6.0, round(target_duration_s / len(raw_scenes), 1))
        forbidden = _FORBIDDEN_BY_CATEGORY.get(category, _FORBIDDEN_BY_CATEGORY["general"])
        contracts: List[SceneContract] = []
        cursor = 0.0

        prev_template: Optional[str] = None
        for idx, item in enumerate(raw_scenes, start=1):
            sem = analyze_narration_semantics(item["narration"], topic)
            # Ritmo dinâmico conforme conteúdo narrado e tipo de plano
            word_count = len(item["narration"].split())
            dur = round(max(6.0, min(14.0, per_scene * (0.85 if word_count < 14 else 1.15 if word_count > 20 else 1.0))), 1)
            start_t = round(cursor, 2)
            end_t = round(cursor + dur, 2)
            cursor = end_t
            chosen_tpl = infer_visual_template(
                narration_text=item["narration"],
                visual_description=item["visual_description"],
                visual_category=category,
                required_elements=item["required"],
                previous_template=prev_template,
            )
            prev_template = chosen_tpl
            motion_pool = [m for m in _CAMERA_MOTIONS if m != "pan_right"] or list(_CAMERA_MOTIONS)
            contract = SceneContract(
                scene_id=f"scene_{idx}",
                narration_text=item["narration"],
                narration_start=start_t,
                narration_end=end_t,
                visual_description=item["visual_description"],
                visual_prompt=item["visual_prompt"],
                visual_category=category,
                required_visual_elements=item["required"],
                forbidden_visual_elements=list(forbidden),
                duration_seconds=dur,
                transition=item["transition"],
                camera_motion=motion_pool[(idx - 1) % len(motion_pool)],
                subtitle_text=item["narration"],
                visual_style=identity.image_style,
                visual_template=chosen_tpl,
                main_concept=sem["main_concept"],
                visual_subject=sem["visual_subject"],
                visual_action=sem["visual_action"],
                environment=sem["environment"],
                narrative_intent=sem["narrative_intent"],
                camera_direction=sem["camera_direction"],
                shot_type=sem["shot_type"],
            )
            contract.generation_prompt = build_scene_generation_prompt(contract)
            contracts.append(contract)

        from agents.video_director.cta_builder import UniversalCTABuilder
        contracts = UniversalCTABuilder().ensure_cta_scene(contracts, topic, identity)
        return identity, contracts


_TEMPLATE_RULES: List[tuple[str, List[str]]] = [
    ("statistics_template", ["%", "porcent", "estatístic", "dados", "número", "bilh", "milh", "pesquisa", "metrics", "data"]),
    ("chart_template", ["crescimento", "econôm", "produtividade", "lucro", "mercado", "retorno", "growth", "chart", "roi"]),
    ("flowchart_template", ["processo", "fluxo", "etapa", "automação", "automatiz", "tarefa", "regra", "pipeline", "flow", "method"]),
    ("network_template", ["rede", "neural", "conex", "ecossistema", "sistema", "integr", "network", "ai_network"]),
    ("timeline_template", ["ano", "futuro", "próximos", "evolução", "histór", "década", "transição", "timeline", "202", "203"]),
    ("comparison_template", ["antes", "depois", "humano", "equipe", "colabora", "versus", "vs", "diferença", "substitu", "collaboration"]),
    ("technology_template", ["código", "programa", "software", "interface", "máquina", "algoritmo", "nuvem", "tech", "code", "digital"]),
    ("cinematic_typography_template", ["imagine", "pergunta", "reflex", "conclus", "futuro do trabalho", "tese", "closing", "editorial"]),
]


def infer_visual_template(
    narration_text: str,
    visual_description: str = "",
    visual_category: str = "",
    required_elements: Optional[List[str]] = None,
    previous_template: Optional[str] = None,
) -> str:
    """Seleciona semanticamente o template visual mais adequado, evitando repetição consecutiva."""
    text = f"{narration_text} {visual_description} {visual_category} {' '.join(required_elements or [])}".lower()
    scored: List[tuple[int, str]] = []
    for tpl_name, keywords in _TEMPLATE_RULES:
        hits = sum(1 for kw in keywords if kw in text)
        scored.append((hits, tpl_name))
    scored.sort(key=lambda x: x[0], reverse=True)

    for _, tpl_name in scored:
        if tpl_name != previous_template:
            return tpl_name
    return scored[0][1]


_SEMANTIC_CONCEPT_MAP: List[tuple[List[str], Dict[str, str]]] = [
    (
        ["atendimento", "cliente", "suporte", "assistente virtual", "chatbot", "sac"],
        {
            "main_concept": "atendimento ao cliente automatizado por IA",
            "visual_subject": "atendente e interface de atendimento inteligente",
            "visual_action": "interagindo com sistema de IA para resolver solicitações de clientes",
            "environment": "central moderna de atendimento digital",
            "narrative_intent": "explicar aplicação prática de IA no atendimento",
            "shot_type": "medium",
            "camera_direction": "medium_shot",
        },
    ),
    (
        ["robô", "robôs", "linha de produção", "montagem", "fábrica", "industrial", "braços robóticos"],
        {
            "main_concept": "automação industrial com robôs",
            "visual_subject": "braços robóticos industriais",
            "visual_action": "executando tarefas repetitivas em linha de montagem",
            "environment": "fábrica moderna automatizada",
            "narrative_intent": "demonstrar substituição de tarefas repetitivas na indústria",
            "shot_type": "wide",
            "camera_direction": "wide_establishing_shot",
        },
    ),
    (
        ["documentos", "analisar", "milhares de", "leitura", "contratos", "relatórios"],
        {
            "main_concept": "análise automatizada de documentos por IA",
            "visual_subject": "analista de negócios e telas de processamento documental",
            "visual_action": "analisando milhares de documentos digitais em segundos",
            "environment": "escritório corporativo tecnológico",
            "narrative_intent": "evidenciar velocidade e escala da análise inteligente",
            "shot_type": "close_up",
            "camera_direction": "over_the_shoulder_close_up",
        },
    ),
    (
        ["história", "século", "império", "guerra", "civilização", "antigo", "revolução"],
        {
            "main_concept": "contexto histórico e evolução",
            "visual_subject": "cenário histórico e arquivos documentais",
            "visual_action": "retratando transformação histórica e cultural",
            "environment": "ambiente histórico preservado ou museu documental",
            "narrative_intent": "contextualizar eventos históricos com precisão",
            "shot_type": "wide",
            "camera_direction": "contemplative_wide_shot",
        },
    ),
    (
        ["educação", "aprender", "estudo", "carreira", "profissional", "habilidade", "ensino"],
        {
            "main_concept": "desenvolvimento profissional e educação",
            "visual_subject": "profissional ou estudante em ambiente de aprendizado",
            "visual_action": "estudando e aplicando novos conhecimentos práticos",
            "environment": "ambiente de estudo ou estúdio profissional iluminado",
            "narrative_intent": "inspirar aprendizado contínuo e evolução profissional",
            "shot_type": "medium",
            "camera_direction": "medium_editorial_shot",
        },
    ),
]


def analyze_narration_semantics(narration_text: str, topic: str = "") -> Dict[str, Any]:
    """
    Analisa semanticamente o trecho de narração para extrair sujeito, ação,
    ambiente, intenção narrativa, tipo de plano e descrição visual precisa.
    """
    text_lower = f"{narration_text} {topic}".lower()
    matched: Optional[Dict[str, str]] = None
    for triggers, profile in _SEMANTIC_CONCEPT_MAP:
        if any(t in text_lower for t in triggers):
            matched = dict(profile)
            break

    if matched is None:
        entities = extract_semantic_entities(narration_text or topic)
        subject = ", ".join(entities[:3]) if entities else (topic or "conceito central")
        matched = {
            "main_concept": topic or subject,
            "visual_subject": subject,
            "visual_action": f"representando visualmente {subject} em contexto real",
            "environment": "ambiente profissional contemporâneo coerente com o tema",
            "narrative_intent": "explicar com clareza o argumento narrado",
            "shot_type": "medium",
            "camera_direction": "medium_editorial_shot",
        }

    visual_description = (
        f"{matched['visual_subject']} {matched['visual_action']} em {matched['environment']}."
    )
    return {
        **matched,
        "visual_description": visual_description,
    }


def build_scene_generation_prompt(scene: SceneContract) -> str:
    """
    Constrói um prompt cinematográfico 16:9 específico para a cena a partir
    de sua representação semântica, evitando prompts genéricos repetitivos.
    """
    subject = scene.visual_subject or scene.main_concept or scene.visual_description
    action = scene.visual_action or "in a clear narrative moment"
    env = scene.environment or "modern documentary environment"
    shot = scene.camera_direction or scene.shot_type or "medium_shot"
    return (
        f"Professional cinematic documentary {shot} of {subject}, {action}, "
        f"set in {env}, realistic human proportions, natural lighting, "
        f"shallow depth of field, premium documentary cinematography, "
        f"realistic textures, 16:9 composition, no text, no watermark."
    )


# ---------------------------------------------------------------------------
# Entity-Based Visual Intelligence (Extração de Entidades & Planejamento)
# ---------------------------------------------------------------------------

@dataclass
class EntityVisualPlan:
    """Planejamento visual obrigatório para cada entidade nomeada no roteiro."""

    name: str
    entity_type: str  # person | company | university | location | product | event | organization | technology
    script_excerpts: List[str] = field(default_factory=list)
    narrative_importance: str = "medium"  # high | medium | low
    scenes_needed: int = 1
    expected_visual_material: str = "contextual_real_media"
    search_terms: List[str] = field(default_factory=list)
    found_sources: List[Dict[str, Any]] = field(default_factory=list)
    asset_quality: str = "none"  # high | medium | low | none
    license_conditions: str = "unverified"
    chronology_hint: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class FactualAlert:
    """Alerta editorial para afirmações factuais incompatíveis com evidências."""

    claim: str
    severity: str  # warning | critical
    evidence_summary: str
    recommendation: str
    requires_human_approval: bool = True

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


_ENTITY_KNOWLEDGE_HINTS: Dict[str, tuple[str, str, List[str]]] = {
    "mit": ("university", "campus_building_signage", ["MIT campus Cambridge Massachusetts", "Massachusetts Institute of Technology building"]),
    "massachusetts institute of technology": ("university", "campus_building_signage", ["MIT campus Cambridge Massachusetts", "MIT Great Dome"]),
    "harvard": ("university", "campus_building_signage", ["Harvard University campus", "Harvard Yard"]),
    "stanford": ("university", "campus_building_signage", ["Stanford University campus", "Stanford Main Quad"]),
    "scale ai": ("company", "company_office_logo_product", ["Scale AI office", "Scale AI logo", "Scale AI Alexandr Wang"]),
    "meta": ("company", "company_office_logo_product", ["Meta headquarters Menlo Park", "Meta logo"]),
    "google": ("company", "company_office_logo_product", ["Googleplex Mountain View", "Google office"]),
    "openai": ("company", "company_office_logo_product", ["OpenAI San Francisco office", "OpenAI logo"]),
    "microsoft": ("company", "company_office_logo_product", ["Microsoft Redmond campus", "Microsoft logo"]),
    "apple": ("company", "company_office_logo_product", ["Apple Park Cupertino", "Apple headquarters"]),
    "silicon valley": ("location", "identifiable_location", ["Silicon Valley California aerial", "Palo Alto tech hub"]),
    "san francisco": ("location", "identifiable_location", ["San Francisco skyline", "San Francisco downtown"]),
    "cambridge": ("location", "identifiable_location", ["Cambridge Massachusetts city", "Cambridge Charles River"]),
    "new york": ("location", "identifiable_location", ["New York City skyline", "Manhattan"]),
    "londres": ("location", "identifiable_location", ["London skyline", "London city"]),
    "london": ("location", "identifiable_location", ["London skyline", "London city"]),
    "paris": ("location", "identifiable_location", ["Paris Eiffel Tower", "Paris cityscape"]),
}

_COMMON_NON_ENTITIES = {
    "O", "A", "Os", "As", "Um", "Uma", "Em", "No", "Na", "Nos", "Nas", "De", "Do", "Da",
    "Por", "Para", "Com", "Sem", "Como", "Quando", "Onde", "Porque", "Mas", "Se", "Ao",
    "Aos", "Pelo", "Pela", "Isso", "Esse", "Essa", "Este", "Esta", "Ele", "Ela", "Eles",
    "Você", "Nós", "Hoje", "Agora", "Depois", "Antes", "Durante", "Sobre", "Entre",
    "Lições", "História", "Capítulo", "Cena", "Roteiro", "Introdução", "Conclusão",
    "The", "In", "On", "At", "To", "For", "With", "From", "By", "An", "And", "But",
}

_UNIVERSITY_CUES = ("universidade", "university", "institute", "instituto", "faculdade", "college", "mit", "harvard", "stanford", "oxford", "cambridge")
_COMPANY_CUES = ("ai", "inc", "corp", "ltd", "llc", "startup", "empresa", "companhia", "tech", "labs", "systems")
_LOCATION_CUES = ("cidade", "país", "vale", "valley", "francisco", "york", "london", "londres", "paris", "tokyo", "brasil", "estados unidos", "california", "massachusetts")
_TECH_CUES = ("ia", "inteligência artificial", "machine learning", "llm", "blockchain", "cloud", "gpu")


def _classify_entity_type(name: str, context: str) -> str:
    lower_name = name.lower()
    lower_ctx = context.lower()
    if lower_name in _ENTITY_KNOWLEDGE_HINTS:
        return _ENTITY_KNOWLEDGE_HINTS[lower_name][0]
    if any(cue in lower_name for cue in _UNIVERSITY_CUES) or any(f"aceito no {lower_name}" in lower_ctx or f"estudou na {lower_name}" in lower_ctx for _ in [1]):
        return "university"
    if any(cue in lower_name.split() for cue in _COMPANY_CUES) or any(
        p in lower_ctx for p in (f"fundou a {lower_name}", f"nasce a {lower_name}", f"empresa {lower_name}", f"investimento da {lower_name}")
    ):
        return "company"
    if any(cue in lower_name for cue in _LOCATION_CUES) or any(
        p in lower_ctx for p in (f"em {lower_name}", f"para {lower_name}", f"cidade de {lower_name}")
    ):
        return "location"
    if any(cue in lower_name for cue in _TECH_CUES):
        return "technology"
    # Multi-word capitalized name (e.g. "Alexandr Wang", "Elon Musk") -> likely person
    words = name.split()
    if len(words) >= 2 and all(w[0].isupper() for w in words if w):
        return "person"
    return "organization"


def _expected_material_for_type(entity_type: str) -> str:
    return {
        "person": "real_portrait_and_video",
        "company": "company_office_logo_product",
        "university": "campus_building_signage",
        "location": "identifiable_location",
        "product": "product_interface_or_hardware",
        "event": "historical_or_event_footage",
        "organization": "official_building_or_emblem",
        "technology": "real_equipment_or_operation",
    }.get(entity_type, "contextual_real_media")


def _default_search_terms(name: str, entity_type: str) -> List[str]:
    lower = name.lower()
    if lower in _ENTITY_KNOWLEDGE_HINTS:
        return list(_ENTITY_KNOWLEDGE_HINTS[lower][2])
    if entity_type == "person":
        return [f"{name} portrait", f"{name} interview", f"{name} conference"]
    if entity_type == "company":
        return [f"{name} headquarters", f"{name} office", f"{name} logo"]
    if entity_type == "university":
        return [f"{name} campus", f"{name} building"]
    if entity_type == "location":
        return [f"{name} skyline", f"{name} landmark"]
    return [name]


def extract_named_entities_from_script(script_text: str) -> List[EntityVisualPlan]:
    """
    Analisa todo o roteiro e extrai pessoas, empresas, universidades, locais,
    produtos, eventos e tecnologias, gerando um EntityVisualPlan por entidade.
    Independente de nicho; retorna lista vazia se não houver entidades nomeadas.
    """
    if not script_text or not script_text.strip():
        return []

    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", script_text) if s.strip()]
    # Captura sequências capitalizadas (ex: "Alexandr Wang", "Scale AI", "MIT", "Meta", "San Francisco")
    pattern = re.compile(r"\b(?:[A-ZÁÉÍÓÚÂÊÔÃÕÇ][a-zA-ZÀ-ÿ0-9\-]*|[A-Z]{2,})(?:\s+(?:[A-ZÁÉÍÓÚÂÊÔÃÕÇ][a-zA-ZÀ-ÿ0-9\-]*|[A-Z]{2,}))*\b")

    entity_map: Dict[str, Dict[str, Any]] = {}
    for sent in sentences:
        for match in pattern.finditer(sent):
            candidate = match.group(0).strip()
            if candidate in _COMMON_NON_ENTITIES or len(candidate) < 2:
                continue
            # Ignora palavras únicas no início da frase que não são siglas conhecidas
            if match.start() == 0 and " " not in candidate and not candidate.isupper() and candidate.lower() not in _ENTITY_KNOWLEDGE_HINTS:
                continue
            key = candidate.lower()
            if key not in entity_map:
                entity_map[key] = {
                    "name": candidate,
                    "excerpts": [],
                    "count": 0,
                }
            entity_map[key]["count"] += 1
            if sent not in entity_map[key]["excerpts"]:
                entity_map[key]["excerpts"].append(sent)

    plans: List[EntityVisualPlan] = []
    for key, info in entity_map.items():
        name = info["name"]
        context = " ".join(info["excerpts"])
        entity_type = _classify_entity_type(name, context)
        count = info["count"]
        importance = "high" if count >= 2 or entity_type in ("person", "company", "university") else "medium"
        year_match = re.search(r"\b(19\d{2}|20\d{2})\b", context)
        plans.append(
            EntityVisualPlan(
                name=name,
                entity_type=entity_type,
                script_excerpts=info["excerpts"][:4],
                narrative_importance=importance,
                scenes_needed=max(1, min(count, 4)),
                expected_visual_material=_expected_material_for_type(entity_type),
                search_terms=_default_search_terms(name, entity_type),
                chronology_hint=year_match.group(1) if year_match else None,
            )
        )
    return plans


def check_script_factual_consistency(script_text: str) -> List[FactualAlert]:
    """
    Verifica afirmações factuais relevantes no roteiro que afetam a escolha de cenas.
    Não altera o roteiro silenciosamente; retorna alertas para aprovação humana.
    """
    alerts: List[FactualAlert] = []
    lower = script_text.lower()

    if "scale ai" in lower and ("170 bilh" in lower or "170 billion" in lower or "us$ 170" in lower):
        alerts.append(
            FactualAlert(
                claim="Avaliação da Scale AI mencionada como US$ 170 bilhões.",
                severity="critical",
                evidence_summary=(
                    "O investimento da Meta em junho de 2025 avaliou a Scale AI em aproximadamente US$ 29 bilhões, "
                    "não US$ 170 bilhões."
                ),
                recommendation="Corrigir o valor para ~US$ 29 bilhões antes de gerar cenas ou narração.",
            )
        )

    if "scale ai" in lower and any(
        term in lower for term in ("integração de pagamentos", "processamento de pagamentos", "payment integration", "pagamentos")
    ):
        alerts.append(
            FactualAlert(
                claim="Descrição da Scale AI associada a integração de pagamentos.",
                severity="critical",
                evidence_summary=(
                    "A Scale AI atua em infraestrutura de dados para treinamento, anotação e avaliação de IA, "
                    "não em integração de pagamentos."
                ),
                recommendation="Substituir por cenas de anotação, avaliação e preparação de dados para IA.",
            )
        )

    return alerts
