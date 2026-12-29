"""Central, model-independent tool registry with strict JSON-schema validation.

Tools are registered once and exposed identically to Hub Ollama agents, on-device
Android models, and direct REST callers. Execution always goes through
``ToolExecutionService`` so permission/HITL policy and persisted results apply
regardless of which model requested the tool.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from liteagent.db import Database
from liteagent.memory.store import MemoryStore
from liteagent.rag.store import RAGStore

RiskTier = Literal[0, 1, 2]


@dataclass(slots=True)
class ToolContext:
    """Execution context supplied to built-in tool handlers."""

    db: Database
    owner_id: str = "local-owner"
    session_id: str | None = None
    task_run_id: str | None = None
    memory_store: MemoryStore | None = None
    rag_store: RAGStore | None = None
    device_id: str = "server"


ToolHandler = Callable[[ToolContext, BaseModel], Awaitable[Any]]


@dataclass(slots=True)
class ToolDefinition:
    """Registered tool with strict Pydantic argument model and policy tier."""

    name: str
    description: str
    args_model: type[BaseModel]
    risk_tier: int
    handler: ToolHandler
    source: str = "builtin"
    enabled: bool = True
    available: bool = True

    def json_schema(self) -> dict[str, Any]:
        schema = self.args_model.model_json_schema()
        schema.setdefault("type", "object")
        schema.setdefault("additionalProperties", False)
        return schema

    def validate_args(self, raw_args: dict[str, Any]) -> BaseModel:
        if not isinstance(raw_args, dict):
            raise ValueError("Tool arguments must be a JSON object.")
        try:
            return self.args_model.model_validate(raw_args)
        except ValidationError as exc:
            raise ValueError(f"Invalid arguments for tool '{self.name}': {exc}") from exc


# ---------------------------------------------------------------------------
# Strict argument schemas (extra fields rejected)
# ---------------------------------------------------------------------------


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class EmptyArgs(_StrictModel):
    pass


class ListTasksArgs(_StrictModel):
    status: Literal["pending", "in_progress", "completed", "cancelled"] | None = None
    include_completed: bool = True
    limit: int = Field(default=50, ge=1, le=200)


class CreateTaskArgs(_StrictModel):
    title: str = Field(min_length=1, max_length=240)
    details: str = Field(default="", max_length=4000)
    priority: int = Field(default=2, ge=1, le=3)
    due_at: str | None = Field(default=None, max_length=64)


class UpdateTaskArgs(_StrictModel):
    task_id: str = Field(min_length=1, max_length=120)
    title: str | None = Field(default=None, min_length=1, max_length=240)
    details: str | None = Field(default=None, max_length=4000)
    status: Literal["pending", "in_progress", "completed", "cancelled"] | None = None
    priority: int | None = Field(default=None, ge=1, le=3)
    due_at: str | None = Field(default=None, max_length=64)


class DeleteTaskArgs(_StrictModel):
    task_id: str = Field(min_length=1, max_length=120)


class ListRemindersArgs(_StrictModel):
    status: Literal["scheduled", "fired", "dismissed", "cancelled"] | None = None
    limit: int = Field(default=50, ge=1, le=200)


class CreateReminderArgs(_StrictModel):
    text: str = Field(min_length=1, max_length=1000)
    remind_at: str = Field(min_length=1, max_length=64)
    task_id: str | None = Field(default=None, max_length=120)


class DeleteReminderArgs(_StrictModel):
    reminder_id: str = Field(min_length=1, max_length=120)


class SaveMemoryArgs(_StrictModel):
    category: Literal["preference", "profile", "project", "constraint", "fact", "workflow"] = (
        "preference"
    )
    content: str = Field(min_length=3, max_length=500)
    pinned: bool = False


class MemorySearchArgs(_StrictModel):
    query: str = Field(min_length=1, max_length=500)
    limit: int = Field(default=5, ge=1, le=20)


class SearchDocumentsArgs(_StrictModel):
    query: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=20)


class SearchConversationsArgs(_StrictModel):
    query: str = Field(min_length=1, max_length=500)
    limit: int = Field(default=20, ge=1, le=100)


class GetPreferenceArgs(_StrictModel):
    key: str = Field(min_length=1, max_length=120)


class SetPreferenceArgs(_StrictModel):
    key: str = Field(min_length=1, max_length=120)
    value: Any


# ---------------------------------------------------------------------------
# Built-in handlers (shared by all providers / models)
# ---------------------------------------------------------------------------


async def _list_tasks(ctx: ToolContext, args: BaseModel) -> Any:
    a: ListTasksArgs = args  # type: ignore[assignment]
    rows = await ctx.db.list_tasks(
        ctx.owner_id,
        status=a.status,
        include_completed=a.include_completed,
        limit=a.limit,
    )
    return {"tasks": rows, "count": len(rows)}


async def _create_task(ctx: ToolContext, args: BaseModel) -> Any:
    a: CreateTaskArgs = args  # type: ignore[assignment]
    row = await ctx.db.create_task(
        title=a.title,
        details=a.details,
        priority=a.priority,
        due_at=a.due_at,
        session_id=ctx.session_id,
        owner_id=ctx.owner_id,
        device_id=ctx.device_id,
    )
    return {"task": row}


async def _update_task(ctx: ToolContext, args: BaseModel) -> Any:
    a: UpdateTaskArgs = args  # type: ignore[assignment]
    row = await ctx.db.update_task(
        a.task_id,
        owner_id=ctx.owner_id,
        title=a.title,
        details=a.details,
        status=a.status,
        priority=a.priority,
        due_at=a.due_at,
        device_id=ctx.device_id,
    )
    if row is None:
        raise LookupError(f"Task '{a.task_id}' not found.")
    return {"task": row}


async def _delete_task(ctx: ToolContext, args: BaseModel) -> Any:
    a: DeleteTaskArgs = args  # type: ignore[assignment]
    deleted = await ctx.db.delete_task(a.task_id, owner_id=ctx.owner_id)
    if not deleted:
        raise LookupError(f"Task '{a.task_id}' not found.")
    return {"deleted": True, "task_id": a.task_id}


async def _list_reminders(ctx: ToolContext, args: BaseModel) -> Any:
    a: ListRemindersArgs = args  # type: ignore[assignment]
    rows = await ctx.db.list_reminders(ctx.owner_id, status=a.status, limit=a.limit)
    return {"reminders": rows, "count": len(rows)}


async def _create_reminder(ctx: ToolContext, args: BaseModel) -> Any:
    a: CreateReminderArgs = args  # type: ignore[assignment]
    row = await ctx.db.create_reminder(
        text=a.text,
        remind_at=a.remind_at,
        task_id=a.task_id,
        owner_id=ctx.owner_id,
        device_id=ctx.device_id,
    )
    return {"reminder": row}


async def _delete_reminder(ctx: ToolContext, args: BaseModel) -> Any:
    a: DeleteReminderArgs = args  # type: ignore[assignment]
    deleted = await ctx.db.delete_reminder(a.reminder_id, owner_id=ctx.owner_id)
    if not deleted:
        raise LookupError(f"Reminder '{a.reminder_id}' not found.")
    return {"deleted": True, "reminder_id": a.reminder_id}


async def _save_memory(ctx: ToolContext, args: BaseModel) -> Any:
    a: SaveMemoryArgs = args  # type: ignore[assignment]
    if ctx.memory_store is None:
        raise RuntimeError("Memory store is unavailable.")
    row = await ctx.memory_store.add_memory(
        category=a.category,
        content=a.content,
        pinned=a.pinned,
        source_session_id=ctx.session_id,
    )
    return {"memory": row}


async def _search_memory(ctx: ToolContext, args: BaseModel) -> Any:
    a: MemorySearchArgs = args  # type: ignore[assignment]
    if ctx.memory_store is None:
        raise RuntimeError("Memory store is unavailable.")
    rows = await ctx.memory_store.list_memories(query=a.query, limit=a.limit)
    return {"memories": rows, "count": len(rows)}


async def _search_documents(ctx: ToolContext, args: BaseModel) -> Any:
    a: SearchDocumentsArgs = args  # type: ignore[assignment]
    if ctx.rag_store is None:
        raise RuntimeError("RAG store is unavailable.")
    rows = await ctx.rag_store.search(a.query, top_k=a.top_k)
    return {"results": rows, "count": len(rows)}


async def _search_conversations(ctx: ToolContext, args: BaseModel) -> Any:
    a: SearchConversationsArgs = args  # type: ignore[assignment]
    like = f"%{a.query}%"
    async with ctx.db.connect() as conn:
        cursor = await conn.execute(
            """
            SELECT s.id AS conversation_id, s.title, m.client_id AS message_id,
                   m.role, m.content, m.created_at, m.device_id
            FROM messages m
            JOIN sessions s ON s.id = m.session_id
            WHERE s.owner_id = ? AND s.deleted = 0 AND m.deleted = 0
              AND (m.content LIKE ? OR s.title LIKE ?)
            ORDER BY m.created_at DESC
            LIMIT ?;
            """,
            (ctx.owner_id, like, like, a.limit),
        )
        rows = [dict(r) for r in await cursor.fetchall()]
    return {"matches": rows, "count": len(rows)}


async def _get_preference(ctx: ToolContext, args: BaseModel) -> Any:
    a: GetPreferenceArgs = args  # type: ignore[assignment]
    row = await ctx.db.get_preference(ctx.owner_id, a.key)
    if row is None:
        return {"found": False, "key": a.key}
    return {"found": True, "key": a.key, "value": json.loads(row["value_json"])}


async def _set_preference(ctx: ToolContext, args: BaseModel) -> Any:
    a: SetPreferenceArgs = args  # type: ignore[assignment]
    row = await ctx.db.set_preference(
        ctx.owner_id,
        a.key,
        json.dumps(a.value),
        device_id=ctx.device_id,
    )
    return {"preference": row}


class ToolRegistry:
    """In-memory + SQLite-backed registry of model-independent tools."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolDefinition] = {}
        self._register_builtins()

    def _register_builtins(self) -> None:
        defs = [
            ToolDefinition(
                name="list_tasks",
                description="List the user's tasks, optionally filtered by status.",
                args_model=ListTasksArgs,
                risk_tier=0,
                handler=_list_tasks,
            ),
            ToolDefinition(
                name="create_task",
                description="Create a pending task with optional due date and priority.",
                args_model=CreateTaskArgs,
                risk_tier=1,
                handler=_create_task,
            ),
            ToolDefinition(
                name="update_task",
                description="Update a task's title, details, due date, priority, or status.",
                args_model=UpdateTaskArgs,
                risk_tier=1,
                handler=_update_task,
            ),
            ToolDefinition(
                name="delete_task",
                description="Delete a task by ID (requires HITL confirmation).",
                args_model=DeleteTaskArgs,
                risk_tier=2,
                handler=_delete_task,
            ),
            ToolDefinition(
                name="list_reminders",
                description="List scheduled reminders ordered by remind_at.",
                args_model=ListRemindersArgs,
                risk_tier=0,
                handler=_list_reminders,
            ),
            ToolDefinition(
                name="create_reminder",
                description="Create a reminder for a specific ISO-8601 time.",
                args_model=CreateReminderArgs,
                risk_tier=1,
                handler=_create_reminder,
            ),
            ToolDefinition(
                name="delete_reminder",
                description="Delete a reminder by ID (requires HITL confirmation).",
                args_model=DeleteReminderArgs,
                risk_tier=2,
                handler=_delete_reminder,
            ),
            ToolDefinition(
                name="save_memory",
                description="Store a long-term user memory with deduplication.",
                args_model=SaveMemoryArgs,
                risk_tier=1,
                handler=_save_memory,
            ),
            ToolDefinition(
                name="search_memory",
                description="Search long-term user memories semantically.",
                args_model=MemorySearchArgs,
                risk_tier=0,
                handler=_search_memory,
            ),
            ToolDefinition(
                name="search_documents",
                description="Hybrid search over indexed local knowledge documents.",
                args_model=SearchDocumentsArgs,
                risk_tier=0,
                handler=_search_documents,
            ),
            ToolDefinition(
                name="search_conversations",
                description="Search past conversation messages owned by the user.",
                args_model=SearchConversationsArgs,
                risk_tier=0,
                handler=_search_conversations,
            ),
            ToolDefinition(
                name="get_preference",
                description="Read a synced user preference value by key.",
                args_model=GetPreferenceArgs,
                risk_tier=0,
                handler=_get_preference,
            ),
            ToolDefinition(
                name="set_preference",
                description="Set a synced user preference value by key.",
                args_model=SetPreferenceArgs,
                risk_tier=1,
                handler=_set_preference,
            ),
        ]
        for definition in defs:
            self.register(definition)

    def register(self, definition: ToolDefinition) -> None:
        self._tools[definition.name] = definition

    def get(self, name: str) -> ToolDefinition | None:
        return self._tools.get(name)

    def list_tools(self) -> list[ToolDefinition]:
        return list(self._tools.values())

    def enabled_tools(self) -> list[ToolDefinition]:
        return [t for t in self._tools.values() if t.enabled and t.available]

    def set_enabled(self, name: str, enabled: bool) -> ToolDefinition | None:
        definition = self._tools.get(name)
        if definition is None:
            return None
        definition.enabled = enabled
        return definition

    async def sync_to_db(self, db: Database) -> None:
        """Persist definitions and apply any persisted enable/disable overrides."""
        existing = {row["name"]: row for row in await db.list_tool_definitions()}
        for definition in self._tools.values():
            prev = existing.get(definition.name)
            if prev is not None:
                definition.enabled = bool(prev["enabled"])
            await db.upsert_tool_definition(
                name=definition.name,
                description=definition.description,
                input_schema=definition.json_schema(),
                risk_tier=definition.risk_tier,
                source=definition.source,
                enabled=definition.enabled,
            )
