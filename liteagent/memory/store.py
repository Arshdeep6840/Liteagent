"""Long-term user memory store with cosine deduplication (0.88) and top-5 cap."""

from __future__ import annotations

from typing import Any

from liteagent.db import Database
from liteagent.memory.extractor import (
    ExtractedMemoryItem,
    MemoryCategory,
    validate_safe_memory_content,
)
from liteagent.perf import TTLCache
from liteagent.rag.embedder import OllamaEmbedder


def _normalize_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        **row,
        "pinned": bool(row.get("pinned", 0)),
        "is_active": bool(row.get("is_active", 1)),
    }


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
        self._embed_cache: TTLCache[list[float]] = TTLCache(ttl_seconds=30.0, max_items=64)
        self._has_memories_cache: TTLCache[bool] = TTLCache(ttl_seconds=15.0, max_items=2)

    async def add_memory(
        self,
        *,
        category: MemoryCategory,
        content: str,
        pinned: bool = False,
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
                pinned=pinned or bool(existing.get("pinned", 0)),
                is_active=True,
            )
            assert updated is not None
            return {
                **_normalize_row(updated),
                "deduplicated": True,
                "similarity": existing["similarity"],
            }

        inserted = await self.db.insert_memory(
            category=item.category,
            content=item.content,
            embedding=vec,
            pinned=pinned,
            source_session_id=source_session_id,
            confidence=item.confidence,
        )
        self._has_memories_cache.clear()
        return {
            **_normalize_row(inserted),
            "deduplicated": False,
            "similarity": None,
        }

    async def list_memories(
        self,
        *,
        category: str | None = None,
        pinned: bool | None = None,
        query: str | None = None,
        active_only: bool = True,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """List stored long-term memories with optional category, pinned, or semantic filters."""
        if query:
            q_vec = await self.embedder.embed_query(query)
            if q_vec is None:
                return []
            rows = await self.db.search_memories(q_vec, top_k=limit)
            filtered: list[dict[str, Any]] = []
            for row in rows:
                norm = _normalize_row(row)
                if category is not None and norm["category"] != category:
                    continue
                if pinned is not None and norm["pinned"] != pinned:
                    continue
                filtered.append(norm)
            return filtered

        rows = await self.db.list_memories(
            category=category,
            pinned=pinned,
            active_only=active_only,
            limit=limit,
        )
        return [_normalize_row(r) for r in rows]

    async def update_memory(
        self,
        memory_id: int,
        *,
        category: MemoryCategory | None = None,
        content: str | None = None,
        pinned: bool | None = None,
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
            pinned=pinned,
            is_active=is_active,
        )
        if updated is None:
            return None
        return _normalize_row(updated)

    async def delete_memory(self, memory_id: int) -> bool:
        """Delete a memory and cascade-remove its sqlite-vec embedding."""
        self._has_memories_cache.clear()
        return await self.db.delete_memory(memory_id)

    async def recall_memories(self, query: str, limit: int = 5) -> list[dict[str, Any]]:
        """Return pinned memories first plus top semantic matches, capped at limit (<=5)."""
        found_flag, has_any = self._has_memories_cache.get("any")
        if found_flag and has_any is False:
            return []
        cap = min(limit, self.max_inject)
        pinned_rows = await self.db.list_memories(pinned=True, active_only=True, limit=cap)
        recalled: list[dict[str, Any]] = [_normalize_row(r) for r in pinned_rows[:cap]]
        seen_ids = {int(r["id"]) for r in recalled}

        if len(recalled) < cap:
            # Skip remote Ollama /api/embed call completely if there are no active memories.
            active_pool = await self.db.list_memories(active_only=True, limit=cap + 1)
            if not active_pool and not recalled:
                self._has_memories_cache.set("any", False)
                return []
            self._has_memories_cache.set("any", True)
            if len(active_pool) > len(recalled):
                key = query.strip().lower()
                found, cached_vec = self._embed_cache.get(key)
                if found and cached_vec is not None:
                    q_vec: list[float] | None = cached_vec
                else:
                    q_vec = await self.embedder.embed_query(query)
                    if q_vec is not None:
                        self._embed_cache.set(key, q_vec)
                if q_vec is not None:
                    semantic = await self.db.search_memories(q_vec, top_k=cap)
                    for row in semantic:
                        if int(row["id"]) in seen_ids:
                            continue
                        recalled.append(_normalize_row(row))
                        seen_ids.add(int(row["id"]))
                        if len(recalled) >= cap:
                            break

        if recalled:
            await self.db.touch_memories_last_used([int(r["id"]) for r in recalled])
        return recalled

    async def retrieve_for_turn(self, query: str) -> list[dict[str, Any]]:
        """Retrieve at most max_inject (5) active memories for prompt injection."""
        return await self.recall_memories(query, limit=self.max_inject)
