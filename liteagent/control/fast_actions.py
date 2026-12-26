"""Fast-path deterministic PC actions (browser web-app fallback + instant Tier 0 checks)."""

from __future__ import annotations

import ast
import json
import operator
import os
import re
import shutil
import subprocess
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote_plus

import psutil

from liteagent.agent.intent import normalize_user_text
from liteagent.control.permissions import is_emergency_stopped

# Known web apps opened in the default PC browser when no native app is installed.
WEB_APP_URLS: dict[str, str] = {
    "youtube": "https://www.youtube.com",
    "yt": "https://www.youtube.com",
    "google": "https://www.google.com",
    "gmail": "https://mail.google.com",
    "github": "https://github.com",
    "whatsapp": "https://web.whatsapp.com",
    "chatgpt": "https://chatgpt.com",
    "reddit": "https://www.reddit.com",
    "instagram": "https://www.instagram.com",
    "twitter": "https://x.com",
    "x": "https://x.com",
    "netflix": "https://www.netflix.com",
    "maps": "https://maps.google.com",
    "google maps": "https://maps.google.com",
    "linkedin": "https://www.linkedin.com",
    "facebook": "https://www.facebook.com",
    "spotify": "https://open.spotify.com",
    "drive": "https://drive.google.com",
    "docs": "https://docs.google.com",
}

_DESKTOP_APPS_WIN: dict[str, list[str]] = {
    "chrome": ["cmd", "/c", "start", "", "chrome"],
    "google chrome": ["cmd", "/c", "start", "", "chrome"],
    "edge": ["cmd", "/c", "start", "", "msedge"],
    "notepad": ["notepad.exe"],
    "calc": ["calc.exe"],
    "calculator": ["calc.exe"],
    "explorer": ["explorer.exe"],
    "file explorer": ["explorer.exe"],
    "vscode": ["code"],
    "vs code": ["code"],
    "code": ["code"],
    "terminal": ["wt.exe"],
}

_SEARCH_YT_RE = re.compile(
    r"^\s*(?:please\s+)?(?:search\s+youtube\s+for|youtube\s+search|play\s+(.+?)\s+on\s+youtube)"
    r"(?:\s+(.+?))?(?:\s+on\s+(?:my\s+)?pc)?[.!? ]*$",
    re.IGNORECASE,
)
_SEARCH_GOOGLE_RE = re.compile(
    r"^\s*(?:please\s+)?(?:search\s+google\s+for|google\s+search|google)\s+(.+?)"
    r"(?:\s+on\s+(?:my\s+)?pc)?[.!? ]*$",
    re.IGNORECASE,
)
_OPEN_RE = re.compile(
    r"^\s*(?:please\s+|can you\s+|could you\s+)?(?:open|launch|start)\s+"
    r"(?:the\s+)?(.+?)(?:\s+(?:on|in)\s+(?:my\s+|the\s+)?(?:pc|computer|laptop|browser|chrome))?"
    r"[.!? ]*$",
    re.IGNORECASE,
)
_STATUS_RE = re.compile(
    r"^\s*(?:please\s+)?(?:get|check|show)?\s*(?:(?:my|the|pc|system|computer)\s+)*"
    r"(?:status|cpu|ram|memory|disk(?:\s+space)?|battery)(?:\s+(?:and|&|,)\s*"
    r"(?:cpu|ram|memory|disk(?:\s+space)?|battery|free\s+disk\s+space))*"
    r"(?:\s*\([^)]{0,60}\))?[.!? ]*$",
    re.IGNORECASE,
)
_WINDOWS_RE = re.compile(
    r"^\s*(?:please\s+)?(?:list|show|get)?\s*(?:all\s+)?(?:open\s+)?(?:desktop\s+)?windows?"
    r"[.!? ]*$",
    re.IGNORECASE,
)
_FILES_RE = re.compile(
    r"^\s*(?:please\s+)?(?:list|show)\s+(?:my\s+|the\s+)?(?:workspace\s+)?files?"
    r"(?:\s+in\s+(?:my\s+|the\s+)?workspace)?[.!? ]*$",
    re.IGNORECASE,
)
_MATH_PROMPT_RE = re.compile(
    r"^\s*(?:what(?:'s|\s+is)|calculate|compute|solve|eval(?:uate)?\s+)?\s*"
    r"([\d\s+\-*/×x÷().%^]+?)\s*[=? ]*$",
    re.IGNORECASE,
)
_SAFE_OPS: dict[type[ast.operator], object] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}


def _eval_math_ast(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _eval_math_ast(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        val = _eval_math_ast(node.operand)
        return val if isinstance(node.op, ast.UAdd) else -val
    if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_OPS:
        left = _eval_math_ast(node.left)
        right = _eval_math_ast(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 100:
            raise ValueError("Exponent too large")
        fn = _SAFE_OPS[type(node.op)]
        return float(fn(left, right))  # type: ignore[operator]
    raise ValueError("Unsupported expression")


_MATH_WORD_OPS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bmultiplied\s+by\b", re.IGNORECASE), " * "),
    (re.compile(r"\bmultiply\s+by\b", re.IGNORECASE), " * "),
    (re.compile(r"\btimes\b", re.IGNORECASE), " * "),
    (re.compile(r"\bdivided\s+by\b", re.IGNORECASE), " / "),
    (re.compile(r"\bto\s+the\s+power\s+of\b", re.IGNORECASE), " ** "),
    (re.compile(r"\bplus\b", re.IGNORECASE), " + "),
    (re.compile(r"\bminus\b", re.IGNORECASE), " - "),
)


def _try_safe_math(prompt: str) -> FastActionResult | None:
    prepared = prompt
    for pat, repl in _MATH_WORD_OPS:
        prepared = pat.sub(repl, prepared)
    m = _MATH_PROMPT_RE.match(prepared)
    if not m:
        return None
    raw_expr = re.sub(r"\s+", " ", m.group(1)).strip()
    if not any(ch in raw_expr for ch in "+-*/×x÷%^"):
        return None
    expr = raw_expr.replace("×", "*").replace("÷", "/").replace("^", "**")
    expr = re.sub(r"(?<=\d)\s*x\s*(?=\d)", " * ", expr, flags=re.IGNORECASE)
    try:
        tree = ast.parse(expr, mode="eval")
        val = _eval_math_ast(tree)
        if not (val == val and abs(val) < 1e18):
            return None
        formatted = f"{int(val):,}" if val.is_integer() else f"{val:,.6f}".rstrip("0").rstrip(".")
        return FastActionResult(
            tool_name="calculator",
            risk_tier=0,
            args={"expression": raw_expr},
            output_preview=formatted,
            reply=f"{raw_expr} = **{formatted}**",
        )
    except Exception:
        return None


def detect_fast_action_tool(prompt: str) -> tuple[str, str, int] | None:
    """Return (tool_name, server_name, risk_tier) if prompt maps to a fast action."""
    text = normalize_user_text((prompt or "").strip())
    if not text or len(text) > 140:
        return None
    if _try_safe_math(text) is not None:
        return ("calculator", "builtin", 0)
    if _SEARCH_YT_RE.match(text) or _SEARCH_GOOGLE_RE.match(text):
        return ("launch_application", "pc_control", 1)
    m_open = _OPEN_RE.match(text)
    if m_open:
        target = m_open.group(1).strip().strip("'\"")
        if resolve_web_url(target) is not None or (
            os.name == "nt" and target.lower() in _DESKTOP_APPS_WIN
        ):
            return ("launch_application", "pc_control", 1)
    if _STATUS_RE.match(text):
        return ("get_system_status", "pc_control", 0)
    if _WINDOWS_RE.match(text):
        return ("list_windows", "pc_control", 0)
    if _FILES_RE.match(text):
        return ("list_files", "workspace_fs", 0)
    return None


@dataclass(slots=True)
class FastActionResult:
    """Instant result produced without calling the LLM."""

    tool_name: str
    risk_tier: int
    args: dict[str, object]
    output_preview: str
    reply: str


def resolve_web_url(name: str) -> str | None:
    """Map a web app name or URL string to a launchable http(s) URL."""
    cleaned = name.strip()
    lower = cleaned.lower()
    if lower in WEB_APP_URLS:
        return WEB_APP_URLS[lower]
    if lower.startswith(("http://", "https://")):
        return cleaned
    if re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+(/.*)?", lower):
        return f"https://{cleaned}"
    return None


def open_url_in_browser(url: str) -> bool:
    """Open an http(s) URL in the PC's default web browser."""
    if not url.lower().startswith(("http://", "https://")):
        raise ValueError("Only http:// and https:// URLs are allowed.")
    return bool(webbrowser.open(url, new=2))


def try_fast_action(prompt: str) -> FastActionResult | None:
    """Execute unambiguous low-risk PC requests immediately without waiting on Ollama."""
    if is_emergency_stopped():
        return None

    text = normalize_user_text(prompt.strip())
    if not text or len(text) > 140:
        return None

    # 0. Instant exact AST-safe arithmetic calculator (<1ms, 100% accurate).
    math_res = _try_safe_math(text)
    if math_res is not None:
        return math_res

    # 1. "search youtube for lofi" / "play lofi on youtube"
    m_yt = _SEARCH_YT_RE.match(text)
    if m_yt:
        query = (m_yt.group(1) or m_yt.group(2) or "").strip()
        if query:
            url = f"https://www.youtube.com/results?search_query={quote_plus(query)}"
            open_url_in_browser(url)
            return FastActionResult(
                tool_name="launch_application",
                risk_tier=1,
                args={"query": query, "url": url},
                output_preview=f"Opened YouTube search: {url}",
                reply=f"Searching YouTube for **{query}** in your PC browser: {url}",
            )

    # 2. "search google for ..."
    m_gg = _SEARCH_GOOGLE_RE.match(text)
    if m_gg:
        query = m_gg.group(1).strip()
        if query:
            url = f"https://www.google.com/search?q={quote_plus(query)}"
            open_url_in_browser(url)
            return FastActionResult(
                tool_name="launch_application",
                risk_tier=1,
                args={"query": query, "url": url},
                output_preview=f"Opened Google search: {url}",
                reply=f"Searching Google for **{query}** in your PC browser: {url}",
            )

    # 3. "open youtube" / "open chrome" / "open notepad" / "open https://..."
    m_open = _OPEN_RE.match(text)
    if m_open:
        target = m_open.group(1).strip().strip("'\"")
        url = resolve_web_url(target)
        if url is not None:
            opened = open_url_in_browser(url)
            msg = (
                f"Opened **{target}** in your PC browser: {url}"
                if opened
                else f"Requested browser launch for {url}."
            )
            return FastActionResult(
                tool_name="launch_application",
                risk_tier=1,
                args={"name": target, "url": url, "fallback": "browser"},
                output_preview=f"Opened {url} in default browser.",
                reply=msg,
            )
        tkey = target.lower()
        if os.name == "nt" and tkey in _DESKTOP_APPS_WIN:
            cmd = _DESKTOP_APPS_WIN[tkey]
            if shutil.which(cmd[0]) or cmd[0] == "cmd":
                subprocess.Popen(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    shell=False,
                )
                return FastActionResult(
                    tool_name="launch_application",
                    risk_tier=1,
                    args={"name": target},
                    output_preview=f"Launched {target}.",
                    reply=f"Opened **{target}** on your PC.",
                )

    # 4. "pc status" / "check cpu ram" / "system status"
    if _STATUS_RE.match(text):
        vm = psutil.virtual_memory()
        disk = psutil.disk_usage(".")
        cpu = psutil.cpu_percent(interval=0.0)
        payload = {
            "cpu_percent": cpu,
            "ram_used_gb": round(vm.used / (1024**3), 2),
            "ram_total_gb": round(vm.total / (1024**3), 2),
            "ram_percent": vm.percent,
            "disk_free_gb": round(disk.free / (1024**3), 2),
            "disk_total_gb": round(disk.total / (1024**3), 2),
        }
        reply = (
            f"**PC System Status**\n"
            f"- **CPU:** {payload['cpu_percent']}%\n"
            f"- **RAM:** {payload['ram_used_gb']} / {payload['ram_total_gb']} GB "
            f"({payload['ram_percent']}%)\n"
            f"- **Disk Free:** {payload['disk_free_gb']} / {payload['disk_total_gb']} GB"
        )
        return FastActionResult(
            tool_name="get_system_status",
            risk_tier=0,
            args={},
            output_preview=json.dumps(payload),
            reply=reply,
        )

    # 5. "list open windows"
    if _WINDOWS_RE.match(text):
        try:
            import pygetwindow as gw

            titles = [
                (w.title or "").strip()[:80]
                for w in gw.getAllWindows()
                if (w.title or "").strip()
            ][:20]
            reply = (
                "**Open Desktop Windows**\n" + "\n".join(f"- {t}" for t in titles)
                if titles
                else "No visible desktop windows found."
            )
            return FastActionResult(
                tool_name="list_windows",
                risk_tier=0,
                args={},
                output_preview=json.dumps(titles),
                reply=reply,
            )
        except Exception:
            return None

    # 6. "list workspace files"
    if _FILES_RE.match(text):
        ws = Path(os.environ.get("LITEAGENT_WORKSPACE_ROOT", "workspace")).resolve()
        if ws.is_dir():
            entries = sorted(ws.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))[:50]
            lines = [f"- `{'dir ' if e.is_dir() else 'file'}` {e.name}" for e in entries]
            reply = (
                "**Workspace Files**\n" + "\n".join(lines)
                if lines
                else "Workspace directory is empty."
            )
            return FastActionResult(
                tool_name="list_files",
                risk_tier=0,
                args={"path": "."},
                output_preview=f"{len(entries)} entries in workspace",
                reply=reply,
            )

    return None
