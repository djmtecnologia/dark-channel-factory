#!/usr/bin/env python3
"""
Windows Environment Diagnostics — Dark Channel Factory v2.7.6
Valida Python, arquitetura 64-bit, FFmpeg, dependências, variáveis de ambiente
obrigatórias (sem expor valores), permissões de diretórios e conectividade
não-destrutiva com serviços externos.
"""
from __future__ import annotations

import argparse
import os
import platform
import shutil
import socket
import struct
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Sequence

RECOMMENDED_PYTHON = (3, 11)
REQUIRED_DEPENDENCIES = (
    "dotenv",
    "pydantic",
    "requests",
    "sqlmodel",
    "fastapi",
)
OPTIONAL_DEPENDENCIES = (
    "edge_tts",
    "tenacity",
    "rich",
    "playwright",
    "PIL",
)
REQUIRED_ENV_BY_MODE: dict[str, tuple[str, ...]] = {
    "homologation": (
        "DATABASE_URL",
        "CLOUD_HUB_URL",
        "LOGS_DIR",
        "OUTPUT_DIR",
    ),
    "production": (
        "DATABASE_URL",
        "CLOUD_HUB_URL",
        "ADMIN_USER",
        "ADMIN_PASS",
        "YOUTUBE_CLIENT_SECRETS_FILE",
        "YOUTUBE_TOKEN_FILE",
    ),
}
PLACEHOLDER_PREFIXES = ("your_", "change_me", "sk-or-v1-your_", "hf_your_")
EXTERNAL_CONNECTIVITY_TARGETS: tuple[tuple[str, str, int], ...] = (
    ("Google OAuth / YouTube API", "www.googleapis.com", 443),
    ("Pexels API", "api.pexels.com", 443),
    ("Pixabay API", "pixabay.com", 443),
)


@dataclass
class CheckResult:
    name: str
    passed: bool
    detail: str
    severity: str = "ERROR"  # ERROR | WARN | INFO


@dataclass
class DiagnosticReport:
    platform_info: str
    python_version: str
    arch_bits: int
    results: list[CheckResult] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(r.passed or r.severity != "ERROR" for r in self.results)


def normalize_windows_path(raw_path: str | Path, base_dir: Path | None = None) -> Path:
    """Normaliza caminhos Windows (relativos, absolutos, com espaços ou barras mistas)."""
    text = str(raw_path).strip().strip('"').strip("'")
    expanded = os.path.expandvars(os.path.expanduser(text))
    path = Path(expanded)
    if not path.is_absolute() and base_dir is not None:
        path = base_dir / path
    return path


def check_python_and_arch(mode: str = "homologation") -> list[CheckResult]:
    version = sys.version_info
    bits = struct.calcsize("P") * 8
    is_exact_311 = (version.major, version.minor) == RECOMMENDED_PYTHON
    if mode == "homologation":
        py_ok = is_exact_311
        py_severity = "INFO" if py_ok else "ERROR"
        py_detail = f"Python {version.major}.{version.minor}.{version.micro}"
        if not py_ok:
            py_detail += " (obrigatório em homologation: Python 3.11 64-bit)"
    else:
        py_ok = version >= RECOMMENDED_PYTHON
        py_severity = "ERROR" if not py_ok else ("INFO" if is_exact_311 else "WARN")
        py_detail = f"Python {version.major}.{version.minor}.{version.micro}"
        if py_ok and not is_exact_311:
            py_detail += " (recomendado: Python 3.11 64-bit)"
    return [
        CheckResult(
            name="python_version",
            passed=py_ok,
            detail=py_detail,
            severity=py_severity,
        ),
        CheckResult(
            name="architecture_64bit",
            passed=bits == 64,
            detail=f"{bits}-bit ({platform.machine()})",
            severity="ERROR",
        ),
    ]


def check_ffmpeg() -> CheckResult:
    ffmpeg_path = shutil.which("ffmpeg")
    if not ffmpeg_path:
        return CheckResult("ffmpeg", False, "FFmpeg não encontrado no PATH", severity="ERROR")
    try:
        proc = subprocess.run(
            [ffmpeg_path, "-version"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        first_line = (proc.stdout or proc.stderr).splitlines()[0] if (proc.stdout or proc.stderr) else "unknown"
        return CheckResult("ffmpeg", proc.returncode == 0, f"{first_line[:80]} ({ffmpeg_path})")
    except (OSError, subprocess.TimeoutExpired) as exc:
        return CheckResult("ffmpeg", False, f"Erro ao executar FFmpeg: {exc}", severity="ERROR")


def check_dependencies(
    required: Sequence[str] = REQUIRED_DEPENDENCIES,
    optional: Sequence[str] = OPTIONAL_DEPENDENCIES,
) -> list[CheckResult]:
    results: list[CheckResult] = []
    for mod in required:
        try:
            __import__(mod)
            results.append(CheckResult(f"dep:{mod}", True, "instalado"))
        except ImportError:
            results.append(CheckResult(f"dep:{mod}", False, "ausente (obrigatório)", severity="ERROR"))
    for mod in optional:
        try:
            __import__(mod)
            results.append(CheckResult(f"dep:{mod}", True, "instalado", severity="INFO"))
        except ImportError:
            results.append(CheckResult(f"dep:{mod}", False, "ausente (opcional)", severity="WARN"))
    return results


def validate_required_env(
    env: Mapping[str, str] | None = None,
    mode: str = "homologation",
    required_vars: Sequence[str] | None = None,
) -> list[CheckResult]:
    """Valida presença de variáveis obrigatórias sem jamais expor seus valores."""
    source = os.environ if env is None else env
    vars_to_check = required_vars or REQUIRED_ENV_BY_MODE.get(mode, REQUIRED_ENV_BY_MODE["homologation"])
    results: list[CheckResult] = []
    for var in vars_to_check:
        val = (source.get(var) or "").strip()
        if not val:
            results.append(CheckResult(f"env:{var}", False, "ausente ou vazio", severity="ERROR"))
        elif any(val.lower().startswith(prefix) for prefix in PLACEHOLDER_PREFIXES):
            results.append(CheckResult(f"env:{var}", False, "contém placeholder de exemplo", severity="ERROR"))
        else:
            results.append(CheckResult(f"env:{var}", True, "definido (valor oculto)"))
    return results


def check_directory_permissions(directories: Sequence[Path]) -> list[CheckResult]:
    results: list[CheckResult] = []
    for directory in directories:
        try:
            directory.mkdir(parents=True, exist_ok=True)
            probe = directory / ".perm_probe.tmp"
            probe.write_text("ok", encoding="utf-8")
            content = probe.read_text(encoding="utf-8")
            probe.unlink()
            passed = content == "ok"
            results.append(CheckResult(f"dir:{directory}", passed, "leitura/escrita OK"))
        except OSError as exc:
            results.append(CheckResult(f"dir:{directory}", False, f"sem permissão: {exc}", severity="ERROR"))
    return results


def check_external_connectivity(
    targets: Sequence[tuple[str, str, int]] = EXTERNAL_CONNECTIVITY_TARGETS,
    timeout_s: float = 3.0,
) -> list[CheckResult]:
    """Teste TCP não-destrutivo (sem chamadas de API ou operações de produção)."""
    results: list[CheckResult] = []
    for label, host, port in targets:
        try:
            with socket.create_connection((host, port), timeout=timeout_s):
                results.append(CheckResult(f"net:{host}:{port}", True, f"{label} acessível (TCP {port})", severity="INFO"))
        except OSError as exc:
            results.append(CheckResult(f"net:{host}:{port}", False, f"{label} inacessível: {exc}", severity="WARN"))
    return results


def run_diagnostics(
    mode: str = "homologation",
    base_dir: Path | None = None,
    check_network: bool = False,
    env: Mapping[str, str] | None = None,
) -> DiagnosticReport:
    root = base_dir or Path.cwd()
    report = DiagnosticReport(
        platform_info=platform.platform(),
        python_version=f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        arch_bits=struct.calcsize("P") * 8,
    )
    report.results.extend(check_python_and_arch(mode=mode))
    report.results.append(check_ffmpeg())
    report.results.extend(check_dependencies())
    report.results.extend(validate_required_env(env=env, mode=mode))

    data_root = root / ("homolog_data" if mode == "homologation" else "output")
    dirs = [
        data_root,
        data_root / "logs",
        data_root / "credentials",
    ]
    report.results.extend(check_directory_permissions(dirs))

    if check_network:
        report.results.extend(check_external_connectivity())

    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Diagnóstico Windows — Dark Channel Factory v2.7.6")
    parser.add_argument("--mode", choices=("homologation", "production"), default="homologation")
    parser.add_argument("--env-file", default=None, help="Arquivo .env opcional para carregar antes da validação")
    parser.add_argument("--check-network", action="store_true", help="Executa teste TCP não-destrutivo de conectividade")
    args = parser.parse_args(argv)

    if args.env_file:
        try:
            from dotenv import load_dotenv
            load_dotenv(args.env_file, override=True)
        except ImportError:
            pass

    report = run_diagnostics(mode=args.mode, check_network=args.check_network)
    print(f"Platform : {report.platform_info}")
    print(f"Python   : {report.python_version} ({report.arch_bits}-bit)")
    print(f"Mode     : {args.mode}")
    print("-" * 64)
    for item in report.results:
        tag = "OK" if item.passed else item.severity
        print(f"[{tag:5}] {item.name:30} | {item.detail}")
    print("-" * 64)
    print(f"STATUS   : {'PASS' if report.ok else 'FAIL'}")
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
