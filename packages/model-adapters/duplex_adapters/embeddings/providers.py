"""Embedding adapters: a locally hosted OpenAI-compatible ``/v1/embeddings`` server
(llama.cpp ``--embedding``) and a labelled mock."""

from __future__ import annotations

import hashlib
import math
import re

import httpx

from ..base import EmbeddingProvider, ProviderError, ProviderUnavailable


def _normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


class OpenAICompatEmbeddings(EmbeddingProvider):
    def __init__(self, record, endpoint=None, timeout_s: float = 60.0):
        super().__init__(record, endpoint, timeout_s)
        if not self.endpoint:
            raise ProviderUnavailable("embeddings", f"no endpoint configured for {record.model_id}")
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(timeout_s, connect=3.0))

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        out: list[list[float]] = []
        try:
            # Small batches keep a CPU-only server responsive and bound request size.
            for i in range(0, len(texts), 8):
                resp = await self._client.post(
                    f"{self.endpoint}/embeddings", json={"model": self.record.model_id, "input": texts[i : i + 8]}
                )
                if resp.status_code >= 400:
                    raise ProviderError("embeddings", f"embedding server returned {resp.status_code}: {resp.text[:200]}")
                data = sorted(resp.json()["data"], key=lambda d: d["index"])
                out.extend(d["embedding"] for d in data)
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise ProviderUnavailable("embeddings", f"cannot reach local embedding server: {exc}") from exc
        except httpx.HTTPError as exc:
            raise ProviderError("embeddings", f"embedding request failed: {exc}") from exc
        if out and len(out[0]) != self.dimension:
            raise ProviderError(
                "embeddings",
                f"model returned dimension {len(out[0])}, registry says {self.dimension}; "
                "the index would be inconsistent",
                retryable=False,
                code="embedding_dimension_mismatch",
            )
        if self.record.settings.get("normalize", True):
            out = [_normalize(v) for v in out]
        return out

    async def health(self):
        root = self.endpoint[:-3] if self.endpoint.endswith("/v1") else self.endpoint
        try:
            resp = await self._client.get(f"{root}/health", timeout=3.0)
            return self._health(resp.status_code == 200, "ok" if resp.status_code == 200 else f"status {resp.status_code}")
        except httpx.HTTPError as exc:
            return self._health(False, f"unreachable: {type(exc).__name__}")

    async def close(self) -> None:
        await self._client.aclose()


_TOKEN = re.compile(r"[a-z0-9]+")


class MockEmbeddings(EmbeddingProvider):
    """MOCK. Hashed bag-of-words vectors: captures lexical overlap only, no semantics."""

    async def embed(self, texts: list[str]) -> list[list[float]]:
        dim = self.dimension
        out = []
        for text in texts:
            vec = [0.0] * dim
            for token in _TOKEN.findall(text.lower()):
                h = int.from_bytes(hashlib.md5(token.encode(), usedforsecurity=False).digest()[:8], "big")
                vec[h % dim] += 1.0 if (h >> 63) & 1 else -1.0
            out.append(_normalize(vec))
        return out
