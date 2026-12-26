"""Voice command orchestration: wake-phrase stripping, dedup cooldown, HITL voice cues."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass

_WAKE_PREFIX_PATTERNS = (
    r"hey[\s,]+lite",
    r"hey[\s,]+light",
    r"hi[\s,]+lite",
    r"ok(?:ay)?[\s,]+lite",
)


def strip_wake_phrase(text: str, wake_phrase: str = "Hey Lite") -> tuple[str, bool]:
    """Strip a leading wake phrase from recognized speech while preserving the command."""
    raw = (text or "").strip()
    if not raw:
        return "", False
    custom = re.escape((wake_phrase or "Hey Lite").strip()).replace(r"\ ", r"[\s,]+")
    combined = "|".join([custom, *_WAKE_PREFIX_PATTERNS])
    pat = re.compile(rf"^\s*(?:{combined})[\s,.:;!?-]*", re.IGNORECASE)
    match = pat.match(raw)
    if not match:
        return raw, False
    cleaned = raw[match.end() :].strip()
    return cleaned, True


@dataclass(slots=True)
class PreparedVoiceCommand:
    """Normalized voice command ready for LiteAgent's normal chat/permission pipeline."""

    command_text: str
    wake_phrase_stripped: bool
    deduplicated: bool
    reason: str = ""


class VoiceCommandOrchestrator:
    """Deduplicates repeated wake triggers and formats sensitive confirmation cues."""

    def __init__(self, cooldown_seconds: float = 2.0) -> None:
        self.cooldown_seconds = max(0.3, cooldown_seconds)
        self._last_cmd_norm = ""
        self._last_cmd_ts = 0.0

    def prepare(self, raw_text: str, wake_phrase: str = "Hey Lite") -> PreparedVoiceCommand:
        cleaned, stripped = strip_wake_phrase(raw_text, wake_phrase=wake_phrase)
        if not cleaned:
            return PreparedVoiceCommand(
                command_text="",
                wake_phrase_stripped=stripped,
                deduplicated=False,
                reason="empty_command",
            )
        norm = " ".join(cleaned.lower().split())
        now = time.monotonic()
        if norm == self._last_cmd_norm and (now - self._last_cmd_ts) < self.cooldown_seconds:
            return PreparedVoiceCommand(
                command_text="",
                wake_phrase_stripped=stripped,
                deduplicated=True,
                reason="duplicate_within_cooldown",
            )
        self._last_cmd_norm = norm
        self._last_cmd_ts = now
        return PreparedVoiceCommand(
            command_text=cleaned,
            wake_phrase_stripped=stripped,
            deduplicated=False,
        )

    @staticmethod
    def confirmation_prompt_for_tool(tool_name: str, risk_tier: int) -> str:
        """Spoken cue when a voice-triggered command hits a HITL approval gate."""
        label = (tool_name or "this action").replace("_", " ")
        return (
            f"Confirmation required before executing {label} (tier {risk_tier}). "
            "Please approve or reject in the LiteAgent interface."
        )
