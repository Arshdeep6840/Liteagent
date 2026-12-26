"""Unit and runtime-integration tests for intent classification & tool routing."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from pydantic import BaseModel

from liteagent.agent.intent import (
    BOTH_TOOLS,
    RAG_TOOLS,
    WEB_TOOLS,
    classify_intent,
    normalize_user_text,
)
from liteagent.agent.mcp_client import ToolSpec
from liteagent.agent.runtime import AgentRuntime, _MCPPolicyToolset
from liteagent.config import Settings
from liteagent.db import Database


class _QueryArgs(BaseModel):
    query: str = ""


def _fake_spec(name: str, server: str, tier: int, *, enabled: bool = True) -> ToolSpec:
    return ToolSpec(
        name=name,
        description=f"mock {name}",
        input_schema={"type": "object", "properties": {"query": {"type": "string"}}},
        risk_tier=tier,
        server_name=server,
        args_model=_QueryArgs,
        enabled=enabled,
        available=True,
    )


def _fake_mcp(specs: list[ToolSpec]) -> Any:
    mcp = MagicMock()
    mcp.list_tools.return_value = specs
    return mcp


def test_typo_normalization() -> None:
    assert normalize_user_text("movie ticked price").lower() == "movie ticket price"
    assert normalize_user_text("weather tommorow").lower() == "weather tomorrow"
    assert normalize_user_text("open youtub").lower() == "open youtube"
    assert normalize_user_text("search pyhton tutorials").lower() == "search python tutorials"
    assert normalize_user_text("find lates ai modles").lower() == "find latest ai models"


@pytest.mark.parametrize(
    "prompt",
    [
        "Search Python tutorials",
        "Search Python tutorial",
        "Find latest AI models",
        "Find latest AI news",
        "Search movie ticket prices",
        "Find best Python courses",
        "movie ticked price",
        "what is doomsday movice ticket prce",
        "weather tommorow",
        "search pyhton tutorials",
        "find lates ai modles",
    ],
)
def test_web_search_intent_never_routes_to_rag(prompt: str) -> None:
    decision = classify_intent(prompt)
    assert decision.intent == "web_search", f"Expected web_search for {prompt!r}, got {decision}"
    assert decision.allowed_tools == WEB_TOOLS
    assert "search_web" in decision.allowed_tools
    assert "search_knowledge_base" not in decision.allowed_tools


@pytest.mark.parametrize(
    "prompt",
    [
        "Search my uploaded PDF",
        "What does my project documentation say?",
        "Check my saved notes about SQLite WAL",
        "Search the knowledge base for architecture decisions",
        "Search my uploded pdf",
    ],
)
def test_local_rag_intent(prompt: str) -> None:
    decision = classify_intent(prompt)
    assert decision.intent == "rag_search", f"Expected rag_search for {prompt!r}, got {decision}"
    assert decision.allowed_tools == RAG_TOOLS
    assert "search_knowledge_base" in decision.allowed_tools
    assert "search_web" not in decision.allowed_tools


def test_mixed_query_routes_to_both_tools() -> None:
    prompt = "Find Python tutorials and compare them with my uploaded course notes"
    decision = classify_intent(prompt)
    assert decision.intent == "both"
    assert decision.allowed_tools == BOTH_TOOLS
    assert "search_web" in decision.allowed_tools
    assert "search_knowledge_base" in decision.allowed_tools
    assert decision.web_query is not None and "python tutorials" in decision.web_query.lower()
    assert decision.rag_query is not None and "course notes" in decision.rag_query.lower()


def test_device_action_typo_open_youtub() -> None:
    decision = classify_intent("open youtub")
    assert decision.intent == "device_action"
    assert decision.normalized_prompt.lower() == "open youtube"


async def test_policy_toolset_enforces_allowed_tools() -> None:
    specs = [
        _fake_spec("search_web", "web_search", 1),
        _fake_spec("fetch_url", "web_search", 1),
        _fake_spec("search_knowledge_base", "rag_search", 0),
        _fake_spec("list_files", "workspace_fs", 0),
    ]
    mcp = _fake_mcp(specs)

    web_tools = await _MCPPolicyToolset(mcp, allowed_tools=WEB_TOOLS).get_tools(None)  # type: ignore[arg-type]
    assert set(web_tools.keys()) == {"search_web", "fetch_url"}

    rag_tools = await _MCPPolicyToolset(mcp, allowed_tools=RAG_TOOLS).get_tools(None)  # type: ignore[arg-type]
    assert set(rag_tools.keys()) == {"search_knowledge_base", "list_files"}

    both_tools = await _MCPPolicyToolset(mcp, allowed_tools=BOTH_TOOLS).get_tools(None)  # type: ignore[arg-type]
    assert set(both_tools.keys()) == {
        "search_web",
        "fetch_url",
        "search_knowledge_base",
        "list_files",
    }


async def test_runtime_reports_unavailable_web_search_without_rag_fallback(
    tmp_path: Path,
) -> None:
    settings = Settings(
        api_token="t" * 32,
        db_path=tmp_path / "liteagent.db",
        workspace_root=tmp_path / "ws",
    )
    settings.workspace_root.mkdir(parents=True, exist_ok=True)
    db = Database(db_path=settings.db_path)
    await db.initialize()
    sess = await db.create_session(title="Web unavailable", active_model=settings.model)

    # Only RAG is enabled; web_search is disabled.
    mcp = _fake_mcp(
        [
            _fake_spec("search_web", "web_search", 1, enabled=False),
            _fake_spec("search_knowledge_base", "rag_search", 0, enabled=True),
        ]
    )
    runtime = AgentRuntime(settings=settings, db=db, mcp_client=mcp)

    async def _not_disconnected() -> bool:
        return False

    events: list[tuple[str, dict[str, Any]]] = []
    async for ev in runtime.stream_chat(
        session_id=sess["id"],
        prompt="Search Python tutorials",
        history_rows=[],
        model_name=settings.model,
        system_prompt=None,
        max_steps=4,
        temperature=0.2,
        is_disconnected=_not_disconnected,
    ):
        data = json.loads(ev.data) if isinstance(ev.data, str) else ev.data
        events.append((ev.event or "message", data))

    names = [e[0] for e in events]
    assert "status" in names
    assert "tool_start" not in names
    text = "".join(d.get("delta", "") for n, d in events if n == "token").lower()
    assert "unavailable" in text
    assert "did not perform a web search" in text
    assert "no matching local knowledge" not in text
    assert events[0][1]["route"] == "web_search"


def test_prune_history_drops_orphaned_trailing_user_prompts() -> None:
    from liteagent.agent.runtime import is_standalone_query, prune_history_to_budget

    history = [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "hello!"},
        {"role": "user", "content": "send hello message to om pg on whatsapp"},
    ]
    pruned = prune_history_to_budget(history, context_window=8192)
    # Trailing unanswered user prompt must be dropped so it never merges with the next turn.
    assert len(pruned) == 2
    assert pruned[-1].parts[0].content == "hello!"

    assert is_standalone_query("what is doomsday movice ticket prce") is True
    assert is_standalone_query("tell me more about that") is False
