"""
Universal CTA Builder — Dark Channel Factory.
Garante que todo vídeo produzido pelo DCF termine com uma cena específica de
encerramento narrada, convidando o espectador a curtir, inscrever-se e comentar
qual tema gostaria de ver nos próximos vídeos.
"""
from __future__ import annotations

from typing import List, Optional

from agents.video_director.scene_intelligence import (
    SceneContract,
    VisualIdentity,
    build_scene_generation_prompt,
)

GLOBAL_VIDEO_CTA_ENABLED: bool = True

_THEME_QUESTIONS = {
    "ai_workplace": "qual outra transformação da inteligência artificial você gostaria de ver explicada aqui no canal?",
    "technology": "qual tecnologia você gostaria que explorássemos no próximo vídeo?",
    "history": "qual outro acontecimento histórico você gostaria de conhecer em detalhes por aqui?",
    "finance": "qual tema de economia ou investimentos você gostaria de ver no próximo vídeo?",
    "education": "qual habilidade ou assunto profissional você gostaria de aprender nos próximos vídeos?",
    "general": "qual tema você gostaria de ver nos próximos vídeos aqui no canal?",
}


class UniversalCTABuilder:
    """Constrói e injeta a cena obrigatória de CTA no encerramento de qualquer vídeo."""

    DEFAULT_DURATION_S: float = 18.0
    MIN_DURATION_S: float = 15.0
    MAX_DURATION_S: float = 25.0

    def build_cta_narration(
        self,
        topic: str,
        visual_category: str = "general",
        channel_name: Optional[str] = None,
    ) -> str:
        """
        Gera narração natural de encerramento adaptada ao tema, contendo
        obrigatoriamente os três convites: curtir, inscrever-se e comentar o próximo tema.
        """
        question = _THEME_QUESTIONS.get(visual_category, _THEME_QUESTIONS["general"])
        channel_ref = f" no {channel_name}" if channel_name else " no canal"
        return (
            f"Se você gostou deste conteúdo sobre {topic}, deixe seu like e inscreva-se{channel_ref} "
            f"para acompanhar os próximos vídeos. E agora quero saber de você: {question} "
            f"Escreva nos comentários, pois sua sugestão pode ser o assunto do nosso próximo vídeo!"
        )

    def build_cta_scene(
        self,
        topic: str,
        identity: VisualIdentity,
        start_time: float,
        scene_index: int,
        channel_name: Optional[str] = None,
    ) -> SceneContract:
        """Cria o SceneContract completo para a cena de encerramento com CTA."""
        narration = self.build_cta_narration(
            topic=topic,
            visual_category=identity.visual_category,
            channel_name=channel_name,
        )
        dur = self.DEFAULT_DURATION_S
        scene = SceneContract(
            scene_id=f"scene_{scene_index:02d}_cta",
            narration_text=narration,
            narration_start=round(start_time, 2),
            narration_end=round(start_time + dur, 2),
            visual_description=(
                f"Cena de encerramento editorial sobre {topic} com espaço limpo para "
                "elementos discretos de curtir, inscrever-se e comentar."
            ),
            visual_prompt=(
                f"Clean cinematic closing studio scene related to {topic}, balanced dark editorial "
                "composition with clear negative space for subscribe and like graphics, 16:9, no watermark"
            ),
            visual_category=identity.visual_category,
            required_visual_elements=["closing_studio", "cta_outro", "clean_composition"],
            forbidden_visual_elements=list(identity.recurring_elements[:0]) + ["formula_1", "quiz"],
            duration_seconds=dur,
            transition="fade",
            camera_motion="slow_zoom_out",
            subtitle_text=narration,
            visual_style="modern_editorial_dark",
            visual_template="cta_closing_template",
            main_concept=f"encerramento e chamada para ação sobre {topic}",
            visual_subject="ambiente editorial de encerramento com elementos sutis de engajamento",
            visual_action="convidando o espectador a curtir, inscrever-se e comentar o próximo tema",
            environment="estúdio editorial limpo coerente com a identidade do canal",
            narrative_intent="engajar audiência com CTA completo ao final do vídeo",
            camera_direction="contemplative_wide_shot",
            shot_type="wide",
            is_cta=True,
        )
        scene.generation_prompt = build_scene_generation_prompt(scene)
        return scene

    def ensure_cta_scene(
        self,
        scenes: List[SceneContract],
        topic: str,
        identity: VisualIdentity,
        channel_name: Optional[str] = None,
    ) -> List[SceneContract]:
        """
        Garante que a lista de cenas termine com uma cena de CTA válida quando
        GLOBAL_VIDEO_CTA_ENABLED estiver ativo.
        """
        if not GLOBAL_VIDEO_CTA_ENABLED:
            return scenes
        if scenes and scenes[-1].is_cta:
            return scenes
        start_time = sum(s.duration_seconds for s in scenes)
        cta_scene = self.build_cta_scene(
            topic=topic,
            identity=identity,
            start_time=start_time,
            scene_index=len(scenes) + 1,
            channel_name=channel_name,
        )
        return [*scenes, cta_scene]
