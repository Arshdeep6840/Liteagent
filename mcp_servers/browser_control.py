"""Lazy-loaded Playwright Chromium Browser Controller MCP server."""

from __future__ import annotations

import ipaddress
import json
import os
import socket
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from mcp.server.mcpserver import MCPServer

from liteagent.control.permissions import is_emergency_stopped

mcp = MCPServer("browser_control")

_pw: Any = None
_browser: Any = None
_page: Any = None


def _screenshots_dir() -> Path:
    data_dir = Path(os.environ.get("LITEAGENT_DATA_DIR", "data")).resolve()
    out = data_dir / "screenshots"
    out.mkdir(parents=True, exist_ok=True)
    return out


def _wrap_untrusted(content: str) -> str:
    return (
        '[UNTRUSTED_EXTERNAL_CONTENT source="browser_control"]\n'
        f"{content}\n"
        "[/UNTRUSTED_EXTERNAL_CONTENT]"
    )


def _check_not_stopped() -> None:
    if is_emergency_stopped():
        raise RuntimeError("Blocked: Emergency stop is currently engaged.")


def _validate_url(url: str, allow_local: bool = False) -> str:
    parsed = urlparse(url.strip())
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("Only http:// and https:// URLs are allowed.")
    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise ValueError("URL must include a hostname.")
    if not allow_local:
        if host in {"localhost", "127.0.0.1", "::1"}:
            raise PermissionError("Localhost blocked unless allow_local=true.")
        try:
            infos = socket.getaddrinfo(host, None)
            for info in infos:
                ip = ipaddress.ip_address(info[4][0])
                if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                    raise PermissionError(f"Blocked non-public IP: {ip}")
        except socket.gaierror:
            pass
    return url.strip()


async def _ensure_page(headless: bool | None = None) -> Any:
    global _pw, _browser, _page
    if _page is not None and not _page.is_closed():
        return _page
    from playwright.async_api import async_playwright

    use_headless = (
        os.environ.get("LITEAGENT_BROWSER_HEADLESS", "true").lower() != "false"
        if headless is None
        else headless
    )
    if _pw is None:
        _pw = await async_playwright().start()
    if _browser is None or not _browser.is_connected():
        _browser = await _pw.chromium.launch(headless=use_headless)
    _page = await _browser.new_page()
    return _page


@mcp.tool()
async def browser_navigate(
    url: str,
    allow_local: bool = False,
    headless: bool | None = None,
    wait_ms: int = 1000,
) -> str:
    """Open a URL in lazy-loaded Chromium and return title + text preview (Tier 1)."""
    _check_not_stopped()
    safe_url = _validate_url(url, allow_local=allow_local)
    page = await _ensure_page(headless=headless)
    await page.goto(safe_url, wait_until="domcontentloaded", timeout=20000)
    if wait_ms > 0:
        await page.wait_for_timeout(min(wait_ms, 5000))
    title = await page.title()
    text = await page.inner_text("body")
    summary = json.dumps(
        {
            "url": page.url,
            "title": title,
            "text_preview": (text or "")[:2500],
        },
        indent=2,
    )
    return _wrap_untrusted(summary)


@mcp.tool()
async def browser_snapshot(max_chars: int = 3000) -> str:
    """Return current page URL, title, text excerpt, and top interactive links (Tier 0)."""
    if _page is None or _page.is_closed():
        return "No active browser page. Call browser_navigate first."
    title = await _page.title()
    text = await _page.inner_text("body")
    links = await _page.eval_on_selector_all(
        "a[href]",
        "els => els.slice(0, 20).map(e => "
        "({text: (e.innerText || '').trim().slice(0, 60), href: e.href}))",
    )
    payload = json.dumps(
        {
            "url": _page.url,
            "title": title,
            "text": (text or "")[: max(200, min(max_chars, 3500))],
            "links": links,
        },
        indent=2,
    )
    return _wrap_untrusted(payload)


@mcp.tool()
async def browser_click(selector: str) -> str:
    """Click an element matching a Playwright CSS/text selector (Tier 2)."""
    _check_not_stopped()
    if _page is None or _page.is_closed():
        raise RuntimeError("No active browser page. Call browser_navigate first.")
    await _page.click(selector, timeout=10000)
    await _page.wait_for_timeout(500)
    return f"Clicked '{selector}'. Current URL: {_page.url}"


@mcp.tool()
async def browser_fill(selector: str, value: str, submit: bool = False) -> str:
    """Fill an input element matching a selector and optionally press Enter (Tier 2)."""
    _check_not_stopped()
    if _page is None or _page.is_closed():
        raise RuntimeError("No active browser page. Call browser_navigate first.")
    await _page.fill(selector, value, timeout=10000)
    if submit:
        await _page.press(selector, "Enter")
        await _page.wait_for_timeout(500)
    return f"Filled '{selector}' (submit={submit}). Current URL: {_page.url}"


@mcp.tool()
async def browser_screenshot() -> str:
    """Save a PNG screenshot of the active Playwright browser page (Tier 1)."""
    _check_not_stopped()
    if _page is None or _page.is_closed():
        raise RuntimeError("No active browser page. Call browser_navigate first.")
    ts = datetime.now(UTC).strftime("%Y%m%d_%H%M%S_%f")
    out_path = _screenshots_dir() / f"browser_{ts}.png"
    await _page.screenshot(path=str(out_path))
    return json.dumps({"path": str(out_path), "url": _page.url}, indent=2)


@mcp.tool()
async def browser_close() -> str:
    """Close the Chromium browser instance to reclaim memory (Tier 0)."""
    global _pw, _browser, _page
    if _page is not None:
        try:
            await _page.close()
        except Exception:
            pass
        _page = None
    if _browser is not None:
        try:
            await _browser.close()
        except Exception:
            pass
        _browser = None
    if _pw is not None:
        try:
            await _pw.stop()
        except Exception:
            pass
        _pw = None
    return "Browser closed."


if __name__ == "__main__":
    mcp.run(transport="stdio")
