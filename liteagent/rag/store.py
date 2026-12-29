"""Hybrid RAG store with SHA-256 deduplication, bounded worker queue, and RRF search."""

from __future__ import annotations

import asyncio
import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from liteagent.config import Settings
from liteagent.db import Database
from liteagent.rag.chunker import chunk_text
from liteagent.rag.embedder import OllamaEmbedder
from liteagent.rag.extractor import SUPPORTED_EXTENSIONS, extract_text
from liteagent.security import resolve_safe_path
from mcp_servers.web_search import wrap_untrusted_content


@dataclass(slots=True)
class _IngestJob:
    source_name: str
    raw_bytes: bytes
    content_hash: str
    future: asyncio.Future[dict[str, Any]]


class RAGStore:
    """Manages async bounded ingestion (concurrency=1) and RRF hybrid search (k=60)."""

    def __init__(self, settings: Settings, db: Database, embedder: OllamaEmbedder) -> None:
        self.settings = settings
        self.db = db
        self.embedder = embedder
        self._queue: asyncio.Queue[_IngestJob | None] = asyncio.Queue(maxsize=32)
        self._worker_task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        """Start the concurrency=1 background ingestion worker."""
        if self._worker_task is None or self._worker_task.done():
            self._worker_task = asyncio.create_task(self._worker_loop())

    async def close(self) -> None:
        """Shut down the ingestion worker cleanly."""
        if self._worker_task is not None and not self._worker_task.done():
            await self._queue.put(None)
            await self._worker_task
        self._worker_task = None

    async def _worker_loop(self) -> None:
        while True:
            job = await self._queue.get()
            if job is None:
                self._queue.task_done()
                break
            try:
                res = await self._process_job(job)
                if not job.future.done():
                    job.future.set_result(res)
            except Exception as exc:
                await self.db.set_document_status(job.source_name, job.content_hash, "failed")
                if not job.future.done():
                    job.future.set_exception(exc)
            finally:
                self._queue.task_done()

    async def _process_job(self, job: _IngestJob) -> dict[str, Any]:
        existing = await self.db.get_document_by_source(job.source_name)
        if (
            existing
            and existing["content_hash"] == job.content_hash
            and existing["status"] == "ready"
            and str(existing.get("embedding_model") or "") == self.settings.embedding_model
            and int(existing.get("embedding_dim") or 0) == self.settings.embedding_dim
            and str(existing.get("embedding_version") or "") == self.settings.embedding_version
        ):
            return {**existing, "skipped": True}

        await self.db.set_document_status(job.source_name, job.content_hash, "indexing")
        text = extract_text(job.source_name, job.raw_bytes)
        chunks = chunk_text(
            source_path=job.source_name,
            text=text,
            chunk_size_chars=self.settings.rag_chunk_size_chars,
            overlap_ratio=self.settings.rag_chunk_overlap_ratio,
        )
        if not chunks:
            raise ValueError(f"Document '{job.source_name}' yielded no indexable chunks.")
        embeddings = await self.embedder.embed_texts([c["text"] for c in chunks])
        return await self.db.upsert_document_with_chunks(
            source_path=job.source_name,
            content_hash=job.content_hash,
            chunks=chunks,
            embeddings=embeddings,
            embedding_model=self.settings.embedding_model,
            embedding_version=self.settings.embedding_version,
        )

    async def ingest_bytes(
        self,
        source_name: str,
        raw_bytes: bytes,
        *,
        background: bool = False,
    ) -> dict[str, Any]:
        """Enqueue bytes into the concurrency=1 worker with SHA-256 deduplication."""
        await self.start()
        content_hash = hashlib.sha256(raw_bytes).hexdigest()
        existing = await self.db.get_document_by_source(source_name)
        if (
            existing
            and existing["content_hash"] == content_hash
            and existing["status"] == "ready"
            and str(existing.get("embedding_model") or "") == self.settings.embedding_model
            and int(existing.get("embedding_dim") or 0) == self.settings.embedding_dim
            and str(existing.get("embedding_version") or "") == self.settings.embedding_version
        ):
            return {**existing, "skipped": True}

        pending = await self.db.set_document_status(source_name, content_hash, "pending")
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        await self._queue.put(
            _IngestJob(
                source_name=source_name,
                raw_bytes=raw_bytes,
                content_hash=content_hash,
                future=fut,
            )
        )
        return pending if background else await fut

    async def ingest_path(
        self,
        raw_path: str,
        *,
        background: bool = False,
    ) -> list[dict[str, Any]]:
        """Ingest an allowlisted workspace file or directory."""
        target = resolve_safe_path(raw_path, self.settings.workspace_root)

        def _collect() -> list[tuple[str, bytes]]:
            if not target.exists():
                raise FileNotFoundError(f"Path not found: {raw_path}")
            paths = (
                [target]
                if target.is_file()
                else [
                    p
                    for p in sorted(target.rglob("*"))
                    if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS
                ]
            )
            return [(str(p), p.read_bytes()) for p in paths]

        collected = await asyncio.to_thread(_collect)
        return [
            await self.ingest_bytes(name, data, background=background) for name, data in collected
        ]

    async def search(self, query: str, top_k: int | None = None) -> list[dict[str, Any]]:
        """Run hybrid sqlite-vec cosine + FTS5 BM25 search with RRF (k=60)."""
        k = top_k or self.settings.rag_top_k
        q_vec = await self.embedder.embed_query(query)
        return await self.db.search_hybrid(query_text=query, query_embedding=q_vec, top_k=k)

    async def search_formatted(self, query: str, top_k: int | None = None) -> str:
        """Return top-K cited chunks wrapped in [UNTRUSTED_EXTERNAL_CONTENT] delimiters."""
        results = await self.search(query=query, top_k=top_k)
        if not results:
            return "No matching local knowledge chunks found."

        blocks: list[str] = []
        for idx, item in enumerate(results, start=1):
            meta = item.get("metadata") or {}
            src = Path(str(item["source_path"])).name
            start_l = meta.get("start_line", "?")
            end_l = meta.get("end_line", "?")
            sec = meta.get("section_header")
            sec_str = f" | {sec}" if sec else ""
            blocks.append(
                f"[{idx}] [{src}:L{start_l}-L{end_l}{sec_str}] (score={item['score']})\n"
                f"{item['text']}"
            )
        citation_note = (
            "Cite exact source filenames and sections from these excerpts; "
            "never fabricate file paths."
        )
        body = f"{citation_note}\n\n" + "\n\n---\n\n".join(blocks)
        return wrap_untrusted_content("local_rag", body)
