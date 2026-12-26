---
trigger: model_decision
description: Apply when working on LiteAgent web/news search tools, intent routing, prompts, or responses involving today's news, latest news, breaking news, or location-specific news.
---

## News Search Quality Rule

When a user asks for today's news, latest news, breaking news, or news about a specific location:

1. Search for actual news articles, not just news websites.
2. Prioritize articles published today, using the user's local date and timezone.
3. Verify publication dates and distinguish publication dates from updated dates.
4. Retrieve at least 3 relevant stories when available.
5. Extract the actual headline, key facts, location, publication time, and source.
6. Provide a short, informative summary for every story.
7. Link directly to the individual article, not the news portal homepage.
8. Include citations or source links for every reported story.
9. Avoid repeating the same story from multiple outlets.
10. Never invent headlines, dates, events, or article URLs.

### If no current news is found
- Search alternative reputable news sources.
- Clearly state when information could not be verified.
- Never substitute generic news website links for actual news.

### Response format
- Heading with topic and current date.
- Numbered headlines.
- Two or three sentences summarizing each story.
- Source name and publication time.
- Direct article link.

### Important
A list of news websites is not a valid answer to a request for news. The response must contain actual, verified news stories.

### LiteAgent Implementation Anchor
- Enforce this rule via the `search_news` MCP tool (`mcp_servers/web_search.py`), news intent detection (`liteagent/agent/intent.py`), and `AUTONOMOUS_SYSTEM_INSTRUCTIONS` (`liteagent/control/planner.py`).
- Preserve untrusted-content wrapping (`[UNTRUSTED_EXTERNAL_CONTENT]`) and `Web Search Tools` permission gates.
