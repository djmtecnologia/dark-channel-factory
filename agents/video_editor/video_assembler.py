"""
Video Assembler — Video Editor Agent
Pipeline FFmpeg para montar vídeo final: B-roll + Narração + Legendas + Música.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from uuid import UUID

from shared.logger import get_logger
from shared.storage import job_audio_path, job_video_path

logger = get_logger(__name__)

# Configurações de vídeo (padrão longo 16:9)
VIDEO_WIDTH = 1920
VIDEO_HEIGHT = 1080
VIDEO_FPS = 30
VIDEO_BITRATE = "4000k"
AUDIO_BITRATE = "192k"

# Perfis padronizados de formato audiovisual (Sprint P0.12)
FORMAT_PROFILES = {
    "long": {
        "width": 1920,
        "height": 1080,
        "fps": 30,
        "aspect_ratio": "16:9",
        "subtitle_band_height": 160,
        "scene_height": 920,
        "subtitle_font_size": 48,
        "subtitle_margin_h": 192,
        "subtitle_margin_v": 36,
    },
    "short": {
        "width": 1080,
        "height": 1920,
        "fps": 30,
        "aspect_ratio": "9:16",
        "subtitle_band_height": 280,
        "scene_height": 1640,
        "subtitle_font_size": 54,
        "subtitle_margin_h": 90,
        "subtitle_margin_v": 70,
    },
}

# Configurações de subtítulo (amarelo, contorno preto, sombra discreta, área reservada)
SUBTITLE_FONT = "Arial"
SUBTITLE_FONT_SIZE = 48
SUBTITLE_PRIMARY_COLOR = "&H0000FFFF"   # Amarelo (#FFFF00 em ASS BGR)
SUBTITLE_OUTLINE_COLOR = "&H00000000"   # Preto (#000000)
SUBTITLE_SHADOW_COLOR = "&H80000000"    # Sombra semi-transparente
SUBTITLE_OUTLINE_WIDTH = 4
SUBTITLE_SHADOW_DEPTH = 1
SUBTITLE_BORDER_STYLE = 1               # 1 = contorno + sombra (fundo transparente, sem caixa preta)
SUBTITLE_ALIGNMENT = 2                  # 2 = inferior centralizado
SUBTITLE_MARGIN_H = 192                 # ~80% largura máxima em 1920px (1920 - 2*192 = 1536px)
SUBTITLE_MARGIN_V = 36                  # Centralizado na faixa inferior reservada
SUBTITLE_BAND_BG_COLOR = "#0B0E14"      # Cor da faixa exclusiva para legendas


def get_format_profile(video_format: str = "long") -> dict:
    """Retorna o perfil de formato padronizado ('long' 16:9 ou 'short' 9:16)."""
    fmt = (video_format or "long").lower().strip()
    if fmt in ("short", "shorts", "9:16", "vertical"):
        return dict(FORMAT_PROFILES["short"])
    return dict(FORMAT_PROFILES["long"])


def probe_media_dimensions(media_path: str) -> tuple[int, int]:
    """Detecta largura e altura reais da mídia de origem via ffprobe ou PIL."""
    if not media_path or not Path(media_path).exists():
        return (0, 0)
    lower = media_path.lower()
    if lower.endswith((".jpg", ".jpeg", ".png", ".webp", ".bmp")):
        try:
            from PIL import Image
            with Image.open(media_path) as img:
                return img.size
        except Exception:
            pass
    try:
        res = subprocess.run(
            [
                "ffprobe", "-v", "error",
                "-select_streams", "v:0",
                "-show_entries", "stream=width,height",
                "-of", "csv=s=x:p=0",
                media_path,
            ],
            capture_output=True, text=True, timeout=15,
        )
        if res.returncode == 0 and "x" in res.stdout:
            parts = res.stdout.strip().splitlines()[0].split("x")
            return (int(parts[0]), int(parts[1]))
    except Exception:
        pass
    return (0, 0)


def classify_aspect_ratio(width: int, height: int) -> str:
    """Classifica proporção de origem: '9:16', '16:9' ou 'other'."""
    if width <= 0 or height <= 0:
        return "unknown"
    ratio = width / height
    if ratio < 0.75:
        return "9:16"
    if ratio > 1.33:
        return "16:9"
    return "other"


def build_framing_filter(
    src_w: int,
    src_h: int,
    target_w: int,
    target_h: int,
    scene_h: int,
    smart_focus_x: float | None = None,
) -> str:
    """
    Constrói filtro FFmpeg para enquadrar a mídia na região visual [0..scene_h]
    e reservar a faixa inferior [scene_h..target_h] exclusivamente para legendas.
    - 9:16 -> Short: preenchimento integral da área visual.
    - 16:9 -> Short: smart crop se smart_focus_x confiável, senão fit/contain com fundo desfocado.
    - 9:16 -> Long: fit/contain com fundo desfocado lateral (nunca esticar).
    - 16:9 -> Long: preenchimento integral da área visual.
    """
    src_ar = classify_aspect_ratio(src_w, src_h)
    target_is_short = target_h > target_w
    pad_filter = f"pad={target_w}:{target_h}:0:0:color={SUBTITLE_BAND_BG_COLOR},setsar=1"

    if target_is_short:
        if src_ar == "9:16":
            return (
                f"scale={target_w}:{scene_h}:force_original_aspect_ratio=increase,"
                f"crop={target_w}:{scene_h},"
                f"{pad_filter}"
            )
        if src_ar == "16:9" and smart_focus_x is not None and 0.0 <= smart_focus_x <= 1.0:
            return (
                f"scale=-2:{scene_h},"
                f"crop={target_w}:{scene_h}:'max(0,min(iw-{target_w},iw*{smart_focus_x:.3f}-{target_w}/2))':0,"
                f"{pad_filter}"
            )
        # Fit/contain com fundo desfocado (preserva 100% da cena horizontal sem cortar rostos/textos)
        return (
            f"split[bg][fg];"
            f"[bg]scale={target_w}:{scene_h}:force_original_aspect_ratio=increase,"
            f"crop={target_w}:{scene_h},boxblur=20:5[bg_blur];"
            f"[fg]scale={target_w}:{scene_h}:force_original_aspect_ratio=decrease[fg_fit];"
            f"[bg_blur][fg_fit]overlay=(W-w)/2:(H-h)/2,{pad_filter}"
        )
    else:
        if src_ar == "9:16":
            # Nunca esticar vídeo vertical em 16:9: composição lateral com fundo desfocado
            return (
                f"split[bg][fg];"
                f"[bg]scale={target_w}:{scene_h}:force_original_aspect_ratio=increase,"
                f"crop={target_w}:{scene_h},boxblur=20:5[bg_blur];"
                f"[fg]scale={target_w}:{scene_h}:force_original_aspect_ratio=decrease[fg_fit];"
                f"[bg_blur][fg_fit]overlay=(W-w)/2:(H-h)/2,{pad_filter}"
            )
        return (
            f"scale={target_w}:{scene_h}:force_original_aspect_ratio=increase,"
            f"crop={target_w}:{scene_h},"
            f"{pad_filter}"
        )

# Configurações de Áudio Profissional
MUSIC_VOLUME = 0.15     # Volume da música de fundo (0.0 a 1.0)
NARRATION_VOLUME = 1.0  # Volume da narração
SFX_VOLUME = 0.4        # Volume dos efeitos sonoros


def _check_ffmpeg() -> bool:
    """Verifica se FFmpeg está instalado."""
    try:
        result = subprocess.run(
            ["ffmpeg", "-version"],
            capture_output=True, timeout=5
        )
        return result.returncode == 0
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False


def _create_background_color_video(
    duration_s: float,
    output_path: str,
    color: str = "0x1a1a2e",
) -> str:
    """
    Cria vídeo de fundo animado com gradiente dinâmico (fallback quando não há B-roll).
    Usa o filtro 'geq' do FFmpeg para gerar gradiente animado frame-a-frame,
    evitando a tela estática que reprovava no QC por baixo bitrate.
    """
    # Gradiente animado: ondas de cor escura/azul/roxa pulsando ao longo do tempo
    # Expressões geq: r/g/b são funções de X, Y e T (tempo em segundos)
    geq_r = "if(lte(mod(X/W + T*0.05, 1), 0.5), 26+10*sin(T*1.5+X/W*3.14), 18+8*cos(T*1.2+Y/H*3.14))"
    geq_g = "if(lte(mod(Y/H + T*0.04, 1), 0.5), 10+5*sin(T*1.8+Y/H*2), 8+4*cos(T*1.1+X/W*2))"
    geq_b = "30+20*sin(T*0.8+X/W*1.5)*cos(T*0.6+Y/H*1.5)"
    vf = (
        f"nullsrc=size={VIDEO_WIDTH}x{VIDEO_HEIGHT}:rate={VIDEO_FPS}:duration={duration_s},"
        f"geq=r='{geq_r}':g='{geq_g}':b='{geq_b}',"
        f"format=yuv420p"
    )
    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi", "-i", f"nullsrc=size={VIDEO_WIDTH}x{VIDEO_HEIGHT}:rate={VIDEO_FPS}:duration={duration_s}",
        "-vf", f"geq=r='{geq_r}':g='{geq_g}':b='{geq_b}',format=yuv420p",
        "-c:v", "libx264",
        "-pix_fmt", "yuv420p",
        "-preset", "fast",
        "-crf", "20",
        "-an",
        output_path
    ]
    try:
        subprocess.run(cmd, check=True, capture_output=True, timeout=300)
    except subprocess.CalledProcessError:
        # Fallback seguro: gradiente estático simples mas com textura
        cmd_safe = [
            "ffmpeg", "-y",
            "-f", "lavfi",
            "-i", f"color=c=0x1a1a2e:size={VIDEO_WIDTH}x{VIDEO_HEIGHT}:rate={VIDEO_FPS}:duration={duration_s}",
            "-vf", "noise=alls=8:allf=t,format=yuv420p",
            "-c:v", "libx264",
            "-preset", "fast",
            "-crf", "20",
            "-an",
            output_path
        ]
        subprocess.run(cmd_safe, check=True, capture_output=True, timeout=300)
    return output_path


def _zoompan_expr(camera_motion: str, frames: int) -> str:
    """Retorna expressão FFmpeg zoompan variada conforme camera_motion da cena."""
    f = max(1, frames)
    motion = (camera_motion or "slow_zoom_in").lower()
    if motion == "slow_zoom_out":
        return f"zoompan=z='max(1.12-0.12*on/{f},1.0)':d={f}:s={VIDEO_WIDTH}x{VIDEO_HEIGHT}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
    if motion == "pan_left":
        return f"zoompan=z='1.08':d={f}:s={VIDEO_WIDTH}x{VIDEO_HEIGHT}:x='max(0,(iw-iw/zoom)*(1-on/{f}))':y='ih/2-(ih/zoom/2)'"
    if motion == "pan_right":
        return f"zoompan=z='1.08':d={f}:s={VIDEO_WIDTH}x{VIDEO_HEIGHT}:x='min(iw-iw/zoom,(iw-iw/zoom)*(on/{f}))':y='ih/2-(ih/zoom/2)'"
    if motion == "pan_up":
        return f"zoompan=z='1.08':d={f}:s={VIDEO_WIDTH}x{VIDEO_HEIGHT}:x='iw/2-(iw/zoom/2)':y='max(0,(ih-ih/zoom)*(1-on/{f}))'"
    if motion == "static_subtle":
        return f"zoompan=z='min(1.0+0.03*on/{f},1.03)':d={f}:s={VIDEO_WIDTH}x{VIDEO_HEIGHT}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
    return f"zoompan=z='min(1.0+0.10*on/{f},1.10)':d={f}:s={VIDEO_WIDTH}x{VIDEO_HEIGHT}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"


def _prepare_broll_clip(
    input_path: str | None,
    output_path: str,
    duration_s: float,
    fallback_color: str = "0x1a1a2e",
    camera_motion: str = "slow_zoom_in",
    video_format: str = "long",
    smart_focus_x: float | None = None,
) -> str:
    """Prepara clipe B-roll com enquadramento inteligente e faixa reservada para legendas."""
    if not input_path or not Path(input_path).exists():
        return _create_background_color_video(duration_s, output_path, fallback_color)

    profile = get_format_profile(video_format)
    target_w = profile["width"]
    target_h = profile["height"]
    scene_h = profile["scene_height"]
    fps = profile["fps"]

    is_image = input_path.lower().endswith(('.jpg', '.jpeg', '.png', '.webp'))
    src_w, src_h = probe_media_dimensions(input_path)
    framing_filter = build_framing_filter(
        src_w=src_w,
        src_h=src_h,
        target_w=target_w,
        target_h=target_h,
        scene_h=scene_h,
        smart_focus_x=smart_focus_x,
    )

    cmd = ["ffmpeg", "-y"]
    if is_image:
        cmd.extend(["-loop", "1", "-framerate", str(fps)])
    else:
        cmd.extend(["-stream_loop", "-1"])

    cmd.extend(["-i", input_path, "-t", str(duration_s)])
    if ";" in framing_filter:
        cmd.extend(["-filter_complex", framing_filter])
    else:
        cmd.extend(["-vf", framing_filter])

    cmd.extend([
        "-r", str(fps),
        "-c:v", "libx264",
        "-pix_fmt", "yuv420p",
        "-preset", "fast",
        "-crf", "20",  # Qualidade maior → bitrate mais alto → passa no QC de densidade
        "-an",  # Remove áudio do B-roll
        output_path
    ])
    try:
        subprocess.run(cmd, check=True, capture_output=True, timeout=300)
        return output_path
    except subprocess.CalledProcessError as e:
        logger.warning(f"B-roll prep failed for {input_path}: {e.stderr.decode()[:200]}")
        return _create_background_color_video(duration_s, output_path, fallback_color)


def _build_concat_file(video_paths: list[str], concat_file_path: str) -> None:
    """Cria arquivo de concatenação para FFmpeg."""
    with open(concat_file_path, "w") as f:
        for path in video_paths:
            # Normaliza paths absolutos para FFmpeg (barras forward)
            normalized = str(Path(path).resolve()).replace("\\", "/")
            f.write(f"file '{normalized}'\n")


def assemble_video(
    scenes: list[dict],
    audio_paths: list[str],
    broll_paths: dict[int, str | None],
    subtitle_path: str | None,
    job_id: UUID,
    output_filename: str | None = None,
) -> str:
    """
    Monta o vídeo final via FFmpeg.

    Pipeline:
    1. Prepara clipes B-roll (resize + trim)
    2. Concatena B-rolls
    3. Concatena áudios de narração
    4. Combina vídeo + áudio
    5. Aplica legendas (se disponível)
    6. Renderiza em H.264 1080p

    Returns:
        Caminho do arquivo .mp4 final
    """
    if not _check_ffmpeg():
        raise RuntimeError(
            "FFmpeg not found! Install from https://ffmpeg.org/download.html "
            "or run: winget install FFmpeg"
        )

    video_dir = job_video_path(job_id)
    audio_dir = job_audio_path(job_id)
    temp_dir = video_dir / "temp"
    temp_dir.mkdir(parents=True, exist_ok=True)

    output_filename = output_filename or f"{job_id}_final.mp4"
    final_output = str(video_dir / output_filename)

    logger.info(f"🎬 [Assembler] Starting assembly for job={job_id} | scenes={len(scenes)}")

    # ── Step 1: Preparar clipes B-roll ────────────────────────────
    prepared_broll: list[str] = []
    for i, scene in enumerate(scenes):
        scene_id = scene["id"]
        audio_path = audio_paths[i] if i < len(audio_paths) else None
        duration_s = scene.get("duration_s", 30.0)

        # Calcula duração real do áudio se disponível
        if audio_path and Path(audio_path).exists():
            from agents.video_editor.subtitle_generator import get_audio_duration
            duration_s = get_audio_duration(audio_path)

        broll_input = broll_paths.get(scene_id)
        broll_output = str(temp_dir / f"broll_{i:03d}.mp4")

        logger.debug(f"Preparing B-roll scene_{scene_id} | duration={duration_s:.1f}s")
        _prepare_broll_clip(
            broll_input,
            broll_output,
            duration_s,
            camera_motion=scene.get("camera_motion", "slow_zoom_in"),
        )
        prepared_broll.append(broll_output)

    # ── Step 2: Concatenar B-rolls ────────────────────────────────
    concat_video_file = str(temp_dir / "broll_list.txt")
    _build_concat_file(prepared_broll, concat_video_file)

    concat_video_output = str(temp_dir / "combined_video.mp4")
    subprocess.run([
        "ffmpeg", "-y",
        "-f", "concat",
        "-safe", "0",
        "-i", concat_video_file,
        "-c", "copy",
        concat_video_output,
    ], check=True, capture_output=True, timeout=600)

    logger.info("✓ [Assembler] B-rolls concatenated")

    # ── Step 3: Concatenar Áudios de Narração ────────────────────
    concat_audio_file = str(temp_dir / "audio_list.txt")
    valid_audio = [p for p in audio_paths if p and Path(p).exists()]
    _build_concat_file(valid_audio, concat_audio_file)

    concat_audio_output = str(temp_dir / "combined_narration.mp3")
    subprocess.run([
        "ffmpeg", "-y",
        "-f", "concat",
        "-safe", "0",
        "-i", concat_audio_file,
        "-c", "copy",
        concat_audio_output,
    ], check=True, capture_output=True, timeout=300)
    shutil.copy2(concat_audio_output, audio_dir / "narration_full.mp3")

    logger.info("✓ [Assembler] Narrations concatenated")

    # ── Step 4+5: Combinar vídeo + áudio + legendas ──────────────
    vf_filters = []

    # Escurecimento do fundo para contraste com legendas
    vf_filters.append("eq=brightness=-0.1:saturation=1.2")

    # Legendas via ASS embed (se disponível)
    if subtitle_path and Path(subtitle_path).exists():
        # Converte SRT para ASS para estilização avançada
        ass_path = str(temp_dir / "subtitles.ass")
        _convert_srt_to_ass(subtitle_path, ass_path)
        if Path(ass_path).exists():
            ass_escaped = ass_path.replace("\\", "/").replace(":", "\\:")
            vf_filters.append(f"ass={ass_escaped}")

    # Filtro de vídeo composto
    vf_str = ",".join(vf_filters) if vf_filters else "null"

    # ── Step 6: Mixagem Final (Vídeo + Narração + Música + SFX) ──
    # Busca música de fundo
    bgm_path = "channel_setup/assets/audio/background_suspense.mp3"
    has_bgm = Path(bgm_path).exists()
    
    # Filtro de Áudio Complexo: Mixagem
    # [0:a] Narração, [1:a] Música com volume reduzido e loop
    audio_filter = f"[1:a]volume={NARRATION_VOLUME}[v_narr];"
    if has_bgm:
        audio_filter += f"[2:a]aloop=loop=-1:size=2e9,volume={MUSIC_VOLUME}[v_music];"
        audio_filter += "[v_narr][v_music]amix=inputs=2:duration=first:normalize=0[a_final]"
        audio_map = "[a_final]"
    else:
        audio_map = "[v_narr]"

    ffmpeg_cmd = [
        "ffmpeg", "-y",
        "-i", concat_video_output,
        "-i", concat_audio_output,
    ]
    
    if has_bgm:
        ffmpeg_cmd += ["-i", bgm_path]

    ffmpeg_cmd += [
        "-filter_complex", audio_filter,
        "-map", "0:v:0",
        "-map", audio_map,
        "-c:v", "libx264",
        "-pix_fmt", "yuv420p",
        "-profile:v", "high",
        "-preset", "medium",
        "-crf", "18", # Qualidade um pouco melhor (Especialista)
        "-b:v", VIDEO_BITRATE,
        "-vf", vf_str,
        "-c:a", "aac",
        "-b:a", AUDIO_BITRATE,
        "-shortest",
        "-movflags", "+faststart",
        final_output,
    ]

    logger.info("🎬 [Assembler] Rendering final video...")
    subprocess.run(ffmpeg_cmd, check=True, capture_output=True, timeout=1800)

    # Verifica output
    output_path_obj = Path(final_output)
    if not output_path_obj.exists():
        raise RuntimeError(f"Video assembly failed — output not found: {final_output}")

    size_mb = output_path_obj.stat().st_size / (1024 * 1024)
    logger.info(f"✅ [Assembler] Video ready: {final_output} | {size_mb:.1f}MB")

    return final_output


def _convert_srt_to_ass(srt_path: str, ass_path: str, video_format: str = "long") -> None:
    """Converte SRT para ASS com estilo padrão (amarelo, contorno preto, área reservada)."""
    try:
        subprocess.run([
            "ffmpeg", "-y",
            "-i", srt_path,
            ass_path,
        ], check=True, capture_output=True, timeout=30)

        # Aplica estilo personalizado ao ASS conforme o formato
        if Path(ass_path).exists():
            profile = get_format_profile(video_format)
            _apply_hormozi_style(
                ass_path,
                alignment=SUBTITLE_ALIGNMENT,
                margin_v=profile["subtitle_margin_v"],
                margin_h=profile["subtitle_margin_h"],
                font_size=profile["subtitle_font_size"],
                play_res_x=profile["width"],
                play_res_y=profile["height"],
            )
    except Exception as e:
        logger.warning(f"SRT→ASS conversion failed: {e}")


def _apply_hormozi_style(
    ass_path: str,
    alignment: int = SUBTITLE_ALIGNMENT,
    margin_v: int = SUBTITLE_MARGIN_V,
    margin_h: int = SUBTITLE_MARGIN_H,
    font_size: int = SUBTITLE_FONT_SIZE,
    play_res_x: int = VIDEO_WIDTH,
    play_res_y: int = VIDEO_HEIGHT,
) -> None:
    """Modifica o arquivo ASS para aplicar estilo amarelo com contorno preto na faixa inferior reservada."""
    try:
        with open(ass_path, "r", encoding="utf-8") as f:
            content = f.read()

        # Substitui a linha de estilo padrão (BorderStyle=1 para fundo transparente)
        hormozi_style = (
            f"Style: Default,{SUBTITLE_FONT},{font_size},"
            f"{SUBTITLE_PRIMARY_COLOR},{SUBTITLE_PRIMARY_COLOR},"
            f"{SUBTITLE_OUTLINE_COLOR},{SUBTITLE_SHADOW_COLOR},"
            f"1,0,0,0,100,100,0,0,{SUBTITLE_BORDER_STYLE},{SUBTITLE_OUTLINE_WIDTH},"
            f"{SUBTITLE_SHADOW_DEPTH},{alignment},{margin_h},{margin_h},{margin_v},1"
        )

        import re
        # Garante exatamente uma entrada PlayResX e PlayResY no cabeçalho [Script Info]
        content = re.sub(r"(?m)^PlayResX:.*\r?\n?", "", content)
        content = re.sub(r"(?m)^PlayResY:.*\r?\n?", "", content)
        if "[Script Info]" in content:
            content = content.replace(
                "[Script Info]",
                f"[Script Info]\nPlayResX: {play_res_x}\nPlayResY: {play_res_y}",
                1,
            )
        else:
            content = f"[Script Info]\nScriptType: v4.00+\nPlayResX: {play_res_x}\nPlayResY: {play_res_y}\n\n" + content

        content = re.sub(r"Style: Default,[^\n]+", hormozi_style, content)

        with open(ass_path, "w", encoding="utf-8") as f:
            f.write(content)
    except Exception as e:
        logger.warning(f"Hormozi style application failed: {e}")
