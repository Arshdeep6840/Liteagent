"""Tier 0 MCP server exposing local hybrid RAG search (sqlite-vec + FTS5)."""

from __future__ import annotations

import os
from pathlib import Path

from mcp.server.mcpserver import MCPServer

from liteagent.config import Settings
from liteagent.db import Database
from liteagent.rag.embedder import OllamaEmbedder
from liteagent.rag.store import RAGStore

mcp = MCPServer("rag_search")

_STORE: RAGStore | None = None


async def _get_store() -> RAGStore:
    global _STORE
    if _STORE is None:
        settings = Settings(
            api_token=os.environ.get("LITEAGENT_API_TOKEN", "r" * 32),
            db_path=Path(os.environ.get("LITEAGENT_DB_PATH", "data/liteagent.db")),
            workspace_root=Path(os.environ.get("LITEAGENT_WORKSPACE_ROOT", "workspace")),
            llm_base_url=os.environ.get("LITEAGENT_LLM_BASE_URL", "http://127.0.0.1:11434/v1"),
            embedding_model=os.environ.get("LITEAGENT_EMBEDDING_MODEL", "nomic-embed-text"),
            embedding_dim=int(os.environ.get("LITEAGENT_EMBEDDING_DIM", "768")),
        )
        db = Database(db_path=settings.db_path, embedding_dim=settings.embedding_dim)
        await db.initialize()
        embedder = OllamaEmbedder(
            llm_base_url=settings.llm_base_url,
            model=settings.embedding_model,
        )
        _STORE = RAGStore(settings=settings, db=db, embedder=embedder)
    return _STORE


@mcp.tool()
async def search_knowledge_base(query: str, top_k: int = 5) -> str:
    """Search ONLY the user's indexed LOCAL/UPLOADED documents via RAG (Tier 0).

    Do NOT use this for internet searches, latest news, prices, tutorials, courses,
    weather, or websites — use `search_web` for external information.
    """
    store = await _get_store()
    return await store.search_formatted(query=query, top_k=max(1, min(top_k, 20)))


if __name__ == "__main__":
    mcp.run(transport="stdio")
