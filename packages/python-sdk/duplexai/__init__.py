"""DuplexAI Python SDK: a thin REST/WebSocket client and a helper for exposing an
existing agent to the platform. Orchestration stays server-side."""

from .agent import BackgroundAgent
from .client import DuplexApiError, DuplexClient, RealtimeConnection

__all__ = ["BackgroundAgent", "DuplexApiError", "DuplexClient", "RealtimeConnection"]
