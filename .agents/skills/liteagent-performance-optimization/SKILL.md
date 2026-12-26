---
name: liteagent-performance-optimization
description: Enforces low-latency engineering, Fast Path vs Agent Path routing, pooled streaming, telemetry instrumentation, and non-regressing benchmarks across LiteAgent (FastAPI backend, MCP servers, web UI, admin dashboard, and Flutter desktop/mobile apps). Use whenever developing, debugging, optimizing, reviewing, or extending LiteAgent features that touch request handling, intent routing, model inference, tools, streaming, database queries, caching, or UI responsiveness.
---

# LiteAgent Performance Engineering Skill

## Core Rule

Always implement the **fastest correct solution** using the minimum necessary processing, model calls, tools, context, database queries, and network requests.

**Never sacrifice accuracy, security, permissions, or functionality for speed.**

---

## Key Repository Entry Points

- **Intent & typo normalization:** `liteagent/agent/intent.py`
- **Deterministic instant actions & AST-safe math:** `liteagent/control/fast_actions.py`
- **Fast Path vs Agent Path & streaming runtime:** `liteagent/agent/runtime.py`
- **TTL caches & greeting check:** `liteagent/perf.py`
- **High-resolution stage telemetry:** `liteagent/telemetry.py`
- **Chat SSE endpoint:** `liteagent/api/chat.py`
- **Centralized per-user permissions:** `liteagent/control/permission_manager.py`
- **Live Admin SSE bus:** `liteagent/admin_events.py`
- **Repeatable benchmark harness:** `scripts/benchmark_perf.py`

---

## Fast Execution Strategy

Classify every request into one of two execution paths before invoking an LLM or preparing MCP tool schemas.

### Fast Path
Use for:
- Greetings and casual conversation
- Simple questions, explanations, and summaries
- Arithmetic and calculations (use deterministic AST-safe evaluation — never waste an LLM call on pure math)
- Text transformations
- Basic local desktop operations (e.g., open app/web app, list windows/workspace files)
- Simple status queries (CPU/RAM/disk, health)

Rules:
- Avoid unnecessary LLM calls; prefer deterministic local logic when exact.
- Skip agent planning and Pydantic AI tool-loop overhead for straightforward turns.
- Do **not** attach unrelated MCP tool schemas (on local CPU models, 40+ schemas multiply TTFT by 50x–100x).
- Do **not** run RAG or memory embedding lookups for unrelated questions.
- Stream directly via persistent pooled HTTP clients using a compact cached system prompt and the fastest suitable model.

### Agent Path
Use for:
- Web searches (`search_web`, `fetch_url`)
- Local/uploaded document queries (`search_knowledge_base`, `list_files`, `read_file`)
- Mixed web + local queries (`both`)
- MCP operations, browser automation, computer use, file operations
- WhatsApp/messaging actions
- Multi-step reasoning and complex workflows

Rules:
- Scope `_MCPPolicyToolset` strictly to the tools required for the intent — never dump every server's schema when a subset suffices.
- Reuse initialized MCP workers, model objects, and HTTP client pools.
- Run independent I/O (e.g., model routing, memory lookup, DB writes) concurrently via `asyncio.gather` when safe.
- Preserve sequential dependencies; never parallelize dependent tool steps.
- Avoid redundant tool calls and repeated context/planning loops.
- Stream responses and tool status events as soon as valid output is available.

### Intent Understanding (No Fragile Keyword-Only Logic)
- Normalize typos, informal English, Hinglish, and Roman Punjabi before routing.
- **Never** translate, rewrite, or run fuzzy typo replacement on quoted user message bodies (e.g., WhatsApp replies in Roman Punjabi/Hinglish/Hindi).
- Never merge orphaned/unanswered earlier user prompts with the current turn (`prune_history_to_budget` + `is_standalone_query`).
- Never claim a search, tool execution, or message delivery occurred unless the corresponding tool actually executed and confirmed it.

---

## Model Optimization

- Select the fastest suitable configured model for the task; never hardcode model names.
- Disable hidden reasoning/thinking overhead (e.g., `LITEAGENT_DISABLE_THINKING=true`) for low-latency non-reasoning models such as `qwen3` when appropriate.
- Avoid unnecessary model switching mid-task.
- Reuse `OpenAIProvider`, `OpenAIChatModel`, and `httpx.AsyncClient` keep-alive pools across requests.
- Respect provider capabilities, context limits, and rate limits; enforce explicit timeouts and bounded retries.

---

## Backend Optimization

- Prefer `async` non-blocking I/O; offload CPU/blocking work (`psutil`, `DDGS`, image preprocessing, subprocesses) with `asyncio.to_thread`.
- Keep FastAPI middleware minimal and attach `X-Request-ID` / `X-Process-Time-Ms`.
- Use bounded `TTLCache` for safe read-heavy metadata (health LLM probe, 7-day metrics, empty-memory flag, model list) with clear invalidation on mutation.
- Keep idle Hub memory strictly under **300 MB RSS** (excluding LLM weights).
- Avoid redundant SQLite connections/queries and never fetch entire tables on hot paths.
- Reuse persistent MCP stdio workers and load heavy engines (Playwright, STT/TTS) lazily.
- Minimize unnecessary JSON serialization and prompt rebuilding.

---

## Streaming & Frontend Responsiveness

- Stream SSE token-by-token instead of buffering complete responses.
- Minimize TTFT first, then optimize total latency and throughput.
- Keep web, desktop, mobile, and admin UIs non-blocking:
  - Use optimistic per-row updates for permission toggles and tool switches (with rollback on failure) — never reload or wipe the whole view on a single change.
  - Batch streaming renders via `requestAnimationFrame` (web) or short timer coalescing (Flutter) and preserve scroll position.
  - Use selective SSE updates (`AdminEventBus`) with debouncing, reconnect backoff, and polling fallback for live dashboards.
  - Prevent duplicate requests with in-flight guards / `AbortController` and clean up listeners/subscriptions on unmount.

---

## Performance Monitoring

Instrument every request with `RequestTrace` / `TelemetryStore` (`liteagent/telemetry.py`) without logging API keys, tokens, or private prompts. Measure:
- Intent classification (`intent_ms`)
- Context / memory retrieval (`memory_ms`)
- RAG retrieval (`rag_ms`)
- Model / prompt preparation (`prompt_ms`)
- MCP preparation (`mcp_prep_ms`)
- Model TTFT (`ttft_ms`) and total LLM time (`llm_ms`)
- Model generation (`generation_ms`) and `tokens_per_sec`
- Individual tool execution (`tool_timings`, `tool_ms`)
- Database/cache hit rates (`cache_stats`)
- LLM call count (`llm_calls`) and total end-to-end latency (`total_ms`)

Track mean, median (P50), P95, tokens/sec, error/timeout rates, and cache hit rates in `/api/v1/admin/performance`. Do not double-count overlapping parallel stages.

---

## Performance Targets (Optimization Goals)

Treat these as engineering goals, not guaranteed results (external providers and networks may exceed them):

| Metric | Target |
|---|---:|
| Simple request TTFT | Under 500 ms |
| General request TTFT | Under 1 second |
| Simple response total | Under 1.5 seconds |
| Local tool execution | Under 500 ms |

---

## Security & Permission Non-Negotiables

Performance optimizations must **never** weaken or bypass:
- Per-user tool permission modes (**Always Allow**, **Ask Me**, **Always Reject**)
- Sensitive-operation safeguards and Tier 2 confirmation gates
- Authentication, constant-time Bearer validation, and owner/session isolation
- Canonical path sandboxing (`resolve_safe_path` / `resolve_allowed_path`)
- Global Emergency Stop and per-user Disable All Tools switches

---

## Mandatory Development Checklist

Whenever modifying LiteAgent:
1. Check whether the change adds latency, prompt tokens, LLM calls, or blocking I/O.
2. Avoid unnecessary dependencies, tool schemas, and duplicate requests.
3. Preserve existing Fast Path, scoped Agent Path, caching, and SSE streaming paths.
4. Benchmark affected functionality with `scripts/benchmark_perf.py` (or targeted tests) where practical.
5. Compare before-and-after measurements and report any regression honestly.
6. **Never claim performance improvements without actual measured numbers.**
