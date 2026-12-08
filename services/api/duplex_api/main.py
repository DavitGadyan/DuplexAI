"""DuplexAI API process: REST ``/v1``, the realtime WebSocket gateway and the Voice Agent runtime.

Model serving, the Reasoning Agent and the event worker are separate processes
(spec §23.1 #6, #10). This process fails closed at start-up if the platform
configuration would allow inference to leave the deployment.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import Any

from duplex_contracts.providers import ConfigurationError
from duplex_core.bus import NatsBus
from duplex_core.config import get_platform_config, get_settings
from duplex_core.db import get_database
from duplex_core.kv import RedisKV
from duplex_core.logging import configure_logging, get_logger
from duplex_core.telemetry import configure_tracing
from duplex_gateway.registry import SessionRegistry
from duplex_gateway.ws import realtime_endpoint
from duplex_models import ModelGateway
from duplex_sessions.service import ApiError, SessionService
from fastapi import FastAPI, Request, WebSocket
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import text

from .deps import AppState
from .routes import catalog, demo, evaluations, sessions

log = get_logger("api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    configure_logging("api", settings.duplex_log_level, settings.duplex_log_transcripts)
    config = get_platform_config()  # validates the local-only policy; raises on violation
    configure_tracing("duplex-api", settings.otel_exporter_otlp_endpoint, config.deployment.external_telemetry)
    gateway = ModelGateway.load()  # validates the active profile against the registry
    db = get_database()
    kv = RedisKV(settings.redis_url)
    bus = NatsBus(settings.nats_url, max_deliver=config.tasks.max_deliver)
    await bus.connect()
    registry = SessionRegistry(db=db, bus=bus, kv=kv, gateway=gateway, config=config)
    app.state.duplex = AppState(
        settings=settings, config=config, db=db, kv=kv, bus=bus, gateway=gateway, registry=registry,
        sessions=SessionService(db, gateway, config, settings),
    )
    app.state.background = set()

    async def warm_voice_model() -> None:
        from duplex_voice.foreground import ForegroundAgent

        try:
            seconds = await ForegroundAgent(gateway.provider("voice_llm")).warm_up()
            log.info("voice_model_warm", seconds=round(seconds, 1), model=gateway.profile.get("voice_llm"))
        except Exception as exc:  # noqa: BLE001 - the model server may still be loading; sessions report it if so
            log.warning("voice_model_warmup_skipped", reason=getattr(exc, "message", str(exc))[:200])

    app.state.background.add(asyncio.create_task(warm_voice_model()))
    log.info("api_started", profile=gateway.profile_name, models=gateway.profile, external_model_apis=config.deployment.external_model_apis)
    try:
        yield
    finally:
        for task in list(app.state.background):
            task.cancel()
        await registry.shutdown()
        await gateway.close()
        await bus.close()
        await kv.close()
        await db.dispose()


def create_app() -> FastAPI:
    app = FastAPI(
        title="DuplexAI API",
        version="0.1.0",
        description="Self-hosted real-time voice and agent orchestration. All inference runs on locally hosted models.",
        lifespan=lifespan,
    )
    settings = get_settings()
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip() for o in settings.duplex_cors_origins.split(",") if o.strip()],
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["authorization", "content-type"],
    )

    @app.exception_handler(ApiError)
    async def api_error(_: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(exc.body(), status_code=exc.status)

    @app.exception_handler(ConfigurationError)
    async def config_error(_: Request, exc: ConfigurationError) -> JSONResponse:
        return JSONResponse({"error": exc.to_dict()}, status_code=422)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        first = exc.errors()[0] if exc.errors() else {}
        where = ".".join(str(p) for p in first.get("loc", []))
        return JSONResponse(
            {"error": {"code": "invalid_request", "message": f"{where}: {first.get('msg', 'invalid request')}", "hint": ""}}, status_code=422
        )

    for module in (sessions, catalog, evaluations, demo):
        app.include_router(module.router)

    @app.websocket("/v1/realtime")
    async def realtime(ws: WebSocket) -> None:
        state: AppState = ws.app.state.duplex
        await realtime_endpoint(ws, state.registry, state.settings.duplex_jwt_secret)

    @app.get("/healthz", tags=["ops"])
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz", tags=["ops"])
    async def readyz(request: Request) -> JSONResponse:
        """Ready when the durable dependencies are reachable. Model health is reported separately
        (``/v1/providers/health``): a missing local model degrades sessions, it does not stop the API."""
        state: AppState = request.app.state.duplex
        checks: dict[str, Any] = {}
        try:
            async with state.db.session() as s:
                await s.execute(text("select 1"))
            checks["postgres"] = True
        except Exception:  # noqa: BLE001
            checks["postgres"] = False
        checks["redis"] = await state.kv.ping()
        checks["nats"] = await state.bus.healthy()
        ok = all(checks.values())
        return JSONResponse({"status": "ready" if ok else "not_ready", "checks": checks, "profile": state.gateway.profile_name,
                             "live_sessions": len(state.registry.live())}, status_code=200 if ok else 503)

    @app.get("/metrics", tags=["ops"], include_in_schema=False)
    async def metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    return app


app = create_app()
