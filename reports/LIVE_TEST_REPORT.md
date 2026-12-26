# LiteAgent — Live Functional Test Report

**Date:** 2026-12-26 (IST, `Asia/Kolkata`)  
**Hub Under Test:** `http://127.0.0.1:8000` (FastAPI + Uvicorn + SQLite WAL schema v6 + 9/9 live stdio MCP servers)  
**Real Model Provider:** Local Ollama (`http://127.0.0.1:11434`) — `qwen3:1.7b`, `nomic-embed-text:latest`  
**Testing Policy:** 100% real execution against the live running Hub, real SQLite database, real Ollama inference, real DuckDuckGo/Yahoo/Bing search & news, real MCP servers, and real headless Chromium via Playwright. Zero mocks, zero fake responses, zero exposed secrets. Disposable test files/sessions/tokens/devices were cleaned up after testing; the user's real `developer_profile` was preserved and restored.

---

## 1. Test Summary

| Category | Count |
|---|---:|
| **Total live checks executed** | **48** |
| **Passed (after fixes & retests)** | **45** |
| **Failed (open bugs)** | **0** |
| **Blocked (missing hardware / optional extras)** | **3** |
| **Not implemented** | **0** |

> All **5 real bugs** discovered during Pass 1 (including a fast-action permission bypass and 1.7B news hallucination) were fixed in the codebase and **retested live** to confirm `PASSED`.

---

## 2. Detailed Results

### A. Backend, Security, Auth & Multi-User Isolation

| Feature | Test performed | Actual result | Status | Evidence |
|---|---|---|---|---|
| Health endpoint | `GET /api/v1/health` | `status=ok`, `active_model=qwen3:1.7b`, `rss=164.14 MB`, `schema_version=6`, `wal`, `mcp=9/9` | **PASSED** | HTTP 200 |
| Auth guard | Missing & invalid Bearer token on `/api/v1/sessions` | `missing=401`, `invalid=401` | **PASSED** | Constant-time rejection |
| Self-service tokens | Generate 2 distinct personal tokens & verify `/api/v1/tokens/me` | Distinct `user_id` UUIDs issued; revoked cleanly on teardown | **PASSED** | HTTP 200 |
| Session CRUD & isolation | User A creates/renames session; User B lists & attempts read | `create=201`, `rename=200`, `user_b_sees=False`, `user_b_read=404` | **PASSED** | Strict owner scoping |
| Input & error validation | Empty prompt, 200 KB prompt, nonexistent session, wrong admin password | `empty=422`, `long=422`, `bad_sess=404`, `bad_adm=401` | **PASSED** | Graceful errors, no crash |
| Models endpoint | `GET /api/v1/models` | Returned 2 live local Ollama models | **PASSED** | HTTP 200 |
| Resource budget | Idle Hub RSS after full benchmark load | `181.34 MB` (budget `< 300 MB`) | **PASSED** | `/api/v1/health` |

### B. Live AI Models, Routing, Quality & Error Handling (`qwen3:1.7b`)

| Feature | Test performed | Actual result | Status | Evidence |
|---|---|---|---|---|
| Greeting (fast mode) | `"Hi"` | `route=fast`, natural greeting, `TTFT=599.1 ms` | **PASSED** | Median TTFT `223.8 ms` (10 runs) |
| General knowledge | `"Explain Python in two sentences."` | Accurate 2-sentence answer, `route=fast`, `TTFT=477.5 ms` | **PASSED** | Median TTFT `219.6 ms` (5 runs) |
| Mathematics (fixed) | `"What is 157 multiplied by 284?"` | Exact **`44,588`** via AST fast-path (`route=fast_action`, `87.8 ms`) | **PASSED** | Was `44,668` (wrong) in Pass 1 |
| Reasoning | `"Explain why SQLite WAL mode improves concurrent database access."` | Accurate WAL reader/writer explanation (`route=fast`) | **PASSED** | Median TTFT `246.8 ms` (5 runs) |
| Typo tolerance | `"doomsday movie ticked price"` | Routed to `web_search` (`search_web` invoked), returned *Avengers: Doomsday* context | **PASSED** | `tools=['search_web']` |
| News Search Quality Rule (fixed) | `"Give me today's Punjab news with actual headlines and sources."` | Invoked real `search_news` in **`1,580.6 ms`**; **11 articles published today (`2026-12-26`), 5 unique returned** with NDTV headline, IST timestamp, summary & direct URL | **PASSED** | Was `46.8 s` hallucinated in Pass 1 |
| Hinglish / Roman Punjabi + HITL | `'Reply to contact Raman (+91 ...) that "me kall da open hi ni kita app" on whatsapp'` | Emitted Tier 2 `approval_required` for `whatsapp_send_message` with exact verbatim message; safely rejected (no real message sent) | **PASSED** | `args.message == 'me kall da open hi ni kita app'` |
| Invalid model error handling | `model_override: "nonexistent-model-xyz:99b"` | Clean SSE `agent_error` reporting Ollama HTTP 404 | **PASSED** | No hang or silent fake reply |
| Multi-turn context retention (fixed) | Turn 1: `"Remember this secret code word: MANGO42."` → Turn 2: `"What was the secret code word I just gave you?"` | Replied `"The secret code word is MANGO42."` | **PASSED** | Fixed in `_stream_fast_mode` |

### C. Live Tools, RAG, Memory, Jobs, Voice, Devices & Control

| Feature | Test performed | Actual result | Status | Evidence |
|---|---|---|---|---|
| PC Status (fast path) | `"Get my PC system status"` | Invoked `get_system_status`, returned live CPU/RAM/disk | **PASSED** | Median `127.4 ms` (10 runs) |
| Workspace Files (fast path) | `"List files in my workspace"` | Invoked `list_files`, saw disposable test files | **PASSED** | Median `127.0 ms` (10 runs) |
| Desktop Windows (fast path) | `"List open desktop windows"` | Invoked `list_windows`, listed live OS windows | **PASSED** | Median `122.9 ms` (10 runs) |
| Hybrid RAG (`sqlite-vec` + FTS5) | Ingest disposable file with `ZEBRA777` → hybrid search | `ingest=200`, `search=200`, recalled `ZEBRA777` | **PASSED** | Real `nomic-embed-text` embedding |
| Memory CRUD | Add fact (with embedding), list, pin, delete | `add=201`, `list=200`, `pin=200` | **PASSED** | Real SQLite WAL |
| Scheduled Jobs | Create disabled job, list, delete | `create=201`, `list=200` | **PASSED** | Real APScheduler store |
| Device dedup | Register `LiveDedupTestDevice` & `livededuptestdevice` (`windows`) | Returned same `device_id` (case-insensitive dedup) | **PASSED** | `same_id=True` |
| Emergency Stop | Engage → verify status → block fast action → reset | `on=200`, `engaged=True`, `blocked=True`, `off=200` | **PASSED** | Verified live |
| Voice STT | `POST /api/v1/voice/transcribe` | `HTTP 503`: `faster-whisper is not installed. Install optional voice extra: uv sync --extra voice` | **BLOCKED** | Optional extra not installed |

### D. Tool Permissions & Security Enforcement

| Feature | Test performed | Actual result | Status | Evidence |
|---|---|---|---|---|
| Always Reject (fixed) | Set `list_files` → `always_reject`; invoke `"List files in my workspace"` | Blocked immediately: `"Permission denied: list_files was not executed."`; User B unaffected (`always_allow`) | **PASSED** | Fast-action bypass closed in `chat.py` |
| Ask Me (reject & approve) | Set `list_files` → `ask_me`; run once rejecting, once approving | `rej_approvals=1`, `app_approvals=1`, file only listed after approval | **PASSED** | Real backend HITL pause |
| Master Disable-All | Enable `disable-all` → request `list_files` | Blocked: `"All tool execution is currently disabled"` | **PASSED** | Restored to `false` after test |
| News under Always Reject | Set `search_news` → `always_reject`; ask `"today's India news"` | Deterministic news flow respected policy and refused execution | **PASSED** | Zero fabricated fallback |

### E. Admin Dashboard & Developer Profile (Live API + Playwright Browser)

| Feature | Test performed | Actual result | Status | Evidence |
|---|---|---|---|---|
| Admin API endpoints | GET all 13 `/api/v1/admin/*` endpoints | `13/13` HTTP 200 | **PASSED** | Real SQLite/runtime data |
| Provider connection test | `POST /api/v1/admin/providers/provider-local-ollama/test` | `reachable=true`, `status_code=200`, `latency_ms=21.61 ms` | **PASSED** | Real Ollama probe |
| Model Manager CRUD | `POST` → `PATCH` (`enabled=false`) → `DELETE` disposable model | `add=201`, `patch=200`, `del=200` | **PASSED** | Cleaned up after test |
| Analytics CSV export | `GET /api/v1/admin/analytics/export?days=7` | `status=200`, `235 bytes` | **PASSED** | Live export |
| Developer Profile API | Invalid URL/IG (`400`), valid update, live SSE `profile_changed`, unset field omission, ETag `304`, magic-byte PNG upload (`200`) & fake PNG rejection (`400`), delete | All assertions passed | **PASSED** | Zero hardcoded data |
| Admin Dashboard UI | Playwright login + click through all 13 tabs | `bad_tabs=[]`, `raw_json_tabs=[]` | **PASSED** | Real structured UI |
| Developer Profile live sync | Edit in Admin tab while Web App tab is open (zero reload) | Web App sidebar button & modal updated instantaneously with `nav_unchanged=True`; preserved real saved fields (LinkedIn, GitHub, Portfolio, location, email) | **PASSED** | Verified live via Playwright |
| Admin button hidden | Check `#admin-nav-link` on Chat Web UI | `hidden=True` | **PASSED** | Security requirement met |

### F. Web UI (Desktop 1440×900 & Mobile 390×844) via Playwright

| Feature | Test performed | Actual result | Status | Evidence |
|---|---|---|---|---|
| Desktop layout | `1440×900` load | `overflow=False` | **PASSED** | `live_web_desktop.png` |
| Mobile viewport layout | `390×844` load | `overflow=False` | **PASSED** | `live_web_mobile.png` |
| Theme switching | Dark → Light → Dark | Cleanly toggled `data-theme` | **PASSED** | Live DOM |
| Token generation modal | Open Settings → Generate token → Use & Save | Modal opened, issued token, saved, and closed cleanly | **PASSED** | `modal_closed=True` |
| Optimistic permissions UI | `ask_me → always_allow → ask_me → always_reject → always_allow` | Zero page reload (`nav_before=1, nav_after=1`) | **PASSED** | Every transition applied immediately |
| Popovers & Drawer | Model popover, MCP popover, Control & Audit drawer | `model=True`, `mcp=True`, `control=True` | **PASSED** | Real live data |
| Chat streaming | Submit `"What is 157 multiplied by 284?"` in UI | Rendered `157 * 284 = 44,588` (`fast_action`, `298 ms`) | **PASSED** | Live browser capture |
| Console / network hygiene | Capture console errors, page errors, HTTP ≥ 400 | `console_errors=0`, `page_errors=0`, `failed_reqs=0` | **PASSED** | Zero JS errors |

---

## 3. Performance & Latency Benchmarks (Real Live Measurements)

| Scenario | Runs | TTFT Median | TTFT P95 | Total Median | Total P95 | Notes |
|---|---:|---:|---:|---:|---:|---|
| Greeting (`"Hi"`) | 10 | **223.8 ms** | 377.1 ms | **1,195.8 ms** | 1,384.4 ms | Down from `1,353.5 / 2,275.1 ms` |
| General Q (`"Explain Python..."`) | 5 | **219.6 ms** | 918.2 ms | **3,373.9 ms** | 3,599.8 ms | Down from `692.7 / 3,649.2 ms` |
| Math (`"What is 157 multiplied by 284?"`) | 10 | **99.3 ms** | 110.1 ms | **100.0 ms** | 110.7 ms | **Exact `44,588`** (down from `2,056.5 ms` wrong) |
| Reasoning (`"Explain SQLite WAL..."`) | 5 | **246.8 ms** | 501.8 ms | **5,401.1 ms** | 5,647.3 ms | Down from `698.0 ms` TTFT |
| PC Status | 10 | **126.8 ms** | 143.1 ms | **127.4 ms** | 144.0 ms | Down from `413.5 ms` |
| Workspace Files | 10 | **126.5 ms** | 146.1 ms | **127.0 ms** | 147.4 ms | Down from `324.9 ms` |
| Open Desktop Windows | 10 | **122.2 ms** | 126.6 ms | **122.9 ms** | 127.3 ms | Down from `365.8 ms` |
| Today's Punjab News (`search_news`) | 1 | — | — | **1,580.6 ms** | — | **29.6× faster** than `46,864.9 ms` hallucinated |
| Concurrency (5 parallel math) | 5 | — | — | **242.6 ms** | — | `5/5` exact, wall **`328.6 ms`** |
| Concurrency (10 parallel math) | 10 | — | — | **489.8 ms** | — | `10/10` exact, wall **`865.1 ms`** |
| Web Search (`"doomsday movie ticked price"`) | 1 | 58,005.7 ms | — | 91,037.6 ms | — | Slowest bottleneck (local 1.7B tool-call + DDGS + summary) |

**Comparison vs. Historical Reference (`605.5 ms` TTFT / `1,580.7 ms` total avg):**
- Core fast-path & conversational medians are **faster than historical reference** (`99–247 ms` TTFT across all 7 scenarios vs `605.5 ms` historical!).
- Remaining bottleneck: **external general web search (`search_web`) with `qwen3:1.7b`** (58 s TTFT / 91 s total due to multi-step tool-calling on a 1.7B CPU/GPU-bound model + DuckDuckGo search latency).

---

## 4. Bug Report & Fixes Applied

| # | Bug | Root Cause | Files Changed | Fix | Retest Result |
|---|---|---|---|---|---|
| 1 | `"What is 157 multiplied by 284?"` returned **`44,668`** (wrong) | `_try_safe_math` only matched symbol operators (`*`, `×`), missing word operators (`multiplied by`, `times`, `divided by`, etc.) | [fast_actions.py](file:///d:/github/LiteAgent/liteagent/control/fast_actions.py) | Normalized word operators before AST evaluation; added `detect_fast_action_tool()` | **PASSED** (`44,588` in `87.8 ms` / median `100.0 ms`) |
| 2 | `search_news` failed schema validation when called by `qwen3:1.7b` | Optional `timezone_offset_minutes: int \| None = None` emitted nullable `anyOf` JSON schema that `qwen3:1.7b` misused | [web_search.py](file:///d:/github/LiteAgent/mcp_servers/web_search.py), [test_news_search.py](file:///d:/github/LiteAgent/tests/test_news_search.py) | Removed nullable param from `@mcp.tool()` signature (kept `_search_news_impl` for tests) | **PASSED** |
| 3 | `qwen3:1.7b` skipped `search_news` and **hallucinated fake Punjab news headlines & URLs** | Prompt-only rules aren't strictly obeyed by a 1.7B local model | [runtime.py](file:///d:/github/LiteAgent/liteagent/agent/runtime.py) | Added deterministic `_stream_news_flow()` invoking `search_news` via `execute_with_policy` directly (respecting all HITL/permission gates) | **PASSED** (`1,580.6 ms`, 11 real today's articles, zero hallucination) |
| 4 | **Permission & Emergency Stop bypass** on fast actions (`list_files`, `get_system_status`, `list_windows`) | `try_fast_action()` ran in `chat.py` before checking `PermissionManager` | [chat.py](file:///d:/github/LiteAgent/liteagent/api/chat.py), [fast_actions.py](file:///d:/github/LiteAgent/liteagent/control/fast_actions.py) | Added `detect_fast_action_tool()` + `PermissionManager.evaluate()` gate prior to executing fast actions | **PASSED** (blocked under `always_reject`, `disable-all`, and Emergency Stop; fell back to HITL under `ask_me`) |
| 5 | Multi-turn context lost in FAST MODE (`MANGO42` forgotten) | `_stream_fast_mode()` skipped history whenever `is_standalone_query()` returned `True`, and `_FOLLOWUP_RE` missed phrasing like `"I just gave you"` | [runtime.py](file:///d:/github/LiteAgent/liteagent/agent/runtime.py) | Always include up to 6 recent paired turns (≤ 2,400 chars) in `_stream_fast_mode()` and expanded `_FOLLOWUP_RE` | **PASSED** (`"The secret code word is MANGO42."`) |

*(Also fixed test-script schema mismatches during audit: `rag_ingest` returns `list`, `ChatStreamRequest` uses `model_override`, and `ModelConfigCreate` uses `name` + `provider_id`; Playwright `goto` switched from `networkidle` to `domcontentloaded` because of persistent SSE.)*

---

## 5. Platform Coverage

| Platform | Coverage | Notes |
|---|---|---|
| **Backend (FastAPI + SQLite WAL + MCP)** | **TESTED LIVE** | Schema v6, 9/9 MCP servers ready, Ollama `qwen3:1.7b` & `nomic-embed-text` live |
| **Web App (`1440×900` & `390×844`)** | **TESTED LIVE** | Real Playwright browser testing — 0 console/page/network errors |
| **Admin Dashboard (`/admin/`)** | **TESTED LIVE** | All 13 tabs, Model Manager CRUD, Provider test, CSV export, live Developer Profile sync |
| **Android Mobile App (physical `SM_M325F`)** | **BLOCKED (hardware unplugged)** | `adb devices` returned empty and no Android emulator is installed. Previous APK build (`18.09 MB`) installed cleanly earlier in this session; widget tests pass (`5/5`). |
| **Native Flutter Windows Desktop `.exe`** | **BLOCKED (missing toolchain)** | `Visual Studio Build Tools 2019 (16.11.46)` is missing **Windows 10/11 SDK** and **C++ CMake tools for Windows**. Standalone Chrome desktop app window (`--app=http://127.0.0.1:8000`) works live and was verified via Playwright. |

---

## 6. Remaining Issues / Recommendations

1. **Blocked optional features:**
   - **Voice STT (`faster-whisper`):** Install with `uv sync --extra voice` if local speech-to-text is needed.
   - **Native Flutter Windows `.exe`:** Complete **Desktop development with C++** (Windows 10/11 SDK + CMake) in Visual Studio Installer.
   - **Physical Android live pass:** Reconnect `SM_M325F` (`RZ8RC0AKQSR`) via USB to execute interactive on-device checks.
2. **Performance follow-up:**
   - Consider applying the same lightweight deterministic pre-fetch pattern used for `search_news` to simple `search_web` queries (e.g., `"doomsday movie ticket price"`) so general web search drops from `~58–91 s` down to `< 8 s` on `qwen3:1.7b`.
