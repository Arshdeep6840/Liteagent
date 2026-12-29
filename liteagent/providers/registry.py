"""Provider registry + light heuristic for small-model/desktop delegation."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from liteagent.config import Settings
from liteagent.providers.base import AIProvider
from liteagent.providers.local_android import LocalAndroidProvider
from liteagent.providers.ollama import OllamaProvider

_COMPLEX_PATTERNS = (
    re.compile(r"\b(?:refactor|implement|debug|architect|codebase|multi[- ]step)\b", re.I),
    re.compile(r"\b(?:analy[sz]e|compare|research|write (?:a )?(?:report|essay|plan))\b", re.I),
    re.compile(r"\b(?:and then|after that|step by step|first .+ then)\b", re.I),
)


@dataclass(slots=True)
class DelegationDecision:
    """Whether a request should stay local or be delegated to a more capable peer."""

    provider_id: str
    model: str
    delegated: bool
    reason: str


class AIProviderRegistry:
    """Central registry for Ollama/desktop and on-device Android providers."""

    def __init__(self, settings: Settings, *, client: Any | None = None) -> None:
        self.settings = settings
        self.providers: dict[str, AIProvider] = {}
        ollama = OllamaProvider(
            provider_id="ollama-local",
            base_url=settings.llm_base_url,
            api_key=settings.resolved_llm_api_key,
            default_model=settings.model,
            embed_model=settings.embedding_model,
            context_window=settings.context_window,
            disable_thinking=settings.disable_thinking,
            client=client,
        )
        android = LocalAndroidProvider(
            provider_id="android-local",
            model_name=settings.android_model,
            context_window=4096,
            client=client,
        )
        self.register(ollama)
        self.register(android)

    def register(self, provider: AIProvider) -> None:
        self.providers[provider.provider_id] = provider

    def get(self, provider_id: str) -> AIProvider | None:
        return self.providers.get(provider_id)

    def primary(self) -> AIProvider:
        return self.providers["ollama-local"]

    def local_mobile(self) -> AIProvider:
        return self.providers["android-local"]

    def provider_for_model(self, model_name: str | None) -> AIProvider:
        """Resolve a model identifier to its owning provider (defaults to Ollama)."""
        if model_name:
            lowered = model_name.lower()
            if lowered.startswith("local:") or lowered.startswith("android:"):
                return self.local_mobile()
            if lowered == self.settings.android_model.lower():
                return self.local_mobile()
            for provider in self.providers.values():
                caps = provider.capabilities(model_name)
                if caps.model_family and caps.model_family in lowered and provider.kind == "ollama":
                    return provider
        return self.primary()

    def build_chat_model(self, model_name: str) -> Any | None:
        provider = self.provider_for_model(model_name)
        return provider.build_chat_model(model_name)

    def should_delegate_to_desktop(
        self,
        prompt: str,
        *,
        active_provider_id: str = "android-local",
        hub_available: bool = True,
    ) -> DelegationDecision:
        """Heuristic: route complex tasks from a small local model to the desktop Hub."""
        local = self.local_mobile()
        desktop = self.primary()
        if active_provider_id != local.provider_id:
            return DelegationDecision(
                provider_id=active_provider_id,
                model=self.settings.model,
                delegated=False,
                reason="already on capable provider",
            )
        if not self.settings.delegation_enabled or not hub_available:
            return DelegationDecision(
                provider_id=local.provider_id,
                model=self.settings.android_model,
                delegated=False,
                reason="desktop delegation unavailable; offline local fallback",
            )
        complex_request = len(prompt) > 700 or any(p.search(prompt) for p in _COMPLEX_PATTERNS)
        if complex_request:
            return DelegationDecision(
                provider_id=desktop.provider_id,
                model=self.settings.model,
                delegated=True,
                reason="complex task delegated to desktop Ollama model",
            )
        return DelegationDecision(
            provider_id=local.provider_id,
            model=self.settings.android_model,
            delegated=False,
            reason="fits local 1.7B model budget",
        )

    async def describe_all(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for provider in self.providers.values():
            health = await provider.health()
            info = provider.describe()
            info["health"] = {
                "reachable": health.reachable,
                "detail": health.detail,
                "models": health.models,
            }
            out.append(info)
        return out

    async def close(self) -> None:
        for provider in self.providers.values():
            try:
                await provider.close()
            except Exception:
                pass
