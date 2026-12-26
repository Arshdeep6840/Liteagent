"""Protected /api/v1/approvals endpoints for HITL decisions & active operations."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status

from liteagent.schemas import ApprovalDecisionRequest, ApprovalDecisionResponse
from liteagent.security import AuthPrincipal, get_current_principal, verify_bearer_token

router = APIRouter(
    prefix="/api/v1",
    tags=["approvals"],
    dependencies=[Depends(verify_bearer_token)],
)


@router.get("/approvals/pending")
async def list_pending_approvals(request: Request) -> dict[str, Any]:
    """List currently active tool operations paused for approval."""
    manager = request.app.state.approval_manager
    return {"items": manager.list_pending()}


@router.post("/approvals/{approval_id}", response_model=ApprovalDecisionResponse)
async def decide_approval(
    approval_id: str,
    body: ApprovalDecisionRequest,
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> ApprovalDecisionResponse:
    """Approve, edit & approve, or reject a paused tool invocation.

    Optionally persists `remember_mode` for this caller's isolated permission profile.
    """
    manager = request.app.state.approval_manager
    try:
        result = await manager.resolve(
            approval_id=approval_id,
            decision=body.decision,
            modified_args=body.modified_args,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Invalid modified_args: {exc}",
        ) from exc

    if result is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Approval '{approval_id}' not found or already resolved.",
        )

    if body.remember_mode is not None:
        pm = getattr(request.app.state, "permission_manager", None) or getattr(
            request.app.state.mcp_client, "permission_manager", None
        )
        if pm is not None:
            await pm.set_tool_permission(
                principal.user_id,
                str(result["tool_name"]),
                body.remember_mode,
            )

    return ApprovalDecisionResponse(**result)
