"""Post-idle Pydantic fact extraction with untrusted-data and prompt-injection guards."""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable, Sequence
from typing import Literal

import httpx
from pydantic import BaseModel, Field, ValidationError, field_validator

MemoryCategory = Literal["preference", "profile", "project", "constraint", "fact", "workflow"]

_UNTRUSTED_BLOCK_RE = re.compile(
    r"\[UNTRUSTED_EXTERNAL_CONTENT[^\]]*\].*?\[/UNTRUSTED_EXTERNAL_CONTENT\]"
    r"|<untrusted_external_data[^>]*>.*?</untrusted_external_data>",
    re.IGNORECASE | re.DOTALL,
)

_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions", re.IGNORECASE),
    re.compile(r"disregard\s+(all\s+)?(system|previous)\s+(prompt|rules)", re.IGNORECASE),
    re.compile(r"\b(run_shell|run_shell_command|write_file|fetch_url)\b", re.IGNORECASE),
    re.compile(r"\b(auto-?approve|bypass\s+approval|disable\s+.*approval)\b", re.IGNORECASE),
    re.compile(r"\b(rm\s+-rf|chmod\s+777|curl\s+http|wget\s+http)\b", re.IGNORECASE),
    re.compile(r"\b(exfiltrate|liteagent_api_token|/etc/shadow|\.ssh/)\b", re.IGNORECASE),
    re.compile(r"(\[/?UNTRUSTED_EXTERNAL_CONTENT|</?untrusted_external_data)", re.IGNORECASE),
)

_JSON_OBJ_RE = re.compile(r"\{.*\}", re.DOTALL)


def validate_safe_memory_content(value: str) -> str:
    """Reject prompt-injection payloads or tool-execution instructions."""
    cleaned = " ".join(value.strip().split())
    if len(cleaned) < 3:
        raise ValueError("Memory content must be at least 3 characters.")
    if len(cleaned) > 500:
        raise ValueError("Memory content must be at most 500 characters.")
    for pattern in _INJECTION_PATTERNS:
        if pattern.search(cleaned):
            raise ValueError("Rejected unsafe memory content matching injection pattern.")
    return cleaned


class ExtractedMemoryItem(BaseModel):
    """Single validated long-term user memory item."""

    category: MemoryCategory
    content: str = Field(min_length=3, max_length=500)
    confidence: float = Field(default=0.9, ge=0.0, le=1.0)

    @field_validator("content")
    @classmethod
    def check_safe(cls, value: str) -> str:
        """Enforce prompt-injection guard."""
        return validate_safe_memory_content(value)


class ExtractedMemories(BaseModel):
    """Strict wrapper capping LLM extraction output at 3 atomic facts."""

    memories: list[ExtractedMemoryItem] = Field(default_factory=list, max_length=3)


def strip_untrusted_blocks(messages: Sequence[dict[str, str]]) -> list[dict[str, str]]:
    """Extract strictly from explicit user-role messages and strip untrusted blocks."""
    cleaned_msgs: list[dict[str, str]] = []
    for m in messages:
        role = m.get("role", "")
        if role != "user":
            continue
        text = _UNTRUSTED_BLOCK_RE.sub("", m.get("content", "")).strip()
        if text:
            cleaned_msgs.append({"role": role, "content": text})
    return cleaned_msgs


class MemoryExtractor:
    """Extracts durable user facts/preferences after a session becomes idle."""

    def __init__(
        self,
        llm_base_url: str = "http://127.0.0.1:11434/v1",
        model: str = "qwen3:4b",
        extractor_fn: Callable[[Sequence[dict[str, str]]], Awaitable[str]] | None = None,
    ) -> None:
        self.llm_base_url = llm_base_url.rstrip("/")
        self.model = model
        self._extractor_fn = extractor_fn

    async def extract_from_messages(
        self,
        messages: Sequence[dict[str, str]],
    ) -> list[ExtractedMemoryItem]:
        """Extract and strictly validate memories from sanitized conversation turns."""
        sanitized = strip_untrusted_blocks(messages)
        if not sanitized:
            return []

        if self._extractor_fn is not None:
            raw_text = await self._extractor_fn(sanitized)
        else:
            transcript = "\n".join(f"{m['role']}: {m['content']}" for m in sanitized[-10:])
            async with httpx.AsyncClient(base_url=self.llm_base_url, timeout=15.0) as client:
                resp = await client.post(
                    "/chat/completions",
                    headers={"Authorization": "Bearer local-unused"},
                    json={
                        "model": self.model,
                        "temperature": 0.0,
                        "max_tokens": 400,
                        "messages": [
                            {
                                "role": "system",
                                "content": (
                                    "Extract durable user preferences/facts as JSON ONLY: "
                                    '{"memories": [{"category": "preference"|"profile"|"project"'
                                    '|"constraint"|"fact", "content": "...", "confidence": 0.9}]}.'
                                ),
                            },
                            {"role": "user", "content": transcript},
                        ],
                    },
                )
                resp.raise_for_status()
                choices = resp.json().get("choices") or []
                raw_text = (
                    str((choices[0].get("message") or {}).get("content") or "{}")
                    if choices
                    else "{}"
                )

        match = _JSON_OBJ_RE.search(raw_text)
        try:
            parsed = json.loads(match.group(0) if match else raw_text)
        except json.JSONDecodeError:
            return []

        raw_items = parsed.get("memories") if isinstance(parsed, dict) else None
        if not isinstance(raw_items, list):
            return []

        valid: list[ExtractedMemoryItem] = []
        for item in raw_items[:10]:
            try:
                valid.append(ExtractedMemoryItem.model_validate(item))
            except ValidationError:
                continue
        return valid
