"""
Produz 2 vídeos de 5 minutos (1 para Estados Unidos en-US e 1 para Brasil pt-BR)
a partir dos tópicos selecionados pelo Topic Intelligence Engine em output/topic_selection_us_br.json.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

os.environ.setdefault("DCF_MODE", "personal")

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from shared.env_loader import load_environment

load_environment()

from PIL import Image, ImageDraw, ImageFont
from agents.designer.thumbnail_generator import _overlay_title, orchestrate_thumbnail_generation
from agents.video_director.asset_matcher import analyze_person_framing
from agents.video_director.public_media_scout import PublicMediaScout
from agents.video_director.scene_intelligence import SceneIntelligenceEngine, extract_semantic_entities
from agents.video_director.visual_dedup import MediaHistoryStore
from agents.video_editor.subtitle_generator import generate_hormozi_subtitles, get_audio_duration
from agents.video_editor.tts_engine import generate_full_narration, get_voice_for_language
from agents.video_editor.video_assembler import SUBTITLE_FONT_SIZE, _convert_srt_to_ass, _prepare_broll_clip
from shared.fact_validator import validate_script_facts
from shared.script_validator import (
    check_ending_integrity,
    validate_5min_script,
    validate_narration_duration,
    validate_scene_narration_mapping,
)
from shared.llm_client import get_completion
from topic_intelligence.engine import TopicIntelligenceEngine
from topic_intelligence.history_store import TopicHistoryStore
from topic_intelligence.models import ChannelEditorialProfile

TOPIC_REPORT_PATH = ROOT_DIR / "output" / "topic_selection_us_br.json"
TOPIC_HISTORY_DB = ROOT_DIR / "data" / "topic_history.db"
MEDIA_HISTORY_PATH = ROOT_DIR / "data" / "media_history.json"
OUT_ROOT = ROOT_DIR / "output" / "videos_5min"


def generate_5min_script(
    topic: str,
    angle: str,
    lang: str,
    script_brief: Optional[Dict[str, Any]] = None,
) -> str:
    """Gera roteiro narrado de ~750 palavras (~5 minutos) para o tópico selecionado."""
    is_pt = lang.startswith("pt")
    brief_topic = (script_brief or {}).get("chosen_topic") or topic
    brief_angle = (script_brief or {}).get("recommended_angle") or angle
    objective = (script_brief or {}).get("content_objective") or ""
    audience = (script_brief or {}).get("target_audience") or ""
    differentiation = (script_brief or {}).get("differentiation") or ""
    ref_videos = (script_brief or {}).get("reference_videos") or []
    ref_titles = [v.get("title", "") for v in ref_videos[:5] if isinstance(v, dict) and v.get("title")]

    if is_pt:
        brief_block = ""
        if script_brief:
            brief_block = (
                f"Objetivo de conteúdo: {objective}\n"
                f"Público-alvo: {audience}\n"
                f"Diferenciação: {differentiation}\n"
                + (f"Vídeos de referência (YouTube): {', '.join(ref_titles)}\n" if ref_titles else "")
            )
        prompt = (
            f"Escreva um roteiro de narração para YouTube em Português (Brasil) com EXATAMENTE cerca de 750 palavras "
            f"(aproximadamente 5 minutos de fala em ritmo natural).\n"
            f"Tópico: {brief_topic}\n"
            f"Ângulo editorial: {brief_angle}\n"
            f"{brief_block}"
            f"Regras:\n"
            f"- Comece direto com um gancho forte e intrigante nos primeiros 15 segundos (uma pergunta ou paradoxo que desperte curiosidade imediata).\n"
            f"- Divida em 5 blocos fluidos (sem títulos de seção, sem colchetes, sem marcações de cena, apenas o texto falado).\n"
            f"- Mantenha a atenção do público o tempo todo usando 'open loops' (ganchos de curiosidade) entre os blocos — antecipe uma revelação importante antes de responder.\n"
            f"- Entregue aprendizado real em cada bloco: explique o 'como' e o 'porquê' com exemplos concretos, mecanismos reais e insights práticos.\n"
            f"- Feche conectando a resposta final ao gancho inicial e faça uma chamada natural para inscrição.\n"
            f"- Retorne APENAS o texto da narração."
        )
    else:
        brief_block = ""
        if script_brief:
            brief_block = (
                f"Content objective: {objective}\n"
                f"Target audience: {audience}\n"
                f"Differentiation: {differentiation}\n"
                + (f"YouTube reference videos: {', '.join(ref_titles)}\n" if ref_titles else "")
            )
        prompt = (
            f"Write a YouTube narration script in English (US) of approximately 750 words "
            f"(about 5 minutes of natural spoken narration).\n"
            f"Topic: {brief_topic}\n"
            f"Editorial angle: {brief_angle}\n"
            f"{brief_block}"
            f"Rules:\n"
            f"- Start directly with a strong, intriguing hook in the first 15 seconds (a question or paradox that sparks immediate curiosity).\n"
            f"- Structure into 5 smooth narrative parts (no section headers, no brackets, no stage directions, spoken text only).\n"
            f"- Maintain viewer retention throughout using open loops (curiosity gaps) between parts — tease a key revelation before answering.\n"
            f"- Deliver real educational value in every part: explain the 'how' and 'why' with concrete examples, mechanisms, and practical takeaways.\n"
            f"- Close by tying back to the opening hook with a natural subscribe CTA.\n"
            f"- Return ONLY the spoken narration text."
        )
    return get_completion(prompt).strip()


def _ollama_generate(prompt: str, model: str = "qwen2.5:3b") -> str:
    """Chama o Ollama local para gerar queries visuais ou textos curtos."""
    import urllib.request
    req = urllib.request.Request(
        "http://localhost:11434/api/generate",
        data=json.dumps({"model": model, "prompt": prompt, "stream": False}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            return (payload.get("response") or "").strip()
    except Exception:
        return ""


def _is_media_relevant(source_url: str, chunk: str) -> bool:
    """Garante aderência ao contexto tech/cyber/energia e bloqueia temas fora de contexto."""
    slug = (source_url or "").rstrip("/").split("/")[-1].replace("-", " ").lower()
    if not slug:
        return True
    blocked_terms = {
        "police", "officer", "weapon", "knife", "gun", "firefighter",
        "makeup", "child", "children", "kid", "kids", "burger", "muffin",
        "breakfast", "wedding", "beach", "protest", "legionnaires", "bridge",
        "wheelchair", "arrested", "teasing", "hot drink", "ordering", "church",
        "neckline", "touching", "removing her hood",
    }
    if any(term in slug for term in blocked_terms):
        return False
    allowed_terms = {
        "computer", "laptop", "screen", "monitor", "code", "coding", "program",
        "hacker", "cyber", "server", "data", "network", "digital", "tech",
        "technology", "ai", "artificial", "robot", "circuit", "chip", "microchip",
        "fiber", "optic", "electric", "power", "energy", "grid", "substation",
        "city", "night", "dark", "neon", "satellite", "globe", "world", "map",
        "security", "lock", "future", "futuristic", "abstract", "glowing", "node",
        "keyboard", "typing", "office", "desk", "chart", "graph", "finance",
    }
    return any(term in slug for term in allowed_terms)


def _extract_chunk_queries(chunk: str, topic: str, idx: int) -> List[str]:
    """Usa o Ollama local para extrair uma query visual em inglês fiel ao trecho narrado."""
    ai_q = _ollama_generate(
        f"Convert this Portuguese narration excerpt into ONE short 2-4 word English stock-video search query "
        f"that visually represents what is being said. Reply ONLY with the 2-4 words, nothing else.\n\n"
        f"Excerpt: {chunk[:320]}"
    )
    ai_q = " ".join(ai_q.replace('"', "").replace(".", "").split()[:4])
    if ai_q and len(ai_q) >= 3:
        return [ai_q, topic]
    return [topic]


def _ensure_pixabay_audio(kind: str, query: str) -> Optional[Path]:
    """Reutiliza BGM/SFX em assets/audio/<kind> ou baixa do Pixabay via Playwright."""
    dest_dir = ROOT_DIR / "assets" / "audio" / kind
    dest_dir.mkdir(parents=True, exist_ok=True)
    existing = sorted(list(dest_dir.glob("*.mp3")) + list(dest_dir.glob("*.wav")))
    if existing:
        print(f"[Audio] Reutilizando {kind} local: {existing[0].name}")
        return existing[0]
    url = (
        f"https://pixabay.com/pt/music/search/{query}/"
        if kind == "bgm"
        else f"https://pixabay.com/pt/sound-effects/search/{query}/"
    )
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(accept_downloads=True)
            page = context.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(2000)
            dl_btn = page.locator("a[download], button:has-text('Download'), a:has-text('Download')").first
            if dl_btn.count() > 0:
                with page.expect_download(timeout=20000) as dl_info:
                    dl_btn.click()
                dl = dl_info.value
                out_path = dest_dir / (dl.suggested_filename or f"pixabay_{kind}.mp3")
                dl.save_as(str(out_path))
                browser.close()
                print(f"[Audio] {kind} baixado do Pixabay: {out_path.name}")
                return out_path
            browser.close()
    except Exception as e:
        print(f"[Audio] Aviso: falha ao baixar {kind} do Pixabay via Playwright ({e}); usando síntese local.")
    return None


def _synthesize_bgm_and_sfx(work_dir: Path, duration: float, num_segments: int, segment_dur: float) -> Path:
    """Usa BGM do Pixabay (se disponível) ou sintetiza trilha dark-tech sutil."""
    pixabay_bgm = _ensure_pixabay_audio("bgm", "dark%20ambient")
    _ = _ensure_pixabay_audio("sfx", "whoosh")
    bgm_path = work_dir / "bgm.wav"
    if pixabay_bgm is not None and pixabay_bgm.exists():
        subprocess.run(
            [
                "ffmpeg", "-y", "-stream_loop", "-1", "-i", str(pixabay_bgm),
                "-t", f"{duration:.2f}",
                "-af", f"volume=0.14,afade=t=in:st=0:d=2,afade=t=out:st={max(0.0, duration - 3.0):.2f}:d=3",
                "-ar", "24000", "-ac", "1", str(bgm_path),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return bgm_path
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", f"sine=frequency=55:duration={duration:.2f}",
            "-f", "lavfi", "-i", f"sine=frequency=110:duration={duration:.2f}",
            "-f", "lavfi", "-i", f"anoisesrc=color=brown:amplitude=0.04:duration={duration:.2f}",
            "-filter_complex",
            "[0:a]volume=0.05[a0];[1:a]volume=0.03[a1];[2:a]lowpass=f=280,volume=0.08[a2];"
            "[a0][a1][a2]amix=inputs=3:duration=longest:normalize=0,afade=t=in:st=0:d=2,afade=t=out:st="
            f"{max(0.0, duration - 3.0):.2f}:d=3[out]",
            "-map", "[out]", "-ar", "24000", "-ac", "1", str(bgm_path),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return bgm_path


def _load_ttf(size: int):
    for font_path in ("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/segoeui.ttf"):
        if Path(font_path).exists():
            try:
                return ImageFont.truetype(font_path, size)
            except Exception:
                pass
    return ImageFont.load_default()


def make_fallback_card(path: Path, title: str, subtitle: str) -> Path:
    img = Image.new("RGB", (1920, 1080), (16, 20, 30))
    draw = ImageDraw.Draw(img)
    draw.rectangle([(80, 80), (1840, 1000)], outline=(70, 130, 220), width=4)
    title_font = _load_ttf(56)
    sub_font = _load_ttf(34)
    draw.text((140, 400), title[:65], fill=(245, 245, 250), font=title_font)
    draw.text((140, 510), subtitle[:90], fill=(160, 190, 235), font=sub_font)
    img.save(path)
    return path


def produce_country_video(country: str, lang: str, report: Dict[str, Any]) -> Dict[str, Any]:
    topic = report.get("chosen_topic") or "AI Technology"
    angle = report.get("editorial_angle") or ""
    script_brief = report.get("script_brief")
    if script_brief is None:
        print(f"[{country}] Aviso: ScriptBrief ausente no relatório; usando modo de compatibilidade (topic + angle).")
    work_dir = OUT_ROOT / country.lower()
    assets_dir = work_dir / "assets"
    work_dir.mkdir(parents=True, exist_ok=True)
    assets_dir.mkdir(parents=True, exist_ok=True)

    final_video = OUT_ROOT / f"video_{country}_5min.mp4"
    print(f"\n[{country}] Gerando/validando roteiro (~5 min) para: {topic}")
    script_text = generate_5min_script(topic, angle, lang, script_brief=script_brief)

    # P0.13: Nunca mascarar roteiro truncado anexando CTA por cima
    pre_cta_ending_ok, pre_cta_ending_err = check_ending_integrity(script_text)
    if not pre_cta_ending_ok:
        script_path = work_dir / "script.txt"
        script_path.write_text(script_text, encoding="utf-8")
        raise RuntimeError(f"[{country}] Roteiro bloqueado pré-TTS (truncamento detectado): {pre_cta_ending_err}")

    if lang.startswith("pt") and "inscreva-se" not in script_text.lower():
        script_text = (
            script_text.rstrip()
            + "\n\nSe você gostou desta análise, inscreva-se no canal, deixe o seu like e comente abaixo a sua opinião sobre esse tema. Até o próximo vídeo!"
        )
    script_path = work_dir / "script.txt"
    script_path.write_text(script_text, encoding="utf-8")
    print(f"[{country}] Roteiro salvo ({len(script_text.split())} palavras)")

    # P0.13: Validação obrigatória do roteiro antes do TTS
    script_report = validate_5min_script(script_text, topic=topic, lang=lang)
    (work_dir / "script_validation.json").write_text(
        json.dumps(script_report.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    if not script_report.passed:
        raise RuntimeError(
            f"[{country}] Roteiro bloqueado pré-TTS: {'; '.join(script_report.reasons)}"
        )

    # Fase 2: Validação factual antes de TTS/renderização
    scene_engine = SceneIntelligenceEngine()
    _, scene_contracts = scene_engine.build_scenes_for_topic(topic)
    detected_entities = sorted(set(extract_semantic_entities(script_text)))
    fact_report = validate_script_facts(script_text, topic=topic, entities=detected_entities)
    (work_dir / "fact_validation.json").write_text(
        json.dumps(fact_report.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    if fact_report.blocked:
        raise RuntimeError(f"[{country}] Roteiro bloqueado na validação factual: {fact_report.block_reason}")

    voice = "pt-BR-AntonioNeural" if lang.startswith("pt") else get_voice_for_language(lang)
    raw_audio = work_dir / "narration.mp3"
    print(f"[{country}] Gerando áudio TTS ({lang}, voice={voice})...")
    import asyncio
    import edge_tts
    try:
        asyncio.run(edge_tts.Communicate(script_text, voice).save(str(raw_audio)))
    except Exception:
        fallback_voice = "pt-BR-FranciscaNeural" if lang.startswith("pt") else "en-US-AriaNeural"
        print(f"[{country}] Tentando voz alternativa: {fallback_voice}")
        asyncio.run(edge_tts.Communicate(script_text, fallback_voice).save(str(raw_audio)))
    audio_dur = get_audio_duration(str(raw_audio))
    print(f"[{country}] Duração do áudio: {audio_dur:.2f}s ({audio_dur / 60:.2f} min)")

    # P0.13: Validar duração real do TTS contra duração solicitada e estimativa do roteiro (sem padding artificial)
    target_dur = 300.0
    narration_ok, narration_cov, narration_reasons = validate_narration_duration(
        audio_dur, script_report.script_duration_estimate, target_duration_s=target_dur
    )
    if not narration_ok:
        raise RuntimeError(
            f"[{country}] Narração bloqueada pós-TTS: {'; '.join(narration_reasons)}"
        )
    final_audio = raw_audio

    print(f"[{country}] Gerando legendas...")
    srt_path = work_dir / "subtitles.srt"
    ass_path = work_dir / "subtitles.ass"
    generate_hormozi_subtitles([{"text": script_text}], [audio_dur], str(srt_path))
    _convert_srt_to_ass(str(srt_path), str(ass_path))

    print(f"[{country}] Buscando mídias orientadas a entidades via PublicMediaScout...")
    scout = PublicMediaScout(download_dir=assets_dir)
    media_history = MediaHistoryStore(MEDIA_HISTORY_PATH)
    session_urls: set[str] = set()
    session_hashes: List[str] = []
    broll_clips: List[Path] = []
    media_manifest: List[Dict[str, Any]] = []
    rep_count = 0

    for idx, sc in enumerate(scene_contracts):
        scene_id = f"{country}_{sc.scene_id}"
        entities = getattr(sc, "entities", []) or []
        entity_types = getattr(sc, "entity_types", {}) or {}
        acquired = None
        if entities:
            ent = entities[0]
            acquired = scout.acquire_for_entity(
                scene_id=scene_id,
                entity_name=ent,
                entity_type=entity_types.get(ent, "concept"),
                fallback_queries=[sc.visual_description or topic],
            )
        if acquired is None:
            acquired = scout.acquire_for_scene(
                scene_id=scene_id,
                queries=[sc.visual_description or topic],
                prefer_video=True,
            )
        if acquired is not None:
            clip_path, lic = acquired
            clip_path = Path(clip_path)
            is_dup, dup_reason = media_history.is_duplicate(
                source_url=lic.source_url,
                media_path=clip_path,
                session_urls=session_urls,
                session_hashes=session_hashes,
            )
            if is_dup:
                rep_count += 1
                print(f"[{country}] Mídia repetida ignorada ({dup_reason})")
                continue
            dhash = media_history.record_media(
                video_id=f"{country}_{topic[:24]}",
                scene_id=scene_id,
                source_url=lic.source_url,
                media_path=clip_path,
            )
            if lic.source_url:
                session_urls.add(lic.source_url)
            if dhash:
                session_hashes.append(dhash)
            broll_clips.append(clip_path)
            media_manifest.append(lic.to_dict())
            print(f"[{country}] Mídia {len(broll_clips)} adquirida ({lic.source_bank}): {clip_path.name}")

    if not broll_clips:
        broad_queries = [
            "cybersecurity",
            "server room",
            "digital network",
            "artificial intelligence",
            "data center",
            "technology abstract",
        ]
        for q_idx, bq in enumerate(broad_queries):
            if len(broll_clips) >= 4:
                break
            acquired = scout.acquire_for_scene(
                scene_id=f"{country}_fallback_{q_idx}",
                queries=[bq],
                prefer_video=True,
            )
            if acquired is None:
                continue
            clip_path, lic = acquired
            clip_path = Path(clip_path)
            is_dup, dup_reason = media_history.is_duplicate(
                source_url=lic.source_url,
                media_path=clip_path,
                session_urls=session_urls,
                session_hashes=session_hashes,
            )
            if is_dup:
                continue
            dhash = media_history.record_media(
                video_id=f"{country}_{topic[:24]}",
                scene_id=f"{country}_fallback_{q_idx}",
                source_url=lic.source_url,
                media_path=clip_path,
            )
            if lic.source_url:
                session_urls.add(lic.source_url)
            if dhash:
                session_hashes.append(dhash)
            broll_clips.append(clip_path)
            media_manifest.append(lic.to_dict())
            print(f"[{country}] Mídia fallback {len(broll_clips)} adquirida ({lic.source_bank}): {clip_path.name}")

    segment_dur = 9.0
    num_segments = max(1, int((audio_dur + segment_dur - 1) // segment_dur))
    words_all = script_text.split()
    chunk_size = max(1, len(words_all) // num_segments)
    for seg_idx in range(len(broll_clips), num_segments):
        chunk_words = words_all[seg_idx * chunk_size : (seg_idx + 1) * chunk_size]
        chunk_text = " ".join(chunk_words)
        seg_queries = _extract_chunk_queries(chunk_text, topic, seg_idx) + [
            "cybersecurity", "server room", "digital network", "artificial intelligence",
            "data center", "power grid", "hacker computer", "technology abstract",
        ]
        acquired = None
        for q_try in seg_queries:
            if acquired is not None:
                break
            for prefer_vid in (True, False):
                cand = scout.acquire_for_scene(
                    scene_id=f"{country}_nar_{seg_idx:02d}_{'vid' if prefer_vid else 'img'}",
                    queries=[q_try],
                    prefer_video=prefer_vid,
                )
                if cand is None:
                    continue
                clip_path, lic = cand
                clip_path = Path(clip_path)
                is_dup, _ = media_history.is_duplicate(
                    source_url=lic.source_url,
                    media_path=clip_path,
                    session_urls=session_urls,
                    session_hashes=session_hashes,
                )
                if is_dup:
                    continue
                if not _is_media_relevant(lic.source_url, chunk_text):
                    print(f"[{country}] Mídia descartada por baixa aderência à narração: {lic.source_url}")
                    continue
                acquired = (clip_path, lic)
                break
        if acquired is not None:
            clip_path, lic = acquired
            dhash = media_history.record_media(
                video_id=f"{country}_{topic[:24]}",
                scene_id=f"{country}_nar_{seg_idx:02d}",
                source_url=lic.source_url,
                media_path=clip_path,
            )
            if lic.source_url:
                session_urls.add(lic.source_url)
            if dhash:
                session_hashes.append(dhash)
            broll_clips.append(clip_path)
            media_manifest.append(lic.to_dict())
            print(f"[{country}] Cena {seg_idx + 1}/{num_segments} alinhada à narração ({lic.source_bank}): {clip_path.name}")

    (work_dir / "media_manifest.json").write_text(
        json.dumps(media_manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    prepared_segments: List[Path] = []
    fallback_img = make_fallback_card(work_dir / "fallback.png", topic, angle)

    for i in range(num_segments):
        seg_out = work_dir / f"seg_{i:03d}.mp4"
        if broll_clips:
            src = broll_clips[i % len(broll_clips)]
            is_img = src.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}
            try:
                if is_img:
                    frames_n = int(segment_dur * 30)
                    subprocess.run(
                        [
                            "ffmpeg", "-y", "-loop", "1", "-i", str(src),
                            "-t", f"{segment_dur:.2f}",
                            "-vf",
                            f"scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,"
                            f"zoompan=z='min(zoom+0.0012,1.25)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames_n}:s=1920x1080:fps=30,setsar=1",
                            "-an", "-c:v", "libx264", "-preset", "fast", "-pix_fmt", "yuv420p", "-r", "30",
                            str(seg_out),
                        ],
                        check=True,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                else:
                    subprocess.run(
                        [
                            "ffmpeg", "-y", "-stream_loop", "-1", "-i", str(src),
                            "-t", f"{segment_dur:.2f}",
                            "-vf", "scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,setsar=1",
                            "-an", "-c:v", "libx264", "-preset", "fast", "-pix_fmt", "yuv420p", "-r", "30",
                            str(seg_out),
                        ],
                        check=True,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                prepared_segments.append(seg_out)
                continue
            except Exception as e:
                print(f"[{country}] Erro ao preparar B-roll {src.name}: {e}")
        subprocess.run(
            [
                "ffmpeg", "-y", "-loop", "1", "-framerate", "30",
                "-i", str(fallback_img), "-t", f"{segment_dur:.2f}",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", "30",
                str(seg_out),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        prepared_segments.append(seg_out)

    concat_list = work_dir / "concat.txt"
    concat_list.write_text("\n".join(f"file '{p.as_posix()}'" for p in prepared_segments), encoding="utf-8")
    concat_video = work_dir / "video_concat.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_list), "-c", "copy", str(concat_video)],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    bgm_path = _synthesize_bgm_and_sfx(work_dir, audio_dur, num_segments, segment_dur)
    mixed_audio = work_dir / "narration_with_bgm.aac"
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-i", str(final_audio),
            "-i", str(bgm_path),
            "-filter_complex", "[0:a]volume=1.0[v];[1:a]volume=0.35[b];[v][b]amix=inputs=2:duration=first:normalize=0[out]",
            "-map", "[out]", "-c:a", "aac", "-b:a", "128k",
            str(mixed_audio),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    final_video = OUT_ROOT / f"video_{country}_5min.mp4"
    ass_escaped = ass_path.as_posix().replace(":", "\\:")
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-i", str(concat_video),
            "-i", str(mixed_audio),
            "-vf", f"ass='{ass_escaped}'",
            "-t", f"{audio_dur:.2f}",
            "-c:v", "libx264", "-preset", "fast", "-crf", "22",
            "-c:a", "aac", "-b:a", "192k",
            "-shortest",
            str(final_video),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    print(f"[{country}] Vídeo final pronto: {final_video} ({audio_dur:.2f}s)")
    thumb_result = orchestrate_thumbnail_generation(
        job_id=f"{country}_5min",
        title=topic,
        language=lang,
        niche=topic,
        video_file_path=str(final_video),
        is_short=False,
    )
    selected_thumb = (thumb_result.get("selected_thumbnail") or {}).get("path") or (
        thumb_result.get("selected_thumbnail") or {}
    ).get("file_path")
    if selected_thumb:
        hook_pt = _ollama_generate(
            f"Crie uma manchete de YouTube extremamente chamativa com NO MÁXIMO 4 palavras em português "
            f"para o tema: {topic}. Responda APENAS com as 4 palavras em maiúsculas."
        ) or topic[:36]
        img_q = _ollama_generate(
            f"Give ONE dramatic 3-word English photo search query for a dark tech YouTube thumbnail about: {topic}. "
            f"Reply ONLY with 3 words."
        ) or "hacker dark neon"
        thumb_cand = scout.acquire_for_scene(
            scene_id=f"{country}_thumb_bg",
            queries=[" ".join(img_q.split()[:4]), "cyber attack dark", "hacker neon"],
            prefer_video=False,
        )
        if thumb_cand is not None:
            thumb_bg_path = Path(thumb_cand[0])
            if thumb_bg_path.exists():
                _overlay_title(thumb_bg_path.read_bytes(), hook_pt[:42], selected_thumb, accent="#FF3B30")
        elif broll_clips:
            bg_frame = work_dir / "thumb_bg.jpg"
            try:
                subprocess.run(
                    ["ffmpeg", "-y", "-ss", "2", "-i", str(broll_clips[0]), "-frames:v", "1", "-q:v", "2", str(bg_frame)],
                    check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
                if bg_frame.exists():
                    _overlay_title(bg_frame.read_bytes(), hook_pt[:42], selected_thumb, accent="#FF3B30")
            except Exception:
                pass
    print(f"[{country}] Thumbnail gerada: {selected_thumb}")
    return {
        "country": country,
        "language": lang,
        "topic": topic,
        "duration_seconds": round(audio_dur, 2),
        "video_path": str(final_video),
        "thumbnail_path": selected_thumb,
    }


def _is_degraded_mode_enabled() -> bool:
    """Lê TOPIC_ALLOW_DEGRADED_MODE após carregar as configurações."""
    raw = os.getenv("TOPIC_ALLOW_DEGRADED_MODE", "false").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def _select_fresh_topics(history_store: TopicHistoryStore) -> Dict[str, Any]:
    """Executa nova seleção de temas consultando o histórico para US e BR."""
    allow_degraded_mode = _is_degraded_mode_enabled()
    mode_label = "DEGRADED (provisório YouTube permitido)" if allow_degraded_mode else "FULL (estrito)"
    print(
        f"[TopicSelection] Modo configurado: {mode_label} "
        f"(TOPIC_ALLOW_DEGRADED_MODE={os.getenv('TOPIC_ALLOW_DEGRADED_MODE', '<unset>')!r})"
    )
    engine = TopicIntelligenceEngine(history_store=history_store)
    profiles = {
        "US": ChannelEditorialProfile(
            channel_id="dark_channel_us",
            channel_name="Dark Channel US",
            primary_niche="AI and technology",
            language="en-US",
            country="US",
        ),
        "BR": ChannelEditorialProfile(
            channel_id="dark_channel_br",
            channel_name="Dark Channel BR",
            primary_niche="inteligência artificial e tecnologia",
            language="pt-BR",
            country="BR",
        ),
    }
    selected: Dict[str, Any] = {}
    for code, profile in profiles.items():
        rep = engine.select_best_topic(
            profile,
            persist_selection=True,
            allow_degraded_mode=allow_degraded_mode,
        )
        if not rep.chosen_topic:
            raise RuntimeError(
                f"[{code}] Não foi possível encontrar um tema suficientemente diferente do histórico. "
                f"Motivo: {rep.blocked_reason or rep.justification}"
            )
        from dataclasses import asdict

        selected[code] = {
            "chosen_topic": rep.chosen_topic,
            "editorial_angle": rep.editorial_angle,
            "youtube_score": rep.youtube_score,
            "google_trends_score": rep.google_trends_score,
            "final_topic_score": rep.final_topic_score,
            "research_timestamp": rep.research_timestamp,
            "selection_mode": rep.selection_mode,
            "selection_label": rep.selection_label,
            "is_provisional": rep.is_provisional,
            "youtube_status": rep.youtube_status,
            "google_trends_status": rep.google_trends_status,
            "candidates_found": rep.candidates_found,
            "candidates_blocked_by_history": rep.candidates_blocked_by_history,
            "sources_used": rep.sources_used,
            "justification": rep.justification,
            "script_brief": asdict(rep.script_brief) if rep.script_brief is not None else None,
        }
    TOPIC_REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    TOPIC_REPORT_PATH.write_text(json.dumps(selected, ensure_ascii=False, indent=2), encoding="utf-8")
    return selected


def main() -> None:
    history_store = TopicHistoryStore(TOPIC_HISTORY_DB)
    data = _select_fresh_topics(history_store)
    OUT_ROOT.mkdir(parents=True, exist_ok=True)

    summary = []
    for country, lang in [("US", "en-US"), ("BR", "pt-BR")]:
        res = produce_country_video(country, lang, data[country])
        brief = data[country].get("script_brief") or {}
        history_store.record_topic(
            channel_id=f"dark_channel_{country.lower()}",
            topic=res["topic"],
            editorial_angle=data[country].get("editorial_angle", ""),
            youtube_score=float(data[country].get("youtube_score") or data[country].get("final_topic_score") or 0.0),
            trends_score=data[country].get("google_trends_score"),
            final_score=float(data[country].get("final_topic_score") or 0.0),
            reference_videos=brief.get("reference_videos") or [],
            trends_data=brief.get("trends_evidences") or {"status": data[country].get("google_trends_status", "UNKNOWN")},
            status="produced",
            selected=True,
            produced=True,
        )
        summary.append(res)

    summary_path = OUT_ROOT / "production_summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n=== RESUMO DA PRODUÇÃO ===")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
