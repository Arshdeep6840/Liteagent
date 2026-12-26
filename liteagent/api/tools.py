"""Protected /api/v1/tools endpoints for runtime MCP tool & server hot-toggling."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status

from liteagent.schemas import ToolResponse, ToolToggleRequest
from liteagent.security import verify_bearer_token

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
        server_name=t.server_name,
        enabled=t.enabled,
        available=t.available,
        healthy=t.available,
    )


@router.get("/tools", response_model=list[ToolResponse])
async def list_tools(request: Request) -> list[ToolResponse]:
    """List discovered MCP tools with risk tiers and live availability."""
    return [_to_tool_response(t) for t in request.app.state.mcp_client.list_tools()]


@router.patch("/tools")
async def toggle_tool(body: ToolToggleRequest, request: Request) -> Any:
    """Enable or disable an MCP tool or server at runtime without restarting FastAPI."""
    mcp_client = request.app.state.mcp_client
    target_tool = body.name or body.tool_name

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
