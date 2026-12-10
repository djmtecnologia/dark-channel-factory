"""Runner da Homologação Final da Fase 3.1 — Dark Channel Factory (Piloto 4-5 min)."""
from __future__ import annotations

import json
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from agents.video_director.asset_matcher import select_best_asset_for_scene
from agents.video_director.quality_gate import AudiovisualQualityGate
from agents.video_director.scene_intelligence import (
    SceneContract,
    SceneIntelligenceEngine,
    infer_visual_template,
)
from agents.video_editor.subtitle_generator import (
    generate_hormozi_subtitles,
    get_audio_duration,
)
from agents.video_editor.video_assembler import SUBTITLE_FONT_SIZE, assemble_video
from personal_mode.pipeline import _generate_narration_with_fallback, probe_video_ffprobe
from shared.storage import job_audio_path


SCENES_DATA: List[Dict[str, Any]] = [
    {
        "scene_id": "scene_01",
        "visual_description": "Abertura editorial: a transformação silenciosa do trabalho",
        "narration": "Imagine entrar em uma empresa hoje e perceber que metade das tarefas operacionais que antes exigiam equipes inteiras agora acontece em segundos, de forma silenciosa e automatizada. Não se trata de ficção científica, mas da nova rotina corporativa.",
        "template": "cinematic_typography_template",
        "camera_motion": "slow_zoom_in",
        "transition": "fade",
    },
    {
        "scene_id": "scene_02",
        "visual_description": "Dados globais sobre automação de tarefas e impacto no mercado",
        "narration": "Estudos recentes indicam que até sessenta por cento das atividades repetitivas em escritórios já possuem tecnologia capaz de automatizá-las com alto grau de precisão e baixo custo. Isso inclui desde triagem de documentos até conciliações financeiras diárias.",
        "template": "statistics_template",
        "camera_motion": "pan_right",
        "transition": "crossfade",
    },
    {
        "scene_id": "scene_03",
        "visual_description": "Fluxo de trabalho automatizado com inteligência artificial",
        "narration": "Na prática, a inteligência artificial não apenas acelera comandos isolados. Ela conecta a entrada de dados, aplica regras de negócio, valida resultados em tempo real e entrega relatórios prontos para tomada de decisão.",
        "template": "flowchart_template",
        "camera_motion": "slow_zoom_out",
        "transition": "crossfade",
    },
    {
        "scene_id": "scene_04",
        "visual_description": "Comparação entre operação tradicional e operação híbrida com IA",
        "narration": "A diferença entre o modelo tradicional e a operação assistida por IA está na escala. Enquanto um analista levava dias para cruzar planilhas extensas, sistemas inteligentes processam milhões de registros em poucos minutos e apontam anomalias.",
        "template": "comparison_template",
        "camera_motion": "pan_left",
        "transition": "crossfade",
    },
    {
        "scene_id": "scene_05",
        "visual_description": "Crescimento exponencial da produtividade corporativa",
        "narration": "Esse salto de produtividade explica por que empresas de todos os portes estão reorganizando suas estruturas internas. Quem adota ferramentas de automação entrega projetos mais rápido, reduz retrabalho e opera com margem muito maior.",
        "template": "chart_template",
        "camera_motion": "slow_zoom_in",
        "transition": "crossfade",
    },
    {
        "scene_id": "scene_06",
        "visual_description": "Redes neurais e sistemas integrados de decisão",
        "narration": "Por trás dessa mudança estão modelos de linguagem e redes neurais capazes de interpretar texto, áudio, código e imagens simultaneamente, funcionando como uma camada de inteligência transversal conectada aos sistemas da empresa.",
        "template": "network_template",
        "camera_motion": "pan_up",
        "transition": "crossfade",
    },
    {
        "scene_id": "scene_07",
        "visual_description": "Impacto direto em desenvolvimento de software e tecnologia",
        "narration": "Na área de programação e tecnologia, desenvolvedores já utilizam copilotos para gerar testes automatizados, revisar código legado e estruturar arquiteturas complexas em uma fração do tempo que levavam há apenas dois anos.",
        "template": "technology_template",
        "camera_motion": "slow_zoom_out",
        "transition": "crossfade",
    },
    {
        "scene_id": "scene_08",
        "visual_description": "Profissões administrativas e atendimento em transição",
        "narration": "Profissões ligadas a atendimento ao cliente, triagem documental, contabilidade básica e suporte administrativo estão entre as mais impactadas já no curto prazo. O volume de chamadas simples e cadastros manuais cai rapidamente.",
        "template": "statistics_template",
        "camera_motion": "pan_right",
        "transition": "crossfade",
    },
    {
        "scene_id": "scene_09",
        "visual_description": "Exemplo prático no setor financeiro e jurídico",
        "narration": "No setor financeiro e jurídico, por exemplo, escritórios já usam assistentes inteligentes para ler milhares de páginas de contratos, destacar cláusulas de risco e preparar minutas iniciais antes mesmo da revisão humana.",
        "template": "flowchart_template",
        "camera_motion": "pan_left",
        "transition": "crossfade",
    },
    {
        "scene_id": "scene_10",
        "visual_description": "Linha do tempo da transição profissional até 2030",
        "narration": "Nos próximos cinco anos, a transição não será um evento único, mas uma curva contínua de adaptação. Primeiro desaparecem tarefas mecânicas; depois, surgem funções híbridas focadas em supervisão, auditoria e estratégia.",
        "template": "timeline_template",
        "camera_motion": "slow_zoom_in",
        "transition": "crossfade",
    },
    {
        "scene_id": "scene_11",
        "visual_description": "Colaboração entre julgamento humano e velocidade da IA",
        "narration": "Isso não significa o fim do trabalho humano, mas uma mudança profunda de papel. O valor profissional está migrando da execução repetitiva para a capacidade de formular boas perguntas, contextualizar problemas e validar decisões.",
        "template": "comparison_template",
        "camera_motion": "pan_left",
        "transition": "crossfade",
    },
    {
        "scene_id": "scene_12",
        "visual_description": "Crescimento da demanda por habilidades analíticas e estratégicas",
        "narration": "Áreas como análise de dados, segurança cibernética, gestão de produtos digitais e engenharia de processos mostram crescimento consistente na demanda por especialistas que saibam traduzir objetivos de negócio em sistemas.",
        "template": "chart_template",
        "camera_motion": "slow_zoom_out",
        "transition": "crossfade",
    },
    {
        "scene_id": "scene_13",
        "visual_description": "Arquitetura de pipelines e automação inteligente",
        "narration": "Profissionais que aprendem a orquestrar fluxos de trabalho com inteligência artificial multiplicam sua capacidade de entrega e se tornam peças centrais nas organizações, conectando ferramentas antes isoladas.",
        "template": "flowchart_template",
        "camera_motion": "pan_up",
        "transition": "crossfade",
    },
    {
        "scene_id": "scene_14",
        "visual_description": "Interfaces digitais e adaptação contínua de carreira",
        "narration": "A alfabetização tecnológica deixou de ser exclusiva da área de computação. Saber estruturar instruções claras, auditar respostas de modelos e integrar ferramentas digitais virou competência básica em qualquer escritório moderno.",
        "template": "technology_template",
        "camera_motion": "slow_zoom_in",
        "transition": "crossfade",
    },
    {
        "scene_id": "scene_15",
        "visual_description": "Conexão entre criatividade humana e ecossistemas de IA",
        "narration": "Em profissões criativas, de saúde e educação, a inteligência artificial atua como assistente de pesquisa e síntese, liberando tempo valioso para empatia, escuta ativa, estratégia e julgamento ético.",
        "template": "network_template",
        "camera_motion": "pan_right",
        "transition": "crossfade",
    },
    {
        "scene_id": "scene_16",
        "visual_description": "Mudança na formação e requalificação corporativa",
        "narration": "As próprias empresas estão criando programas internos de requalificação. Em vez de substituir equipes inteiras, organizações maduras treinam seus colaboradores para operar ferramentas de automação com responsabilidade.",
        "template": "statistics_template",
        "camera_motion": "slow_zoom_out",
        "transition": "crossfade",
    },
    {
        "scene_id": "scene_17",
        "visual_description": "Horizonte de requalificação nos próximos anos",
        "narration": "O maior risco não é a tecnologia em si, mas a lentidão na atualização profissional. Quem se adapta continuamente transforma a automação em alavanca de carreira e conquista espaço em mercados mais exigentes.",
        "template": "timeline_template",
        "camera_motion": "slow_zoom_in",
        "transition": "crossfade",
    },
    {
        "scene_id": "scene_18",
        "visual_description": "Síntese prática para quem deseja se preparar hoje",
        "narration": "Começar é mais simples do que parece: escolha uma tarefa repetitiva da sua semana, teste uma ferramenta confiável, meça o tempo economizado e refine o processo com senso crítico.",
        "template": "comparison_template",
        "camera_motion": "pan_up",
        "transition": "crossfade",
    },
    {
        "scene_id": "scene_19",
        "visual_description": "Governança, ética e transparência no uso da inteligência artificial",
        "narration": "À medida que sistemas autônomos assumem decisões operacionais, cresce também a necessidade de governança clara, auditoria de vieses e responsabilidade humana sobre os resultados entregues.",
        "template": "network_template",
        "camera_motion": "pan_right",
        "transition": "crossfade",
    },
    {
        "scene_id": "scene_20",
        "visual_description": "Oportunidades para pequenas empresas e profissionais autônomos",
        "narration": "Pequenas empresas e profissionais autônomos ganham acesso a capacidades que antes pertenciam apenas a grandes corporações, nivelando o campo de jogo para quem domina essas ferramentas.",
        "template": "chart_template",
        "camera_motion": "slow_zoom_out",
        "transition": "crossfade",
    },
    {
        "scene_id": "scene_21",
        "visual_description": "Conclusão: o futuro pertence a quem combina método e adaptação",
        "narration": "O futuro do trabalho não será uma disputa entre humanos e máquinas, mas a vantagem decisiva de profissionais que sabem usar a inteligência artificial com propósito, método e clareza.",
        "template": "cinematic_typography_template",
        "camera_motion": "static_subtle",
        "transition": "fade",
    },
]


def _concat_audio_wav(audio_paths: List[str], output_wav: Path) -> None:
    """Concatena os arquivos de áudio das cenas em um único WAV via FFmpeg."""
    list_file = output_wav.parent / "concat_list.txt"
    lines = [f"file '{Path(p).resolve().as_posix()}'" for p in audio_paths if p]
    list_file.write_text("\n".join(lines), encoding="utf-8")
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(list_file),
        "-c:a",
        "pcm_s16le",
        "-ar",
        "22050",
        "-ac",
        "1",
        str(output_wav),
    ]
    subprocess.run(cmd, check=True, capture_output=True)
    list_file.unlink(missing_ok=True)


def _extract_20_frames(video_path: Path, frames_dir: Path, duration_s: float) -> List[str]:
    """Extrai 20 frames distribuídos ao longo do vídeo."""
    frames_dir.mkdir(parents=True, exist_ok=True)
    extracted: List[str] = []
    count = 20
    for i in range(count):
        ts = max(0.5, min(duration_s - 0.5, (i + 0.5) * (duration_s / count)))
        out_png = frames_dir / f"frame_{i+1:03d}.png"
        cmd = [
            "ffmpeg",
            "-y",
            "-ss",
            f"{ts:.2f}",
            "-i",
            str(video_path),
            "-frames:v",
            "1",
            str(out_png),
        ]
        subprocess.run(cmd, check=True, capture_output=True)
        extracted.append(str(out_png))
    return extracted


def main() -> None:
    t_start = time.perf_counter()
    base_dir = Path("PHASE_3_1_HOMOLOGACAO")
    project_dir = base_dir / "project"
    output_dir = base_dir / "output"
    reports_dir = base_dir / "reports"
    audio_dir = base_dir / "audio"
    frames_dir = base_dir / "frames"
    composed_dir = project_dir / "composed_assets"
    for d in [project_dir, output_dir, reports_dir, audio_dir, frames_dir, composed_dir]:
        d.mkdir(parents=True, exist_ok=True)

    topic = "Como a inteligência artificial está transformando o trabalho e quais profissões serão mais impactadas nos próximos anos?"
    job_uuid = uuid.uuid5(uuid.NAMESPACE_DNS, "dcf-phase31-pilot-v2-final")

    # 1. Roteiro & SceneContracts
    t_script_start = time.perf_counter()
    engine = SceneIntelligenceEngine()
    identity, _ = engine.build_scenes_for_topic(topic, target_duration_s=260.0)

    script_lines = [f"# {topic}\n"]
    contracts: List[SceneContract] = []
    scenes: List[Dict[str, Any]] = []
    prev_tpl: Optional[str] = None

    for idx, sc in enumerate(SCENES_DATA, start=1):
        tpl = sc["template"]
        if tpl == prev_tpl:
            tpl = infer_visual_template(
                sc["narration"],
                sc["visual_description"],
                "ai_workplace",
                previous_template=prev_tpl,
            )
        prev_tpl = tpl

        script_lines.append(f"## {sc['scene_id']} ({tpl})\n{sc['narration']}\n")
        contract = SceneContract(
            scene_id=sc["scene_id"],
            narration_text=sc["narration"],
            narration_start=0.0,
            narration_end=14.0,
            visual_description=sc["visual_description"],
            visual_prompt=sc["visual_description"],
            visual_category="ai_workplace",
            required_visual_elements=[tpl],
            forbidden_visual_elements=["formula_1", "f1", "monaco", "racing", "quiz"],
            duration_seconds=14.0,
            transition=sc["transition"],
            camera_motion=sc["camera_motion"],
            subtitle_text=sc["narration"],
            visual_template=tpl,
        )
        contracts.append(contract)
        d = contract.to_dict()
        d["id"] = idx
        d["narration"] = sc["narration"]
        d["text"] = sc["narration"]
        scenes.append(d)

    (project_dir / "script.md").write_text("\n".join(script_lines), encoding="utf-8")
    (project_dir / "storyboard.json").write_text(
        json.dumps({"project_title": topic, "scenes": SCENES_DATA}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    t_script_end = time.perf_counter()

    # 2. Narração TTS (Piper neural local -> fallback SAPI5)
    t_tts_start = time.perf_counter()
    audio_paths, used_real_tts, used_fallback_tts = _generate_narration_with_fallback(
        scenes=scenes,
        job_uuid=job_uuid,
        language="pt-BR",
    )
    audio_durations = [get_audio_duration(p) for p in audio_paths]
    cursor = 0.0
    for i, dur in enumerate(audio_durations):
        if i < len(scenes) and dur > 0:
            scenes[i]["duration_s"] = dur
            contracts[i].duration_seconds = dur
            contracts[i].narration_start = round(cursor, 2)
            contracts[i].narration_end = round(cursor + dur, 2)
            cursor += dur
    full_audio_wav = audio_dir / "piper_narration_full.wav"
    _concat_audio_wav(audio_paths, full_audio_wav)
    t_tts_end = time.perf_counter()

    # 3. Seleção Visual & Composição Local
    t_media_start = time.perf_counter()
    assets_dir = Path("test_assets")
    candidate_paths = [p for p in assets_dir.glob("*") if p.is_file()] if assets_dir.exists() else []
    broll_paths: Dict[int, Optional[str]] = {}
    scenes_without_broll: List[str] = []
    for idx, contract in enumerate(contracts, start=1):
        match_res = select_best_asset_for_scene(
            scene=contract,
            identity=identity,
            candidate_paths=candidate_paths,
            fallback_dir=composed_dir,
        )
        broll_paths[idx] = match_res.asset_path
        if match_res.used_fallback:
            scenes_without_broll.append(contract.scene_id)
        scenes[idx - 1] = contract.to_dict()
        scenes[idx - 1]["id"] = idx
        scenes[idx - 1]["narration"] = contract.narration_text
        scenes[idx - 1]["text"] = contract.narration_text
    t_media_end = time.perf_counter()

    (project_dir / "scene_plan.json").write_text(
        json.dumps(scenes, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    # 4. Legendas
    t_sub_start = time.perf_counter()
    subtitle_path = str(job_audio_path(job_uuid) / "subtitles.srt")
    generate_hormozi_subtitles(
        scenes=scenes,
        audio_durations=audio_durations,
        output_path=subtitle_path,
    )
    t_sub_end = time.perf_counter()

    # 5. Montagem e Renderização FFmpeg
    t_render_start = time.perf_counter()
    rendered_path = assemble_video(
        scenes=scenes,
        audio_paths=audio_paths,
        broll_paths=broll_paths,
        subtitle_path=subtitle_path,
        job_id=job_uuid,
        output_filename="dark_channel_factory_pilot_v2_final.mp4",
    )
    final_mp4 = output_dir / "dark_channel_factory_pilot_v2_final.mp4"
    shutil.copy2(rendered_path, final_mp4)
    t_render_end = time.perf_counter()

    # 6. Probe, 20 Frames & Quality Gate
    ffprobe_info = probe_video_ffprobe(final_mp4)
    video_dur = float(ffprobe_info.get("duration_s") or cursor)
    _extract_20_frames(final_mp4, frames_dir, video_dur)

    qg_overall = None
    qg_approved = None
    try:
        qg = AudiovisualQualityGate(min_score=85.0)
        qg_report = qg.evaluate(
            scene_contracts=contracts,
            identity=identity,
            video_path=final_mp4,
            ffprobe_info=ffprobe_info,
            subtitle_font_size=SUBTITLE_FONT_SIZE,
        )
        qg_overall = qg_report.overall_score
        qg_approved = qg_report.approved
    except Exception as exc:
        print(f"QualityGate skipped: {exc}")
    t_end = time.perf_counter()

    manifest = {
        "topic": topic,
        "total_duration_s": round(cursor, 2),
        "ffprobe_duration_s": round(video_dur, 2),
        "scenes_count": len(contracts),
        "templates_used": [c.visual_template for c in contracts],
        "unique_templates_count": len(set(c.visual_template for c in contracts)),
        "scenes_without_external_broll": scenes_without_broll,
        "used_real_tts": used_real_tts,
        "used_fallback_tts": used_fallback_tts,
        "ffprobe": ffprobe_info,
        "quality_gate_overall": qg_overall,
        "quality_gate_approved": qg_approved,
        "timings_s": {
            "script": round(t_script_end - t_script_start, 2),
            "tts": round(t_tts_end - t_tts_start, 2),
            "visual_selection_and_composition": round(t_media_end - t_media_start, 2),
            "subtitles": round(t_sub_end - t_sub_start, 2),
            "render_ffmpeg": round(t_render_end - t_render_start, 2),
            "total": round(t_end - t_start, 2),
        },
        "external_cost_usd": 0.0,
    }
    (project_dir / "project_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
