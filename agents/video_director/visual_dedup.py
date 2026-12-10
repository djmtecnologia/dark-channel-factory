"""
Deduplicação visual e histórico de mídias entre cenas e vídeos consecutivos.
Combina verificação de URL/caminho exato com hash perceptual (dHash).
"""
from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from PIL import Image


def compute_dhash(image_path: Path, hash_size: int = 8) -> Optional[str]:
    """Calcula dHash (64-bit hex) de uma imagem usando PIL."""
    try:
        with Image.open(image_path) as img:
            gray = img.convert("L").resize((hash_size + 1, hash_size), Image.Resampling.LANCZOS)
            pixels = list(gray.getdata())
            diff: List[int] = []
            for row in range(hash_size):
                row_start = row * (hash_size + 1)
                for col in range(hash_size):
                    diff.append(1 if pixels[row_start + col] > pixels[row_start + col + 1] else 0)
            decimal_value = 0
            for bit in diff:
                decimal_value = (decimal_value << 1) | bit
            return f"{decimal_value:016x}"
    except Exception:
        return None


def compute_video_dhash(video_path: Path) -> Optional[str]:
    """Extrai o primeiro frame representativo do vídeo via ffmpeg e calcula dHash."""
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            frame_path = Path(tmpdir) / "frame.png"
            subprocess.run(
                [
                    "ffmpeg", "-y", "-ss", "0.5", "-i", str(video_path),
                    "-vframes", "1", "-q:v", "2", str(frame_path),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            if frame_path.exists():
                return compute_dhash(frame_path)
    except Exception:
        pass
    return None


def compute_media_dhash(media_path: Path) -> Optional[str]:
    """Calcula dHash para imagem ou vídeo."""
    ext = media_path.suffix.lower()
    if ext in {".png", ".jpg", ".jpeg", ".webp", ".bmp"}:
        return compute_dhash(media_path)
    if ext in {".mp4", ".mov", ".mkv", ".webm", ".avi"}:
        return compute_video_dhash(media_path)
    return None


def hamming_distance(hash_a: str, hash_b: str) -> int:
    """Distância de Hamming entre dois hashes hexadecimais."""
    try:
        return bin(int(hash_a, 16) ^ int(hash_b, 16)).count("1")
    except Exception:
        return 64


class MediaHistoryStore:
    """Persiste URLs, arquivos e dHashes de mídias usadas em vídeos anteriores."""

    def __init__(self, history_path: Path) -> None:
        self.history_path = Path(history_path)
        self.history_path.parent.mkdir(parents=True, exist_ok=True)
        self.records: List[Dict[str, Any]] = self._load()

    def _load(self) -> List[Dict[str, Any]]:
        if not self.history_path.exists():
            return []
        try:
            data = json.loads(self.history_path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def save(self) -> None:
        self.history_path.write_text(
            json.dumps(self.records[-500:], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def is_duplicate(
        self,
        *,
        source_url: str = "",
        media_path: Optional[Path] = None,
        dhash: Optional[str] = None,
        max_hamming: int = 6,
        session_urls: Optional[Set[str]] = None,
        session_hashes: Optional[List[str]] = None,
    ) -> Tuple[bool, str]:
        """Verifica se a mídia já foi usada (URL exata ou similaridade visual)."""
        if source_url:
            if session_urls and source_url in session_urls:
                return True, f"URL repetida no mesmo vídeo: {source_url}"
            if any(r.get("source_url") == source_url for r in self.records):
                return True, f"URL já utilizada em vídeo anterior: {source_url}"

        effective_hash = dhash or (compute_media_dhash(media_path) if media_path else None)
        if effective_hash:
            for h in (session_hashes or []):
                if hamming_distance(effective_hash, h) <= max_hamming:
                    return True, f"Cena visualmente semelhante no mesmo vídeo (dHash={effective_hash})"
            for r in self.records:
                prev_h = r.get("dhash")
                if prev_h and hamming_distance(effective_hash, prev_h) <= max_hamming:
                    return True, f"Cena visualmente semelhante a vídeo anterior (dHash={effective_hash})"

        return False, ""

    def record_media(
        self,
        *,
        video_id: str,
        scene_id: str,
        source_url: str,
        media_path: Optional[Path] = None,
        dhash: Optional[str] = None,
    ) -> Optional[str]:
        effective_hash = dhash or (compute_media_dhash(media_path) if media_path else None)
        self.records.append(
            {
                "video_id": video_id,
                "scene_id": scene_id,
                "source_url": source_url,
                "filename": media_path.name if media_path else "",
                "dhash": effective_hash,
            }
        )
        self.save()
        return effective_hash
