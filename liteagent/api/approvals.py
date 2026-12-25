"""Protected /api/v1/approvals/{approval_id} HITL decision endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status

from liteagent.schemas import ApprovalDecisionRequest, ApprovalDecisionResponse
from liteagent.security import verify_bearer_token

router = APIRouter(
    prefix="/api/v1",
    tags=["approvals"],
    dependencies=[Depends(verify_bearer_token)],
)


@router.post("/approvals/{approval_id}", response_model=ApprovalDecisionResponse)
async def decide_approval(
    approval_id: str,
    body: ApprovalDecisionRequest,
    request: Request,
) -> ApprovalDecisionResponse:
    """Approve, edit & approve, or reject a paused Tier 1/2 tool invocation."""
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
    return ApprovalDecisionResponse(**result)
