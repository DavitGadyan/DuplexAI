"""Structured JSON logging with redaction on by default (spec §22.8).

Logs never contain audio payloads or secrets. Transcript-like text is replaced
by its length unless ``DUPLEX_LOG_TRANSCRIPTS=true`` is set explicitly.
"""

from __future__ import annotations

import logging
import sys
from typing import Any

import structlog

SECRET_KEY_PARTS = ("token", "secret", "password", "api_key", "apikey", "authorization", "key_hash", "jwt")
AUDIO_KEYS = frozenset({"audio", "pcm", "frame", "frames", "samples", "chunk", "audio_bytes"})
TEXT_KEYS = frozenset(
    {
        "text",
        "transcript",
        "user_text",
        "say",
        "spoken_text",
        "prompt",
        "messages",
        "answer",
        "query",
        "user_request",
        "content",
        "arguments",
        "result",
    }
)
REDACTED = "[redacted]"


def _redact_value(key: str, value: Any, log_transcripts: bool, depth: int = 0) -> Any:
    lowered = key.lower()
    if isinstance(value, bytes | bytearray | memoryview):
        return f"[bytes {len(value)}]"
    if any(part in lowered for part in SECRET_KEY_PARTS):
        return REDACTED
    if lowered in AUDIO_KEYS:
        return f"[audio {len(value)}]" if hasattr(value, "__len__") else "[audio]"
    if lowered in TEXT_KEYS and not log_transcripts:
        if isinstance(value, str):
            return f"[redacted len={len(value)}]"
        return REDACTED
    if depth < 4:
        if isinstance(value, dict):
            return {k: _redact_value(str(k), v, log_transcripts, depth + 1) for k, v in value.items()}
        if isinstance(value, list | tuple):
            return [_redact_value(key, v, log_transcripts, depth + 1) for v in value[:50]]
    return value


def make_redactor(log_transcripts: bool):
    def redact(_logger: Any, _method: str, event_dict: dict[str, Any]) -> dict[str, Any]:
        for key in list(event_dict):
            if key in {"event", "level", "timestamp", "logger", "service"}:
                continue
            event_dict[key] = _redact_value(key, event_dict[key], log_transcripts)
        return event_dict

    return redact


def configure_logging(service: str, level: str = "INFO", log_transcripts: bool = False) -> None:
    logging.basicConfig(stream=sys.stdout, level=getattr(logging, level.upper(), logging.INFO), format="%(message)s")
    for noisy in ("httpx", "httpcore", "nats", "uvicorn.access"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            make_redactor(log_transcripts),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(getattr(logging, level.upper(), logging.INFO)),
        cache_logger_on_first_use=True,
    )
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(service=service)


def get_logger(name: str | None = None) -> structlog.stdlib.BoundLogger:
    return structlog.get_logger(name)
