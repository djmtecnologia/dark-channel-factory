"""Configuração do Personal Mode (DCF_MODE=personal)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv(override=False)
except ImportError:
    pass


def get_dcf_mode() -> str:
    """Retorna o modo de execução atual ('personal' ou 'standard')."""
    raw = os.getenv("DCF_MODE", "standard").strip().lower()
    return raw if raw in {"personal", "standard"} else "standard"


def is_personal_mode() -> bool:
    """Indica se o sistema está operando em DCF_MODE=personal."""
    return get_dcf_mode() == "personal"


@dataclass(frozen=True)
class PersonalModeConfig:
    """Configuração local do Personal Mode, sem dependências de Redis/Cloud Hub."""

    mode: str = "personal"
    base_dir: Path = Path("data/personal")
    db_path: Path = Path("data/personal/projects.db")
    projects_dir: Path = Path("data/personal/projects")
    default_language: str = "pt-BR"
    default_duration_s: int = 180
    default_video_type: str = "documentary"
    default_visual_style: str = "cinematic"
    default_target_audience: str = "general"
    video_resolution: str = "1920x1080"
    video_fps: int = 30
    video_codec: str = "h264"
    audio_codec: str = "aac"
    aspect_ratio: str = "16:9"
    max_cost_per_video_usd: float = 0.50
    allow_paid_calls: bool = False
    auto_publish_allowed: bool = False

    @classmethod
    def from_env(cls, base_dir: Path | str | None = None) -> "PersonalModeConfig":
        """Constrói e valida configuração a partir de variáveis de ambiente."""
        root = Path(base_dir) if base_dir is not None else Path(os.getenv("DCF_PERSONAL_DIR", "data/personal"))
        projects_env = os.getenv("DCF_PERSONAL_PROJECTS_DIR")
        projects_dir = Path(projects_env) if projects_env else (root / "projects")

        try:
            max_cost = float(os.getenv("DCF_PERSONAL_MAX_COST_USD", str(cls.max_cost_per_video_usd)))
        except ValueError as exc:
            raise ValueError("DCF_PERSONAL_MAX_COST_USD inválido") from exc
        if max_cost <= 0:
            raise ValueError("DCF_PERSONAL_MAX_COST_USD deve ser maior que zero")

        try:
            duration_s = int(os.getenv("DCF_PERSONAL_DURATION_S", str(cls.default_duration_s)))
        except ValueError as exc:
            raise ValueError("DCF_PERSONAL_DURATION_S inválido") from exc
        if duration_s <= 0:
            raise ValueError("DCF_PERSONAL_DURATION_S deve ser maior que zero")

        try:
            fps = int(os.getenv("DCF_PERSONAL_FPS", str(cls.video_fps)))
        except ValueError as exc:
            raise ValueError("DCF_PERSONAL_FPS inválido") from exc
        if fps <= 0:
            raise ValueError("DCF_PERSONAL_FPS deve ser maior que zero")

        language = os.getenv("DCF_PERSONAL_LANGUAGE", cls.default_language).strip()
        if not language:
            raise ValueError("DCF_PERSONAL_LANGUAGE não pode ser vazio")

        resolution = os.getenv("DCF_PERSONAL_RESOLUTION", cls.video_resolution).strip()
        if not resolution:
            raise ValueError("DCF_PERSONAL_RESOLUTION não pode ser vazio")

        codec = os.getenv("DCF_PERSONAL_CODEC", cls.video_codec).strip()
        if not codec:
            raise ValueError("DCF_PERSONAL_CODEC não pode ser vazio")

        allow_paid = os.getenv("DCF_PERSONAL_ALLOW_PAID", "false").strip().lower() == "true"
        return cls(
            mode=get_dcf_mode(),
            base_dir=root,
            db_path=root / "projects.db",
            projects_dir=projects_dir,
            default_language=language,
            default_duration_s=duration_s,
            video_resolution=resolution,
            video_fps=fps,
            video_codec=codec,
            max_cost_per_video_usd=max_cost,
            allow_paid_calls=allow_paid,
            auto_publish_allowed=False,
        )

    def to_safe_dict(self) -> dict:
        """Retorna configuração efetiva serializável sem segredos ou credenciais."""
        return {
            "mode": self.mode,
            "base_dir": str(self.base_dir),
            "db_path": str(self.db_path),
            "projects_dir": str(self.projects_dir),
            "default_language": self.default_language,
            "default_duration_s": self.default_duration_s,
            "default_video_type": self.default_video_type,
            "default_visual_style": self.default_visual_style,
            "default_target_audience": self.default_target_audience,
            "video_resolution": self.video_resolution,
            "video_fps": self.video_fps,
            "video_codec": self.video_codec,
            "audio_codec": self.audio_codec,
            "aspect_ratio": self.aspect_ratio,
            "max_cost_per_video_usd": self.max_cost_per_video_usd,
            "allow_paid_calls": self.allow_paid_calls,
            "auto_publish_allowed": self.auto_publish_allowed,
        }

    def ensure_directories(self) -> None:
        """Garante que os diretórios locais existam."""
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.projects_dir.mkdir(parents=True, exist_ok=True)
