"""LLM adapter for locally hosted OpenAI-compatible servers (llama.cpp server, vLLM, SGLang).

"OpenAI-compatible" names the wire format only. The endpoint is validated as an
internal host by the platform config before this adapter is ever constructed.
"""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx

from ..base import ChatMessage, LLMProvider, ProviderError, ProviderUnavailable


def _server_root(endpoint: str) -> str:
    return endpoint[: -len("/v1")] if endpoint.endswith("/v1") else endpoint


class OpenAICompatLLM(LLMProvider):
    def __init__(self, record, endpoint=None, timeout_s: float = 60.0):
        super().__init__(record, endpoint, timeout_s)
        if not self.endpoint:
            raise ProviderUnavailable(record.capability.value, f"no endpoint configured for {record.model_id}")
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(timeout_s, connect=3.0),
            limits=httpx.Limits(max_connections=16, max_keepalive_connections=8),
        )

    async def stream_chat(
        self,
        messages: list[ChatMessage],
        *,
        json_schema: dict[str, Any] | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        purpose: str = "chat",
    ) -> AsyncIterator[str]:
        settings = self.record.settings
        body: dict[str, Any] = {
            "model": self.record.model_id,
            "messages": [m.as_dict() for m in messages],
            "stream": True,
            "max_tokens": max_tokens or settings.get("max_tokens", 512),
            "temperature": settings.get("temperature", 0.3) if temperature is None else temperature,
            "cache_prompt": True,
            # Qwen3 chat template switch. Thinking tokens would delay first audio
            # and cannot appear inside grammar-constrained output anyway.
            "chat_template_kwargs": {"enable_thinking": False},
        }
        if json_schema is not None:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": purpose.replace(".", "_"), "strict": True, "schema": json_schema},
            }
        cap = self.record.capability.value
        try:
            async with self._client.stream("POST", f"{self.endpoint}/chat/completions", json=body) as resp:
                if resp.status_code >= 400:
                    detail = (await resp.aread()).decode(errors="replace")[:300]
                    raise ProviderError(
                        cap, f"{self.record.model_id} returned {resp.status_code}: {detail}",
                        retryable=resp.status_code >= 500 or resp.status_code == 429,
                    )
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta", {}).get("content")
                    if delta:
                        yield delta
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise ProviderUnavailable(cap, f"cannot reach local model server for {self.record.model_id}: {exc}") from exc
        except httpx.TimeoutException as exc:
            raise ProviderError(cap, f"{self.record.model_id} timed out", code="provider_timeout") from exc
        except httpx.HTTPError as exc:
            raise ProviderError(cap, f"{self.record.model_id} stream failed: {exc}") from exc

    async def health(self):
        started = time.perf_counter()
        root = _server_root(self.endpoint)
        try:
            resp = await self._client.get(f"{root}/health", timeout=3.0)
            ok = resp.status_code == 200
            usage: dict[str, Any] = {}
            loaded = None
            if ok:
                try:
                    props = (await self._client.get(f"{root}/props", timeout=3.0)).json()
                    loaded = str(props.get("model_path", "")).rsplit("/", 1)[-1] or None
                    usage = {
                        "n_ctx": props.get("default_generation_settings", {}).get("n_ctx"),
                        "total_slots": props.get("total_slots"),
                    }
                except Exception:  # noqa: BLE001 - /props is llama.cpp specific and optional
                    pass
            return self._health(
                ok,
                "ok" if ok else f"status {resp.status_code}",
                latency_ms=int((time.perf_counter() - started) * 1000),
                loaded_revision=loaded,
                resource_usage=usage,
            )
        except httpx.HTTPError as exc:
            return self._health(False, f"unreachable: {type(exc).__name__}")

    async def close(self) -> None:
        await self._client.aclose()
