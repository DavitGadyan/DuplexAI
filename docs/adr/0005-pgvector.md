# ADR 0005: pgvector instead of a separate vector database

**Status:** accepted · 2026-12-08

## Decision
Store chunks and embeddings in PostgreSQL with pgvector (HNSW, cosine). Retrieval is dense search followed by a cross-encoder rerank.

## Why
- One database to back up, and tenant scoping uses the same `organization_id` filter as everything else.
- The corpus sizes this release targets are small.

## Cost
- Dense vectors only. BGE-M3's sparse and multi-vector outputs are not used, so there is no hybrid lexical search.
- At millions of chunks a dedicated store would be faster.

## Rule kept from the spec
Each index row records the embedding model, revision, dimension, normalisation and metric. Ingesting with a different model creates a new index version; querying an index with a different model is refused (`IndexMismatch`).
