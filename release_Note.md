# LiteAgent v1.1.0 — Lightweight Cross-Platform Open-Source AI Assistant

LiteAgent is a 100% open-source, local-first AI assistant built on a **Hybrid Hub-and-Spoke** architecture. A lean Python FastAPI Hub runs multi-step reasoning, hybrid local RAG, editable memory, and sandboxed MCP tools on your laptop or home server, while a single Flutter app connects across mobile and desktop over an encrypted Tailscale/WireGuard mesh—with optional on-device `llama.cpp` fallback when offline.

## Highlights

- **Cross-Device Live Sync & 3-Tier HITL Approvals:** Stream tokens and tool traces over SSE across desktop and mobile simultaneously. Tier 0 read-only tools execute automatically, while Tier 1 writes and Tier 2 shell commands pause with live **Approve / Edit & Approve / Reject** cards (including late-join replay on mobile and a 5-minute auto-reject timeout).
- **Zero-Daemon Local Hybrid RAG (`sqlite-vec` + `FTS5`):** Index Markdown, text, source code, and PDFs into a single SQLite WAL file (`liteagent.db`) using Ollama embeddings (`nomic-embed-text`) and Reciprocal Rank Fusion (`k=60`) for sub-200 ms cited retrieval—zero PyTorch or external vector DB servers.
- **Hardened Tier 2 Docker Shell Sandbox:** Approved shell commands execute inside ephemeral, non-root containers (`--network=none --read-only --cap-drop=ALL --pids-limit=64 --memory=512m`) mounted exclusively to your workspace allowlist.
- **Offline Mobile Mode & In-App GGUF Manager:** Detects an unreachable Hub within 3 seconds, switches to an isolated local `llama.cpp` GGUF model (auto-unloaded after 5 minutes idle to protect battery and stay under 2.5 GB RAM), and queues Hub-dependent tasks in SQLite for automatic FIFO sync upon reconnect.
- **Proactive & Multimodal v1.1 Upgrades:**
  - **Editable Long-Term Memory:** Cosine-deduplicated semantic recall (capped at 5 memories per turn) with prompt-injection filtering and a Flutter Memory Inspector.
  - **Unattended Scheduler & Folder Watcher:** SQLite-backed cron jobs and `watchfiles` auto-indexing constrained at the schema level (`CHECK(max_tier_auto = 0)`) so background tasks never mutate files or run shell commands silently.
  - **Local Vision & Mobile Share Sheet:** Share images, PDFs, or URLs straight from mobile apps with automatic EXIF/GPS stripping, 1280px downscaling, and VLM routing.
  - **Optional Local Voice & Observability:** Lazy-loaded `faster-whisper` + `piper-tts`, 7-day local TTFT/TPS metrics (`/api/v1/metrics`), `deploy/watch_model_upgrade.py` regression gating, and atomic `PRAGMA user_version` SQLite migrations.

## Verification & Resource Footprint
- **Idle Hub Memory:** Under 300 MB RSS (excluding external Ollama/`llama-server` weights).
- **Security:** Loopback-only binding (`127.0.0.1`), constant-time 256-bit Bearer auth stored in native OS Keychain/Keystore, canonical path-traversal guards, and OWASP-aligned prompt-injection red-team coverage.
- **Test Suite:** 55/55 `pytest` tests passing under `-W error::DeprecationWarning`, clean `ruff check .`, and verified online SQLite WAL backups (`deploy/backup_db.sh`).

## Quick Start
```bash
ollama pull qwen3:8b && ollama pull nomic-embed-text
docker build -f docker/sandbox.Dockerfile -t liteagent-sandbox:latest .
uv sync && uv run uvicorn liteagent.main:app --host 127.0.0.1 --port 8000
tailscale serve --bg [http://127.0.0.1:8000](http://127.0.0.1:8000)