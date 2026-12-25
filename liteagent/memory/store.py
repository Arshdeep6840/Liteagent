"""Long-term user memory store with cosine deduplication (0.88) and top-5 cap."""

from __future__ import annotations

from typing import Any

from liteagent.db import Database
from liteagent.memory.extractor import (
    ExtractedMemoryItem,
    MemoryCategory,
    validate_safe_memory_content,
)
from liteagent.rag.embedder import OllamaEmbedder


class MemoryStore:
    """Manages editable user memories with cosine deduplication at threshold 0.88."""

    def __init__(
        self,
        db: Database,
        embedder: OllamaEmbedder,
        dedup_threshold: float = 0.88,
        max_inject: int = 5,
    ) -> None:
        self.db = db
        self.embedder = embedder
        self.dedup_threshold = dedup_threshold
        self.max_inject = max_inject

    async def add_memory(
        self,
        *,
        category: MemoryCategory,
        content: str,
        source_session_id: str | None = None,
        confidence: float = 1.0,
    ) -> dict[str, Any]:
        """Validate, embed, deduplicate (cosine >= 0.88), and store a user memory."""
        item = ExtractedMemoryItem(category=category, content=content, confidence=confidence)
        vecs = await self.embedder.embed_texts([item.content])
        if not vecs:
            raise RuntimeError("Failed to generate embedding for memory.")
        vec = vecs[0]

        existing = await self.db.find_similar_memory(
            vec,
            min_cosine_similarity=self.dedup_threshold,
        )
        if existing is not None:
            updated = await self.db.update_memory(
                int(existing["id"]),
                category=item.category,
                content=item.content,
                embedding=vec,
                confidence=max(float(existing["confidence"]), item.confidence),
                is_active=True,
            )
            assert updated is not None
            return {
                **updated,
                "is_active": bool(updated["is_active"]),
                "deduplicated": True,
                "similarity": existing["similarity"],
            }

        inserted = await self.db.insert_memory(
            category=item.category,
            content=item.content,
            embedding=vec,
            source_session_id=source_session_id,
            confidence=item.confidence,
        )
        return {
            **inserted,
            "is_active": bool(inserted["is_active"]),
            "deduplicated": False,
            "similarity": None,
        }

    async def list_memories(
        self,
        *,
        category: str | None = None,
        active_only: bool = True,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """List stored long-term memories."""
        rows = await self.db.list_memories(
            category=category,
            active_only=active_only,
            limit=limit,
        )
        return [{**r, "is_active": bool(r["is_active"])} for r in rows]

    async def update_memory(
        self,
        memory_id: int,
        *,
        category: MemoryCategory | None = None,
        content: str | None = None,
        is_active: bool | None = None,
    ) -> dict[str, Any] | None:
        """Edit an existing memory and re-embed if content changed."""
        emb: list[float] | None = None
        cleaned: str | None = None
        if content is not None:
            cleaned = validate_safe_memory_content(content)
            vecs = await self.embedder.embed_texts([cleaned])
            emb = vecs[0] if vecs else None

        updated = await self.db.update_memory(
            memory_id,
            category=category,
            content=cleaned,
            embedding=emb,
            is_active=is_active,
        )
        if updated is None:
            return None
        return {**updated, "is_active": bool(updated["is_active"])}

    async def delete_memory(self, memory_id: int) -> bool:
        """Delete a memory and cascade-remove its sqlite-vec embedding."""
        return await self.db.delete_memory(memory_id)

    async def retrieve_for_turn(self, query: str) -> list[dict[str, Any]]:
        """Retrieve at most max_inject (5) active memories for prompt injection."""
        q_vec = await self.embedder.embed_query(query)
        if q_vec is None:
            return []
        rows = await self.db.search_memories(q_vec, top_k=self.max_inject)
        return [{**r, "is_active": bool(r["is_active"])} for r in rows[: self.max_inject]]
