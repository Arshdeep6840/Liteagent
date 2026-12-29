"""Model-independent AI provider interface shared by Hub and mobile adapters."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class ProviderCapabilities:
    """Capabilities advertised by an AI provider/model runtime."""

    chat: bool = True
    streaming: bool = True
    tools: bool = True
    vision: bool = False
    embeddings: bool = False
    offline: bool = False
    max_context_tokens: int = 32_768
    model_family: str = ""
    quantized: bool = False


@dataclass(slots=True)
class ProviderHealth:
    """Sanitized provider health snapshot (never includes secrets)."""

    provider_id: str
    kind: str
    reachable: bool
    detail: str = ""
    models: list[str] = field(default_factory=list)


@dataclass(slots=True)
class ChatMessage:
    """Canonical model-independent message for provider calls."""

    role: str
    content: str
    tool_call_id: str | None = None
    name: str | None = None


class AIProvider(ABC):
    """Common contract every chat/embedding backend must implement."""

    provider_id: str
    kind: str

    @abstractmethod
    def capabilities(self, model_name: str | None = None) -> ProviderCapabilities:
        """Return static capabilities for a model served by this provider."""

    @abstractmethod
    async def health(self) -> ProviderHealth:
        """Probe provider availability without raising."""

    @abstractmethod
    async def list_models(self) -> list[str]:
        """Return model identifiers available from this provider."""

    @abstractmethod
    async def stream_chat(
        self,
        messages: list[ChatMessage],
        *,
        model_name: str | None = None,
        temperature: float = 0.2,
        max_tokens: int | None = None,
    ) -> AsyncIterator[str]:
        """Yield text deltas for a chat completion."""

    async def generate(
        self,
        messages: list[ChatMessage],
        *,
        model_name: str | None = None,
        temperature: float = 0.2,
        max_tokens: int | None = None,
    ) -> str:
        """Collect a streamed completion into a single string."""
        parts: list[str] = []
        async for delta in self.stream_chat(
            messages,
            model_name=model_name,
            temperature=temperature,
            max_tokens=max_tokens,
        ):
            parts.append(delta)
        return "".join(parts)

    async def embed(self, texts: list[str], *, model_name: str | None = None) -> list[list[float]]:
        """Generate embeddings when the provider supports them."""
        raise NotImplementedError(f"Provider '{self.provider_id}' does not support embeddings.")

    def build_chat_model(self, model_name: str) -> Any | None:
        """Optionally return a Pydantic AI chat model for agent execution."""
        return None

    async def close(self) -> None:
        """Release any driver resources."""
        return None

    def describe(self, model_name: str | None = None) -> dict[str, Any]:
        """Serialize provider metadata for REST APIs/admin UI."""
        caps = self.capabilities(model_name)
        return {
            "provider_id": self.provider_id,
            "kind": self.kind,
            "capabilities": {
                "chat": caps.chat,
                "streaming": caps.streaming,
                "tools": caps.tools,
                "vision": caps.vision,
                "embeddings": caps.embeddings,
                "offline": caps.offline,
                "max_context_tokens": caps.max_context_tokens,
                "model_family": caps.model_family,
                "quantized": caps.quantized,
            },
        }
