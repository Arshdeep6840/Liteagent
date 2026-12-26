"""Natural-language typo normalization, intent classification, and tool-scope routing."""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

IntentKind = Literal[
    "web_search",
    "rag_search",
    "both",
    "device_action",
    "message",
    "general",
]

# Exact high-frequency typo corrections for everyday & intent words.
_TYPO_MAP: dict[str, str] = {
    # Everyday phrases & nouns
    "ticked": "ticket",
    "tiket": "ticket",
    "tikets": "tickets",
    "tickts": "tickets",
    "pric": "price",
    "pirce": "price",
    "prics": "prices",
    "tommorow": "tomorrow",
    "tomorow": "tomorrow",
    "tommorrow": "tomorrow",
    "tmrw": "tomorrow",
    "tmr": "tomorrow",
    "todya": "today",
    "weahter": "weather",
    "wheather": "weather",
    "wether": "weather",
    "forcast": "forecast",
    "newz": "news",
    "moive": "movie",
    "movi": "movie",
    "movice": "movie",
    "movei": "movie",
    "tcket": "ticket",
    "tikt": "ticket",
    "prce": "price",
    "priec": "price",
    "pice": "price",
    "wht": "what",
    # Tech & web apps
    "youtub": "youtube",
    "youtbe": "youtube",
    "ytube": "youtube",
    "utube": "youtube",
    "pyhton": "python",
    "pythn": "python",
    "pthon": "python",
    "pytohn": "python",
    "javascirpt": "javascript",
    "gogle": "google",
    "googl": "google",
    "googel": "google",
    "whtasapp": "whatsapp",
    "whatsap": "whatsapp",
    "whatapp": "whatsapp",
    "whastapp": "whatsapp",
    "githb": "github",
    "contect": "contact",
    "contct": "contact",
    "cntact": "contact",
    "messege": "message",
    "mesage": "message",
    "messge": "message",
    "rely": "reply",
    "rply": "reply",
    "modle": "model",
    "modles": "models",
    "tutrial": "tutorial",
    "tutrials": "tutorials",
    "tutoiral": "tutorial",
    "tutorail": "tutorial",
    "tutorails": "tutorials",
    "tutoral": "tutorial",
    "tutorals": "tutorials",
    "cours": "course",
    "corse": "course",
    "corses": "courses",
    "coures": "courses",
    "coursess": "courses",
    # Action / search verbs
    "serch": "search",
    "seach": "search",
    "saerch": "search",
    "sarch": "search",
    "serach": "search",
    "fnd": "find",
    "fnid": "find",
    "lates": "latest",
    "latset": "latest",
    "letest": "latest",
    "currnt": "current",
    "curent": "current",
    "recnt": "recent",
    "onlien": "online",
    "opne": "open",
    "opn": "open",
    "launc": "launch",
    # Local / RAG words
    "uploded": "uploaded",
    "uplaoded": "uploaded",
    "uploade": "uploaded",
    "documnet": "document",
    "documnets": "documents",
    "documenation": "documentation",
    "documentaion": "documentation",
    "documntation": "documentation",
    "knowlege": "knowledge",
    "knowledg": "knowledge",
    "knowladge": "knowledge",
    "projct": "project",
    "poject": "project",
    "fiels": "files",
    "notess": "notes",
    "compar": "compare",
    "comapre": "compare",
}

# Only fuzzy-match against safe intent-anchor keywords (prevents mangling user nouns).
_FUZZY_ANCHORS: tuple[str, ...] = (
    "search",
    "tutorial",
    "latest",
    "tomorrow",
    "weather",
    "ticket",
    "movie",
    "price",
    "youtube",
    "python",
    "uploaded",
    "documentation",
    "knowledge",
    "compare",
    "course",
)

_TOKEN_RE = re.compile(r"[A-Za-z0-9']+")

WEB_TOOLS = frozenset({"search_web", "search_news", "fetch_url"})
RAG_TOOLS = frozenset({"search_knowledge_base", "list_files", "read_file", "search_files"})
BOTH_TOOLS = WEB_TOOLS | RAG_TOOLS
MESSAGE_TOOLS = frozenset(
    {"whatsapp_resolve_contact", "whatsapp_send_message", "mobile_list_adb_devices"}
)

# News-specific intent detection (today's/latest/breaking/location news).
_NEWS_QUERY_RE = re.compile(
    r"\b(?:"
    r"news|headlines?|breaking\s+stories|current\s+events"
    r"|what(?:'s|\s+is|\s+are)?\s+happening\s+(?:today|now|in\b)"
    r"|what\s+happened\s+(?:today|yesterday|this\s+week)"
    r"|daily\s+(?:brief|digest|roundup|update|updates)"
    r")\b",
    re.IGNORECASE,
)

NEWS_SEARCH_QUALITY_RULE = """
News Search Quality Rule:
1. Call `search_news` FIRST to retrieve actual individual news articles (NOT news homepages).
2. Prioritize articles published today in the user's local date and timezone.
3. Verify publication dates and distinguish publication dates from updated dates.
4. Retrieve at least 3 relevant unique stories when available.
5. Extract the actual headline, key facts, location (if stated), publication time, and source.
6. Provide 2-3 informative sentences summarizing every story.
7. Link directly to the individual article URL as [Headline](URL), NOT a news portal homepage.
8. Include citations/source links for every reported story.
9. Avoid repeating the same story from multiple outlets.
10. Never invent headlines, dates, events, or article URLs.
If no current news is found:
- Try an alternative query via `search_news` (e.g. broader topic or `timelimit="w"`).
- Clearly state when current news could not be verified.
- Never substitute generic news website links for actual news.
Response format:
- Heading with topic and current local date.
- Numbered headlines.
- 2-3 sentences summarizing each story.
- Source name and publication time.
- Direct article link.
A list of news websites is NOT a valid answer to a request for news.
""".strip()


def build_news_routing_note(now: datetime | None = None) -> str:
    """Build the news routing directive anchored to the user's local date/timezone."""
    local_now = now if now is not None else datetime.now().astimezone()
    date_str = local_now.strftime("%Y-%m-%d")
    tz_label = local_now.strftime("%Z") or local_now.strftime("UTC%z")
    return (
        f"ROUTING DIRECTIVE: The user is asking for NEWS (current local date: "
        f"{date_str} {tz_label}). Call `search_news` with a clean topic/location query "
        "(and `timelimit='d'` first to prioritize today's articles). Optionally call "
        "`fetch_url` only if you need to verify publication vs updated dates or missing facts.\n"
        f"{NEWS_SEARCH_QUALITY_RULE}\n"
        "Do NOT use or mention local RAG/knowledge base. Never claim a search ran unless "
        "`search_news` or `search_web` was actually invoked."
    )

# Strong local/internal/owned-document signals -> RAG / file search.
_RAG_STRONG_RE = re.compile(
    r"\b(?:"
    r"my\s+(?:(?:uploaded|saved|indexed|local|personal|internal|project|course|study|class|"
    r"meeting|work)\s+)+"
    r"(?:pdf|pdfs|file|files|doc|docs|document|documents|notes|repo|codebase|report|reports|data)"
    r"|my\s+(?:pdf|pdfs|doc|docs|document|documents|documentation|notes|knowledge(?:\s+base)?|"
    r"workspace|files|course\s+notes|project\s+docs?|project\s+documentation)"
    r"|uploaded\s+(?:pdf|pdfs|file|files|doc|docs|document|documents|notes|report|reports)"
    r"|saved\s+(?:pdf|pdfs|file|files|doc|docs|document|documents|notes)"
    r"|indexed\s+(?:pdf|pdfs|file|files|doc|docs|document|documents|notes)"
    r"|local\s+(?:knowledge(?:\s+base)?|docs?|documents?|notes|pdf|pdfs|files?)"
    r"|internal\s+(?:knowledge(?:\s+base)?|docs?|documentation|documents?|notes|wiki)"
    r"|knowledge\s+base"
    r"|project\s+(?:docs?|documentation|readme|notes|architecture|spec|specs)"
    r"|in\s+(?:my|the)\s+(?:workspace|repo|repository|knowledge\s+base)"
    r"|according\s+to\s+my\s+\w+"
    r"|what\s+does\s+my\s+[\w\s]{1,40}\s+say"
    r")\b",
    re.IGNORECASE,
)

# Explicit web/external search intent.
_WEB_EXPLICIT_RE = re.compile(
    r"\b(?:"
    r"search\s+(?:the\s+)?(?:web|internet|online|google|for)"
    r"|find\s+online"
    r"|look\s*up"
    r"|google\b"
    r"|browse\s+(?:for|the\s+web|online)"
    r"|search\b"
    r"|find\s+(?:the\s+)?(?:best|latest|top|recent|current|cheap|cheapest|good|free|new)\b"
    r"|find\s+[\w\s]{1,50}\b(?:tutorial|tutorials|course|courses|news|price|prices|reviews?|"
    r"website|websites|url|link|models?|guides?|articles?|videos?|docs?)\b"
    r"|compare\s+(?:them|these|it|those)\s+with\b"
    r")\b",
    re.IGNORECASE,
)

# Current, live, external, or location-specific information signals.
_CURRENT_INFO_RE = re.compile(
    r"\b(?:"
    r"latest|recent|newest|trending|breaking"
    r"|today|tonight|tomorrow|this\s+week|this\s+month|right\s+now|currently|current"
    r"|live\s+(?:score|price|weather|news|status|updates?)"
    r"|news|headlines|updates?"
    r"|price|prices|pricing|cost|costs|ticket\s+price|ticket\s+prices"
    r"|weather|forecast|temperature|rain\s+today|rain\s+tomorrow"
    r"|stock\s+price|crypto\s+price|bitcoin\s+price|exchange\s+rate"
    r"|who\s+won|release\s+date|schedule|showtimes?"
    r"|near\s+me|nearby"
    r"|best\s+[\w\s]{1,35}\b(?:courses?|tutorials?|models?|laptops?|phones?|tools?|frameworks?)"
    r"|tutorial|tutorials|courses?"
    r"|website|websites|official\s+site|homepage"
    r"|202[5-9]|2030"
    r")\b",
    re.IGNORECASE,
)

# Explicit PC/mobile/device/browser-launch commands that belong to device control.
_DEVICE_ACTION_RE = re.compile(
    r"^\s*(?:please\s+|can\s+you\s+|could\s+you\s+)?(?:"
    r"(?:open|launch|start|close|minimize|focus|switch\s+to)\s+(?!online\b|results?\b)"
    r"|(?:get|check|show)\s+(?:my\s+)?(?:pc|system|computer|cpu|ram|memory|disk|battery)"
    r"|(?:pc|system)\s+status"
    r"|list\s+(?:open\s+)?(?:desktop\s+)?windows?"
    r"|list\s+(?:running\s+)?processes"
    r"|list\s+(?:my\s+|the\s+)?workspace\s+files?"
    r"|take\s+(?:a\s+)?screenshot|capture\s+screenshot"
    r"|run\s+(?:a\s+)?(?:shell|cmd|powershell|bash|terminal)\s+command"
    r"|execute\s+(?:a\s+)?command"
    r"|find\s+(?:all\s+)?duplicate\s+(?:files|images)"
    r")\b",
    re.IGNORECASE,
)

# Mixed-query connector ("and compare", "vs my", "with my uploaded", etc.)
_MIXED_WEB_LOCAL_RE = re.compile(
    r"\b(?:and\s+compare|compare\s+(?:them|those|that|it|these)?\s*(?:with|to|against)|"
    r"vs\.?\s+my|versus\s+my|alongside\s+my|cross[- ]check\s+with)\b",
    re.IGNORECASE,
)

# Explicit "search web / find X" paired with local reference.
_EXTERNAL_CLAUSE_RE = re.compile(
    r"\b(?:search\s+(?:the\s+)?(?:web|online|internet)|find\s+(?:the\s+)?(?:latest|best|top|new)?\s*"
    r"[\w\s]{1,35}(?:tutorials?|courses?|news|models?|prices?|guides?|articles?|docs?)|"
    r"look\s*up\s+(?:the\s+)?(?:latest|online|current)|latest\s+[\w\s]{1,30}\s+news)\b",
    re.IGNORECASE,
)

_RAG_VERB_STRIP_RE = re.compile(
    r"^\s*(?:search|find|check|read|look\s+in|query)\s+",
    re.IGNORECASE,
)
_WEB_LEAD_STRIP_RE = re.compile(
    r"^\s*(?:please\s+|can\s+you\s+|could\s+you\s+)?"
    r"(?:search\s+(?:the\s+)?(?:web|internet|online)\s+(?:for\s+)?|"
    r"search\s+(?:google\s+)?for\s+|search\s+|find\s+online\s+|find\s+|"
    r"look\s*up\s+|google\s+)",
    re.IGNORECASE,
)


# Messaging intent patterns (WhatsApp / reply / send / tell).
# Quoted message text is extracted verbatim from the ORIGINAL prompt to preserve
# Roman Punjabi, Hinglish, Hindi, and informal spelling without mangling it.
_MSG_TRIGGER_RE = re.compile(
    r"\b(?:reply\s+to|send\s+(?:a\s+)?(?:whatsapp\s+)?(?:message|msg)|"
    r"tell\s+(?:contact\s+)?|message\s+(?:contact\s+)?|msg\s+(?:contact\s+)?|"
    r"whatsapp\s+(?:contact\s+)?)\b",
    re.IGNORECASE,
)

_RECIPIENT_PATTERN = r"(?P<recipient>[A-Za-z0-9+][A-Za-z0-9 ._\-+()]{0,64}?)"
_INLINE_PHONE_RE = re.compile(r"\(\s*(\+?[\d][\d\s\-]{6,18}\d)\s*\)")

_MSG_QUOTED_RE = re.compile(
    r"""^\s*(?:please\s+|can\s+you\s+|could\s+you\s+)?"""
    r"""(?:reply\s+to|send\s+(?:a\s+)?(?:whatsapp\s+)?(?:message|msg)\s+to|"""
    r"""message|msg|tell|whatsapp)\s+"""
    r"""(?:(?:my\s+)?(?:contact|contect|friend)\s+)?"""
    + _RECIPIENT_PATTERN
    + r"""\s+(?:on\s+(?:whatsapp|whatsap|whtasapp|whatapp|whastapp)\s+)?"""
    r"""(?:(?:that|saying|with|:|,)\s*)?"""
    r"""(?P<q>["“'‘])(?P<msg>[^"”'’]+?)(?:["”'’])\s*"""
    r"""(?:\s+on\s+(?:whatsapp|whatsap|whtasapp|whatapp|whastapp))?[.!? ]*$""",
    re.IGNORECASE,
)

_MSG_QUOTED_MSG_FIRST_RE = re.compile(
    r"""^\s*(?:please\s+|can\s+you\s+|could\s+you\s+)?"""
    r"""(?:send|reply)\s+(?:a\s+)?(?:(?:whatsapp|whatsap)\s+)?"""
    r"""(?P<q>["“'‘])(?P<msg>[^"”'’]+?)(?:["”'’])\s+to\s+"""
    r"""(?:(?:my\s+)?(?:contact|contect|friend)\s+)?"""
    + _RECIPIENT_PATTERN
    + r"""\s*(?:\s+on\s+(?:whatsapp|whatsap|whtasapp|whatapp|whastapp))?[.!? ]*$""",
    re.IGNORECASE,
)

_MSG_UNQUOTED_RE = re.compile(
    r"""^\s*(?:please\s+|can\s+you\s+|could\s+you\s+)?"""
    r"""(?:reply\s+to|send\s+(?:a\s+)?(?:whatsapp\s+)?(?:message|msg)\s+to|"""
    r"""message|msg|tell|whatsapp)\s+"""
    r"""(?:(?:my\s+)?(?:contact|contect|friend)\s+)?"""
    + _RECIPIENT_PATTERN
    + r"""\s+(?:on\s+(?:whatsapp|whatsap|whtasapp|whatapp|whastapp)\s+)?"""
    r"""(?:that|saying|:)\s+"""
    r"""(?P<msg>.+?)\s*(?:\s+on\s+(?:whatsapp|whatsap|whtasapp|whatapp|whastapp))?[.!]*$""",
    re.IGNORECASE,
)

_MSG_UNQUOTED_MSG_FIRST_RE = re.compile(
    r"""^\s*(?:please\s+|can\s+you\s+|could\s+you\s+)?"""
    r"""(?:send|sent|reply)\s+(?:a\s+)?(?P<msg>.+?)\s+(?:message|msg|messege|mesage)\s+to\s+"""
    r"""(?:(?:my\s+)?(?:contact|contect|friend)\s+)?"""
    + _RECIPIENT_PATTERN
    + r"""\s+on\s+(?:whatsapp|whatsap|whtasapp|whatapp|whastapp)[.!? ]*$""",
    re.IGNORECASE,
)

_MSG_ONLY_RECIPIENT_RE = re.compile(
    r"""^\s*(?:please\s+|can\s+you\s+|could\s+you\s+)?"""
    r"""(?:reply\s+to|send\s+(?:a\s+)?(?:whatsapp\s+)?(?:message|msg)\s+to|"""
    r"""message|msg|whatsapp)\s+"""
    r"""(?:(?:my\s+)?(?:contact|contect|friend)\s+)?"""
    + _RECIPIENT_PATTERN
    + r"""\s+on\s+(?:whatsapp|whatsap|whtasapp|whatapp|whastapp)[.!? ]*$""",
    re.IGNORECASE,
)

_WHATSAPP_MENTION_RE = re.compile(
    r"\b(?:whatsapp|whatsap|whtasapp|whatapp|whastapp)\b",
    re.IGNORECASE,
)


@dataclass(slots=True)
class IntentDecision:
    """Resolved natural-language intent and strict tool-scope routing decision."""

    intent: IntentKind
    normalized_prompt: str
    web_query: str | None = None
    rag_query: str | None = None
    recipient: str | None = None
    recipient_phone: str | None = None
    message_text: str | None = None
    platform: str | None = None
    is_reply: bool = False
    is_news: bool = False
    needs_current_info: bool = False
    confidence: float = 0.8
    reason: str = ""
    allowed_tools: frozenset[str] | None = None
    routing_note: str = ""


def _parse_messaging_intent(raw_prompt: str) -> IntentDecision | None:
    """Parse messaging intents while preserving exact message text verbatim."""
    raw = raw_prompt.strip()
    if not raw:
        return None
    has_wa = bool(_WHATSAPP_MENTION_RE.search(raw))
    has_trigger = bool(_MSG_TRIGGER_RE.search(raw)) or bool(
        re.search(r"\b(?:send|reply|rply|rely|message|msg|messege|mesage|tell)\b", raw, re.I)
    )
    lead_match = re.match(r"^\s*(?:reply\s+to|message|msg|tell)\b", raw, re.I)
    if not (has_trigger and (has_wa or lead_match)):
        return None

    is_reply = bool(re.match(r"^\s*(?:please\s+)?(?:reply|rply|rely)\b", raw, re.I))
    platform = "whatsapp" if has_wa else None

    for pattern in (
        _MSG_QUOTED_RE,
        _MSG_QUOTED_MSG_FIRST_RE,
        _MSG_UNQUOTED_MSG_FIRST_RE,
        _MSG_UNQUOTED_RE,
    ):
        m = pattern.match(raw)
        if m:
            raw_recipient = m.group("recipient").strip(" ,:-")
            m_phone = _INLINE_PHONE_RE.search(raw_recipient)
            recipient_phone = m_phone.group(1).strip() if m_phone else None
            recipient = (
                _INLINE_PHONE_RE.sub("", raw_recipient).strip(" ,:-")
                if m_phone
                else raw_recipient
            ) or raw_recipient
            # Preserve exact user message text (no typo rewriting or translation!).
            message_text = m.group("msg").strip()
            # Guard against "open whatsapp and search" or empty recipient/msg
            if not recipient or not message_text:
                continue
            if recipient.lower() in {"on", "the", "a", "an", "to"}:
                continue
            return IntentDecision(
                intent="message",
                normalized_prompt=raw,
                recipient=recipient,
                recipient_phone=recipient_phone,
                message_text=message_text,
                platform=platform or "whatsapp",
                is_reply=is_reply,
                confidence=0.96,
                reason="messaging_intent_with_body",
                allowed_tools=MESSAGE_TOOLS,
                routing_note=(
                    "ROUTING DIRECTIVE: The user wants to send/reply a message via WhatsApp. "
                    "Do NOT rewrite, translate, or give manual instructions. Preserve the exact "
                    "user message verbatim (Roman Punjabi/Hinglish/Hindi/English). Resolve the "
                    "recipient with `whatsapp_resolve_contact` first, then send via "
                    "`whatsapp_send_message` (Tier 2 confirmation). Never claim delivered unless "
                    "the tool actually confirmed delivery."
                ),
            )

    m_only = _MSG_ONLY_RECIPIENT_RE.match(raw)
    if m_only:
        recipient = m_only.group("recipient").strip(" ,:-")
        return IntentDecision(
            intent="message",
            normalized_prompt=raw,
            recipient=recipient,
            message_text=None,
            platform=platform or "whatsapp",
            is_reply=is_reply,
            confidence=0.88,
            reason="messaging_intent_missing_body",
            allowed_tools=MESSAGE_TOOLS,
            routing_note=(
                f"ROUTING DIRECTIVE: The user wants to message {recipient} on WhatsApp but did "
                "not specify the message text. Ask concisely what message to send. Do NOT give "
                "manual instructions to open WhatsApp."
            ),
        )

    return None


def normalize_user_text(text: str) -> str:
    """Normalize common everyday typos and informal spelling without mangling nouns."""
    if not text:
        return ""

    def _fix_token(match: re.Match[str]) -> str:
        raw = match.group(0)
        low = raw.lower()
        if low in _TYPO_MAP:
            return _TYPO_MAP[low]
        # Skip short words, uppercase acronyms, and words with digits.
        if len(low) < 5 or any(ch.isdigit() for ch in low) or raw.isupper():
            return raw
        if low in _FUZZY_ANCHORS or low.rstrip("s") in _FUZZY_ANCHORS:
            return raw
        close = difflib.get_close_matches(low, _FUZZY_ANCHORS, n=1, cutoff=0.84)
        return close[0] if close else raw

    return _TOKEN_RE.sub(_fix_token, text).strip()


def _extract_web_query(normalized: str) -> str:
    # Trim trailing comparison against local docs so web query stays focused.
    cleaned = re.split(
        r"\b(?:and\s+compare|compare\s+(?:them|these|those|it)?\s*(?:with|to|against)|"
        r"vs\.?\s+my|versus\s+my)\b",
        normalized,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]
    cleaned = _WEB_LEAD_STRIP_RE.sub("", cleaned).strip(" ?!.")
    return cleaned or normalized.strip(" ?!.")


def _extract_rag_query(normalized: str) -> str:
    # Focus on the local/uploaded portion for mixed queries.
    parts = re.split(
        r"\b(?:with|to|against|versus|vs\.?)\s+(?=my\b|uploaded\b|saved\b|local\b)",
        normalized,
        maxsplit=1,
        flags=re.IGNORECASE,
    )
    target = parts[1] if len(parts) > 1 else parts[0]
    target = _RAG_VERB_STRIP_RE.sub("", target).strip(" ?!.")
    return target or normalized.strip(" ?!.")


def classify_intent(prompt: str) -> IntentDecision:
    """Classify user intent deterministically with typo tolerance and zero LLM overhead."""
    # 0. Check messaging intents BEFORE typo normalization so Roman Punjabi/Hinglish/Hindi
    #    message text is preserved verbatim without mangling or translation.
    msg_intent = _parse_messaging_intent(prompt)
    if msg_intent is not None:
        return msg_intent

    normalized = normalize_user_text(prompt)
    if not normalized:
        return IntentDecision(
            intent="general",
            normalized_prompt="",
            confidence=1.0,
            reason="empty",
        )

    # 1. Explicit PC/mobile/app launch commands take priority (e.g. "open youtub", "pc status").
    if _DEVICE_ACTION_RE.match(normalized):
        # Exception: "open website / find X online" when not launching a named app is web.
        if not re.match(r"^\s*(?:please\s+)?search\b", normalized, re.IGNORECASE):
            return IntentDecision(
                intent="device_action",
                normalized_prompt=normalized,
                confidence=0.92,
                reason="explicit_device_action",
                allowed_tools=None,
                routing_note="",
            )

    has_rag = bool(_RAG_STRONG_RE.search(normalized))
    has_web_explicit = bool(_WEB_EXPLICIT_RE.search(normalized))
    has_current = bool(_CURRENT_INFO_RE.search(normalized))
    has_external_clause = bool(_EXTERNAL_CLAUSE_RE.search(normalized))
    has_mixed_connector = bool(_MIXED_WEB_LOCAL_RE.search(normalized))

    # Avoid treating pure "search my uploaded PDF" as web search just because of the word "search".
    pure_local_search = has_rag and not has_mixed_connector and not has_external_clause
    if pure_local_search:
        # Check if user explicitly asked for "search online / web" alongside local docs.
        if re.search(r"\b(?:online|web|internet|google|latest\s+\w+\s+news)\b", normalized, re.I):
            pure_local_search = False

    if pure_local_search:
        return IntentDecision(
            intent="rag_search",
            normalized_prompt=normalized,
            rag_query=_extract_rag_query(normalized),
            needs_current_info=False,
            confidence=0.92,
            reason="local_document_or_knowledge_intent",
            allowed_tools=RAG_TOOLS,
            routing_note=(
                "ROUTING DIRECTIVE: The user is asking about their OWN uploaded, saved, or local "
                "project documents. Call `search_knowledge_base` (and/or `list_files`/`read_file` "
                "if inspecting workspace files). Do NOT claim a file or knowledge search ran "
                "unless you actually invoked the tool."
            ),
        )

    # 2. Mixed query: both external web info AND local/uploaded docs.
    if has_rag and (has_external_clause or has_mixed_connector or has_web_explicit or has_current):
        return IntentDecision(
            intent="both",
            normalized_prompt=normalized,
            web_query=_extract_web_query(normalized),
            rag_query=_extract_rag_query(normalized),
            needs_current_info=True,
            confidence=0.90,
            reason="mixed_web_and_local_intent",
            allowed_tools=BOTH_TOOLS,
            routing_note=(
                "ROUTING DIRECTIVE: This is a MIXED query requiring BOTH external web search and "
                "local knowledge/files. You MUST call `search_web` for current/online information "
                "AND `search_knowledge_base` (or `list_files`/`read_file`) for the user's "
                "uploaded/local documents, then compare both clearly. Present actual web results "
                "with titles, summaries, and clickable [Title](URL) links. Never claim a tool "
                "ran unless you actually called it."
            ),
        )

    # 3. Web search / news / current or location-specific information intent.
    is_news = bool(_NEWS_QUERY_RE.search(normalized))
    if is_news:
        return IntentDecision(
            intent="web_search",
            normalized_prompt=normalized,
            web_query=_extract_web_query(normalized),
            is_news=True,
            needs_current_info=True,
            confidence=0.93,
            reason="news_search",
            allowed_tools=WEB_TOOLS,
            routing_note=build_news_routing_note(),
        )

    if has_web_explicit or has_current:
        return IntentDecision(
            intent="web_search",
            normalized_prompt=normalized,
            web_query=_extract_web_query(normalized),
            needs_current_info=has_current,
            confidence=0.90 if has_web_explicit else 0.80,
            reason="explicit_web_search" if has_web_explicit else "current_or_external_info",
            allowed_tools=WEB_TOOLS,
            routing_note=(
                "ROUTING DIRECTIVE: The user wants EXTERNAL INTERNET information (NOT local "
                "knowledge/RAG). Call `search_web` with a clean query (fixing any typos) and "
                "optionally `fetch_url` to read top results. Present ACTUAL returned results "
                "with titles, short summaries, and clickable [Title](URL) links. Do NOT use or "
                "mention local RAG/knowledge base. Never fabricate URLs or claim a search ran "
                "unless `search_web` was actually invoked and returned results."
            ),
        )

    # 4. General request — keep full toolset available.
    return IntentDecision(
        intent="general",
        normalized_prompt=normalized,
        confidence=0.65,
        reason="general_request",
        allowed_tools=None,
        routing_note="",
    )
