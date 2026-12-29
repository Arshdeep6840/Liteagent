"""Dynamic MCP client loader, crash isolation, and 3-tier HITL policy interceptor."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi.sse import ServerSentEvent
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from pydantic import BaseModel, Field, create_model

from liteagent.agent.approvals import ApprovalManager
from liteagent.config import Settings
from liteagent.control.permission_manager import PermissionManager
from liteagent.control.permissions import resolve_allowed_path
from liteagent.db import Database
from liteagent.schemas import (
    SSEApprovalRequiredEvent,
    SSEStatusEvent,
    SSEToolResultEvent,
    SSEToolStartEvent,
)
from liteagent.security import resolve_safe_path


@dataclass(slots=True)
class ToolSpec:
    """Discovered MCP tool metadata with risk tier and Pydantic validator model."""

    name: str
    description: str
    input_schema: dict[str, Any]
    risk_tier: int
    server_name: str
    args_model: type[BaseModel]
    enabled: bool = True
    available: bool = True


_JSON_TYPE_MAP: dict[str, Any] = {
    "string": str,
    "integer": int,
    "number": float,
    "boolean": bool,
    "array": list[Any],
    "object": dict[str, Any],
}


def build_args_model(tool_name: str, schema: dict[str, Any]) -> type[BaseModel]:
    """Build a strict Pydantic v2 BaseModel from an MCP tool's JSON schema."""
    properties: dict[str, Any] = schema.get("properties") or {}
    required = set(schema.get("required") or [])
    fields: dict[str, tuple[Any, Any]] = {}

    for prop_name, prop_schema in properties.items():
        if not isinstance(prop_schema, dict):
            continue
        raw_type = prop_schema.get("type", "string")
        if isinstance(raw_type, list):
            non_null = [t for t in raw_type if t != "null"]
            py_type = _JSON_TYPE_MAP.get(non_null[0], Any) if non_null else Any
            nullable = "null" in raw_type
        else:
            py_type = _JSON_TYPE_MAP.get(raw_type, Any)
            nullable = False

        desc = prop_schema.get("description")
        if prop_name in required and "default" not in prop_schema:
            ann = (py_type | None) if nullable else py_type
            fields[prop_name] = (ann, Field(..., description=desc))
        else:
            default = prop_schema.get("default")
            ann = (py_type | None) if (nullable or default is None) else py_type
            fields[prop_name] = (ann, Field(default=default, description=desc))

    cls_name = "".join(part.capitalize() for part in tool_name.split("_")) + "Args"
    return create_model(cls_name, **fields)  # type: ignore[call-overload]


class _MCPServerWorker:
    """Owns one stdio_client + ClientSession inside a single dedicated asyncio.Task."""

    def __init__(self, name: str, params: StdioServerParameters) -> None:
        self.name = name
        self.params = params
        self.status = "starting"
        self.error: str | None = None
        self.tools: list[Any] = []
        self._ready_fut: asyncio.Future[list[Any]] | None = None
        self._requests: asyncio.Queue[
            tuple[str, dict[str, Any], asyncio.Future[tuple[str, bool]]] | None
        ] = asyncio.Queue()
        self._task: asyncio.Task[None] | None = None

    async def start(self, startup_timeout: float = 15.0) -> list[Any]:
        loop = asyncio.get_running_loop()
        self._ready_fut = loop.create_future()
        self._task = asyncio.create_task(self._run(), name=f"mcp-{self.name}")
        return await asyncio.wait_for(self._ready_fut, timeout=startup_timeout)

    async def _run(self) -> None:
        try:
            async with (
                stdio_client(self.params) as (read_stream, write_stream),
                ClientSession(read_stream, write_stream) as session,
            ):
                await session.initialize()
                listed = await session.list_tools()
                self.tools = list(listed.tools)
                self.status = "ready"
                if self._ready_fut and not self._ready_fut.done():
                    self._ready_fut.set_result(self.tools)

                while True:
                    req = await self._requests.get()
                    if req is None:
                        break
                    tool_name, arguments, reply_fut = req
                    try:
                        res = await session.call_tool(tool_name, arguments)
                        parts = [
                            getattr(item, "text", str(item))
                            for item in (res.content or [])
                        ]
                        text = "\n".join(parts) if parts else ""
                        is_err = bool(
                            getattr(res, "is_error", getattr(res, "isError", False))
                        )
                        if not reply_fut.done():
                            reply_fut.set_result((text, is_err))
                    except Exception as exc:
                        self.status = "error"
                        self.error = str(exc)
                        if not reply_fut.done():
                            reply_fut.set_exception(exc)
                        break
        except Exception as exc:
            self.status = "error"
            self.error = str(exc)
            if self._ready_fut and not self._ready_fut.done():
                self._ready_fut.set_exception(exc)

    async def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        call_timeout: float = 30.0,
    ) -> tuple[str, bool]:
        if self.status != "ready":
            raise RuntimeError(f"MCP server '{self.name}' is {self.status}: {self.error}")
        loop = asyncio.get_running_loop()
        reply_fut: asyncio.Future[tuple[str, bool]] = loop.create_future()
        await self._requests.put((tool_name, arguments, reply_fut))
        return await asyncio.wait_for(reply_fut, timeout=call_timeout)

    async def close(self) -> None:
        if self._task is None:
            return
        await self._requests.put(None)
        try:
            await asyncio.wait_for(self._task, timeout=3.0)
        except TimeoutError:
            self._task.cancel()
        except Exception:
            pass
        self._task = None


class MCPClientManager:
    """Loads mcp_servers.json, isolates server crashes, and enforces 3-tier HITL policy."""

    def __init__(
        self,
        settings: Settings,
        db: Database,
        approval_manager: ApprovalManager,
        permission_manager: PermissionManager | None = None,
    ) -> None:
        self.settings = settings
        self.db = db
        self.approval_manager = approval_manager
        self.permission_manager = permission_manager or PermissionManager(db)
        self._workers: dict[str, _MCPServerWorker] = {}
        self._tools: dict[str, ToolSpec] = {}
        self._tool_to_server: dict[str, str] = {}

    def _build_env(self) -> dict[str, str]:
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith("LITEAGENT_API_TOKEN")
        }
        env["LITEAGENT_WORKSPACE_ROOT"] = str(self.settings.workspace_root.resolve())
        env["LITEAGENT_ALLOWED_ROOTS"] = json.dumps(
            [str(p) for p in self.settings.resolved_allowed_roots]
        )
        env["LITEAGENT_HOST_CONTROL_ENABLED"] = (
            "true" if self.settings.host_control_enabled else "false"
        )
        env["LITEAGENT_BROWSER_HEADLESS"] = (
            "true" if self.settings.browser_headless else "false"
        )
        env["LITEAGENT_DATA_DIR"] = str(self.settings.db_path.parent.resolve())
        env["LITEAGENT_DB_PATH"] = str(self.settings.db_path)
        env["LITEAGENT_EMBEDDING_DIM"] = str(self.settings.embedding_dim)
        env["LITEAGENT_LLM_BASE_URL"] = self.settings.llm_base_url
        env["LITEAGENT_EMBEDDING_MODEL"] = self.settings.embedding_model
        repo_root = str(Path(__file__).resolve().parents[2])
        existing_pp = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = f"{repo_root}{os.pathsep}{existing_pp}" if existing_pp else repo_root
        return env

    async def initialize(self) -> None:
        """Read mcp_servers.json and start all enabled MCP servers with crash isolation."""
        cfg_path = self.settings.mcp_config_path
        if not cfg_path.exists():
            return

        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        servers = raw.get("servers") or raw.get("mcpServers") or {}
        child_env = self._build_env()
        persisted_states = await self.db.get_tool_states()

        for server_name, cfg in servers.items():
            if not bool(cfg.get("enabled", True)):
                continue
            if bool(cfg.get("host_control", False)) and not self.settings.host_control_enabled:
                continue

            raw_cmd = str(cfg.get("command", "python"))
            raw_args = [str(a) for a in (cfg.get("args") or [])]
            if raw_cmd == "uv" and len(raw_args) >= 2 and raw_args[:2] == ["run", "python"]:
                cmd = sys.executable
                args = raw_args[2:]
            elif raw_cmd in {"python", "python3"}:
                cmd = sys.executable
                args = raw_args
            else:
                cmd = raw_cmd
                args = raw_args

            tiers = {
                str(k): int(v)
                for k, v in (cfg.get("tool_tiers") or cfg.get("toolTiers") or {}).items()
            }
            worker = _MCPServerWorker(
                name=server_name,
                params=StdioServerParameters(command=cmd, args=args, env=child_env),
            )
            self._workers[server_name] = worker

            try:
                discovered = await worker.start()
                for tool in discovered:
                    t_name = str(tool.name)
                    raw_schema = (
                        getattr(tool, "input_schema", None)
                        or getattr(tool, "inputSchema", None)
                        or {"type": "object"}
                    )
                    schema = dict(raw_schema)
                    spec = ToolSpec(
                        name=t_name,
                        description=str(tool.description or ""),
                        input_schema=schema,
                        risk_tier=tiers.get(t_name, 1),
                        server_name=server_name,
                        args_model=build_args_model(t_name, schema),
                        enabled=persisted_states.get(t_name, True),
                        available=True,
                    )
                    self._tools[t_name] = spec
                    self._tool_to_server[t_name] = server_name
            except Exception:
                # Isolate crashed server without crashing Hub
                await worker.close()

    def list_tools(self) -> list[ToolSpec]:
        """Return all discovered tools."""
        return list(self._tools.values())

    async def set_tool_enabled(self, tool_name: str, enabled: bool) -> ToolSpec | None:
        """Hot-toggle a tool's enabled state and persist to SQLite."""
        spec = self._tools.get(tool_name)
        if spec is None:
            return None
        spec.enabled = enabled
        await self.db.set_tool_enabled(tool_name, enabled)
        return spec

    async def set_server_enabled(self, server_name: str, enabled: bool) -> list[ToolSpec]:
        """Hot-toggle all tools for an MCP server and persist overrides to SQLite."""
        updated: list[ToolSpec] = []
        for spec in self._tools.values():
            if spec.server_name == server_name:
                spec.enabled = enabled
                await self.db.set_tool_enabled(spec.name, enabled)
                updated.append(spec)
        return updated

    def server_statuses(self) -> dict[str, str]:
        """Return mapping of server_name -> status."""
        return {name: w.status for name, w in self._workers.items()}

    def active_server_count(self) -> int:
        """Count ready MCP servers."""
        return sum(1 for w in self._workers.values() if w.status == "ready")

    async def execute_with_policy(
        self,
        *,
        tool_name: str,
        raw_args: dict[str, Any],
        task_run_id: str,
        session_id: str,
        step: int,
        emit_event: Callable[[ServerSentEvent], Awaitable[None]],
        unattended: bool = False,
        owner_id: str = "local-owner",
    ) -> tuple[str, bool]:
        """Enforce Pydantic validation, 3-tier HITL gate, audit log, and 4000-char cap."""
        spec = self._tools[tool_name]
        if not spec.enabled:
            msg = f"Tool '{tool_name}' is currently disabled."
            await self.db.log_tool_audit(
                task_run_id=task_run_id,
                tool_name=tool_name,
                risk_tier=spec.risk_tier,
                args_json=json.dumps(raw_args, ensure_ascii=False),
                approval_status="rejected",
                output_preview=msg,
                duration_ms=0,
            )
            return msg, True
        if not spec.available:
            msg = f"Tool '{tool_name}' is unavailable because its MCP server is unhealthy."
            await self.db.log_tool_audit(
                task_run_id=task_run_id,
                tool_name=tool_name,
                risk_tier=spec.risk_tier,
                args_json=json.dumps(raw_args, ensure_ascii=False),
                approval_status="rejected",
                output_preview=msg,
                duration_ms=0,
            )
            return msg, True

        validated = spec.args_model.model_validate(raw_args)
        args_dict = validated.model_dump()

        await emit_event(
            ServerSentEvent(
                event="status",
                data=SSEStatusEvent(
                    task_run_id=task_run_id,
                    session_id=session_id,
                    stage="calling_tool",
                    step=step,
                ).model_dump(),
            )
        )
        await emit_event(
            ServerSentEvent(
                event="tool_start",
                data=SSEToolStartEvent(
                    tool_name=tool_name,
                    risk_tier=spec.risk_tier,
                    args=args_dict,
                ).model_dump(),
            )
        )

        # Centralized backend permission enforcement (Emergency Stop -> Disable All ->
        # Always Reject -> Ask Me -> Always Allow w/ sensitive & unattended safeguards).
        decision = await self.permission_manager.evaluate(
            owner_id=owner_id,
            tool_name=tool_name,
            server_name=spec.server_name,
            risk_tier=spec.risk_tier,
            args=args_dict,
            unattended=unattended,
        )
        if decision.action == "reject":
            msg = f"Permission denied for '{tool_name}': {decision.reason}"
            await self.db.log_tool_audit(
                task_run_id=task_run_id,
                tool_name=tool_name,
                risk_tier=spec.risk_tier,
                args_json=json.dumps(args_dict, ensure_ascii=False),
                approval_status="rejected",
                output_preview=msg,
                duration_ms=0,
            )
            await emit_event(
                ServerSentEvent(
                    event="tool_result",
                    data=SSEToolResultEvent(
                        tool_name=tool_name,
                        ok=False,
                        output_preview=msg[:300],
                        duration_ms=0,
                    ).model_dump(),
                )
            )
            return msg, True

        needs_approval = decision.action == "ask"
        audit_id: str | None = None
        exec_args = args_dict

        if needs_approval:
            await emit_event(
                ServerSentEvent(
                    event="status",
                    data=SSEStatusEvent(
                        task_run_id=task_run_id,
                        session_id=session_id,
                        stage="waiting_approval",
                        step=step,
                    ).model_dump(),
                )
            )
            await self.db.update_task_run(
                task_run_id,
                status="waiting_approval",
                step_count=step,
            )

            async def _on_created(payload: dict[str, Any]) -> None:
                await emit_event(
                    ServerSentEvent(
                        event="approval_required",
                        data=SSEApprovalRequiredEvent(**payload).model_dump(),
                    )
                )

            def _validate_modified(candidate: dict[str, Any]) -> dict[str, Any]:
                validated_mod = spec.args_model.model_validate(candidate).model_dump()
                if (
                    self._tool_to_server.get(tool_name) == "workspace_fs"
                    and "path" in validated_mod
                ):
                    resolve_safe_path(str(validated_mod["path"]), self.settings.workspace_root)
                elif self._tool_to_server.get(tool_name) == "pc_control":
                    for key in ("path", "src", "dst", "root", "cwd"):
                        if key in validated_mod and validated_mod[key]:
                            resolve_allowed_path(
                                str(validated_mod[key]),
                                self.settings.resolved_allowed_roots,
                                default_root=self.settings.workspace_root,
                            )
                return validated_mod

            outcome = await self.approval_manager.request_approval(
                task_run_id=task_run_id,
                session_id=session_id,
                tool_name=tool_name,
                risk_tier=spec.risk_tier,
                args=args_dict,
                timeout_seconds=self.settings.approval_timeout_seconds,
                validator=_validate_modified,
                on_created=_on_created,
                owner_id=owner_id,
                extra_meta={
                    "description": spec.description[:240],
                    "category": decision.category,
                    "server_name": spec.server_name,
                    "target_resource": decision.target_resource,
                    "consequences": decision.consequences,
                    "current_mode": decision.effective_mode,
                    "sensitive_safeguard": decision.sensitive_safeguard,
                },
            )
            audit_id = outcome.approval_id
            await self.db.update_task_run(task_run_id, status="running", step_count=step)

            if not outcome.approved:
                msg = f"Tool '{tool_name}' was {outcome.status} and did not execute."
                await emit_event(
                    ServerSentEvent(
                        event="tool_result",
                        data=SSEToolResultEvent(
                            tool_name=tool_name,
                            ok=False,
                            output_preview=msg,
                            duration_ms=0,
                        ).model_dump(),
                    )
                )
                return msg, False

            exec_args = outcome.args

        server_name = self._tool_to_server[tool_name]
        worker = self._workers[server_name]
        t0 = time.monotonic()
        try:
            raw_output, is_error = await worker.call_tool(tool_name, exec_args)
        except Exception as exc:
            duration_ms = int((time.monotonic() - t0) * 1000)
            if not isinstance(exc, TimeoutError):
                worker.status = "error"
                worker.error = str(exc)
                for t_name, s_name in self._tool_to_server.items():
                    if s_name == server_name and t_name in self._tools:
                        self._tools[t_name].available = False
            err_msg = f"MCP server '{server_name}' failed: {exc}"
            if audit_id:
                await self.db.update_tool_audit(
                    audit_id,
                    approval_status="approved",
                    output_preview=err_msg,
                    duration_ms=duration_ms,
                )
            else:
                await self.db.log_tool_audit(
                    task_run_id=task_run_id,
                    tool_name=tool_name,
                    risk_tier=spec.risk_tier,
                    args_json=json.dumps(exec_args, ensure_ascii=False),
                    approval_status="auto",
                    output_preview=err_msg,
                    duration_ms=duration_ms,
                )
            await emit_event(
                ServerSentEvent(
                    event="tool_result",
                    data=SSEToolResultEvent(
                        tool_name=tool_name,
                        ok=False,
                        output_preview=err_msg[:300],
                        duration_ms=duration_ms,
                    ).model_dump(),
                )
            )
            if audit_id:
                await self._notify_approval_finished(
                    owner_id=owner_id,
                    approval_id=audit_id,
                    tool_name=tool_name,
                    task_run_id=task_run_id,
                    session_id=session_id,
                    ok=False,
                    preview=err_msg,
                )
            return err_msg, True

        duration_ms = int((time.monotonic() - t0) * 1000)
        cap = self.settings.max_tool_output_chars
        bounded = raw_output[:cap] + "\n...[truncated]" if len(raw_output) > cap else raw_output

        if audit_id:
            await self.db.update_tool_audit(
                audit_id,
                approval_status="modified"
                if exec_args != args_dict
                else "approved",
                output_preview=bounded,
                duration_ms=duration_ms,
            )
        else:
            await self.db.log_tool_audit(
                task_run_id=task_run_id,
                tool_name=tool_name,
                risk_tier=spec.risk_tier,
                args_json=json.dumps(exec_args, ensure_ascii=False),
                approval_status="auto",
                output_preview=bounded,
                duration_ms=duration_ms,
            )

        await emit_event(
            ServerSentEvent(
                event="tool_result",
                data=SSEToolResultEvent(
                    tool_name=tool_name,
                    ok=not is_error,
                    output_preview=bounded[:300],
                    duration_ms=duration_ms,
                ).model_dump(),
            )
        )
        if audit_id:
            await self._notify_approval_finished(
                owner_id=owner_id,
                approval_id=audit_id,
                tool_name=tool_name,
                task_run_id=task_run_id,
                session_id=session_id,
                ok=not is_error,
                preview=bounded,
            )
        return bounded, is_error

    async def _notify_approval_finished(
        self,
        *,
        owner_id: str,
        approval_id: str,
        tool_name: str,
        task_run_id: str,
        session_id: str,
        ok: bool,
        preview: str,
    ) -> None:
        """Emit approved-task completion notification without affecting execution."""
        notifications = getattr(self.approval_manager, "notifications", None)
        if notifications is None:
            return
        try:
            await notifications.notify_approval_completed(
                owner_id=owner_id,
                approval_id=approval_id,
                tool_name=tool_name,
                task_run_id=task_run_id,
                session_id=session_id,
                ok=ok,
                preview=preview,
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            pass

    async def close(self) -> None:
        """Close all MCP server workers cleanly."""
        await asyncio.gather(*(w.close() for w in self._workers.values()), return_exceptions=True)
        self._workers.clear()
