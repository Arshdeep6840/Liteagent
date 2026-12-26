"""Protected /api/v1/models endpoint listing configured & locally available models."""

from __future__ import annotations

from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, Request

from liteagent.config import Settings, get_settings
from liteagent.perf import TTLCache
from liteagent.security import verify_bearer_token

router = APIRouter(
    prefix="/api/v1",
    tags=["models"],
    dependencies=[Depends(verify_bearer_token)],
)

_MODELS_CACHE: TTLCache[list[dict[str, Any]]] = TTLCache(ttl_seconds=10.0, max_items=4)


def _infer_capabilities(model_id: str, settings: Settings) -> list[str]:
    low = model_id.lower()
    caps: list[str] = []
    if "embed" in low:
        return ["embedding"]
    caps.append("chat")
    if "vl" in low or "vision" in low or "llava" in low or model_id == settings.vision_model:
        if "vl" in low or "vision" in low or "llava" in low:
            caps.append("vision")
    if any(k in low for k in ("qwen", "llama", "mistral", "gemma", "deepseek", "phi", "gpt")):
        caps.append("tools")
    if model_id == settings.fast_model:
        caps.append("fast")
    if settings.heavy_model and model_id == settings.heavy_model:
        caps.append("heavy")
    if "code" in low or "coder" in low:
        caps.append("code")
    if settings.disable_thinking and "qwen3" in low:
        caps.append("low-latency")
    return list(dict.fromkeys(caps))


async def _fetch_live_models(
    base_url: str,
    client: httpx.AsyncClient | None = None,
) -> tuple[bool, set[str]]:
    url = f"{base_url.rstrip('/')}/models"
    try:
        if client is not None:
            resp = await client.get(url)
        else:
            async with httpx.AsyncClient(timeout=1.8) as tmp:
                resp = await tmp.get(url)
        if resp.status_code >= 400:
            return False, set()
        payload = resp.json()
        data = payload.get("data") if isinstance(payload, dict) else []
        ids = {
            str(item.get("id"))
            for item in (data or [])
            if isinstance(item, dict) and item.get("id")
        }
        return True, ids
    except (httpx.HTTPError, OSError, ValueError):
        return False, set()


@router.get("/models")
async def list_models(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    """List configured and live local LLM models with availability and capabilities."""
    cache_key = f"{settings.llm_base_url}|{settings.model}"
    found, cached = _MODELS_CACHE.get(cache_key)
    if found and cached is not None:
        return {
            "default_model": settings.model,
            "routing_enabled": settings.routing_enabled,
            "models": cached,
        }

    http_client = getattr(request.app.state, "http_client", None)
    reachable, live_ids = await _fetch_live_models(settings.llm_base_url, client=http_client)

    base_low = settings.llm_base_url.lower()
    provider = "ollama" if "11434" in base_low or "ollama" in base_low else "local-openai"
    configured_order = [
        settings.model,
        settings.fast_model,
        *([] if not settings.heavy_model else [settings.heavy_model]),
        settings.vision_model,
    ]
    seen: set[str] = set()
    ordered_ids: list[str] = []
    for mid in [*configured_order, *sorted(live_ids)]:
        if mid and mid not in seen:
            seen.add(mid)
            ordered_ids.append(mid)

    models: list[dict[str, Any]] = []
    for mid in ordered_ids:
        caps = _infer_capabilities(mid, settings)
        is_embed = caps == ["embedding"]
        available = mid in live_ids if reachable else False
        models.append(
            {
                "id": mid,
                "name": mid,
                "provider": provider,
                "available": available,
                "is_default": mid == settings.model,
                "selectable": not is_embed,
                "capabilities": caps,
            }
        )

    _MODELS_CACHE.set(cache_key, models)
    return {
        "default_model": settings.model,
        "routing_enabled": settings.routing_enabled,
        "provider_reachable": reachable,
        "models": models,
    }
