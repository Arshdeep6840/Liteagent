"""Typed configuration for LiteAgent Hub using pydantic-settings."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class Settings(BaseSettings):
    """Application settings loaded from LITEAGENT_* environment variables / .env."""

    model_config = SettingsConfigDict(
        env_prefix="LITEAGENT_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    host: str = Field(default="127.0.0.1")
    port: int = Field(default=8000, ge=1, le=65535)
    allow_non_loopback: bool = Field(default=False)
    api_token: SecretStr = Field(..., description="Minimum 32-character Bearer API token.")

    db_path: Path = Field(default=Path("data/liteagent.db"))
    workspace_root: Path = Field(default=Path("workspace"))
    mcp_config_path: Path = Field(default=Path("mcp_servers.json"))

    llm_base_url: str = Field(default="http://127.0.0.1:11434/v1")
    model: str = Field(default="qwen3:8b")
    fast_model: str = Field(default="qwen3:4b")
    vision_model: str = Field(default="qwen3-vl:8b")
    embedding_model: str = Field(default="nomic-embed-text")
    embedding_dim: int = Field(default=768, ge=1, le=8192)
    memory_dedup_threshold: float = Field(default=0.88, ge=0.5, le=0.999)
    memory_max_inject: int = Field(default=5, ge=1, le=20)
    routing_enabled: bool = Field(default=True)
    router_timeout_seconds: float = Field(default=2.0, ge=0.1, le=10.0)
    rag_chunk_size_chars: int = Field(default=2400, ge=200, le=12000)
    rag_chunk_overlap_ratio: float = Field(default=0.15, ge=0.0, le=0.5)
    rag_top_k: int = Field(default=5, ge=1, le=20)
    context_window: int = Field(default=32768, ge=1024)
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
