"""Modular PC & mobile device control primitives for LiteAgent."""

from __future__ import annotations

from liteagent.control.permissions import (
    classify_command_risk,
    is_emergency_stopped,
    reset_emergency_stop,
    resolve_allowed_path,
    resolve_allowed_roots,
    trigger_emergency_stop,
)
from liteagent.control.planner import AUTONOMOUS_SYSTEM_INSTRUCTIONS, PlanStep, TaskPlan
from liteagent.control.terminal import CommandResult, execute_shell_command

__all__ = [
    "AUTONOMOUS_SYSTEM_INSTRUCTIONS",
    "CommandResult",
    "PlanStep",
    "TaskPlan",
    "classify_command_risk",
    "execute_shell_command",
    "is_emergency_stopped",
    "reset_emergency_stop",
    "resolve_allowed_path",
    "resolve_allowed_roots",
    "trigger_emergency_stop",
]
