"""Protected /api/v1/memory GET/POST/PATCH/DELETE endpoints."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field

from liteagent.security import verify_bearer_token

MemoryCategoryLiteral = Literal["preference", "profile", "project", "constraint", "fact"]


class MemoryCreateRequest(BaseModel):
    """POST /api/v1/memory payload."""

    category: MemoryCategoryLiteral = "preference"
    content: str = Field(min_length=3, max_length=500)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    source_session_id: str | None = None


class MemoryUpdateRequest(BaseModel):
    """PATCH /api/v1/memory/{id} payload."""

    category: MemoryCategoryLiteral | None = None
    content: str | None = Field(default=None, min_length=3, max_length=500)
    is_active: bool | None = None


class MemoryResponse(BaseModel):
    """Long-term user memory response."""

    id: int
    category: MemoryCategoryLiteral
    content: str
    source_session_id: str | None = None
    confidence: float
    is_active: bool
    created_at: str
    updated_at: str
    deduplicated: bool = False
    similarity: float | None = None


router = APIRouter(
    prefix="/api/v1",
    tags=["memory"],
    dependencies=[Depends(verify_bearer_token)],
)


@router.get("/memory", response_model=list[MemoryResponse])
async def list_memories(
    request: Request,
    category: Annotated[str | None, Query()] = None,
    active_only: Annotated[bool, Query()] = True,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[MemoryResponse]:
    """List editable long-term user memories."""
    rows = await request.app.state.memory_store.list_memories(
        category=category,
        active_only=active_only,
        limit=limit,
    )
    return [MemoryResponse(**r) for r in rows]


@router.post("/memory", response_model=MemoryResponse, status_code=status.HTTP_201_CREATED)
async def create_memory(body: MemoryCreateRequest, request: Request) -> MemoryResponse:
    """Validate, embed, deduplicate (0.88), and store a user memory."""
    try:
        row = await request.app.state.memory_store.add_memory(
            category=body.category,
            content=body.content,
            source_session_id=body.source_session_id,
            confidence=body.confidence,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return MemoryResponse(**row)


@router.patch("/memory/{memory_id}", response_model=MemoryResponse)
async def update_memory(
    memory_id: int,
    body: MemoryUpdateRequest,
    request: Request,
) -> MemoryResponse:
    """Edit an existing memory and re-embed if content changed."""
    try:
        updated = await request.app.state.memory_store.update_memory(
            memory_id,
            category=body.category,
            content=body.content,
            is_active=body.is_active,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Memory '{memory_id}' not found.",
        )
    return MemoryResponse(**updated)


@router.delete("/memory/{memory_id}")
async def delete_memory(memory_id: int, request: Request) -> dict[str, object]:
    """Delete a memory and cascade-remove its vector embedding."""
    deleted = await request.app.state.memory_store.delete_memory(memory_id)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Memory '{memory_id}' not found.",
        )
    return {"id": memory_id, "deleted": True}
