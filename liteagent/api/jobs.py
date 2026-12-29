"""Protected /api/v1/jobs CRUD and manual trigger endpoints."""

from __future__ import annotations

from typing import Annotated

from apscheduler.triggers.cron import CronTrigger
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field, field_validator

from liteagent.security import AuthPrincipal, get_current_principal, verify_bearer_token


def _validate_cron(expr: str) -> str:
    try:
        CronTrigger.from_crontab(expr.strip())
    except Exception as exc:
        raise ValueError(f"Invalid cron expression '{expr}': {exc}") from exc
    return expr.strip()


class JobCreateRequest(BaseModel):
    """POST /api/v1/jobs payload."""

    name: str = Field(min_length=1, max_length=120)
    cron_expr: str = Field(min_length=5, max_length=64)
    prompt: str = Field(min_length=1, max_length=16_000)
    session_id: str | None = None

    @field_validator("cron_expr")
    @classmethod
    def check_cron(cls, value: str) -> str:
        """Reject malformed cron expressions with 422."""
        return _validate_cron(value)


class JobUpdateRequest(BaseModel):
    """PATCH /api/v1/jobs/{job_id} payload."""

    name: str | None = Field(default=None, min_length=1, max_length=120)
    cron_expr: str | None = Field(default=None, min_length=5, max_length=64)
    prompt: str | None = Field(default=None, min_length=1, max_length=16_000)
    enabled: bool | None = None

    @field_validator("cron_expr")
    @classmethod
    def check_cron(cls, value: str | None) -> str | None:
        """Reject malformed cron expressions with 422."""
        return _validate_cron(value) if value is not None else None


class JobResponse(BaseModel):
    """Scheduled job metadata response."""

    id: str
    name: str
    cron_expr: str
    prompt: str
    session_id: str | None = None
    max_tier_auto: int = 0
    enabled: bool
    last_run_at: str | None = None
    last_status: str | None = None
    next_run_at: str | None = None
    created_at: str


class JobRunTriggerResponse(BaseModel):
    """POST /api/v1/jobs/{job_id}/run response."""

    job_id: str
    task_run_id: str
    status: str = "triggered"


router = APIRouter(
    prefix="/api/v1",
    tags=["jobs"],
    dependencies=[Depends(verify_bearer_token)],
)


def _to_job_response(job: dict[str, object], request: Request) -> JobResponse:
    scheduler = request.app.state.scheduler
    return JobResponse(
        id=str(job["id"]),
        name=str(job["name"]),
        cron_expr=str(job["cron_expr"]),
        prompt=str(job["prompt"]),
        session_id=str(job["session_id"]) if job.get("session_id") else None,
        max_tier_auto=int(job.get("max_tier_auto", 0)),  # type: ignore[arg-type]
        enabled=bool(job.get("enabled", 1)),
        last_run_at=str(job["last_run_at"]) if job.get("last_run_at") else None,
        last_status=str(job["last_status"]) if job.get("last_status") else None,
        next_run_at=scheduler.get_next_run_at(str(job["id"])),
        created_at=str(job["created_at"]),
    )


@router.get("/jobs", response_model=list[JobResponse])
async def list_jobs(
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> list[JobResponse]:
    """List the caller's persisted scheduled jobs with last/next run metadata."""
    rows = await request.app.state.db.list_scheduled_jobs(owner_id=principal.user_id)
    return [_to_job_response(r, request) for r in rows]


@router.post("/jobs", response_model=JobResponse, status_code=status.HTTP_201_CREATED)
async def create_job(
    body: JobCreateRequest,
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> JobResponse:
    """Create and schedule a new caller-owned cron job (max_tier_auto=0 enforced)."""
    if body.session_id:
        owned = await request.app.state.db.get_session(
            body.session_id, owner_id=principal.user_id
        )
        if owned is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Session '{body.session_id}' not found.",
            )
    job = await request.app.state.scheduler.add_job(
        name=body.name,
        cron_expr=body.cron_expr,
        prompt=body.prompt,
        session_id=body.session_id,
        owner_id=principal.user_id,
    )
    return _to_job_response(job, request)


@router.patch("/jobs/{job_id}", response_model=JobResponse)
async def update_job(
    job_id: str,
    body: JobUpdateRequest,
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> JobResponse:
    """Update a caller-owned scheduled job's settings or enabled state live."""
    updated = await request.app.state.scheduler.update_job(
        job_id,
        name=body.name,
        cron_expr=body.cron_expr,
        prompt=body.prompt,
        enabled=body.enabled,
        owner_id=principal.user_id,
    )
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Scheduled job '{job_id}' not found.",
        )
    return _to_job_response(updated, request)


@router.delete("/jobs/{job_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_job(
    job_id: str,
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> Response:
    """Unschedule and delete a caller-owned scheduled job."""
    deleted = await request.app.state.scheduler.delete_job(
        job_id, owner_id=principal.user_id
    )
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Scheduled job '{job_id}' not found.",
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/jobs/{job_id}/run",
    response_model=JobRunTriggerResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def trigger_job(
    job_id: str,
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> JobRunTriggerResponse:
    """Trigger a caller-owned scheduled job immediately in unattended=True mode."""
    task_run_id = await request.app.state.scheduler.trigger_job_now(
        job_id, owner_id=principal.user_id
    )
    if task_run_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Scheduled job '{job_id}' not found.",
        )
    return JobRunTriggerResponse(job_id=job_id, task_run_id=task_run_id)
