"""Local retrieval (spec §22.3 embeddings and reranking, §23.3 phase 4).

Dense retrieval over pgvector, then a cross-encoder rerank, both on locally
hosted models. Every index records the embedding model, revision, dimension,
normalisation and distance metric it was built with. Querying an index with a
different embedding model is refused: vectors from two models are not comparable.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from duplex_adapters import EmbeddingProvider, RerankProvider
from duplex_core import ids
from duplex_core.logging import get_logger

log = get_logger("rag")

MAX_CHUNK_CHARS = 900


@dataclass
class Passage:
    source_id: str
    title: str
    locator: str
    text: str
    score: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return {"source_id": self.source_id, "title": self.title, "locator": self.locator, "text": self.text, "score": round(self.score, 4)}


@dataclass
class Document:
    source_id: str
    title: str
    content: str
    uri: str | None = None
    metadata: dict[str, Any] | None = None


class IndexMismatch(Exception):
    pass


class Retriever(Protocol):
    async def search(self, org_id: str, project_id: str, query: str, top_k: int = 5) -> list[Passage]: ...
    async def get_document(self, org_id: str, project_id: str, source_id: str) -> Document | None: ...


# --------------------------------------------------------------------------- chunking

_HEADING = re.compile(r"^(#{1,4})\s+(.*)$")


def chunk_markdown(doc: Document) -> list[tuple[str, str]]:
    """Split a markdown document into ``(locator, text)`` chunks along its headings.

    The locator is the section heading, which is what a citation shows the user.
    """
    sections: list[tuple[str, list[str]]] = [("Introduction", [])]
    for line in doc.content.splitlines():
        m = _HEADING.match(line)
        if m:
            sections.append((m.group(2).strip(), []))
        else:
            sections[-1][1].append(line)
    chunks: list[tuple[str, str]] = []
    for heading, lines in sections:
        body = "\n".join(lines).strip()
        if not body:
            continue
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]
        current = ""
        part = 1
        for para in paragraphs:
            if current and len(current) + len(para) + 2 > MAX_CHUNK_CHARS:
                chunks.append((heading if part == 1 else f"{heading} (part {part})", current))
                part += 1
                current = para
            else:
                current = f"{current}\n\n{para}" if current else para
        if current:
            chunks.append((heading if part == 1 else f"{heading} (part {part})", current))
    return chunks


def load_corpus(directory: str | Path) -> list[Document]:
    docs = []
    for path in sorted(Path(directory).glob("*.md")):
        content = path.read_text()
        first = next((ln for ln in content.splitlines() if ln.startswith("# ")), f"# {path.stem}")
        docs.append(Document(source_id=path.stem, title=first[2:].strip(), content=content, uri=f"/reports/{path.stem}"))
    return docs


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(y * y for y in b)) or 1.0
    return dot / (na * nb)


async def _rerank(reranker: RerankProvider | None, query: str, candidates: list[Passage], top_k: int) -> list[Passage]:
    if not candidates:
        return []
    if reranker is None:
        return candidates[:top_k]
    hits = await reranker.rerank(query, [f"{p.title} - {p.locator}\n{p.text}" for p in candidates], top_k)
    out = []
    for hit in hits:
        passage = candidates[hit.index]
        passage.score = hit.score
        out.append(passage)
    return out


# --------------------------------------------------------------------------- in-memory (tests, examples)


class InMemoryRetriever:
    def __init__(self, embedder: EmbeddingProvider, reranker: RerankProvider | None = None):
        self._embedder = embedder
        self._reranker = reranker
        self._docs: dict[tuple[str, str, str], Document] = {}
        self._chunks: list[tuple[str, str, Passage, list[float]]] = []

    async def ingest(self, org_id: str, project_id: str, docs: list[Document]) -> int:
        count = 0
        for doc in docs:
            self._docs[(org_id, project_id, doc.source_id)] = doc
            chunks = chunk_markdown(doc)
            vectors = await self._embedder.embed([f"{doc.title} - {loc}\n{text}" for loc, text in chunks])
            for (loc, text), vec in zip(chunks, vectors, strict=True):
                self._chunks.append((org_id, project_id, Passage(doc.source_id, doc.title, loc, text), vec))
                count += 1
        return count

    async def search(self, org_id: str, project_id: str, query: str, top_k: int = 5) -> list[Passage]:
        (qvec,) = await self._embedder.embed([query])
        scored = [
            Passage(p.source_id, p.title, p.locator, p.text, _cosine(qvec, vec))
            for o, pr, p, vec in self._chunks
            if o == org_id and pr == project_id  # tenant scoping applies to retrieval too
        ]
        scored.sort(key=lambda p: p.score, reverse=True)
        return await _rerank(self._reranker, query, scored[: max(top_k * 4, 12)], top_k)

    async def get_document(self, org_id: str, project_id: str, source_id: str) -> Document | None:
        return self._docs.get((org_id, project_id, source_id))


# --------------------------------------------------------------------------- pgvector


class PgRetriever:
    def __init__(self, db, embedder: EmbeddingProvider, reranker: RerankProvider | None = None, index_name: str = "reports"):
        self._db = db
        self._embedder = embedder
        self._reranker = reranker
        self._index_name = index_name

    async def _active_index(self, s, org_id: str, project_id: str):
        from duplex_core.db import models as m
        from duplex_core.db.repo import scoped

        rows = (
            await s.execute(
                scoped(m.RagIndex, org_id)
                .where(m.RagIndex.project_id == project_id, m.RagIndex.name == self._index_name)
                .order_by(m.RagIndex.version.desc())
            )
        ).scalars().all()
        if not rows:
            return None
        # One index version per embedding model. Only the version built with the model
        # that is serving queries now may be searched; vectors from two models are never compared.
        model_id = self._embedder.record.model_id
        for row in rows:
            if row.embedding_model_id == model_id:
                return row
        raise IndexMismatch(
            f"index '{self._index_name}' was built with '{rows[0].embedding_model_id}', but the active embedding model is "
            f"'{model_id}'. Run `make seed PROFILE=<profile>` to build an index version for this model."
        )

    async def search(self, org_id: str, project_id: str, query: str, top_k: int = 5) -> list[Passage]:
        from duplex_core.db import models as m
        from sqlalchemy import select

        (qvec,) = await self._embedder.embed([query])
        async with self._db.session() as s:
            index = await self._active_index(s, org_id, project_id)
            if index is None:
                return []
            distance = m.RagChunk.embedding.cosine_distance(qvec)
            rows = (
                await s.execute(
                    select(m.RagChunk, m.RagDocument, distance.label("distance"))
                    .join(m.RagDocument, m.RagDocument.id == m.RagChunk.document_id)
                    .where(m.RagChunk.organization_id == org_id, m.RagChunk.index_id == index.id)
                    .order_by(distance)
                    .limit(max(top_k * 4, 12))
                )
            ).all()
        candidates = [
            Passage(doc.source_id, doc.title, chunk.locator, chunk.text, 1.0 - float(dist)) for chunk, doc, dist in rows
        ]
        return await _rerank(self._reranker, query, candidates, top_k)

    async def get_document(self, org_id: str, project_id: str, source_id: str) -> Document | None:
        from duplex_core.db import models as m
        from duplex_core.db.repo import scoped

        async with self._db.session() as s:
            index = await self._active_index(s, org_id, project_id)
            if index is None:
                return None
            row = (
                await s.execute(
                    scoped(m.RagDocument, org_id).where(m.RagDocument.index_id == index.id, m.RagDocument.source_id == source_id)
                )
            ).scalar_one_or_none()
            if row is None:
                return None
            return Document(row.source_id, row.title, row.content, row.uri, row.doc_metadata)


async def ingest_documents(db, embedder: EmbeddingProvider, org_id: str, project_id: str, docs: list[Document], index_name: str = "reports") -> dict[str, Any]:
    """Create or refresh the index for the *current* embedding model.

    A different embedding model gets its own index version. Versions are kept side
    by side and never mixed: a query only ever searches the version built with the
    model that is embedding the query (spec §22.3).
    """
    from duplex_core.db import models as m
    from duplex_core.db.repo import scoped
    from sqlalchemy import delete, func, select

    record = embedder.record
    async with db.session() as s:
        existing = (
            await s.execute(
                scoped(m.RagIndex, org_id).where(
                    m.RagIndex.project_id == project_id, m.RagIndex.name == index_name, m.RagIndex.embedding_model_id == record.model_id
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            version = int(
                (
                    await s.execute(
                        select(func.coalesce(func.max(m.RagIndex.version), 0)).where(
                            m.RagIndex.organization_id == org_id, m.RagIndex.project_id == project_id, m.RagIndex.name == index_name
                        )
                    )
                ).scalar_one()
            ) + 1
            existing = m.RagIndex(
                id=ids.new_id("ragidx"), organization_id=org_id, project_id=project_id, name=index_name, version=version,
                embedding_model_id=record.model_id, embedding_revision=record.model_revision, dimension=embedder.dimension,
                normalized=bool(record.settings.get("normalize", True)), metric=str(record.settings.get("metric", "cosine")),
                active=True,
            )
            s.add(existing)
            await s.flush()
        else:
            existing.active = True
            await s.execute(delete(m.RagDocument).where(m.RagDocument.organization_id == org_id, m.RagDocument.index_id == existing.id))
        index_id, version = existing.id, existing.version

    chunk_count = 0
    for doc in docs:
        chunks = chunk_markdown(doc)
        vectors = await embedder.embed([f"{doc.title} - {loc}\n{text}" for loc, text in chunks])
        async with db.session() as s:
            row = m.RagDocument(
                id=ids.new_id("ragdoc"), organization_id=org_id, project_id=project_id, index_id=index_id,
                source_id=doc.source_id, title=doc.title, uri=doc.uri, doc_metadata=doc.metadata or {}, content=doc.content,
            )
            s.add(row)
            await s.flush()
            for ordinal, ((loc, text), vec) in enumerate(zip(chunks, vectors, strict=True)):
                s.add(
                    m.RagChunk(
                        id=ids.new_id("ragchk"), organization_id=org_id, index_id=index_id, document_id=row.id,
                        ordinal=ordinal, locator=loc, text=text, embedding=vec,
                    )
                )
                chunk_count += 1
    log.info("ingested", index=index_name, version=version, documents=len(docs), chunks=chunk_count, embedding_model=record.model_id)
    return {"index_id": index_id, "version": version, "documents": len(docs), "chunks": chunk_count, "embedding_model": record.model_id}
