"""Reranker adapters: llama.cpp server ``/v1/rerank`` (``--reranking``) and a labelled mock."""

from __future__ import annotations

import re

import httpx

from ..base import ProviderError, ProviderUnavailable, RerankHit, RerankProvider


class LlamaCppReranker(RerankProvider):
    def __init__(self, record, endpoint=None, timeout_s: float = 60.0):
        super().__init__(record, endpoint, timeout_s)
        if not self.endpoint:
            raise ProviderUnavailable("reranker", f"no endpoint configured for {record.model_id}")
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(timeout_s, connect=3.0))

    async def rerank(self, query: str, documents: list[str], top_n: int) -> list[RerankHit]:
        if not documents:
            return []
        try:
            resp = await self._client.post(
                f"{self.endpoint}/rerank",
                json={"model": self.record.model_id, "query": query, "documents": documents, "top_n": top_n},
            )
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise ProviderUnavailable("reranker", f"cannot reach local reranker: {exc}") from exc
        except httpx.HTTPError as exc:
            raise ProviderError("reranker", f"rerank request failed: {exc}") from exc
        if resp.status_code >= 400:
            raise ProviderError("reranker", f"reranker returned {resp.status_code}: {resp.text[:200]}")
        results = resp.json().get("results", [])
        hits = [RerankHit(index=int(r["index"]), score=float(r["relevance_score"])) for r in results]
        hits.sort(key=lambda h: h.score, reverse=True)
        return hits[:top_n]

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


class MockReranker(RerankProvider):
    """MOCK. Scores by token overlap with the query."""

    async def rerank(self, query: str, documents: list[str], top_n: int) -> list[RerankHit]:
        q = set(_TOKEN.findall(query.lower()))
        hits = []
        for i, doc in enumerate(documents):
            d = set(_TOKEN.findall(doc.lower()))
            hits.append(RerankHit(index=i, score=len(q & d) / (len(q) or 1)))
        hits.sort(key=lambda h: h.score, reverse=True)
        return hits[:top_n]
