"""Protected /api/v1/models endpoint listing configured & locally available models."""

from __future__ import annotations

import asyncio
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, Request

from liteagent.config import Settings, get_settings
from liteagent.perf import TTLCache
from liteagent.security import decrypt_secret, provider_auth_headers, verify_bearer_token

router = APIRouter(
    prefix="/api/v1",
    tags=["models"],
    dependencies=[Depends(verify_bearer_token)],
)

_MODELS_CACHE: TTLCache[dict[str, Any]] = TTLCache(ttl_seconds=10.0, max_items=4)
_MODEL_PROVIDER_ROUTES: dict[str, str] = {}


def invalidate_models_cache() -> None:
    """Clear cached /api/v1/models list and discovered model-to-provider routes."""
    _MODELS_CACHE.clear()
    _MODEL_PROVIDER_ROUTES.clear()


def resolve_cached_model_provider_id(model_id: str) -> str | None:
    """Return cached owning provider_configurations.id for a discovered model ID."""
    return _MODEL_PROVIDER_ROUTES.get(model_id)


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
    headers: dict[str, str] | None = None,
) -> tuple[bool, set[str]]:
    url = f"{base_url.rstrip('/')}/models"
    try:
        if client is not None:
            resp = await client.get(url, headers=headers)
        else:
            async with httpx.AsyncClient(timeout=1.8) as tmp:
                resp = await tmp.get(url, headers=headers)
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
    """List configured and live LLM models from local default and enabled admin providers."""
    cache_key = f"{settings.llm_base_url}|{settings.model}"
    found, cached = _MODELS_CACHE.get(cache_key)
    if found and cached is not None:
        return cached

    http_client = getattr(request.app.state, "http_client", None)
    db = getattr(request.app.state, "db", None)
    master_secret = settings.api_token.get_secret_value()

    db_providers: list[dict[str, Any]] = []
    db_models: list[dict[str, Any]] = []
    if db is not None:
        try:
            db_providers = await db.list_enabled_providers_with_secrets()
            db_models = await db.list_model_configs()
        except Exception:
            db_providers = []
            db_models = []

    default_norm = settings.llm_base_url.rstrip("/").lower()
    extra_providers = [
        p
        for p in db_providers
        if str(p.get("base_url") or "").strip()
        and str(p["base_url"]).rstrip("/").lower() != default_norm
    ]

    async def _probe_extra(
        provider_row: dict[str, Any],
    ) -> tuple[dict[str, Any], bool, set[str]]:
        secret = decrypt_secret(str(provider_row.get("api_key_encrypted") or ""), master_secret)
        headers = provider_auth_headers(str(provider_row.get("provider_type") or ""), secret)
        ok, ids = await _fetch_live_models(
            str(provider_row["base_url"]),
            client=http_client,
            headers=headers,
        )
        return provider_row, ok, ids

    local_task = _fetch_live_models(
        settings.llm_base_url,
        client=http_client,
        headers=settings.llm_auth_headers,
    )
    extra_results = await asyncio.gather(
        *[_probe_extra(p) for p in extra_providers],
        return_exceptions=True,
    )
    reachable, live_ids = await local_task

    base_low = settings.llm_base_url.lower()
    default_provider_label = (
        "ollama" if "11434" in base_low or "ollama" in base_low else "local-openai"
    )
    configured_order = [
        settings.model,
        settings.fast_model,
        *([] if not settings.heavy_model else [settings.heavy_model]),
        settings.vision_model,
    ]
    seen_ids: set[str] = set()
    models: list[dict[str, Any]] = []
    any_reachable = reachable
    new_routes: dict[str, str] = {}

    for mid in [*configured_order, *sorted(live_ids)]:
        if not mid or mid in seen_ids:
            continue
        seen_ids.add(mid)
        caps = _infer_capabilities(mid, settings)
        is_embed = caps == ["embedding"]
        available = mid in live_ids if reachable else False
        models.append(
            {
                "id": mid,
                "name": mid,
                "provider": default_provider_label,
                "provider_id": "default",
                "available": available,
                "is_default": mid == settings.model,
                "selectable": not is_embed,
                "capabilities": caps,
            }
        )

    provider_by_id = {str(p["id"]): p for p in db_providers}
    configured_by_provider: dict[str, list[dict[str, Any]]] = {}
    for m in db_models:
        pid = str(m.get("provider_id") or "")
        if m.get("enabled") and pid in provider_by_id:
            configured_by_provider.setdefault(pid, []).append(m)

    for res in extra_results:
        if isinstance(res, Exception):
            continue
        provider_row, p_ok, p_live_ids = res
        if p_ok:
            any_reachable = True
        pid = str(provider_row["id"])
        p_label = str(provider_row.get("name") or provider_row.get("provider_type") or "remote")
        configured_names = [
            str(m["name"]).strip()
            for m in configured_by_provider.get(pid, [])
            if str(m.get("name") or "").strip()
        ]
        # Prefer explicit live + configured models for the provider.
        all_p_models = list(dict.fromkeys([*configured_names, *sorted(p_live_ids)]))
        for raw_name in all_p_models:
            # Disambiguate only if another provider already registered the exact same ID.
            model_id = f"{pid}::{raw_name}" if raw_name in seen_ids else raw_name
            if model_id in seen_ids:
                continue
            seen_ids.add(model_id)
            new_routes[model_id] = pid
            caps = _infer_capabilities(raw_name, settings)
            is_embed = caps == ["embedding"]
            models.append(
                {
                    "id": model_id,
                    "name": raw_name,
                    "provider": p_label,
                    "provider_id": pid,
                    "available": (raw_name in p_live_ids) if p_ok else True,
                    "is_default": False,
                    "selectable": not is_embed,
                    "capabilities": caps,
                }
            )

    # Also include enabled admin model_configurations tied to the default provider or unbound.
    for m in db_models:
        if not m.get("enabled"):
            continue
        raw_name = str(m.get("name") or "").strip()
        pid = str(m.get("provider_id") or "")
        if not raw_name or raw_name in seen_ids:
            continue
        if pid and pid not in provider_by_id:
            continue
        seen_ids.add(raw_name)
        caps = _infer_capabilities(raw_name, settings)
        is_embed = caps == ["embedding"]
        p_label = default_provider_label
        if pid and pid in provider_by_id:
            new_routes[raw_name] = pid
            p_label = str(provider_by_id[pid].get("name") or p_label)
        models.append(
            {
                "id": raw_name,
                "name": raw_name,
                "provider": p_label,
                "provider_id": pid or "default",
                "available": True,
                "is_default": bool(m.get("is_default")) and raw_name == settings.model,
                "selectable": not is_embed,
                "capabilities": caps,
            }
        )

    _MODEL_PROVIDER_ROUTES.clear()
    _MODEL_PROVIDER_ROUTES.update(new_routes)
    payload = {
        "default_model": settings.model,
        "routing_enabled": settings.routing_enabled,
        "provider_reachable": any_reachable,
        "models": models,
    }
    _MODELS_CACHE.set(cache_key, payload)
    return payload
