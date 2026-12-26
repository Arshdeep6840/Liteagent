"""Open-source web search and fetch MCP server (Tier 1) with untrusted delimiters."""

from __future__ import annotations

import asyncio
import html
import ipaddress
import re
import socket
from datetime import UTC, datetime, timedelta, timezone
from urllib.parse import urlparse

import httpx
from ddgs import DDGS
from mcp.server.mcpserver import MCPServer

mcp = MCPServer("web_search")

_TAG_RE = re.compile(r"<(script|style)[^>]*>.*?</\1>|<[^>]+>", re.IGNORECASE | re.DOTALL)
_WS_RE = re.compile(r"\s+")
_NEWS_STOPWORDS = frozenset(
    {
        "the", "a", "an", "of", "in", "on", "to", "for", "and", "or", "is", "are",
        "was", "were", "with", "at", "by", "from", "as", "it", "its", "this", "that",
        "after", "over", "into", "about", "new", "news", "latest", "breaking", "today",
    }
)
_GENERIC_HOME_PATHS = frozenset(
    {
        "", "/", "/news", "/news/", "/home", "/home/", "/latest", "/latest/",
        "/world", "/world/", "/india", "/india/", "/us", "/us/", "/uk", "/uk/",
        "/top-stories", "/top-stories/", "/headlines", "/headlines/",
        "/index", "/index.html", "/index.htm", "/index.php",
    }
)


def _is_individual_article_url(url: str) -> bool:
    """Reject generic news portal homepages/section roots in favor of article URLs."""
    parsed = urlparse((url or "").strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    path = (parsed.path or "").lower().rstrip("/")
    if f"{path}/" in _GENERIC_HOME_PATHS or path in _GENERIC_HOME_PATHS:
        return False
    # Require either a multi-segment path or a slug/id path segment.
    segments = [seg for seg in path.split("/") if seg]
    if not segments:
        return False
    if len(segments) == 1 and len(segments[0]) < 16 and not any(ch.isdigit() for ch in segments[0]):
        return False
    return True


def _headline_tokens(title: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", (title or "").lower())
    return {w for w in words if len(w) > 2 and w not in _NEWS_STOPWORDS}


def _is_duplicate_story(title: str, seen_token_sets: list[set[str]]) -> bool:
    tokens = _headline_tokens(title)
    if not tokens:
        return False
    for prev in seen_token_sets:
        union = tokens | prev
        if not union:
            continue
        if len(tokens & prev) / len(union) >= 0.58:
            return True
    return False


def _parse_pub_datetime(raw_date: str, local_tz: timezone | datetime) -> datetime | None:
    text = (raw_date or "").strip()
    if not text:
        return None
    normalized = text.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    tzinfo = local_tz if isinstance(local_tz, timezone) else local_tz.tzinfo
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(tzinfo) if tzinfo is not None else dt


def _run_ddgs_news(query: str, limit: int, timelimit: str | None) -> list[dict[str, object]]:
    """Query DuckDuckGo/DDGS News with graceful timelimit fallback."""
    kwargs: dict[str, object] = {"max_results": limit}
    if timelimit in {"d", "w", "m"}:
        kwargs["timelimit"] = timelimit
    items = list(DDGS().news(query, **kwargs))
    return items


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


async def _search_news_impl(
    query: str,
    max_results: int = 5,
    timelimit: str = "d",
    timezone_offset_minutes: int | None = None,
) -> str:
    """Core news search implementation with optional timezone offset override."""
    limit = max(1, min(max_results, 10))
    fetch_limit = min(20, max(limit * 3, 10))
    if timezone_offset_minutes is not None:
        clamped = max(-840, min(840, timezone_offset_minutes))
        local_tz = timezone(timedelta(minutes=clamped))
        now_local = datetime.now(local_tz)
    else:
        now_local = datetime.now().astimezone()
        local_tz = timezone(now_local.utcoffset() or timedelta(0))

    today_str = now_local.strftime("%Y-%m-%d")
    tz_label = now_local.strftime("%Z") or now_local.strftime("UTC%z")

    requested_tl = timelimit if timelimit in {"d", "w", "m"} else "d"
    raw_items: list[dict[str, object]] = []
    used_tl = requested_tl
    try:
        raw_items = await asyncio.to_thread(_run_ddgs_news, query, fetch_limit, requested_tl)
        if not raw_items and requested_tl == "d":
            used_tl = "w"
            raw_items = await asyncio.to_thread(_run_ddgs_news, query, fetch_limit, "w")
    except Exception as exc:
        return wrap_untrusted_content(
            "ddgs_news",
            f"News search unavailable or failed: {type(exc).__name__}: {exc}. "
            "Do NOT substitute generic news portal homepages or invent headlines.",
        )

    articles_today: list[dict[str, str]] = []
    articles_older: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    seen_titles: list[set[str]] = []

    for item in raw_items:
        title = str(item.get("title", "")).strip()
        url = str(item.get("url", item.get("href", ""))).strip()
        body = str(item.get("body", "")).strip()
        source = str(item.get("source", "")).strip() or (urlparse(url).hostname or "Unknown")
        raw_date = str(item.get("date", "")).strip()

        if not title or not url or url in seen_urls:
            continue
        if not _is_individual_article_url(url):
            continue
        if _is_duplicate_story(title, seen_titles):
            continue

        pub_dt = _parse_pub_datetime(raw_date, local_tz)
        if pub_dt is not None:
            pub_date_str = pub_dt.strftime("%Y-%m-%d")
            pub_display = f"{pub_dt.strftime('%Y-%m-%d %H:%M')} {tz_label}"
            is_today = pub_date_str == today_str
        else:
            pub_display = raw_date or "Publication date unverified"
            is_today = False

        entry = {
            "title": title,
            "url": url,
            "body": body,
            "source": source,
            "pub_display": pub_display,
            "is_today": "yes" if is_today else "no",
        }
        seen_urls.add(url)
        seen_titles.append(_headline_tokens(title))
        if is_today:
            articles_today.append(entry)
        else:
            articles_older.append(entry)

    # Prioritize today's articles; only pad with recent older articles clearly labeled.
    ordered = (articles_today + articles_older)[:limit]
    if not ordered:
        return wrap_untrusted_content(
            "ddgs_news",
            f"No verified individual news articles found for '{query}' "
            f"(local date: {today_str} {tz_label}). Try an alternative reputable news query, "
            "and clearly tell the user if no current news could be verified. "
            "Do NOT substitute news website homepages or fabricate headlines.",
        )

    header = [
        f"Topic: {query}",
        f"Local Date: {today_str} ({tz_label})",
        f"Window searched: {'past 24 hours' if used_tl == 'd' else 'past 7 days (fallback)'}",
        f"Articles published today: {len(articles_today)} | "
        f"Total unique verified articles returned: {len(ordered)}",
    ]
    if not articles_today:
        header.append(
            "NOTE: No articles with verified publication date matching today "
            f"({today_str}) were returned. Label the publication dates clearly."
        )
    if len(ordered) < 3:
        header.append(
            f"NOTE: Only {len(ordered)} unique article(s) found; try an alternative "
            "query if needed and state clearly if fewer than 3 could be verified."
        )

    lines: list[str] = ["\n".join(header), ""]
    for idx, art in enumerate(ordered, start=1):
        freshness = "Published today" if art["is_today"] == "yes" else "Earlier publication"
        lines.append(
            f"{idx}. [{art['title']}]({art['url']})\n"
            f"   Source: {art['source']}\n"
            f"   Publication Time: {art['pub_display']} ({freshness}; updated time not verified)\n"
            f"   Summary: {art['body']}\n"
            f"   Direct Article URL: {art['url']}"
        )
    return wrap_untrusted_content("ddgs_news", "\n".join(lines))


@mcp.tool()
async def search_news(
    query: str,
    max_results: int = 5,
    timelimit: str = "d",
) -> str:
    """Search VERIFIED INDIVIDUAL NEWS ARTICLES via DuckDuckGo News (no API key, Tier 1).

    Always use this for today's news, latest news, breaking news, or news about a
    specific location. Rejects generic news portal homepages, deduplicates repeated
    stories across outlets, and reports publication dates in the host's local time.
    """
    return await _search_news_impl(
        query=query,
        max_results=max_results,
        timelimit=timelimit,
    )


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
