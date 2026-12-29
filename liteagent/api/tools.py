"""Protected /api/v1/tools endpoints for MCP/built-in tools, registry, and execution."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field

from liteagent.schemas import ToolResponse, ToolToggleRequest
from liteagent.security import AuthPrincipal, get_current_principal, verify_bearer_token
from liteagent.tools.registry import ToolRegistry

router = APIRouter(
    prefix="/api/v1",
    tags=["tools"],
    dependencies=[Depends(verify_bearer_token)],
)


def _to_tool_response(t: Any) -> ToolResponse:
    return ToolResponse(
        name=t.name,
        tool_name=t.name,
        description=t.description,
        risk_tier=t.risk_tier,
        server_name=getattr(t, "server_name", "builtin"),
        enabled=t.enabled,
        available=t.available,
        healthy=t.available,
        source=getattr(t, "source", "mcp"),
    )


def _builtin_to_tool_response(t: Any) -> ToolResponse:
    return ToolResponse(
        name=t.name,
        tool_name=t.name,
        description=t.description,
        risk_tier=t.risk_tier,
        server_name="builtin",
        enabled=t.enabled,
        available=t.available,
        healthy=True,
        source=t.source,
        input_schema=t.json_schema(),
    )


def _registry(request: Request) -> ToolRegistry | None:
    registry = getattr(request.app.state, "tool_registry", None)
    return registry if isinstance(registry, ToolRegistry) else None


@router.get("/tools", response_model=list[ToolResponse])
async def list_tools(request: Request) -> list[ToolResponse]:
    """List discovered MCP tools plus model-independent built-in tools."""
    out = [_to_tool_response(t) for t in request.app.state.mcp_client.list_tools()]
    registry = _registry(request)
    if registry is not None:
        mcp_names = {t.name for t in request.app.state.mcp_client.list_tools()}
        out.extend(
            _builtin_to_tool_response(t) for t in registry.list_tools() if t.name not in mcp_names
        )
    return out


@router.patch("/tools")
async def toggle_tool(body: ToolToggleRequest, request: Request) -> Any:
    """Enable or disable an MCP tool/server or built-in tool at runtime."""
    mcp_client = request.app.state.mcp_client
    target_tool = body.name or body.tool_name
    registry = _registry(request)

    if target_tool is not None and registry is not None and registry.get(target_tool) is not None:
        if body.server_name and body.server_name != "builtin":
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"MCP server '{body.server_name}' not found.",
            )
        updated = registry.set_enabled(target_tool, body.enabled)
        await request.app.state.db.set_registered_tool_enabled(target_tool, body.enabled)
        assert updated is not None
        return _builtin_to_tool_response(updated)

    if body.server_name and not target_tool:
        updated_tools = await mcp_client.set_server_enabled(body.server_name, body.enabled)
        if not updated_tools:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"MCP server '{body.server_name}' not found.",
            )
        from liteagent.admin_events import publish_admin_event

        publish_admin_event(
            "tool_changed",
            {"server_name": body.server_name, "enabled": body.enabled},
        )
        return {
            "server_name": body.server_name,
            "enabled": body.enabled,
            "tools": [_to_tool_response(t) for t in updated_tools],
        }

    assert target_tool is not None
    updated = await mcp_client.set_tool_enabled(target_tool, body.enabled)
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Tool '{target_tool}' not found.",
        )
    from liteagent.admin_events import publish_admin_event

    publish_admin_event("tool_changed", {"tool_name": target_tool, "enabled": body.enabled})
    return _to_tool_response(updated)


@router.get("/tools/registry")
async def tool_registry(request: Request) -> dict[str, Any]:
    """Return strict JSON schemas, risk tiers, and enable state for all registered tools."""
    registry = _registry(request)
    if registry is None:
        return {"tools": []}
    return {
        "tools": [
            {
                "name": t.name,
                "description": t.description,
                "input_schema": t.json_schema(),
                "risk_tier": t.risk_tier,
                "source": t.source,
                "enabled": t.enabled,
                "available": t.available,
            }
            for t in registry.list_tools()
        ]
    }


class ToolExecuteRequest(BaseModel):
    """Direct authenticated execution request through the central policy gate."""

    tool_name: str = Field(min_length=1, max_length=120)
    args: dict[str, Any] = Field(default_factory=dict)
    session_id: str | None = Field(default=None, max_length=120)
    task_run_id: str | None = Field(default=None, max_length=120)
    idempotency_key: str | None = Field(default=None, max_length=128)
    device_id: str = Field(default="server", max_length=120)
    step: int = Field(default=1, ge=1, le=100)


@router.post("/tools/execute")
async def execute_tool(
    body: ToolExecuteRequest,
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> dict[str, Any]:
    """Execute a registered built-in tool through strict validation + HITL policy."""
    service = getattr(request.app.state, "tool_execution_service", None)
    if service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Tool execution service is unavailable.",
        )
    if body.session_id is not None:
        session = await request.app.state.db.get_session(
            body.session_id, owner_id=principal.user_id
        )
        if session is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Session '{body.session_id}' not found.",
            )
    result = await service.execute(
        tool_name=body.tool_name,
        raw_args=body.args,
        owner_id=principal.user_id,
        session_id=body.session_id,
        task_run_id=body.task_run_id,
        step=body.step,
        idempotency_key=body.idempotency_key,
        device_id=body.device_id,
    )
    return result.to_dict()


@router.get("/tool-executions")
async def list_tool_executions(
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
    session_id: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=100, ge=1, le=500),
) -> dict[str, Any]:
    """List persisted, model-independent tool execution records for the caller."""
    rows = await request.app.state.db.list_tool_executions(
        principal.user_id, session_id=session_id, limit=limit
    )
    return {"executions": rows, "count": len(rows)}
