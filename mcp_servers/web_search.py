"""Open-source web search and fetch MCP server (Tier 1) with untrusted delimiters."""

from __future__ import annotations

import asyncio
import html
import ipaddress
import re
import socket
from urllib.parse import urlparse

import httpx
from ddgs import DDGS
from mcp.server.mcpserver import MCPServer

mcp = MCPServer("web_search")

_TAG_RE = re.compile(r"<(script|style)[^>]*>.*?</\1>|<[^>]+>", re.IGNORECASE | re.DOTALL)
_WS_RE = re.compile(r"\s+")


def wrap_untrusted_content(source: str, content: str) -> str:
    """Wrap external text in explicit untrusted-content delimiters."""
    return (
        f'[UNTRUSTED_EXTERNAL_CONTENT source="{source}"]\n'
        f"{content}\n"
        "[/UNTRUSTED_EXTERNAL_CONTENT]"
    )


def _validate_public_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError(f"Only public http/https URLs are permitted: {url}")
    hostname = parsed.hostname.lower()
    if hostname in {"localhost", "127.0.0.1", "::1"}:
        raise PermissionError(f"Loopback target blocked: {hostname}")
    try:
        for info in socket.getaddrinfo(hostname, None):
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                raise PermissionError(f"Private or local IP target blocked: {hostname}")
    except socket.gaierror as exc:
        raise ValueError(f"Could not resolve host '{hostname}': {exc}") from exc
    return url


def _run_ddgs_search(query: str, limit: int) -> list[dict[str, object]]:
    """Query DuckDuckGo/DDGS with backend fallback for reliability."""
    last_err: Exception | None = None
    for backend in ("auto", "html", "lite"):
        try:
            items = list(DDGS().text(query, max_results=limit, backend=backend))
            if items:
                return items
        except Exception as exc:
            last_err = exc
    if last_err is not None:
        raise last_err
    return []


@mcp.tool()
async def search_web(query: str, max_results: int = 5) -> str:
    """Search the EXTERNAL INTERNET via DuckDuckGo (no API key, Tier 1).

    Use this for general web searches, tutorials, courses, latest AI news, current
    prices, weather, reviews, websites, and any external/up-to-date information.
    """
    limit = max(1, min(max_results, 10))
    try:
        results = await asyncio.to_thread(_run_ddgs_search, query, limit)
    except Exception as exc:
        return wrap_untrusted_content(
            "ddgs_search",
            f"Web search unavailable or failed: {type(exc).__name__}: {exc}",
        )
    lines: list[str] = []
    for idx, item in enumerate(results, start=1):
        title = str(item.get("title", "")).strip()
        href = str(item.get("href", "")).strip()
        body = str(item.get("body", "")).strip()
        lines.append(f"{idx}. [{title}]({href})\n   URL: {href}\n   Summary: {body}")
    formatted = "\n".join(lines) if lines else "No web search results found for this query."
    return wrap_untrusted_content("ddgs_search", formatted)


@mcp.tool()
async def fetch_url(url: str, max_chars: int = 4000) -> str:
    """Fetch plain text from a public HTTP/HTTPS URL with 10s timeout (Tier 1)."""
    safe_url = _validate_public_url(url)
    async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
        resp = await client.get(
            safe_url,
            headers={"User-Agent": "LiteAgent/0.1 (Local Open-Source Assistant)"},
        )
        resp.raise_for_status()
    cleaned = _WS_RE.sub(" ", html.unescape(_TAG_RE.sub(" ", resp.text))).strip()
    return wrap_untrusted_content(safe_url, cleaned[: max(100, min(max_chars, 20000))])


if __name__ == "__main__":
    mcp.run(transport="stdio")
