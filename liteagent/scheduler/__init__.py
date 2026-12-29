"""Proactive APScheduler, folder watcher, and notification services."""

from __future__ import annotations

from typing import Any

__all__ = ["NotificationService", "ProactiveScheduler"]


def __getattr__(name: str) -> Any:
    """Lazily expose scheduler exports to avoid runtime <-> scheduler import cycles."""
    if name == "ProactiveScheduler":
        from liteagent.scheduler.engine import ProactiveScheduler

        return ProactiveScheduler
    if name == "NotificationService":
        from liteagent.scheduler.notifications import NotificationService

        return NotificationService
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
