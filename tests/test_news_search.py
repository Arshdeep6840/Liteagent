"""Tests for the News Search Quality Rule, intent detection, and search_news MCP tool."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

from liteagent.agent.intent import WEB_TOOLS, build_news_routing_note, classify_intent
from liteagent.control.permission_manager import categorize_tool
from mcp_servers.web_search import (
    _is_duplicate_story,
    _is_individual_article_url,
    _search_news_impl,
    search_news,
)


@pytest.mark.parametrize(
    "prompt",
    [
        "today's news",
        "latest AI news",
        "Find latest AI news",
        "breaking news in Punjab",
        "news about Chandrayaan",
        "what is happening today in India",
        "top headlines today",
        "todya newz",
    ],
)
def test_news_prompts_set_is_news_and_include_rule(prompt: str) -> None:
    decision = classify_intent(prompt)
    assert decision.intent == "web_search"
    assert decision.is_news is True
    assert decision.allowed_tools == WEB_TOOLS
    assert "search_news" in decision.allowed_tools
    assert "search_news" in decision.routing_note
    assert "News Search Quality Rule" in decision.routing_note
    assert "NOT a news portal homepage" in decision.routing_note


@pytest.mark.parametrize(
    "prompt",
    [
        "Search Python tutorials",
        "movie ticket price",
        "weather tomorrow",
    ],
)
def test_non_news_web_prompts_keep_is_news_false(prompt: str) -> None:
    decision = classify_intent(prompt)
    assert decision.intent == "web_search"
    assert decision.is_news is False
    assert "News Search Quality Rule" not in decision.routing_note


def test_build_news_routing_note_uses_local_date_and_tz() -> None:
    ist = timezone(timedelta(hours=5, minutes=30), name="IST")
    fixed = datetime(2026, 12, 26, 22, 49, tzinfo=ist)
    note = build_news_routing_note(now=fixed)
    assert "2026-12-26" in note
    assert "IST" in note
    assert "Never invent headlines, dates, events, or article URLs" in note


def test_individual_article_url_filter() -> None:
    # Reject homepages and generic section roots
    assert _is_individual_article_url("https://www.bbc.com") is False
    assert _is_individual_article_url("https://www.bbc.com/") is False
    assert _is_individual_article_url("https://www.bbc.com/news") is False
    assert _is_individual_article_url("https://www.bbc.com/news/") is False
    assert _is_individual_article_url("https://timesofindia.indiatimes.com/india") is False
    assert _is_individual_article_url("javascript:alert(1)") is False

    # Accept real individual articles
    assert (
        _is_individual_article_url(
            "https://www.chicagotribune.com/2026/12/26/quantum-computing-cryogenics-illinois/"
        )
        is True
    )
    assert (
        _is_individual_article_url("https://example.org/tech/open-source-ai-release-2026")
        is True
    )


def test_duplicate_story_detection() -> None:
    seen = [{"quantum", "computing", "push", "illinois", "forefront"}]
    assert (
        _is_duplicate_story(
            "Illinois poised to be at the forefront of quantum computing push",
            seen,
        )
        is True
    )
    assert (
        _is_duplicate_story(
            "India launches new weather satellite from Sriharikota",
            seen,
        )
        is False
    )


def test_search_news_categorized_under_web_search_tools() -> None:
    assert categorize_tool("search_news", "web_search") == "Web Search Tools"


async def test_search_news_filters_homepages_dedupes_and_orders_today_first() -> None:
    now_utc = datetime.now(UTC)
    today_iso = now_utc.isoformat()
    old_iso = (now_utc - timedelta(days=3)).isoformat()

    fake_items = [
        # Generic homepage -> must be filtered out
        {
            "title": "Top News Portal",
            "url": "https://news.example.com/news",
            "body": "Homepage",
            "source": "Portal",
            "date": today_iso,
        },
        # Older article
        {
            "title": "Mars rover discovers ancient dried riverbed minerals",
            "url": "https://space.example.com/2026/12/23/mars-rover-riverbed-minerals",
            "body": "Scientists analyzed rock samples showing ancient river deposits.",
            "source": "Space Daily",
            "date": old_iso,
        },
        # Today article 1
        {
            "title": "Open source AI alliance releases lightweight local model benchmark",
            "url": "https://tech.example.com/2026/12/26/open-source-ai-benchmark-release",
            "body": "Maintainers published a reproducible benchmark for small local LLMs.",
            "source": "Tech Wire",
            "date": today_iso,
        },
        # Duplicate of today article 1 from another outlet -> must be deduped
        {
            "title": "Open source AI alliance releases lightweight local model benchmark report",
            "url": "https://mirror.example.org/2026/12/26/ai-alliance-local-model-benchmark",
            "body": "A second outlet covering the same benchmark announcement.",
            "source": "Mirror News",
            "date": today_iso,
        },
    ]

    fake_ddgs = MagicMock()
    fake_ddgs.news.return_value = fake_items
    with patch("mcp_servers.web_search.DDGS", return_value=fake_ddgs):
        out = await _search_news_impl("tech news", max_results=5, timezone_offset_minutes=330)

    assert out.startswith('[UNTRUSTED_EXTERNAL_CONTENT source="ddgs_news"]')
    assert out.endswith("[/UNTRUSTED_EXTERNAL_CONTENT]")
    assert "Top News Portal" not in out
    assert "Mirror News" not in out
    assert "Tech Wire" in out
    assert "Space Daily" in out
    assert "Published today" in out
    assert "Earlier publication" in out
    # Today's article must appear BEFORE the older article
    assert out.index("Tech Wire") < out.index("Space Daily")


async def test_search_news_falls_back_to_week_and_handles_empty_honestly() -> None:
    fake_ddgs = MagicMock()
    fake_ddgs.news.side_effect = [[], []]
    with patch("mcp_servers.web_search.DDGS", return_value=fake_ddgs):
        out = await search_news("hyper niche topic xyz", max_results=3, timelimit="d")

    assert fake_ddgs.news.call_count == 2
    assert "No verified individual news articles found" in out
    assert "Do NOT substitute news website homepages" in out
