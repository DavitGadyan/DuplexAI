"""Event, session, WebSocket and provider contracts. The single source of truth for
both the Python services and the generated TypeScript client types."""

from .envelope import SCHEMA_VERSION, EventEnvelope, utcnow
from .events import EVENT_SPECS, EventSpec, UnknownEventType, is_durable, validate_payload
from .providers import (
    Capability,
    ConfigurationError,
    ModelRecord,
    ProviderCapabilities,
    ProviderDescriptor,
    ProviderHealth,
)
from .session import (
    INPUT_AUDIO_FORMAT,
    OUTPUT_AUDIO_FORMAT,
    AudioFormat,
    InvalidTransition,
    SessionCreateRequest,
    SessionCreateResponse,
    SessionMode,
    SessionStatus,
    SessionTokenResponse,
    SessionView,
    assert_session_transition,
)

__all__ = [
    "EVENT_SPECS",
    "INPUT_AUDIO_FORMAT",
    "OUTPUT_AUDIO_FORMAT",
    "SCHEMA_VERSION",
    "AudioFormat",
    "Capability",
    "ConfigurationError",
    "EventEnvelope",
    "EventSpec",
    "InvalidTransition",
    "ModelRecord",
    "ProviderCapabilities",
    "ProviderDescriptor",
    "ProviderHealth",
    "SessionCreateRequest",
    "SessionCreateResponse",
    "SessionMode",
    "SessionStatus",
    "SessionTokenResponse",
    "SessionView",
    "UnknownEventType",
    "assert_session_transition",
    "is_durable",
    "utcnow",
    "validate_payload",
]
