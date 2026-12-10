"""
Logger centralizado — Dark Channel Factory
Usa Rich para output bonito no terminal e aplica redação automática de segredos.
"""
from __future__ import annotations

import logging
import os
import re
import traceback
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.logging import RichHandler

# Console global compartilhado
console = Console(markup=True)

_configured = False

_STANDARD_LOG_RECORD_ATTRS = frozenset({
    "name", "msg", "args", "levelname", "levelno", "pathname", "filename",
    "module", "exc_info", "exc_text", "stack_info", "lineno", "funcName",
    "created", "msecs", "relativeCreated", "thread", "threadName",
    "processName", "process", "message", "asctime", "taskName",
})

_REDACTION_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # Authorization headers / Bearer tokens
    (re.compile(r"(Authorization\s*[:=]\s*Bearer\s+)[^\s\"',;]+", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"(Bearer\s+)[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE), r"\1[REDACTED]"),
    # URLs with embedded credentials (scheme://user:pass@host)
    (re.compile(r"([a-zA-Z][a-zA-Z0-9+.\-]*://[^/\s:@]+:)([^/\s@]+)(@)"), r"\1[REDACTED]\3"),
    # URLs with sensitive query parameters
    (
        re.compile(
            r"([?&](?:key|api_key|apikey|token|access_token|refresh_token|client_secret|secret|password|passwd|auth|session|session_id|sig)=)([^&\s\"'#]+)",
            re.IGNORECASE,
        ),
        r"\1[REDACTED]",
    ),
    # Known API key / token / Google OAuth client secret prefixes
    (re.compile(r"\b(sk-(?:or-v1-|proj-)?[A-Za-z0-9_\-]{12,})\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\b(AIza[0-9A-Za-z\-_]{20,})\b"), "[REDACTED_GOOGLE_KEY]"),
    (re.compile(r"\b(GOCSPX-[0-9A-Za-z\-_]{10,})\b"), "[REDACTED_CLIENT_SECRET]"),
    (re.compile(r"\b(hf_[A-Za-z0-9]{12,})\b"), "[REDACTED_HF_TOKEN]"),
    (re.compile(r"\b(gsk_[A-Za-z0-9]{12,})\b"), "[REDACTED_GROQ_KEY]"),
    (re.compile(r"\b(ya29\.[0-9A-Za-z\-_]+)\b"), "[REDACTED_OAUTH_TOKEN]"),
    (re.compile(r"\b(1//[0-9A-Za-z\-_]{12,})\b"), "[REDACTED_REFRESH_TOKEN]"),
    # Cookie / Session headers and named cookie pairs
    (re.compile(r"((?:Set-)?Cookie\s*[:=]\s*)([^\r\n\"']+)", re.IGNORECASE), r"\1[REDACTED_COOKIE]"),
    (
        re.compile(
            r"\b((?:SID|HSID|SSID|APISID|SAPISID|__Secure-1PSID|__Secure-3PSID|sessionid|session_token|JSESSIONID)=)([^;\s\"']+)",
            re.IGNORECASE,
        ),
        r"\1[REDACTED_COOKIE]",
    ),
    # Key-value assignments for sensitive fields (JSON, query strings, env, headers)
    (
        re.compile(
            r"([\"']?(?:refresh_token|access_token|client_secret|api_key|apikey|password|passwd|secret|cookie|set-cookie|token|session_id|private_key)[\"']?\s*[:=]\s*[\"']?)([^\"'\s,;}\]]+)",
            re.IGNORECASE,
        ),
        r"\1[REDACTED]",
    ),
]


def redact_secrets(text: str) -> str:
    """Remove tokens, senhas, cookies, URLs sensíveis e API keys de strings antes de gravar em log."""
    if not isinstance(text, str) or not text:
        return text
    sanitized = text
    for pattern, replacement in _REDACTION_PATTERNS:
        sanitized = pattern.sub(replacement, sanitized)
    return sanitized


def _redact_value(value: Any) -> Any:
    """Aplica redação recursiva em strings, dicts, listas e tuplas (campos extras de LogRecord)."""
    if isinstance(value, str):
        return redact_secrets(value)
    if isinstance(value, dict):
        sanitized_dict: dict[Any, Any] = {}
        sensitive_keys = {
            "refresh_token", "access_token", "client_secret", "api_key", "apikey",
            "password", "passwd", "secret", "cookie", "set-cookie", "token",
            "authorization", "session_id", "private_key",
        }
        for k, v in value.items():
            if isinstance(k, str) and k.lower() in sensitive_keys:
                sanitized_dict[k] = "[REDACTED]"
            else:
                sanitized_dict[k] = _redact_value(v)
        return sanitized_dict
    if isinstance(value, list):
        return [_redact_value(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_redact_value(item) for item in value)
    return value


class SecretRedactingFilter(logging.Filter):
    """Filtro de logging que mascara segredos em mensagens, exceções/tracebacks e campos extras."""

    def filter(self, record: logging.LogRecord) -> bool:
        # 1. Mensagem formatada
        try:
            rendered = record.getMessage()
        except Exception:
            rendered = str(record.msg)
        record.msg = redact_secrets(rendered)
        record.args = None

        # 2. Exceções e tracebacks (preserva stack trace técnico, redige segredos)
        if record.exc_info:
            try:
                formatted_tb = "".join(traceback.format_exception(*record.exc_info))
                record.exc_text = redact_secrets(formatted_tb).rstrip()
            except Exception:
                record.exc_text = "[REDACTED_TRACEBACK]"
            # Limpa exc_info bruto para impedir que handlers (ex: RichHandler) imprimam segredos
            record.exc_info = None
        elif record.exc_text:
            record.exc_text = redact_secrets(record.exc_text)

        if record.stack_info:
            record.stack_info = redact_secrets(str(record.stack_info))

        # 3. Campos extras de LogRecord
        for attr_name in list(record.__dict__.keys()):
            if attr_name not in _STANDARD_LOG_RECORD_ATTRS:
                record.__dict__[attr_name] = _redact_value(record.__dict__[attr_name])

        return True


def setup_logging(log_level: str | None = None) -> None:
    """Configura logging global. Chame uma vez no entry point."""
    import sys
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8")
        if hasattr(sys.stderr, "reconfigure"):
            sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

    global _configured
    if _configured:
        return

    level_str = log_level or os.getenv("LOG_LEVEL", "INFO")
    level = getattr(logging, level_str.upper(), logging.INFO)

    secret_filter = SecretRedactingFilter()

    rich_handler = RichHandler(
        console=console,
        rich_tracebacks=True,
        show_path=False,
        markup=True,
    )
    rich_handler.addFilter(secret_filter)
    handlers: list[logging.Handler] = [rich_handler]

    # Só adiciona FileHandler se NÃO estiver no Vercel
    if not os.getenv("VERCEL"):
        logs_dir = Path(os.getenv("LOGS_DIR", "output/logs"))
        logs_dir.mkdir(parents=True, exist_ok=True)
        log_file = logs_dir / "pipeline.log"
        file_handler = logging.FileHandler(log_file, encoding="utf-8")
        file_handler.addFilter(secret_filter)
        handlers.append(file_handler)

    logging.basicConfig(
        level=level,
        format="%(asctime)s | %(name)s | %(levelname)s | %(message)s",
        handlers=handlers,
    )
    root_logger = logging.getLogger()
    root_logger.addFilter(secret_filter)
    for h in root_logger.handlers:
        if not any(isinstance(f, SecretRedactingFilter) for f in h.filters):
            h.addFilter(secret_filter)
    _configured = True


def get_logger(name: str) -> logging.Logger:
    """Retorna logger configurado para o módulo dado."""
    if not _configured:
        setup_logging()
    return logging.getLogger(name)
