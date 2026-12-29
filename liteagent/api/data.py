"""Protected REST endpoints for synced tasks, reminders, preferences, and tool executions."""

from __future__ import annotations

import json
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field

from liteagent.security import AuthPrincipal, get_current_principal

router = APIRouter(
    prefix="/api/v1",
    tags=["data"],
)


class TaskCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=240)
    details: str = Field(default="", max_length=4000)
    priority: int = Field(default=2, ge=1, le=3)
    due_at: str | None = Field(default=None, max_length=64)
    session_id: str | None = Field(default=None, max_length=120)
    device_id: str = Field(default="server", max_length=120)


class TaskUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=240)
    details: str | None = Field(default=None, max_length=4000)
    status: Literal["pending", "in_progress", "completed", "cancelled"] | None = None
    priority: int | None = Field(default=None, ge=1, le=3)
    due_at: str | None = Field(default=None, max_length=64)
    device_id: str | None = Field(default=None, max_length=120)


class ReminderCreateRequest(BaseModel):
    text: str = Field(min_length=1, max_length=1000)
    remind_at: str = Field(min_length=1, max_length=64)
    task_id: str | None = Field(default=None, max_length=120)
    device_id: str = Field(default="server", max_length=120)


class ReminderUpdateRequest(BaseModel):
    text: str | None = Field(default=None, min_length=1, max_length=1000)
    remind_at: str | None = Field(default=None, min_length=1, max_length=64)
    status: Literal["scheduled", "fired", "dismissed", "cancelled"] | None = None


class PreferenceSetRequest(BaseModel):
    value: Any
    device_id: str = Field(default="server", max_length=120)


# ---------------------------------------------------------------------------
# Tasks
# ---------------------------------------------------------------------------


@router.get("/tasks")
async def list_tasks(
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    include_completed: bool = True,
    limit: int = Query(default=200, ge=1, le=500),
) -> dict[str, Any]:
    rows = await request.app.state.db.list_tasks(
        principal.user_id,
        status=status_filter,
        include_completed=include_completed,
        limit=limit,
    )
    return {"tasks": rows, "count": len(rows)}


@router.post("/tasks", status_code=status.HTTP_201_CREATED)
async def create_task(
    body: TaskCreateRequest,
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> dict[str, Any]:
    row = await request.app.state.db.create_task(
        title=body.title,
        details=body.details,
        priority=body.priority,
        due_at=body.due_at,
        session_id=body.session_id,
        owner_id=principal.user_id,
        device_id=body.device_id,
    )
    return row


@router.patch("/tasks/{task_id}")
async def update_task(
    task_id: str,
    body: TaskUpdateRequest,
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> dict[str, Any]:
    row = await request.app.state.db.update_task(
        task_id,
        owner_id=principal.user_id,
        **body.model_dump(exclude_none=True),
    )
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found.")
    return row


@router.delete("/tasks/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_task(
    task_id: str,
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> None:
    if not await request.app.state.db.delete_task(task_id, owner_id=principal.user_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found.")


# ---------------------------------------------------------------------------
# Reminders
# ---------------------------------------------------------------------------


@router.get("/reminders")
async def list_reminders(
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    limit: int = Query(default=200, ge=1, le=500),
) -> dict[str, Any]:
    rows = await request.app.state.db.list_reminders(
        principal.user_id, status=status_filter, limit=limit
    )
    return {"reminders": rows, "count": len(rows)}


@router.post("/reminders", status_code=status.HTTP_201_CREATED)
async def create_reminder(
    body: ReminderCreateRequest,
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> dict[str, Any]:
    return await request.app.state.db.create_reminder(
        text=body.text,
        remind_at=body.remind_at,
        task_id=body.task_id,
        owner_id=principal.user_id,
        device_id=body.device_id,
    )


@router.patch("/reminders/{reminder_id}")
async def update_reminder(
    reminder_id: str,
    body: ReminderUpdateRequest,
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> dict[str, Any]:
    row = await request.app.state.db.update_reminder(
        reminder_id,
        owner_id=principal.user_id,
        **body.model_dump(exclude_none=True),
    )
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Reminder not found.")
    return row


@router.delete("/reminders/{reminder_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_reminder(
    reminder_id: str,
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> None:
    if not await request.app.state.db.delete_reminder(reminder_id, owner_id=principal.user_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Reminder not found.")


# ---------------------------------------------------------------------------
# Preferences
# ---------------------------------------------------------------------------


@router.get("/preferences")
async def list_preferences(
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> dict[str, Any]:
    rows = await request.app.state.db.list_preferences(principal.user_id)
    values = {}
    for row in rows:
        try:
            values[row["key"]] = json.loads(row["value_json"])
        except ValueError:
            values[row["key"]] = row["value_json"]
    return {"preferences": values, "rows": rows}


@router.put("/preferences/{key}")
async def set_preference(
    key: str,
    body: PreferenceSetRequest,
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> dict[str, Any]:
    row = await request.app.state.db.set_preference(
        principal.user_id,
        key,
        json.dumps(body.value),
        device_id=body.device_id,
    )
    return {"key": key, "value": body.value, "version": int(row["version"])}


@router.delete("/preferences/{key}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_preference(
    key: str,
    request: Request,
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> None:
    if not await request.app.state.db.delete_preference(principal.user_id, key):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Preference not found.")
