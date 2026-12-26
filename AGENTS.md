# LiteAgent Architecture & Guardrails

1. **100% Open-Source & Local Stack:** Never introduce paid APIs, cloud vector databases, Redis, or heavy external daemons. Run inference locally via Ollama or `llama-server` on `127.0.0.1`.
2. **Resource Budget:** Keep Hub idle memory strictly under **300 MB RSS** (excluding LLM weights). Stream responses via FastAPI SSE using async generators with zero blocking I/O inside `async def` routes.
3. **Loopback-Only Default & Constant-Time Auth:** Bind Uvicorn strictly to `127.0.0.1` unless `LITEAGENT_ALLOW_NON_LOOPBACK=true` is explicitly set. Protect every `/api/v1/*` route (except `/api/v1/health`) with constant-time Bearer token validation (`secrets.compare_digest`) using a `>= 32`-character `SecretStr` token.
4. **SQLite WAL Persistence:** Store `sessions`, `messages`, `task_runs`, and `tool_audit_log` in a single SQLite database (`aiosqlite`) with `PRAGMA journal_mode = WAL;` at startup and `PRAGMA foreign_keys = ON; PRAGMA busy_timeout = 5000;` on **every** connection.
5. **3-Tier HITL Approval Gates:**
   - **Tier 0 (Read-Only):** Auto-execute and log.
   - **Tier 1 (Local Write / External Read):** Configurable HITL approval gate.
   - **Tier 2 (Shell / Delete / Mutation):** Always pause execution, emit `approval_required`, and auto-reject after 5 minutes.
6. **Canonical Path Sandboxing:** Validate all filesystem paths with `resolve_safe_path`, blocking `..` traversal, prefix collisions, null bytes, and symlink escapes outside `workspace_root`.
7. **Agent Guardrails:** Enforce `max_steps=10`, per-task wall-clock timeout (`180s`), Pydantic argument validation, and context pruning at 80% of the active model's context window.
8. **Performance Skill:** Follow `.agents/skills/liteagent-performance-optimization/SKILL.md` (`liteagent-performance-optimization`) for Fast Path vs Agent Path routing, pooled SSE streaming, stage telemetry, optimistic UI updates, and measured benchmarking without weakening security or permissions.
9. **News Search Quality Rule:** Follow `.agents/rules/news-search.md` for any news search feature, tool, or prompt: return verified, deduplicated, dated individual news articles via `search_news`, never generic news portal homepages.
