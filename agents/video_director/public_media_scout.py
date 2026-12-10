"""
Public Media Scout & License Manifest — Dark Channel Factory.
Busca vídeos (Prioridade 1) e imagens (Prioridade 2) públicos com licença verificável
(Pexels, Pixabay) e registra manifesto completo de rastreabilidade e licenciamento.
"""
from __future__ import annotations

import os
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Set
from urllib.parse import urlparse

import requests

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    load_dotenv = None

from shared.logger import get_logger

logger = get_logger(__name__)

_REQUEST_TIMEOUT = 20


@dataclass
class AssetLicenseRecord:
    """Registro de licenciamento e rastreabilidade para cada asset utilizado."""

    scene_id: str
    filename: str
    media_type: str  # "video" | "image" | "infographic" | "ai_image"
    source_bank: str  # "pexels" | "pixabay" | "local_template" | "ai_local"
    source_url: str
    author: str
    license_type: str
    usage_conditions: str
    query_used: str = ""
    entity_name: str = ""
    is_official_or_reliable: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class PublicMediaScout:
    """Adquire vídeos e imagens públicos por contexto evitando duplicação entre cenas."""

    def __init__(self, download_dir: Path) -> None:
        if load_dotenv is not None:
            load_dotenv(override=False)
        self.download_dir = Path(download_dir)
        self.download_dir.mkdir(parents=True, exist_ok=True)
        self.pexels_key = os.getenv("PEXELS_API_KEY", "").strip()
        self.pixabay_key = os.getenv("PIXABAY_API_KEY", "").strip()
        self._used_ids: Set[str] = set()
        self.last_failure_reasons: Dict[str, str] = {}

    def credential_status(self) -> Dict[str, Any]:
        """Retorna status das credenciais sem expor segredos."""
        missing: List[str] = []
        if not self.pexels_key:
            missing.append("PEXELS_API_KEY")
        if not self.pixabay_key:
            missing.append("PIXABAY_API_KEY")
        return {
            "pexels_configured": bool(self.pexels_key),
            "pixabay_configured": bool(self.pixabay_key),
            "missing_credentials": missing,
        }

    def _safe_get(
        self,
        url: str,
        *,
        headers: Optional[Dict[str, str]] = None,
        params: Optional[Dict[str, Any]] = None,
        scene_id: str = "",
        bank: str = "",
    ) -> Optional[requests.Response]:
        for attempt in range(2):
            try:
                resp = requests.get(url, headers=headers, params=params, timeout=_REQUEST_TIMEOUT)
                if resp.status_code == 429:
                    retry_after = min(int(resp.headers.get("Retry-After", "2") or 2), 5)
                    logger.warning(f"{bank} rate limit (429); aguardando {retry_after}s")
                    if attempt == 0:
                        time.sleep(retry_after)
                        continue
                    if scene_id:
                        self.last_failure_reasons[scene_id] = "rate_limited"
                    return None
                if resp.status_code in {401, 403}:
                    logger.warning(f"{bank} erro de autenticação HTTP {resp.status_code}")
                    if scene_id:
                        self.last_failure_reasons[scene_id] = "auth_error"
                    return None
                resp.raise_for_status()
                return resp
            except requests.RequestException as exc:
                status = getattr(getattr(exc, "response", None), "status_code", None)
                logger.warning(f"{bank} falha HTTP (status={status})")
                if scene_id and scene_id not in self.last_failure_reasons:
                    self.last_failure_reasons[scene_id] = "http_error"
                return None
        return None

    def acquire_for_scene(
        self,
        scene_id: str,
        queries: List[str],
        prefer_video: bool = True,
    ) -> Optional[tuple[Path, AssetLicenseRecord]]:
        """
        Tenta adquirir mídia pública para a cena seguindo a ordem:
        1. Vídeo público (Pexels -> Pixabay)
        2. Imagem pública (Pexels -> Pixabay)
        """
        if not self.pexels_key and not self.pixabay_key:
            self.last_failure_reasons[scene_id] = "missing_credentials"
            logger.warning(
                f"Cena {scene_id}: sem credenciais PEXELS_API_KEY ou PIXABAY_API_KEY configuradas."
            )
            return None

        if prefer_video:
            for q in queries:
                res = self._search_pexels_video(scene_id, q) or self._search_pixabay_video(scene_id, q)
                if res is not None:
                    self.last_failure_reasons.pop(scene_id, None)
                    return res

        for q in queries:
            res = self._search_pexels_photo(scene_id, q) or self._search_pixabay_photo(scene_id, q)
            if res is not None:
                self.last_failure_reasons.pop(scene_id, None)
                return res

        if scene_id not in self.last_failure_reasons:
            self.last_failure_reasons[scene_id] = "no_results"
        return None

    def _download_file(self, url: str, dest: Path) -> bool:
        if dest.exists() and dest.stat().st_size > 10_000:
            return True
        try:
            resp = requests.get(
                url,
                headers={"User-Agent": "DarkChannelFactory/2.0 (Educational/Documentary Pipeline)"},
                timeout=_REQUEST_TIMEOUT,
                stream=True,
            )
            resp.raise_for_status()
            with open(dest, "wb") as f:
                for chunk in resp.iter_content(chunk_size=65536):
                    if chunk:
                        f.write(chunk)
            return dest.exists() and dest.stat().st_size > 10_000
        except Exception as exc:
            logger.warning(f"Falha ao baixar {url}: {exc}")
            if dest.exists():
                dest.unlink(missing_ok=True)
            return False

    def _search_pexels_video(self, scene_id: str, query: str) -> Optional[tuple[Path, AssetLicenseRecord]]:
        if not self.pexels_key:
            return None
        try:
            resp = requests.get(
                "https://api.pexels.com/videos/search",
                headers={"Authorization": self.pexels_key},
                params={"query": query, "per_page": 8, "orientation": "landscape"},
                timeout=_REQUEST_TIMEOUT,
            )
            resp.raise_for_status()
            for vid in resp.json().get("videos", []):
                uid = f"pexels_vid_{vid.get('id')}"
                if uid in self._used_ids:
                    continue
                files = [
                    vf for vf in vid.get("video_files", [])
                    if (vf.get("width") or 0) >= 1280 and vf.get("file_type") == "video/mp4"
                ]
                files.sort(key=lambda x: abs((x.get("width") or 0) - 1920))
                if not files:
                    continue
                dl_url = files[0]["link"]
                dest = self.download_dir / f"{scene_id}_{uid}.mp4"
                if self._download_file(dl_url, dest):
                    self._used_ids.add(uid)
                    author = (vid.get("user") or {}).get("name") or "Pexels Contributor"
                    rec = AssetLicenseRecord(
                        scene_id=scene_id,
                        filename=dest.name,
                        media_type="video",
                        source_bank="pexels",
                        source_url=vid.get("url") or dl_url,
                        author=author,
                        license_type="Pexels License",
                        usage_conditions="Free for commercial and personal use; no attribution required; no resale as standalone stock.",
                        query_used=query,
                    )
                    return dest, rec
        except Exception as exc:
            logger.warning(f"Pexels video search failed for '{query}': {exc}")
        return None

    def _search_pixabay_video(self, scene_id: str, query: str) -> Optional[tuple[Path, AssetLicenseRecord]]:
        if not self.pixabay_key:
            return None
        try:
            resp = requests.get(
                "https://pixabay.com/api/videos/",
                params={"key": self.pixabay_key, "q": query, "per_page": 8, "video_type": "film"},
                timeout=_REQUEST_TIMEOUT,
            )
            resp.raise_for_status()
            for hit in resp.json().get("hits", []):
                uid = f"pixabay_vid_{hit.get('id')}"
                if uid in self._used_ids:
                    continue
                videos = hit.get("videos") or {}
                chosen = videos.get("large") or videos.get("medium") or {}
                dl_url = chosen.get("url")
                if not dl_url or (chosen.get("width") or 0) < 1280:
                    continue
                dest = self.download_dir / f"{scene_id}_{uid}.mp4"
                if self._download_file(dl_url, dest):
                    self._used_ids.add(uid)
                    rec = AssetLicenseRecord(
                        scene_id=scene_id,
                        filename=dest.name,
                        media_type="video",
                        source_bank="pixabay",
                        source_url=hit.get("pageURL") or dl_url,
                        author=hit.get("user") or "Pixabay Contributor",
                        license_type="Pixabay Content License",
                        usage_conditions="Free for commercial and non-commercial use; no attribution required; no standalone redistribution.",
                        query_used=query,
                    )
                    return dest, rec
        except Exception as exc:
            logger.warning(f"Pixabay video search failed for '{query}': {exc}")
        return None

    def _search_pexels_photo(self, scene_id: str, query: str) -> Optional[tuple[Path, AssetLicenseRecord]]:
        if not self.pexels_key:
            return None
        try:
            resp = requests.get(
                "https://api.pexels.com/v1/search",
                headers={"Authorization": self.pexels_key},
                params={"query": query, "per_page": 8, "orientation": "landscape"},
                timeout=_REQUEST_TIMEOUT,
            )
            resp.raise_for_status()
            for photo in resp.json().get("photos", []):
                uid = f"pexels_img_{photo.get('id')}"
                if uid in self._used_ids:
                    continue
                if (photo.get("width") or 0) < 1280:
                    continue
                dl_url = (photo.get("src") or {}).get("large2x") or (photo.get("src") or {}).get("original")
                if not dl_url:
                    continue
                ext = Path(urlparse(dl_url).path).suffix or ".jpg"
                dest = self.download_dir / f"{scene_id}_{uid}{ext}"
                if self._download_file(dl_url, dest):
                    self._used_ids.add(uid)
                    rec = AssetLicenseRecord(
                        scene_id=scene_id,
                        filename=dest.name,
                        media_type="image",
                        source_bank="pexels",
                        source_url=photo.get("url") or dl_url,
                        author=photo.get("photographer") or "Pexels Photographer",
                        license_type="Pexels License",
                        usage_conditions="Free for commercial and personal use; no attribution required.",
                        query_used=query,
                    )
                    return dest, rec
        except Exception as exc:
            logger.warning(f"Pexels photo search failed for '{query}': {exc}")
        return None

    def _search_pixabay_photo(self, scene_id: str, query: str) -> Optional[tuple[Path, AssetLicenseRecord]]:
        if not self.pixabay_key:
            return None
        try:
            resp = requests.get(
                "https://pixabay.com/api/",
                params={
                    "key": self.pixabay_key,
                    "q": query,
                    "image_type": "photo",
                    "orientation": "horizontal",
                    "min_width": 1280,
                    "per_page": 8,
                },
                timeout=_REQUEST_TIMEOUT,
            )
            resp.raise_for_status()
            for hit in resp.json().get("hits", []):
                uid = f"pixabay_img_{hit.get('id')}"
                if uid in self._used_ids:
                    continue
                dl_url = hit.get("largeImageURL")
                if not dl_url:
                    continue
                dest = self.download_dir / f"{scene_id}_{uid}.jpg"
                if self._download_file(dl_url, dest):
                    self._used_ids.add(uid)
                    rec = AssetLicenseRecord(
                        scene_id=scene_id,
                        filename=dest.name,
                        media_type="image",
                        source_bank="pixabay",
                        source_url=hit.get("pageURL") or dl_url,
                        author=hit.get("user") or "Pixabay Contributor",
                        license_type="Pixabay Content License",
                        usage_conditions="Free for commercial and non-commercial use; no attribution required.",
                        query_used=query,
                    )
                    return dest, rec
        except Exception as exc:
            logger.warning(f"Pixabay photo search failed for '{query}': {exc}")
        return None

    def _search_wikimedia_commons(
        self,
        scene_id: str,
        query: str,
        entity_name: str = "",
    ) -> Optional[tuple[Path, AssetLicenseRecord]]:
        """Busca imagens verificáveis no Wikimedia Commons com metadados de licença e autor."""
        try:
            resp = requests.get(
                "https://commons.wikimedia.org/w/api.php",
                params={
                    "action": "query",
                    "format": "json",
                    "generator": "search",
                    "gsrnamespace": 6,
                    "gsrsearch": f"{query} filetype:bitmap",
                    "gsrlimit": 8,
                    "prop": "imageinfo",
                    "iiprop": "url|extmetadata|size",
                    "iiurlwidth": 1920,
                },
                headers={"User-Agent": "DarkChannelFactory/2.0 (Educational/Documentary Pipeline)"},
                timeout=_REQUEST_TIMEOUT,
            )
            resp.raise_for_status()
            pages = (resp.json().get("query") or {}).get("pages") or {}
            for page_id, page in pages.items():
                uid = f"wikimedia_{page_id}"
                if uid in self._used_ids:
                    continue
                infos = page.get("imageinfo") or []
                if not infos:
                    continue
                info = infos[0]
                width = int(info.get("width") or 0)
                height = int(info.get("height") or 0)
                if width < 640 or height < 480:
                    continue
                dl_url = info.get("thumburl") or info.get("url")
                if not dl_url or dl_url.lower().endswith(".svg"):
                    continue
                meta = info.get("extmetadata") or {}
                license_short = (meta.get("LicenseShortName") or {}).get("value", "CC / Wikimedia Commons")
                usage_terms = (meta.get("UsageTerms") or {}).get("value", license_short)
                artist_raw = (meta.get("Artist") or {}).get("value", "Wikimedia Contributor")
                # Remove tags HTML simples do campo Artist
                import re as _re
                author = _re.sub(r"<[^>]+>", "", str(artist_raw)).strip()[:120] or "Wikimedia Contributor"
                ext = Path(urlparse(dl_url).path).suffix or ".jpg"
                dest = self.download_dir / f"{scene_id}_{uid}{ext}"
                if self._download_file(dl_url, dest):
                    self._used_ids.add(uid)
                    rec = AssetLicenseRecord(
                        scene_id=scene_id,
                        filename=dest.name,
                        media_type="image",
                        source_bank="wikimedia_commons",
                        source_url=info.get("descriptionurl") or dl_url,
                        author=author,
                        license_type=str(license_short)[:80],
                        usage_conditions=str(usage_terms)[:160],
                        query_used=query,
                        entity_name=entity_name,
                        is_official_or_reliable=True,
                    )
                    return dest, rec
        except Exception as exc:
            logger.warning(f"Wikimedia Commons search failed for '{query}': {exc}")
        return None

    def acquire_for_entity(
        self,
        scene_id: str,
        entity_name: str,
        entity_type: str,
        search_terms: List[str],
    ) -> Optional[tuple[Path, AssetLicenseRecord]]:
        """
        Busca material visual real para uma entidade nomeada.
        Prioriza Wikimedia Commons (acervo verificável) para pessoas, universidades,
        empresas e locais específicos antes de bancos genéricos.
        """
        queries = [t for t in search_terms if t and t.strip()] or [entity_name]
        for q in queries:
            res = self._search_wikimedia_commons(scene_id, q, entity_name=entity_name)
            if res is not None:
                return res

        # Para locais e tecnologias, bancos públicos podem ter cenas reais identificáveis
        if entity_type in ("location", "technology", "product"):
            for q in queries:
                res = self._search_pexels_photo(scene_id, q) or self._search_pixabay_photo(scene_id, q)
                if res is not None:
                    res[1].entity_name = entity_name
                    return res
        return None
