---
name: liteagent-architect
description: Enforces the LiteAgent SRS architecture when scaffolding or modifying the Python FastAPI Hub, SQLite WAL + sqlite-vec database, SSE streaming endpoints, or Ollama/llama.cpp routing. Do not use for writing MCP tool servers (use liteagent-mcp-hitl) or test/eval suites (use liteagent-eval-security).
---

# LiteAgent Hub Architect

Follow these strict SRS constraints on every backend change:

## Core Architecture Rules
1. **100% Open Source & Local:** Never introduce paid APIs, cloud vector DBs, Redis, or heavy daemons. Use Ollama or llama-server (OpenAI-compatible API) on `127.0.0.1`.
2. **Single-File Persistence:** Store `sessions`, `messages`, `task_runs`, `tool_audit_log`, `documents`, `document_chunks`, and `chunk_embeddings` in one SQLite database (`liteagent.db`) configured with `PRAGMA journal_mode=WAL;` and `sqlite-vec`.
3. **Resource Budget:** Keep Hub idle memory under 300 MB RSS (excluding LLM weights). Stream responses via FastAPI SSE (`/api/v1/chat/stream`) using async generators.
4. **Network & Auth Hardening:** Bind Uvicorn strictly to `127.0.0.1` by default. Protect every `/api/v1/*` route (except `/health`) with constant-time Bearer token validation (`secrets.compare_digest`).
5. **Agent Guardrails:** Enforce `max_steps=10`, per-task wall-clock timeout (`180s`), Pydantic argument validation before tool execution, and context pruning at 80% of the active model's context window.

## Verification Checklist
Before finishing any backend change, confirm:
- No blocking I/O inside `async def` FastAPI routes.
- All configuration (model names, quantization, paths, token) loads from environment variables / `.env`.
- Database schema changes remain idempotent and compatible with SQLite WAL mode.
