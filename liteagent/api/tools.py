"""Protected /api/v1/tools endpoints for runtime MCP tool hot-toggling."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status

from liteagent.schemas import ToolResponse, ToolToggleRequest
from liteagent.security import verify_bearer_token

router = APIRouter(
    prefix="/api/v1",
    tags=["tools"],
    dependencies=[Depends(verify_bearer_token)],
)


@router.get("/tools", response_model=list[ToolResponse])
async def list_tools(request: Request) -> list[ToolResponse]:
    """List discovered MCP tools with risk tiers and live availability."""
    return [
        ToolResponse(
            name=t.name,
            description=t.description,
            risk_tier=t.risk_tier,
            server_name=t.server_name,
            enabled=t.enabled,
            available=t.available,
        )
        for t in request.app.state.mcp_client.list_tools()
    ]


@router.patch("/tools", response_model=ToolResponse)
async def toggle_tool(body: ToolToggleRequest, request: Request) -> ToolResponse:
    """Enable or disable an MCP tool at runtime without restarting FastAPI."""
    updated = await request.app.state.mcp_client.set_tool_enabled(body.name, body.enabled)
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Tool '{body.name}' not found.",
        )
    return ToolResponse(
        name=updated.name,
        description=updated.description,
        risk_tier=updated.risk_tier,
        server_name=updated.server_name,
        enabled=updated.enabled,
        available=updated.available,
    )
