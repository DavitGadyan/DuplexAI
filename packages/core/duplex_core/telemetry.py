"""Metrics (Prometheus) and tracing (OpenTelemetry) shared by all services (spec §17).

Telemetry stays inside the deployment: an OTLP exporter is only attached when an
endpoint is configured *and* it is an internal host, unless
``deployment.external_telemetry`` is explicitly true.
"""

from __future__ import annotations

from contextlib import contextmanager
from urllib.parse import urlparse

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from prometheus_client import Counter, Gauge, Histogram

_LAT_BUCKETS = (0.025, 0.05, 0.1, 0.15, 0.25, 0.4, 0.6, 0.8, 1.0, 1.5, 2.0, 3.0, 5.0, 8.0, 13.0, 21.0, 34.0, 60.0)

ACTIVE_SESSIONS = Gauge("duplex_active_sessions", "Live voice sessions", ["mode"])
SESSION_CONNECTS = Counter("duplex_session_connects_total", "WebSocket join attempts", ["result"])
RECONNECTS = Counter("duplex_reconnects_total", "Session resumes after a disconnect")
AUDIO_SECONDS = Counter("duplex_audio_seconds_total", "Audio duration processed", ["direction"])
INTERRUPTIONS = Counter("duplex_interruptions_total", "Agent responses cut off by user speech")
STALE_AUDIO_DROPPED = Counter("duplex_stale_audio_chunks_total", "Output chunks dropped for an old generation")
STALE_RESULTS = Counter("duplex_stale_task_results_total", "Task results discarded as superseded")
PROVIDER_ERRORS = Counter("duplex_provider_errors_total", "Local inference provider failures", ["capability"])
TASKS = Counter("duplex_tasks_total", "Background tasks by terminal status", ["status", "kind"])
TOOL_CALLS = Counter("duplex_tool_calls_total", "Tool executions", ["tool", "status"])
ACTIONS = Counter("duplex_agent_actions_total", "Agent-to-app actions", ["name", "outcome"])
APP_EVENTS = Counter("duplex_app_events_total", "App-to-agent events", ["name"])

ENDPOINT_LATENCY = Histogram("duplex_endpoint_seconds", "Speech end to endpoint decision", buckets=_LAT_BUCKETS)
STT_FINAL_LATENCY = Histogram("duplex_stt_final_seconds", "Endpoint to final transcript", buckets=_LAT_BUCKETS)
STT_PARTIAL_LATENCY = Histogram("duplex_stt_partial_seconds", "Speech start to first partial", buckets=_LAT_BUCKETS)
LLM_FIRST_TOKEN = Histogram("duplex_llm_first_token_seconds", "LLM time to first token", ["role"], buckets=_LAT_BUCKETS)
TTS_FIRST_AUDIO = Histogram("duplex_tts_first_audio_seconds", "TTS request to first audio", buckets=_LAT_BUCKETS)
TIME_TO_FIRST_AUDIO = Histogram(
    "duplex_time_to_first_audio_seconds", "End of user speech to first agent audio", buckets=_LAT_BUCKETS
)
BARGE_IN_STOP = Histogram("duplex_barge_in_stop_seconds", "Speech detected to output cancelled", buckets=_LAT_BUCKETS)
TASK_ACK = Histogram("duplex_task_ack_seconds", "Delegation decision to task queued", buckets=_LAT_BUCKETS)
TASK_DURATION = Histogram("duplex_task_duration_seconds", "Background task run time", ["kind"], buckets=_LAT_BUCKETS)
EVENT_DISPATCH = Histogram("duplex_event_dispatch_seconds", "Event append to client send", buckets=_LAT_BUCKETS)

_configured = False


def configure_tracing(service: str, otlp_endpoint: str = "", allow_external: bool = False) -> None:
    global _configured
    if _configured:
        return
    provider = TracerProvider(resource=Resource.create({"service.name": service}))
    if otlp_endpoint:
        from duplex_core.config import get_platform_config

        host = urlparse(otlp_endpoint).hostname
        if allow_external or get_platform_config().is_internal_host(host):
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
            from opentelemetry.sdk.trace.export import BatchSpanProcessor

            provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=otlp_endpoint)))
    trace.set_tracer_provider(provider)
    _configured = True


def tracer(name: str = "duplex") -> trace.Tracer:
    return trace.get_tracer(name)


def current_trace_id() -> str | None:
    ctx = trace.get_current_span().get_span_context()
    return f"{ctx.trace_id:032x}" if ctx.is_valid else None


def current_traceparent() -> str | None:
    ctx = trace.get_current_span().get_span_context()
    if not ctx.is_valid:
        return None
    return f"00-{ctx.trace_id:032x}-{ctx.span_id:016x}-01"


def parent_context_from_traceparent(traceparent: str | None):
    """Rebuild a parent context on the other side of the bus so one trace spans both agents."""
    if not traceparent:
        return None
    try:
        _, trace_hex, span_hex, _ = traceparent.split("-")
        parent = trace.SpanContext(
            trace_id=int(trace_hex, 16),
            span_id=int(span_hex, 16),
            is_remote=True,
            trace_flags=trace.TraceFlags(0x01),
        )
    except ValueError:
        return None
    return trace.set_span_in_context(trace.NonRecordingSpan(parent))


@contextmanager
def span(name: str, traceparent: str | None = None, **attributes):
    ctx = parent_context_from_traceparent(traceparent)
    with tracer().start_as_current_span(name, context=ctx) as sp:
        for k, v in attributes.items():
            if v is not None:
                sp.set_attribute(k, v)
        yield sp
