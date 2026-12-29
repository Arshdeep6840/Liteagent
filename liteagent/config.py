"""Typed configuration for LiteAgent Hub using pydantic-settings."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class Settings(BaseSettings):
    """Application settings loaded from LITEAGENT_* environment variables / .env."""

    model_config = SettingsConfigDict(
        env_prefix="LITEAGENT_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    host: str = Field(default="127.0.0.1")
    port: int = Field(
        default=8000,
        ge=1,
        le=65535,
        validation_alias=AliasChoices("LITEAGENT_PORT", "PORT"),
    )
    allow_non_loopback: bool = Field(default=False)
    scheduler_enabled: bool = Field(
        default=True,
        description="Enable APScheduler and folder watcher (set false on extra replicas).",
    )
    max_request_bytes: int = Field(
        default=25 * 1024 * 1024,
        ge=1024,
        le=250 * 1024 * 1024,
        description="Maximum HTTP request body size in bytes.",
    )
    rate_limit_enabled: bool = Field(
        default=True,
        description="Enable in-memory rate limiting on auth and token-generation endpoints.",
    )
    auth_rate_limit_per_minute: int = Field(default=20, ge=1, le=1000)
    api_token: SecretStr = Field(..., description="Minimum 32-character Bearer API token.")
    admin_username: str = Field(default="admin", min_length=1, max_length=64)
    admin_password: SecretStr | None = Field(
        default=None,
        description="Admin dashboard login password (configured in .env).",
    )

    db_path: Path = Field(default=Path("data/liteagent.db"))
    workspace_root: Path = Field(default=Path("workspace"))
    allowed_roots: list[str] = Field(default_factory=list)
    host_control_enabled: bool = Field(default=True)
    browser_headless: bool = Field(default=True)
    mcp_config_path: Path = Field(default=Path("mcp_servers.json"))

    llm_base_url: str = Field(default="http://127.0.0.1:11434/v1")
    llm_api_key: SecretStr | None = Field(
        default=None,
        description=(
            "Optional Bearer API key for remote Ollama proxies or OpenAI-compatible providers."
        ),
    )
    model: str = Field(default="qwen3:8b")
    heavy_model: str | None = Field(default=None)
    fast_model: str = Field(default="qwen3:4b")
    vision_model: str = Field(default="qwen3-vl:8b")
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: [
            "http://127.0.0.1:8000",
            "http://localhost:8000",
            "http://127.0.0.1:3000",
            "http://localhost:3000",
        ]
    )
    embedding_model: str = Field(
        default="nomic-embed-text",
        validation_alias=AliasChoices("LITEAGENT_EMBED_MODEL", "LITEAGENT_EMBEDDING_MODEL"),
    )
    embedding_dim: int = Field(
        default=768,
        ge=1,
        le=8192,
        validation_alias=AliasChoices("LITEAGENT_EMBED_DIMS", "LITEAGENT_EMBEDDING_DIM"),
    )
    embedding_version: str = Field(
        default="1",
        description="Version tag of the embedding preprocessing/prompt contract.",
    )
    android_model: str = Field(
        default="qwen3-1.7b-instruct-q4_k_m",
        description="Default quantized on-device Android GGUF model identifier.",
    )
    delegation_enabled: bool = Field(default=True)
    memory_dedup_threshold: float = Field(default=0.88, ge=0.5, le=0.999)
    memory_max_inject: int = Field(default=5, ge=1, le=20)
    routing_enabled: bool = Field(default=False)
    disable_thinking: bool = Field(default=True)
    router_timeout_seconds: float = Field(default=2.0, ge=0.1, le=10.0)
    ntfy_url: str | None = Field(default=None)
    rag_chunk_size_chars: int = Field(default=2400, ge=200, le=12000)
    rag_chunk_overlap_ratio: float = Field(default=0.15, ge=0.0, le=0.5)
    rag_top_k: int = Field(default=5, ge=1, le=20)
    context_window: int = Field(
        default=32768,
        ge=1024,
        validation_alias=AliasChoices("LITEAGENT_CONTEXT_LIMIT", "LITEAGENT_CONTEXT_WINDOW"),
    )
    context_prune_ratio: float = Field(default=0.8, gt=0.1, le=0.95)
    max_steps: int = Field(default=10, ge=1, le=50)
    max_tool_output_chars: int = Field(default=4000, ge=256, le=65536)
    task_timeout_seconds: float = Field(default=180.0, ge=1.0, le=3600.0)
    approval_timeout_seconds: float = Field(default=300.0, ge=0.1, le=3600.0)
    tier1_require_approval: bool = Field(default=True)

    @field_validator("api_token")
    @classmethod
    def validate_api_token_length(cls, value: SecretStr) -> SecretStr:
        """Enforce a minimum 32-character Bearer token."""
        secret = value.get_secret_value().strip()
        if len(secret) < 32:
            raise ValueError("LITEAGENT_API_TOKEN must be at least 32 characters long.")
        return SecretStr(secret)

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: object) -> list[str]:
        """Accept JSON array or comma-separated origin list from env."""
        if isinstance(value, str):
            raw = value.strip()
            if not raw:
                return []
            if raw.startswith("["):
                import json

                parsed = json.loads(raw)
                return [str(o).strip() for o in parsed if str(o).strip()]
            return [o.strip() for o in raw.split(",") if o.strip()]
        if isinstance(value, list):
            return [str(o).strip() for o in value if str(o).strip()]
        return []

    @field_validator("cors_origins")
    @classmethod
    def validate_cors_origins(cls, origins: list[str]) -> list[str]:
        """Reject wildcard '*' origins alongside Bearer credentialed requests."""
        if any(o.strip() == "*" for o in origins):
            raise ValueError("Wildcard '*' CORS origin is forbidden with Bearer auth.")
        return origins

    @field_validator("allowed_roots", mode="before")
    @classmethod
    def parse_allowed_roots(cls, value: object) -> list[str]:
        """Accept JSON array or semicolon/comma-separated directory list."""
        if value is None or value == "":
            return []
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        if isinstance(value, str):
            raw = value.strip()
            if not raw:
                return []
            if raw.startswith("["):
                import json

                parsed = json.loads(raw)
                return [str(item).strip() for item in parsed if str(item).strip()]
            sep = ";" if ";" in raw else ","
            return [part.strip() for part in raw.split(sep) if part.strip()]
        return [str(value).strip()]

    @property
    def resolved_allowed_roots(self) -> list[Path]:
        """Return canonical deduplicated allowed roots (always includes workspace_root)."""
        roots: list[Path] = []
        for item in [self.workspace_root, *self.allowed_roots]:
            resolved = Path(item).expanduser().resolve(strict=False)
            if resolved not in roots:
                roots.append(resolved)
        return roots

    @property
    def resolved_heavy_model(self) -> str:
        """Return configured heavy_model or fall back to primary model."""
        return self.heavy_model or self.model

    @property
    def resolved_llm_api_key(self) -> str:
        """Return configured LLM Bearer key, or 'local-unused' for local Ollama."""
        if self.llm_api_key is None:
            return "local-unused"
        raw = self.llm_api_key.get_secret_value().strip()
        return raw or "local-unused"

    @property
    def llm_auth_headers(self) -> dict[str, str]:
        """Return Authorization header for the configured LLM endpoint."""
        return {"Authorization": f"Bearer {self.resolved_llm_api_key}"}

    @model_validator(mode="after")
    def validate_loopback_host(self) -> Settings:
        """Reject non-loopback host bindings unless LITEAGENT_ALLOW_NON_LOOPBACK=true."""
        if not self.allow_non_loopback and self.host.strip().lower() not in _LOOPBACK_HOSTS:
            raise ValueError(
                f"Non-loopback host '{self.host}' is blocked by default. "
                "Set LITEAGENT_ALLOW_NON_LOOPBACK=true to override."
            )
        return self


@lru_cache
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()  # type: ignore[call-arg]
