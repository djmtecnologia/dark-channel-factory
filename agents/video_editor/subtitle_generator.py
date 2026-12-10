"""
Subtitle Generator — Video Editor Agent
Gera legendas estilo "Alex Hormozi" (3-4 palavras, bold, alta visibilidade).
Usa arquivo .srt para sincronização precisa com TTS.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path


@dataclass
class SubtitleCue:
    index: int
    start_ms: int
    end_ms: int
    text: str

    def to_srt(self) -> str:
        return (
            f"{self.index}\n"
            f"{_ms_to_srt_time(self.start_ms)} --> {_ms_to_srt_time(self.end_ms)}\n"
            f"{self.text}\n"
        )


def _ms_to_srt_time(ms: int) -> str:
    """Converte milissegundos para formato SRT HH:MM:SS,mmm"""
    seconds, ms = divmod(ms, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{ms:03d}"


def generate_hormozi_subtitles(
    scenes: list[dict],
    audio_durations: list[float],
    output_path: str,
    words_per_cue: int = 6,
    max_chars_per_line: int = 38,
    max_lines: int = 2,
    min_duration_ms: int = 800,
    max_duration_ms: int = 3500,
) -> str:
    """
    Gera arquivo .srt com legendas estilo Alex Hormozi.
    - 2-4 palavras por cue
    - Distribuição temporal proporcional à duração do áudio

    Args:
        scenes: Lista de dicts de Scene
        audio_durations: Duração de cada cena em segundos
        output_path: Caminho do arquivo .srt de saída
        words_per_cue: Palavras por legenda

    Returns:
        Caminho do arquivo .srt gerado
    """
    cues: list[SubtitleCue] = []
    cue_index = 1
    current_ms = 0

    for scene, duration_s in zip(scenes, audio_durations):
        text = scene.get("text", "")
        words = _clean_and_split(text)

        if not words:
            current_ms += int(duration_s * 1000)
            continue

        # Calcula duração por palavra baseado no áudio real
        total_duration_ms = int(duration_s * 1000)
        ms_per_word = total_duration_ms / max(len(words), 1)

        # Agrupa em cues de N palavras
        for i in range(0, len(words), words_per_cue):
            chunk = words[i:i + words_per_cue]
            chunk_words_count = len(chunk)
            chunk_duration_ms = int(ms_per_word * chunk_words_count)

            # Garante duração mínima e máxima configuráveis por cue
            chunk_duration_ms = max(min_duration_ms, min(max_duration_ms, chunk_duration_ms))

            # Quebra de linha segura sem descartar palavras; divide em blocos de até max_lines
            raw_line = " ".join(chunk)
            wrapped = _wrap_subtitle_lines(raw_line, max_chars_per_line=max_chars_per_line, max_lines=max_lines)
            wrapped_lines = wrapped.splitlines()
            blocks = [
                "\n".join(wrapped_lines[j:j + max_lines])
                for j in range(0, len(wrapped_lines), max_lines)
            ] or [""]

            total_block_words = sum(len(b.split()) for b in blocks) or 1
            block_start_ms = current_ms
            for b_idx, block_text in enumerate(blocks):
                if b_idx == len(blocks) - 1:
                    block_end_ms = current_ms + chunk_duration_ms
                else:
                    b_words = len(block_text.split())
                    b_dur = max(1, int(chunk_duration_ms * (b_words / total_block_words)))
                    block_end_ms = min(current_ms + chunk_duration_ms, block_start_ms + b_dur)

                cues.append(SubtitleCue(
                    index=cue_index,
                    start_ms=block_start_ms,
                    end_ms=block_end_ms,
                    text=block_text,
                ))
                block_start_ms = block_end_ms
                cue_index += 1

            current_ms += chunk_duration_ms

    # Escreve arquivo .srt
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        for cue in cues:
            f.write(cue.to_srt() + "\n")

    return output_path


def _wrap_subtitle_lines(text: str, max_chars_per_line: int = 42, max_lines: int = 2) -> str:
    """Quebra o texto da legenda em linhas de até max_chars_per_line sem cortar nem descartar palavras."""
    words = text.split()
    lines: list[str] = []
    current = ""
    for w in words:
        candidate = f"{current} {w}".strip() if current else w
        if len(candidate) <= max_chars_per_line:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = w
    if current:
        lines.append(current)
    return "\n".join(lines)


def _clean_and_split(text: str) -> list[str]:
    """Limpa texto preservando acentuação pt-BR e divide em palavras."""
    text = re.sub(r"[^\w\sÀ-ÿ.,!?;:\-%]", "", text)
    text = re.sub(r"[\"'()\[\]{}<>]", "", text)
    words = text.split()
    return [w for w in words if w.strip()]


def get_audio_duration(audio_path: str) -> float:
    """Retorna duração de um arquivo de áudio em segundos via mutagen ou ffprobe."""
    try:
        # Tenta mutagen primeiro (mais leve)
        try:
            from mutagen.mp3 import MP3  # type: ignore
            audio = MP3(audio_path)
            return audio.info.length
        except ImportError:
            pass

        # Fallback: ffprobe
        import subprocess
        result = subprocess.run(
            [
                "ffprobe", "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                audio_path,
            ],
            capture_output=True, text=True, timeout=10
        )
        return float(result.stdout.strip())
    except Exception:
        return 30.0  # Duração padrão se falhar
