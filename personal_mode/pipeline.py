"""Pipeline audiovisual end-to-end para o Personal Mode (DCF_MODE=personal)."""
from __future__ import annotations

import json
import os
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from agents.video_director.asset_matcher import select_best_asset_for_scene
from agents.video_director.public_media_scout import AssetLicenseRecord, PublicMediaScout
from agents.video_director.quality_gate import AudiovisualQualityGate
from agents.video_director.scene_intelligence import SceneIntelligenceEngine
from agents.video_editor.subtitle_generator import (
    generate_hormozi_subtitles,
    get_audio_duration,
)
from agents.video_editor.tts_engine import generate_full_narration, get_voice_for_language
from agents.video_editor.video_assembler import SUBTITLE_FONT_SIZE, assemble_video
from personal_mode.config import PersonalModeConfig
from personal_mode.cost_tracker import CostTracker
from personal_mode.store import PersonalProjectStore, ProjectStatus
from shared.logger import get_logger
from shared.storage import job_audio_path

logger = get_logger(__name__)


@dataclass
class PipelineResult:
    """Resultado da execução do pipeline audiovisual no Personal Mode."""

    project_id: str
    status: str
    video_path: str
    audio_paths: List[str]
    subtitle_path: Optional[str]
    scenes: List[Dict[str, Any]]
    duration_s: float
    used_real_tts: bool
    used_fallback_tts: bool
    used_local_assets: bool
    ffprobe_info: Dict[str, Any]
    quality_report: Optional[Dict[str, Any]] = None


def _build_structured_ptbr_scenes(topic: str, target_duration_s: int = 40) -> List[Dict[str, Any]]:
    """
    Gera um roteiro estruturado em pt-BR (abertura, desenvolvimento, encerramento)
    quando não há LLM local/remoto disponível, sem custos.
    """
    per_scene = max(6.0, round(target_duration_s / 5.0, 1))
    return [
        {
            "id": 1,
            "scene_id": "scene_1",
            "order": 1,
            "scene_type": "hook",
            "narrative_purpose": "Abertura e gancho inicial",
            "emotion": "curiosity",
            "duration_s": per_scene,
            "text": f"Você já parou para pensar em como {topic} está transformando o nosso dia a dia?",
            "narration": f"Você já parou para pensar em como {topic} está transformando o nosso dia a dia?",
            "b_roll_visual": "Abertura tecnológica com gráfico de fluxo",
            "b_roll_query": "technology abstract",
            "transition_in": "fade",
            "transition_out": "crossfade",
        },
        {
            "id": 2,
            "scene_id": "scene_2",
            "order": 2,
            "scene_type": "context",
            "narrative_purpose": "Contextualização do tema",
            "emotion": "interest",
            "duration_s": per_scene,
            "narration": f"Nos últimos anos, {topic} deixou de ser apenas uma tendência e passou a gerar resultados reais.",
            "b_roll_visual": "Código e arquitetura em tela",
            "b_roll_query": "software code",
            "transition_in": "crossfade",
            "transition_out": "crossfade",
        },
        {
            "id": 3,
            "scene_id": "scene_3",
            "order": 3,
            "scene_type": "development",
            "narrative_purpose": "Desenvolvimento narrativo principal",
            "emotion": "insight",
            "duration_s": per_scene,
            "narration": "O segredo está em combinar automação inteligente com processos bem definidos e validação contínua.",
            "b_roll_visual": "Diagrama de pipeline audiovisual",
            "b_roll_query": "workflow diagram",
            "transition_in": "crossfade",
            "transition_out": "crossfade",
        },
        {
            "id": 4,
            "scene_id": "scene_4",
            "order": 4,
            "scene_type": "climax",
            "narrative_purpose": "Aplicação prática",
            "emotion": "confidence",
            "duration_s": per_scene,
            "narration": "Com a estrutura certa, qualquer projeto sai do papel com qualidade profissional e controle total.",
            "b_roll_visual": "Visualização de dados e métricas",
            "b_roll_query": "analytics dashboard",
            "transition_in": "crossfade",
            "transition_out": "crossfade",
        },
        {
            "id": 5,
            "scene_id": "scene_5",
            "order": 5,
            "scene_type": "cta",
            "narrative_purpose": "Encerramento",
            "emotion": "resolution",
            "duration_s": per_scene,
            "narration": "Esse é apenas o começo. Acompanhe os próximos passos e veja a evolução na prática.",
            "b_roll_visual": "Encerramento limpo com gradiente",
            "b_roll_query": "minimalist dark background",
            "transition_in": "crossfade",
            "transition_out": "fade",
        },
    ]


def _synthesize_sapi_wav(text: str, output_wav: Path, culture: str = "pt-BR") -> None:
    """Sintetiza fala offline no Windows usando System.Speech (SAPI5), gratuito."""
    output_wav.parent.mkdir(parents=True, exist_ok=True)
    safe_text = text.replace("'", "''").replace('"', ' ')
    ps_script = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        f"$v = $s.GetInstalledVoices() | Where-Object {{ $_.VoiceInfo.Culture.Name -eq '{culture}' }} | Select-Object -First 1; "
        "if ($v) { $s.SelectVoice($v.VoiceInfo.Name) }; "
        f"$s.SetOutputToWaveFile('{str(output_wav)}'); "
        f"$s.Speak('{safe_text}'); "
        "$s.Dispose()"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps_script],
        check=True,
        capture_output=True,
        timeout=60,
    )


def _synthesize_piper_wav(text: str, output_wav: Path, model_path: Path) -> None:
    """Sintetiza narração neural local via Piper TTS (ONNX CPU)."""
    import wave
    from piper.voice import PiperVoice

    output_wav.parent.mkdir(parents=True, exist_ok=True)
    voice = PiperVoice.load(str(model_path))
    with wave.open(str(output_wav), "wb") as wf:
        voice.synthesize_wav(text, wf)


def _generate_narration_with_fallback(
    scenes: List[Dict[str, Any]],
    job_uuid: uuid.UUID,
    language: str,
) -> tuple[List[str], bool, bool]:
    """
    Tenta edge-tts primeiro; se falhar (ex: 403/offline), tenta Piper TTS neural local;
    se indisponível, usa Windows SAPI5 (pt-BR).
    Retorna (audio_paths, used_real_tts, used_fallback_tts).
    """
    voice = get_voice_for_language(language)
    try:
        paths = generate_full_narration(scenes=scenes, job_id=job_uuid, voice=voice)
        if paths and all(Path(p).exists() and Path(p).stat().st_size > 0 for p in paths):
            return paths, True, False
    except Exception as exc:
        logger.warning(f"[PersonalPipeline] edge-tts indisponível ({exc}); tentando Piper TTS local.")

    audio_dir = job_audio_path(job_uuid)
    audio_dir.mkdir(parents=True, exist_ok=True)
    piper_model = Path("models/piper/pt_BR-faber-medium.onnx")
    if piper_model.exists() and (language or "pt-BR").lower().startswith("pt"):
        try:
            piper_paths: List[str] = []
            for idx, scene in enumerate(scenes, start=1):
                wav_path = audio_dir / f"scene_{idx}.wav"
                mp3_path = audio_dir / f"scene_{idx}.mp3"
                _synthesize_piper_wav(scene["narration"], wav_path, piper_model)
                subprocess.run(
                    ["ffmpeg", "-y", "-i", str(wav_path), "-c:a", "libmp3lame", "-b:a", "192k", str(mp3_path)],
                    check=True,
                    capture_output=True,
                    timeout=60,
                )
                wav_path.unlink(missing_ok=True)
                piper_paths.append(str(mp3_path))
            return piper_paths, True, False
        except Exception as exc:
            logger.warning(f"[PersonalPipeline] Piper TTS falhou ({exc}); usando fallback Windows SAPI5.")

    sapi_paths: List[str] = []
    for idx, scene in enumerate(scenes, start=1):
        wav_path = audio_dir / f"scene_{idx}.wav"
        mp3_path = audio_dir / f"scene_{idx}.mp3"
        _synthesize_sapi_wav(scene["narration"], wav_path, culture=language or "pt-BR")
        subprocess.run(
            ["ffmpeg", "-y", "-i", str(wav_path), "-c:a", "libmp3lame", "-b:a", "192k", str(mp3_path)],
            check=True,
            capture_output=True,
            timeout=60,
        )
        wav_path.unlink(missing_ok=True)
        sapi_paths.append(str(mp3_path))
    return sapi_paths, False, True


def _collect_local_broll(scenes: List[Dict[str, Any]]) -> Dict[int, Optional[str]]:
    """Associa assets locais disponíveis em test_assets/ às cenas (fallback None -> gradiente animado)."""
    assets_dir = Path("test_assets")
    candidates = [
        assets_dir / "flowchart_test.png",
        assets_dir / "code_test.png",
        assets_dir / "quiz_pt_test.jpg",
        assets_dir / "flowchart_test_short.png",
        assets_dir / "code_test_short.png",
    ]
    available = [str(p.resolve()) for p in candidates if p.exists()]
    broll: Dict[int, Optional[str]] = {}
    for idx, scene in enumerate(scenes):
        sid = int(scene.get("id", idx + 1))
        if available and idx < len(available):
            broll[sid] = available[idx]
        else:
            broll[sid] = None
    return broll


def probe_video_ffprobe(video_path: str) -> Dict[str, Any]:
    """Valida o MP4 gerado usando ffprobe e retorna metadados técnicos."""
    cmd = [
        "ffprobe",
        "-v", "error",
        "-show_format",
        "-show_streams",
        "-of", "json",
        video_path,
    ]
    res = subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=30)
    data = json.loads(res.stdout)
    streams = data.get("streams", [])
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    fmt = data.get("format", {})
    return {
        "valid": bool(v_stream and a_stream and float(fmt.get("duration", 0)) > 0),
        "duration_s": float(fmt.get("duration", 0)),
        "size_bytes": int(fmt.get("size", 0)),
        "video_codec": v_stream.get("codec_name") if v_stream else None,
        "pix_fmt": v_stream.get("pix_fmt") if v_stream else None,
        "width": v_stream.get("width") if v_stream else None,
        "height": v_stream.get("height") if v_stream else None,
        "fps": v_stream.get("r_frame_rate") if v_stream else None,
        "audio_codec": a_stream.get("codec_name") if a_stream else None,
        "has_audio": a_stream is not None,
    }


def run_personal_pipeline(
    store: PersonalProjectStore,
    cfg: PersonalModeConfig,
    project_id: str,
) -> PipelineResult:
    """Executa o pipeline audiovisual completo para um projeto do Personal Mode."""
    proj = store.get_project(project_id)
    if proj is None:
        raise ValueError(f"Projeto não encontrado: {project_id}")

    job_uuid = uuid.uuid5(uuid.NAMESPACE_DNS, f"dcf-personal-{project_id}")
    tracker = CostTracker(store)

    try:
        # 1. Roteiro & Direção Visual (Scene Intelligence)
        store.update_stage(project_id, status=ProjectStatus.SCRIPT_GENERATING, current_stage="script")
        script_brief: Optional[Dict[str, Any]] = None
        if getattr(proj, "script_brief_json", None):
            try:
                script_brief = json.loads(proj.script_brief_json)
            except Exception:
                script_brief = None
        engine = SceneIntelligenceEngine()
        identity, contracts = engine.build_scenes_for_topic(proj.topic, target_duration_s=proj.duration or 50)
        scenes = [c.to_dict() for c in contracts]
        plan_dir = cfg.base_dir / "output" / project_id
        plan_dir.mkdir(parents=True, exist_ok=True)
        script_file = plan_dir / "script.json"
        script_payload: Dict[str, Any] = {"topic": proj.topic, "scenes": scenes}
        if script_brief is not None:
            script_payload["script_brief"] = script_brief
        script_file.write_text(json.dumps(script_payload, ensure_ascii=False, indent=2), encoding="utf-8")
        (plan_dir / "visual_identity.json").write_text(json.dumps(identity.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        store.update_stage(project_id, status=ProjectStatus.SCRIPT_READY, current_stage="script", script_path=str(script_file))

        # 2. Planejamento / Scene Planner
        store.update_stage(project_id, status=ProjectStatus.PLAN_GENERATING, current_stage="plan")
        plan_file = plan_dir / "scenes_plan.json"
        plan_file.write_text(
            json.dumps(scenes, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        store.update_stage(project_id, status=ProjectStatus.PLAN_READY, current_stage="plan", master_plan_path=str(plan_file))

        # 3. Narração
        store.update_stage(project_id, status=ProjectStatus.NARRATION_GENERATING, current_stage="narration")
        audio_paths, used_real_tts, used_fallback_tts = _generate_narration_with_fallback(
            scenes=scenes,
            job_uuid=job_uuid,
            language=proj.language or "pt-BR",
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
        store.update_stage(project_id, status=ProjectStatus.NARRATION_READY, current_stage="narration", audio_path=str(Path(audio_paths[0]).parent) if audio_paths else None)

        # 4. Assets Visuais (Prioridade 1: Vídeos Públicos -> Prioridade 2: Imagens Públicas -> Prioridade 4: Infográficos)
        store.update_stage(project_id, status=ProjectStatus.MEDIA_FETCHING, current_stage="media")
        assets_dir = Path("test_assets")
        candidate_paths = [p for p in assets_dir.glob("*") if p.is_file()] if assets_dir.exists() else []
        composed_dir = plan_dir / "composed_assets"
        public_media_dir = plan_dir / "public_media"
        scout = PublicMediaScout(public_media_dir)
        cred_status = scout.credential_status()
        logger.info(
            f"PublicMediaScout credenciais: pexels={cred_status['pexels_configured']}, "
            f"pixabay={cred_status['pixabay_configured']}, missing={cred_status['missing_credentials']}"
        )
        asset_manifest: List[Dict[str, Any]] = []
        broll_paths: Dict[int, Optional[str]] = {}
        for idx, contract in enumerate(contracts, start=1):
            use_infographic = getattr(contract, "visual_template", "auto") in {"comparison", "flowchart", "stats", "timeline"}
            acquired = None
            if not use_infographic:
                raw_broll_query = scenes[idx - 1].get("b_roll_query", "")
                queries = list(dict.fromkeys([
                    raw_broll_query,
                    " ".join(contract.required_visual_elements[:3]) if contract.required_visual_elements else "",
                    contract.visual_description,
                    "modern office technology team",
                ]))
                queries = [q.strip() for q in queries if q and q.strip()]
                acquired = scout.acquire_for_scene(contract.scene_id, queries, prefer_video=True)

            if acquired is not None:
                media_path, license_rec = acquired
                contract.asset_path = str(media_path)
                contract.asset_source = license_rec.source_bank
                contract.asset_match_score = 92.0
                broll_paths[idx] = str(media_path)
                asset_manifest.append(license_rec.to_dict())
            elif use_infographic:
                match_res = select_best_asset_for_scene(
                    scene=contract,
                    identity=identity,
                    candidate_paths=candidate_paths,
                    fallback_dir=composed_dir,
                )
                broll_paths[idx] = match_res.asset_path
                contract.asset_path = match_res.asset_path or ""
                contract.asset_source = "local_template"
                asset_manifest.append(AssetLicenseRecord(
                    scene_id=contract.scene_id,
                    filename=Path(match_res.asset_path).name if match_res.asset_path else "none",
                    media_type="infographic",
                    source_bank="local_template",
                    source_url="local://dcf-template",
                    author="Dark Channel Factory",
                    license_type="Internal Infographic",
                    usage_conditions="Generated locally by DCF Asset Matcher for data/flowchart scene.",
                    query_used=contract.visual_description,
                ).to_dict())
            else:
                reason = scout.last_failure_reasons.get(contract.scene_id, "no_results")
                logger.warning(f"Cena {contract.scene_id}: sem asset público adequado (motivo={reason}). Fallback procedural proibido.")
                contract.asset_path = ""
                contract.asset_source = "missing_asset"
                contract.asset_match_score = 0.0
                broll_paths[idx] = None
                asset_manifest.append(AssetLicenseRecord(
                    scene_id=contract.scene_id,
                    filename="none",
                    media_type="missing",
                    source_bank="none",
                    source_url="",
                    author="N/A",
                    license_type="N/A",
                    usage_conditions=f"Missing asset (reason={reason}); silent procedural fallback prohibited.",
                    query_used=contract.visual_description,
                ).to_dict())
            scenes[idx - 1] = contract.to_dict()
        (plan_dir / "asset_manifest.json").write_text(
            json.dumps(asset_manifest, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        store.update_stage(project_id, status=ProjectStatus.MEDIA_READY, current_stage="media", assets_path=str(composed_dir.resolve()))

        # 5. Legendas
        store.update_stage(project_id, status=ProjectStatus.SUBTITLE_GENERATING, current_stage="subtitles")
        subtitle_path = str(job_audio_path(job_uuid) / "subtitles.srt")
        generate_hormozi_subtitles(
            scenes=scenes,
            audio_durations=audio_durations,
            output_path=subtitle_path,
        )
        store.update_stage(project_id, status=ProjectStatus.SUBTITLE_READY, current_stage="subtitles", subtitles_path=subtitle_path)

        # 6. Renderização MP4
        store.update_stage(project_id, status=ProjectStatus.RENDERING, current_stage="render")
        output_filename = f"{project_id}_final.mp4"
        final_video_path = assemble_video(
            scenes=scenes,
            audio_paths=audio_paths,
            broll_paths=broll_paths,
            subtitle_path=subtitle_path,
            job_id=job_uuid,
            output_filename=output_filename,
        )
        ffprobe_info = probe_video_ffprobe(final_video_path)
        if not ffprobe_info["valid"]:
            raise RuntimeError(f"MP4 inválido na validação ffprobe: {ffprobe_info}")

        # 7. Quality Gate Audiovisual
        qgate = AudiovisualQualityGate(min_score=80.0)
        qreport = qgate.evaluate(
            scenes=contracts,
            identity=identity,
            ffprobe_info=ffprobe_info,
            subtitle_path=subtitle_path,
            subtitle_font_size=SUBTITLE_FONT_SIZE,
            require_audio=True,
            require_cinematic_coverage=True,
        )
        (plan_dir / "quality_report.json").write_text(
            json.dumps(qreport.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        if not qreport.approved:
            raise RuntimeError(
                f"Quality Gate reprovado (score={qreport.overall_score}): {qreport.blocking_issues}"
            )

        store.update_stage(project_id, status=ProjectStatus.RENDERED, current_stage="render", final_video_path=final_video_path)
        store.update_stage(project_id, status=ProjectStatus.AWAITING_APPROVAL, current_stage="approval", final_video_path=final_video_path)

        # Registra custo zero (recursos locais/gratuitos)
        tracker.record_usage(
            project_id,
            provider="local_pipeline",
            service="tts_and_ffmpeg",
            model="sapi5_pt_br" if used_fallback_tts else "edge_tts",
            estimated_cost_usd=0.0,
            actual_cost_usd=0.0,
        )

        return PipelineResult(
            project_id=project_id,
            status=ProjectStatus.AWAITING_APPROVAL.value,
            video_path=final_video_path,
            audio_paths=audio_paths,
            subtitle_path=subtitle_path,
            scenes=scenes,
            duration_s=ffprobe_info["duration_s"],
            used_real_tts=used_real_tts,
            used_fallback_tts=used_fallback_tts,
            used_local_assets=True,
            ffprobe_info=ffprobe_info,
            quality_report=qreport.to_dict(),
        )
    except Exception as exc:
        store.update_stage(project_id, status=ProjectStatus.FAILED, current_stage="failed", error_message=str(exc))
        raise
