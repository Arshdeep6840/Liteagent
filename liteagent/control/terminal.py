"""Terminal Manager: bounded CMD, PowerShell, and Bash execution with diagnostics."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from liteagent.control.permissions import is_emergency_stopped

ShellKind = Literal["powershell", "cmd", "bash", "auto"]


@dataclass(slots=True)
class CommandResult:
    """Structured result from a terminal execution."""

    shell: str
    command: str
    cwd: str
    exit_code: int
    stdout: str
    stderr: str
    duration_ms: int
    timed_out: bool = False
    verified: bool = False

    def format_for_agent(self, max_chars: int = 3800) -> str:
        """Render bounded output with exit status and troubleshooting hint."""
        status = "TIMEOUT" if self.timed_out else ("OK" if self.verified else "FAILED")
        parts = [
            f"[{status}] shell={self.shell} exit_code={self.exit_code} "
            f"duration_ms={self.duration_ms} cwd={self.cwd}"
        ]
        if self.stdout.strip():
            parts.append(f"--- STDOUT ---\n{self.stdout.strip()}")
        if self.stderr.strip():
            parts.append(f"--- STDERR ---\n{self.stderr.strip()}")
        if not self.verified and not self.timed_out:
            parts.append(
                "--- RECOVERY HINT ---\n"
                "Inspect exit_code and stderr above, fix arguments/paths/permissions, "
                "and re-verify the outcome."
            )
        rendered = "\n".join(parts)
        if len(rendered) > max_chars:
            return rendered[:max_chars] + "\n...[truncated]"
        return rendered


def _resolve_shell(shell: ShellKind) -> tuple[str, list[str]]:
    if shell == "auto":
        if os.name == "nt":
            shell = "powershell"
        else:
            shell = "bash"

    if shell == "powershell":
        pwsh = shutil.which("pwsh") or shutil.which("powershell")
        if not pwsh:
            raise FileNotFoundError("PowerShell executable not found on PATH.")
        return "powershell", [
            pwsh,
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
        ]
    if shell == "cmd":
        cmd_exe = shutil.which("cmd") or os.environ.get("COMSPEC", "cmd.exe")
        return "cmd", [cmd_exe, "/d", "/s", "/c"]
    if shell == "bash":
        bash_exe = shutil.which("bash")
        if not bash_exe:
            raise FileNotFoundError("Bash executable not found on PATH.")
        return "bash", [bash_exe, "-lc"]
    raise ValueError(f"Unsupported shell: {shell}")


def execute_shell_command(
    command: str,
    *,
    shell: ShellKind = "auto",
    cwd: Path | None = None,
    timeout_seconds: float = 60.0,
    max_output_chars: int = 3800,
) -> CommandResult:
    """Execute a command in PowerShell, CMD, or Bash with strict timeout & output cap."""
    if is_emergency_stopped():
        return CommandResult(
            shell=shell,
            command=command,
            cwd=str(cwd or Path.cwd()),
            exit_code=-1,
            stdout="",
            stderr="Blocked: Emergency stop is currently engaged.",
            duration_ms=0,
            timed_out=False,
            verified=False,
        )

    cleaned = command.strip()
    if not cleaned:
        raise ValueError("Command must not be empty.")
    if "\x00" in cleaned:
        raise ValueError("Command must not contain null bytes.")

    resolved_shell, prefix = _resolve_shell(shell)
    workdir = Path(cwd).resolve() if cwd is not None else Path.cwd().resolve()
    bounded_timeout = max(1.0, min(float(timeout_seconds), 180.0))

    # Strip LiteAgent Bearer tokens from subprocess environments.
    child_env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("LITEAGENT_API_TOKEN")
    }
    child_env["PYTHONIOENCODING"] = "utf-8"

    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            [*prefix, cleaned],
            cwd=str(workdir),
            env=child_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=bounded_timeout,
            shell=False,
        )
        duration_ms = int((time.monotonic() - t0) * 1000)
        out = proc.stdout[:max_output_chars] if proc.stdout else ""
        err = proc.stderr[:max_output_chars] if proc.stderr else ""
        return CommandResult(
            shell=resolved_shell,
            command=cleaned,
            cwd=str(workdir),
            exit_code=proc.returncode,
            stdout=out,
            stderr=err,
            duration_ms=duration_ms,
            timed_out=False,
            verified=proc.returncode == 0,
        )
    except subprocess.TimeoutExpired as exc:
        duration_ms = int((time.monotonic() - t0) * 1000)
        partial_out = (
            exc.stdout.decode("utf-8", errors="replace")
            if isinstance(exc.stdout, bytes)
            else str(exc.stdout or "")
        )[:max_output_chars]
        partial_err = (
            exc.stderr.decode("utf-8", errors="replace")
            if isinstance(exc.stderr, bytes)
            else str(exc.stderr or "")
        )[:max_output_chars]
        return CommandResult(
            shell=resolved_shell,
            command=cleaned,
            cwd=str(workdir),
            exit_code=-1,
            stdout=partial_out,
            stderr=f"{partial_err}\nCommand timed out after {bounded_timeout}s.".strip(),
            duration_ms=duration_ms,
            timed_out=True,
            verified=False,
        )
