"""Local-desktop helpers for LiteAgent (native notifications & sound)."""

from __future__ import annotations

from typing import Any

__all__ = [
    "DesktopNotificationBridge",
    "DesktopNotifier",
    "NotificationPayload",
    "iter_sse_events",
]


def __getattr__(name: str) -> Any:
    """Lazily expose notification helpers (keeps ``python -m`` warning-free)."""
    if name in __all__:
        from liteagent.desktop import notifications

        return getattr(notifications, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
