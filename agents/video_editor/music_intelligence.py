"""
Music Intelligence & Selection Engine (Sprint P0.17).
Analisa o roteiro completo para gerar um MusicDirectionBrief editorial,
selecionar ou compor trilha instrumental cinematográfica sem zumbidos/drones isolados,
e planejar a evolução musical contínua ao longo do documentário.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Dict, List


@dataclass
class MusicDirectionBrief:
    documentary_genre: str
    music_genre: str
    music_style: str
    emotional_profile: str
    dominant_mood: str
    secondary_moods: List[str]
    tempo_bpm_range: str
    instrumentation: List[str]
    rhythmic_intensity: str
    tension_curve: List[Dict[str, Any]]
    music_reference_keywords: List[str]
    vocal_policy: str
    music_selection_reason: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


_PROFILE_DEFINITIONS: Dict[str, Dict[str, Any]] = {
    "tecnocracia_investigacao": {
        "keywords": (
            "tecnocracia", "tecnocrata", "algoritmo", "vigilância", "controle",
            "poder", "howard scott", "decisões invisíveis", "democracia", "especialistas",
        ),
        "documentary_genre": "investigative_historical_documentary",
        "music_genre": "cinematic_investigative_suspense",
        "music_style": "orchestral_hybrid_suspense",
        "emotional_profile": "curiosity_to_escalating_tension_and_reflection",
        "dominant_mood": "suspense",
        "secondary_moods": ["investigation", "tension", "drama", "reflection"],
        "tempo_bpm_range": "72-92",
        "instrumentation": [
            "low_strings_cello_contrabass",
            "orchestral_string_textures",
            "subtle_rhythmic_pulse",
            "moderate_cinematic_percussion",
            "muted_piano_accents",
        ],
        "rhythmic_intensity": "moderate_progressive",
        "music_reference_keywords": [
            "cinematic_suspense", "investigative_documentary", "orchestral_tension",
            "power_and_control", "no_vocals", "no_generic_edm",
        ],
        "vocal_policy": "strictly_instrumental_no_vocals",
        "music_selection_reason": (
            "Roteiro investigativo sobre poder, controle e decisões invisíveis exige "
            "suspense instrumental cinematográfico com cordas graves, texturas orquestrais, "
            "pulsação rítmica discreta e tensão crescente, sem vocais ou zumbidos contínuos."
        ),
    },
    "historia": {
        "keywords": ("império", "século", "guerra", "civilização", "revolução", "antigo", "dinastia", "idade média"),
        "documentary_genre": "historical_documentary",
        "music_genre": "orchestral_historical_score",
        "music_style": "classical_cinematic_orchestra",
        "emotional_profile": "solemn_discovery_and_historical_weight",
        "dominant_mood": "drama",
        "secondary_moods": ["mystery", "reflection", "tension"],
        "tempo_bpm_range": "64-84",
        "instrumentation": ["orchestral_strings", "french_horn", "timpani", "harp", "solo_cello"],
        "rhythmic_intensity": "measured_stately",
        "music_reference_keywords": ["historical_orchestral", "documentary_score", "period_atmosphere"],
        "vocal_policy": "strictly_instrumental_no_vocals",
        "music_selection_reason": "Narrativa histórica pede orquestração clássica documental com peso dramático.",
    },
    "biografia": {
        "keywords": ("nasceu", "infância", "trajetória", "legado", "vida de", "biografia", "memórias"),
        "documentary_genre": "biographical_documentary",
        "music_genre": "emotional_progressive_score",
        "music_style": "intimate_piano_and_strings",
        "emotional_profile": "empathy_struggle_and_legacy",
        "dominant_mood": "reflection",
        "secondary_moods": ["drama", "inspiration"],
        "tempo_bpm_range": "68-88",
        "instrumentation": ["solo_piano", "warm_strings", "acoustic_cello", "subtle_woodwinds"],
        "rhythmic_intensity": "gentle_flowing",
        "music_reference_keywords": ["emotional_piano", "biographical_score", "progressive_strings"],
        "vocal_policy": "strictly_instrumental_no_vocals",
        "music_selection_reason": "Biografia requer trilha emocional e progressiva centrada em piano e cordas.",
    },
    "ciencia": {
        "keywords": ("ciência", "universo", "átomo", "experimento", "descoberta", "física", "biologia", "espaço"),
        "documentary_genre": "science_discovery_documentary",
        "music_genre": "ambient_cinematic_discovery",
        "music_style": "minimalist_electronic_orchestral",
        "emotional_profile": "wonder_exploration_and_revelation",
        "dominant_mood": "mystery",
        "secondary_moods": ["inspiration", "reflection"],
        "tempo_bpm_range": "76-96",
        "instrumentation": ["marimba_arpeggios", "warm_synth_pads", "strings", "soft_piano"],
        "rhythmic_intensity": "curious_pulsing",
        "music_reference_keywords": ["scientific_discovery", "wonder", "exploration_score"],
        "vocal_policy": "strictly_instrumental_no_vocals",
        "music_selection_reason": "Documentário científico pede música de descoberta e exploração com pulsação curiosa.",
    },
    "economia": {
        "keywords": ("economia", "mercado", "inflação", "banco central", "pib", "dívida", "bolsa", "moeda"),
        "documentary_genre": "economic_analysis_documentary",
        "music_genre": "analytical_moderate_tension",
        "music_style": "minimalist_percussive_score",
        "emotional_profile": "analytical_urgency_and_consequence",
        "dominant_mood": "investigation",
        "secondary_moods": ["tension", "drama"],
        "tempo_bpm_range": "84-102",
        "instrumentation": ["pizzicato_strings", "muted_piano", "light_percussion", "bass_pulse"],
        "rhythmic_intensity": "analytical_steady",
        "music_reference_keywords": ["analytical_tension", "financial_documentary", "steady_pulse"],
        "vocal_policy": "strictly_instrumental_no_vocals",
        "music_selection_reason": "Tema econômico pede tensão moderada e ritmo analítico preciso.",
    },
    "superacao": {
        "keywords": ("superação", "resiliência", "vencer", "obstáculo", "coragem", "conquista", "esperança"),
        "documentary_genre": "inspirational_documentary",
        "music_genre": "uplifting_cinematic_crescendo",
        "music_style": "inspiring_orchestral_build",
        "emotional_profile": "adversity_to_triumph",
        "dominant_mood": "inspiration",
        "secondary_moods": ["drama", "reflection"],
        "tempo_bpm_range": "78-104",
        "instrumentation": ["piano", "soaring_strings", "cinematic_drums", "acoustic_guitar"],
        "rhythmic_intensity": "building_uplifting",
        "music_reference_keywords": ["inspiring_crescendo", "triumph", "emotional_build"],
        "vocal_policy": "strictly_instrumental_no_vocals",
        "music_selection_reason": "História de superação pede trilha inspiradora e crescente.",
    },
    "geopolitica": {
        "keywords": ("geopolítica", "fronteira", "tratado", "potência", "aliança", "conflito", "soberania", "diplomacia"),
        "documentary_genre": "geopolitical_documentary",
        "music_genre": "strategic_dramatic_score",
        "music_style": "dark_orchestral_brass_and_strings",
        "emotional_profile": "strategic_tension_and_global_stakes",
        "dominant_mood": "tension",
        "secondary_moods": ["investigation", "drama"],
        "tempo_bpm_range": "74-94",
        "instrumentation": ["low_brass", "ostinato_strings", "taiko_percussion", "contrabass"],
        "rhythmic_intensity": "strategic_driving",
        "music_reference_keywords": ["geopolitical_drama", "strategic_tension", "orchestral_stakes"],
        "vocal_policy": "strictly_instrumental_no_vocals",
        "music_selection_reason": "Geopolítica exige atmosfera dramática e estratégica com peso orquestral.",
    },
}


def analyze_script_for_music(script_text: str, topic: str = "") -> MusicDirectionBrief:
    """Analisa o roteiro completo e gera o MusicDirectionBrief editorial."""
    combined = f"{topic}\n{script_text}".lower()

    best_profile_key = "tecnocracia_investigacao"
    best_score = -1
    for key, cfg in _PROFILE_DEFINITIONS.items():
        score = sum(1 for kw in cfg["keywords"] if kw in combined)
        if score > best_score:
            best_score = score
            best_profile_key = key

    cfg = _PROFILE_DEFINITIONS[best_profile_key]

    if best_profile_key == "tecnocracia_investigacao":
        tension_curve = [
            {"phase": "abertura", "progress_range": [0.0, 0.12], "mood": "suspense", "intensity": 0.55, "note": "Suspense e curiosidade"},
            {"phase": "contextualizacao", "progress_range": [0.12, 0.28], "mood": "investigation", "intensity": 0.62, "note": "Investigação"},
            {"phase": "historia_tecnocracia", "progress_range": [0.28, 0.50], "mood": "drama", "intensity": 0.58, "note": "Atmosfera documental histórica"},
            {"phase": "desenvolvimento", "progress_range": [0.50, 0.72], "mood": "tension", "intensity": 0.80, "note": "Tensão crescente"},
            {"phase": "consequencias_sociais", "progress_range": [0.72, 0.88], "mood": "drama", "intensity": 0.72, "note": "Drama e reflexão"},
            {"phase": "conclusao", "progress_range": [0.88, 1.0], "mood": "reflection", "intensity": 0.48, "note": "Encerramento reflexivo"},
        ]
    else:
        sec = cfg["secondary_moods"]
        tension_curve = [
            {"phase": "abertura", "progress_range": [0.0, 0.15], "mood": cfg["dominant_mood"], "intensity": 0.55, "note": "Abertura temática"},
            {"phase": "desenvolvimento", "progress_range": [0.15, 0.55], "mood": sec[0] if sec else cfg["dominant_mood"], "intensity": 0.68, "note": "Desenvolvimento narrativo"},
            {"phase": "climax", "progress_range": [0.55, 0.85], "mood": sec[1] if len(sec) > 1 else cfg["dominant_mood"], "intensity": 0.82, "note": "Clímax emocional"},
            {"phase": "conclusao", "progress_range": [0.85, 1.0], "mood": sec[-1] if sec else "reflection", "intensity": 0.50, "note": "Conclusão e CTA"},
        ]

    return MusicDirectionBrief(
        documentary_genre=cfg["documentary_genre"],
        music_genre=cfg["music_genre"],
        music_style=cfg["music_style"],
        emotional_profile=cfg["emotional_profile"],
        dominant_mood=cfg["dominant_mood"],
        secondary_moods=list(cfg["secondary_moods"]),
        tempo_bpm_range=cfg["tempo_bpm_range"],
        instrumentation=list(cfg["instrumentation"]),
        rhythmic_intensity=cfg["rhythmic_intensity"],
        tension_curve=tension_curve,
        music_reference_keywords=list(cfg["music_reference_keywords"]),
        vocal_policy=cfg["vocal_policy"],
        music_selection_reason=cfg["music_selection_reason"],
    )
