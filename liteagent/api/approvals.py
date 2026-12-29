"""Protected /api/v1/approvals endpoints for HITL decisions & active operations."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status

from liteagent.agent.approvals import ApprovalExpiredError, ApprovalReplayError
from liteagent.schemas import ApprovalDecisionRequest, ApprovalDecisionResponse
from liteagent.security import AuthPrincipal, get_current_principal, verify_bearer_token

router = APIRouter(
    prefix="/api/v1",
    tags=["approvals"],
    dependencies=[Depends(verify_bearer_token)],
)


@router.get("/approvals/pending")
async def list_pending_approvals(
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> dict[str, Any]:
    """List caller-owned tool operations currently paused for approval."""
    manager = request.app.state.approval_manager
    return {"items": manager.list_pending(owner_id=principal.user_id)}


@router.post("/approvals/{approval_id}", response_model=ApprovalDecisionResponse)
async def decide_approval(
    approval_id: str,
    body: ApprovalDecisionRequest,
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> ApprovalDecisionResponse:
    """Approve, edit & approve, or reject a caller-owned paused tool invocation.

    Owner checks, single-use decision persistence, optional nonce replay protection,
    and expiry enforcement prevent cross-user tampering and duplicate/replayed decisions.
    """
    manager = request.app.state.approval_manager
    db = request.app.state.db
    try:
        result = await manager.resolve(
            approval_id=approval_id,
            decision=body.decision,
            modified_args=body.modified_args,
            owner_id=principal.user_id,
            decision_nonce=body.nonce,
        )
    except ApprovalReplayError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except ApprovalExpiredError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Invalid modified_args: {exc}",
        ) from exc
    except PermissionError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Invalid modified_args: {exc}",
        ) from exc

    if result is None:
        row = await db.get_approval(approval_id)
        if row is not None and str(row.get("owner_id") or "") == principal.user_id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Approval '{approval_id}' is no longer pending or was already resolved.",
            )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Approval '{approval_id}' not found.",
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
