"""Protected provider registry + desktop delegation decision endpoints."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from liteagent.config import Settings, get_settings
from liteagent.providers.registry import AIProviderRegistry
from liteagent.security import verify_bearer_token

router = APIRouter(
    prefix="/api/v1",
    tags=["providers"],
    dependencies=[Depends(verify_bearer_token)],
)


def _registry(request: Request, settings: Settings) -> AIProviderRegistry:
    reg = getattr(request.app.state, "provider_registry", None)
    if isinstance(reg, AIProviderRegistry):
        return reg
    reg = AIProviderRegistry(settings)
    request.app.state.provider_registry = reg
    return reg


class DelegationRequest(BaseModel):
    """Ask whether a task should stay on-device or delegate to desktop Hub."""

    prompt: str = Field(min_length=1, max_length=100_000)
    active_provider_id: str = Field(default="android-local", max_length=64)
    hub_available: bool = True


@router.get("/providers")
async def list_providers(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    """List all AI providers (Ollama desktop + Android local) with health/capabilities."""
    registry = _registry(request, settings)
    providers = await registry.describe_all()
    return {
        "default_provider_id": "ollama-local",
        "android_model": settings.android_model,
        "providers": providers,
    }


@router.post("/providers/delegate")
async def decide_delegation(
    body: DelegationRequest,
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    """Return deterministic local-vs-desktop delegation decision for small models."""
    registry = _registry(request, settings)
    decision = registry.should_delegate_to_desktop(
        body.prompt,
        active_provider_id=body.active_provider_id,
        hub_available=body.hub_available,
    )
    return {
        "provider_id": decision.provider_id,
        "model": decision.model,
        "delegated": decision.delegated,
        "reason": decision.reason,
    }
