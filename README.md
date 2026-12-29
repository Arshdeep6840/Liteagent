# LiteAgent

**100% open-source, local-first AI assistant Hub and cross-platform client built on a Hybrid Hub-and-Spoke architecture.**

[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB.svg)](https://www.python.org/downloads/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.168%2B-009688.svg)](https://fastapi.tiangolo.com/)
[![Flutter](https://img.shields.io/badge/Flutter-3.4%2B-02569B.svg)](https://flutter.dev/)
[![SQLite WAL + sqlite-vec](https://img.shields.io/badge/SQLite-WAL%20%2B%20sqlite--vec-003B57.svg)](https://github.com/asg017/sqlite-vec)
[![Version](https://img.shields.io/badge/version-0.1.0-informational.svg)](pyproject.toml)

LiteAgent runs a lean Python FastAPI Hub on your laptop or home server—handling multi-step tool execution, local hybrid RAG, editable long-term memory, and scheduled workflows—while a single Flutter client and built-in web UI connect over loopback or an encrypted Tailscale mesh, with optional on-device `llama.cpp` fallback when offline.

---

## Table of Contents

- [Overview](#overview)
- [Key Features](#key-features)
- [Demo / Screenshots](#demo--screenshots)
- [Tech Stack](#tech-stack)
- [Project Architecture](#project-architecture)
- [Project Structure](#project-structure)
- [Prerequisites](#prerequisites)
- [Installation and Setup](#installation-and-setup)
- [Environment Variables](#environment-variables)
- [Running the Application](#running-the-application)
- [API Documentation](#api-documentation)
- [Usage](#usage)
- [Testing](#testing)
- [Deployment](#deployment)
- [Troubleshooting](#troubleshooting)
- [Future Improvements / Roadmap](#future-improvements--roadmap)
- [Contributing](#contributing)
- [License](#license)
- [Author / Contact](#author--contact)

---

## Overview

Most local AI setups force a trade-off: run small models directly on a phone that struggle with multi-step tasks, or send private files, shell commands, and personal context to third-party cloud APIs.

LiteAgent solves this by separating **reasoning and execution** from **client interfaces**:

- **Hub (PC / Home Server):** Runs FastAPI on `127.0.0.1:8000` backed by local Ollama / `llama-server` models, a single SQLite WAL database (`sqlite-vec` + `FTS5`), and isolated MCP (Model Context Protocol) tool servers.
- **Spokes (Web, Desktop, Mobile):** Connect via SSE streams and REST APIs protected by constant-time 256-bit Bearer authentication, with cross-device live sync and mobile offline GGUF fallback.

---

## Key Features

- **Real-Time SSE Streaming & Cancellation:** Token-by-token Markdown streaming (`POST /api/v1/chat/stream`), mid-stream cancellation (`POST /api/v1/tasks/{task_run_id}/cancel` or client disconnect), step checkpointing, and hard loop guards (`max_steps=10`, `180s` task timeout).
- **3-Tier Human-in-the-Loop (HITL) Governance:**
  - **Tier 0 (Auto):** Read-only workspace, RAG search, and inspection tools execute automatically.
  - **Tier 1 (Configurable HITL):** Workspace writes, web search/fetch, and non-destructive UI actions pause for approval (configurable via `LITEAGENT_TIER1_REQUIRE_APPROVAL`).
  - **Tier 2 (Mandatory HITL):** Shell commands, Docker sandbox execution, and high-impact host/device actions always pause with **Approve**, **Edit & Approve**, or **Reject** cards and a 300-second auto-reject timeout.
- **Cross-Device Live Sync & Late-Join Replay:** Per-session `SessionEventBus` (`GET /api/v1/sessions/{id}/events`) broadcasts tokens, tool traces, and pending `approval_required` requests across desktop and mobile clients in real time.
- **Zero-Daemon Local Hybrid RAG:** Indexes `.md`, `.txt`, `.pdf`, and source code files into SQLite (`documents`, `document_chunks`, `chunks_fts`, `chunk_embeddings`) using Ollama `/api/embed` (`nomic-embed-text`, 768 dims) and Reciprocal Rank Fusion (`k=60`) with SHA-256 deduplication and an async background queue (`concurrency=1`).
- **Hardened Tier 2 Docker Shell Sandbox:** Runs approved shell commands in ephemeral non-root containers (`docker/sandbox.Dockerfile`, UID/GID `1000:1000`) with `--network=none`, `--read-only`, `--cap-drop=ALL`, `--pids-limit=64`, `--memory=512m`, 60s timeout, and 4,000-character output capping.
- **Host, Browser & Mobile Device Control MCP Servers:** Includes `pc_control`, `screen_gui`, `browser_control` (Playwright), `mobile_bridge` (ADB), and `whatsapp_bridge` registered in `mcp_servers.json` with per-tool risk tiers and runtime enable/disable toggles.
- **Editable Long-Term Memory:** Extracts atomic facts from user messages with cosine deduplication (`0.88` threshold), prompt-injection filtering, and bounded per-turn recall (`max 5` items) managed via `/api/v1/memory` and the Flutter Memory screen.
- **Unattended Scheduler & Folder Watcher:** SQLite-persisted APScheduler cron jobs (`CHECK(max_tier_auto = 0)` enforced in SQL) and `watchfiles` workspace auto-indexing. Any Tier 1/2 tool invoked during a background job pauses in `waiting_approval`.
- **Two-Stage Model Routing & Local Vision:** Optional heuristic + fast-model JSON classifier (`LITEAGENT_ROUTING_ENABLED`) with safe fallback to `heavy_model`, plus image preprocessing (`EXIF` stripping, `1280px` max edge, 10 MB cap) routed to `vision_model`.
- **Offline Mobile Mode & GGUF Manager:** Flutter client detects unreachable Hubs within 3 seconds, switches to an isolated `llama_cpp_dart` GGUF model (auto-disposed after 5 minutes idle), and queues Hub tasks in SQLite `pending_tasks` for FIFO auto-flush on reconnect.
- **Optional Local Voice Loop:** Lazy-loaded `faster-whisper` (STT) and `piper-tts` (TTS) behind `/api/v1/voice/{transcribe,speak}` with automatic idle unloading.
- **Admin Dashboard & Observability:** Built-in web UI (`client/index.html`) and Admin console (`client/admin/index.html`), 7-day TTFT/TPS/RSS metrics (`/api/v1/metrics`), and `PRAGMA user_version` SQLite migrations.

---

## Demo / Screenshots

- **Built-in Web UI:** Available at `http://127.0.0.1:8000/` when the Hub is running (`client/index.html`).
- **Admin Console:** Available at `http://127.0.0.1:8000/admin/` (`client/admin/index.html`).

> **Screenshots Placeholder:** Add screenshots of the Desktop/Web chat stream, Mobile HITL Approval Card, and Knowledge Drawer in `docs/images/` and link them here once captured.

---

## Tech Stack

| Layer | Technologies |
|---|---|
| **Backend / Hub** | Python 3.11+, FastAPI, Uvicorn, Pydantic AI, `pydantic-settings`, `httpx`, `psutil` |
| **Database & Search** | SQLite (WAL mode, `PRAGMA user_version` migrations), `aiosqlite`, `sqlite-vec`, FTS5, `pypdf` |
| **MCP & Automation** | `mcp` (stdio servers), `ddgs`, `playwright`, `pyautogui`, `mss`, `pygetwindow`, `apscheduler`, `watchfiles` |
| **Media & Optional Voice** | `pillow` (EXIF strip & resize), `faster-whisper`, `piper-tts` (optional `[voice]` extra) |
| **Frontend (Web)** | Vanilla HTML/CSS/JS (`client/`), EventSource SSE |
| **Frontend (Cross-Platform)** | Flutter (`>=3.4.0 <4.0.0`), `flutter_secure_storage`, `sqflite`, `llama_cpp_dart`, `file_picker`, `flutter_local_notifications`, `receive_sharing_intent`, `crypto` |
| **Infrastructure & QA** | `uv`, Docker (`python:3.11-slim` sandbox & Hub), Tailscale Serve, `systemd`, `pytest`, `pytest-asyncio`, `ruff` |

---

## Project Architecture

```mermaid
flowchart LR
    subgraph Clients["Spoke Clients"]
        Web["Built-in Web UI<br/>(client/index.html)"]
        Flutter["Flutter App<br/>(Linux/macOS/Win/Android/iOS/Web)"]
        Offline["On-Device GGUF Isolate<br/>(llama_cpp_dart + SQLite Queue)"]
        Flutter <--> Offline
    end

    subgraph Mesh["Private Transport"]
        Loopback["127.0.0.1:8000 (Local)"]
        Tailscale["Tailscale Serve HTTPS<br/>(tailnet-only)"]
    end

    subgraph Hub["LiteAgent Hub (FastAPI)"]
        API["REST & SSE API<br/>(/api/v1/* + Bearer Auth)"]
        Runtime["AgentRuntime + ModelRouter<br/>(max_steps=10, 180s timeout)"]
        Approvals["ApprovalManager (3-Tier HITL)<br/>+ SessionEventBus"]
        RAG["Hybrid RAG + Memory<br/>(sqlite-vec + FTS5 + RRF k=60)"]
        Scheduler["APScheduler + watchfiles<br/>(max_tier_auto = 0)"]
        DB[("SQLite WAL<br/>liteagent.db")]
        API --> Runtime
        Runtime --> Approvals
        Runtime --> RAG
        Scheduler --> Runtime
        API --> DB
        RAG --> DB
    end

    subgraph Execution["Local Inference & Sandboxed Tools"]
        Ollama["Ollama / llama-server<br/>(Chat, Embed, Vision)"]
        MCP["MCP stdio Servers<br/>(workspace_fs, web_search, rag_search,<br/>pc_control, screen_gui, browser, mobile, whatsapp)"]
        Docker["Docker Tier 2 Sandbox<br/>(--network=none, --read-only, UID 1000)"]
    end

    Web --> Loopback
    Flutter --> Tailscale
    Loopback --> API
    Tailscale --> API
    Runtime --> Ollama
    RAG --> Ollama
    Approvals --> MCP
    MCP --> Docker
```

### Core Component Responsibilities

- **`liteagent/main.py`:** Initializes structured logging, SQLite schema migrations, `RAGStore`, `MemoryStore`, `ApprovalManager`, `SessionEventBus`, `ModelRouter`, `MCPClientManager`, `AgentRuntime`, `ProactiveScheduler`, and mounts `client/`.
- **`liteagent/security.py`:** Enforces constant-time Bearer token verification (`secrets.compare_digest`) and `resolve_safe_path()` blocking `..` traversal, prefix collisions, null bytes, and symlink escapes.
- **`liteagent/agent/`:** `runtime.py` manages Pydantic AI execution, retries, and context-window pruning; `approvals.py` handles Tier 0/1/2 pausing and 300s auto-reject; `mcp_client.py` isolates crashed MCP stdio servers; `event_bus.py` handles per-session pub/sub and late-join approval replay.
- **`liteagent/rag/` & `liteagent/memory/`:** Manage document extraction, chunking, Ollama embedding batches, RRF hybrid search, and cosine-deduplicated long-term user memories.

---

## Project Structure

```text
.
├── AGENTS.md                  # Architecture, security, and resource guardrails
├── FEATURES.md                # Per-device feature breakdown (Web, Desktop, Mobile)
├── pyproject.toml             # Python dependencies, ruff, and pytest configuration
├── mcp_servers.json           # Registered MCP stdio servers and 0/1/2 tool risk tiers
├── .env.example               # Environment variable template
├── liteagent/                 # FastAPI Hub source package
│   ├── main.py                # App lifespan, middleware, router registration, Uvicorn runner
│   ├── config.py              # pydantic-settings (LITEAGENT_* env vars & validation)
│   ├── db.py                  # Async SQLite WAL manager, sqlite-vec loader, user_version migrations
│   ├── schemas.py             # Pydantic v2 request/response and typed SSE event models
│   ├── security.py            # Bearer auth & canonical path sandboxing
│   ├── agent/                 # runtime, approvals, event_bus, mcp_client, router, intent
│   ├── api/                   # /api/v1/* endpoints (chat, sessions, rag, memory, jobs, voice, admin, ...)
│   ├── control/               # Fast actions, permissions, planner, terminal helpers
│   ├── memory/                # Long-term memory extractor and vector store
│   ├── providers/             # Ollama and local Android provider registry
│   ├── rag/                   # extractor, chunker, embedder, and RRF store
│   ├── scheduler/             # APScheduler cron engine, watchfiles watcher, notifications
│   ├── sync/                  # Cross-device sync service
│   ├── tools/                 # Tool registry and execution service
│   ├── vision/                # Image validation, EXIF stripping, 1280px downscaling
│   └── voice/                 # Lazy-loaded faster-whisper STT and piper-tts
├── mcp_servers/               # Standalone MCP stdio server implementations
│   ├── workspace_fs.py        # Tier 0 list/read, Tier 1 write (sandboxed)
│   ├── web_search.py          # Tier 1 DuckDuckGo search & URL fetch
│   ├── rag_search.py          # Tier 0 local hybrid RAG search
│   ├── sandbox_shell.py       # Tier 2 ephemeral Docker shell runner
│   ├── pc_control.py          # System status, processes, windows, file ops
│   ├── screen_gui.py          # Screen info, screenshot, mouse/keyboard control
│   ├── browser_control.py     # Playwright browser automation
│   ├── mobile_bridge.py       # ADB device inspection & control
│   └── whatsapp_bridge.py     # Contact resolution & messaging
├── client/                    # Built-in web UI (index.html) & admin console (admin/)
├── app/                       # Cross-platform Flutter client (Linux/macOS/Win/Android/iOS/Web)
│   ├── pubspec.yaml           # Flutter dependencies
│   ├── lib/core/              # API client and flutter_secure_storage config
│   ├── lib/features/          # chat, approvals, knowledge, memory, automation, offline, voice, settings, share_intent
│   └── test/                  # Flutter unit & widget tests
├── docker/
│   └── sandbox.Dockerfile     # Non-root python:3.11-slim image for Tier 2 shell commands
├── deploy/                    # Production & ops scripts
│   ├── Dockerfile.hub         # Containerized 24/7 Hub image
│   ├── docker-compose.hub.yml # Compose setup with 127.0.0.1 binding and persistent volumes
│   ├── liteagent.service      # User systemd unit
│   ├── setup_tailscale.sh     # Tailscale Serve private HTTPS setup
│   ├── backup_db.sh           # Online SQLite WAL snapshot + integrity check + 7-copy rotation
│   └── watch_model_upgrade.py # Model benchmark regression gate
└── tests/                     # Python test suite and evaluation datasets
    └── evals/                 # golden_30_tasks.json, rag_eval_dataset.json, run_tool_eval.py
```

---

## Prerequisites

- **Python:** `3.11+`
- **uv:** Python package and environment manager ([install uv](https://docs.astral.sh/uv/))
- **Local LLM Runtime:** [Ollama](https://ollama.com/) (or an OpenAI-compatible `llama-server` on `http://127.0.0.1:11434/v1`)
- **Optional — Tier 2 Shell Sandbox:** Docker Engine
- **Optional — Flutter Client (`app/`):** Flutter SDK (`Dart >=3.4.0 <4.0.0`) + platform build tools (e.g., `clang`, `cmake`, `ninja-build`, `libgtk-3-dev` on Ubuntu for Linux desktop)
- **Optional — Remote Mobile Access:** [Tailscale](https://tailscale.com/download)

---

## Installation and Setup

### 1. Clone the Repository

```bash
git clone <your-repository-url> liteagent
cd liteagent
```

### 2. Install Hub Dependencies

```bash
uv sync
```

To include optional local voice dependencies (`faster-whisper` and `piper-tts`):

```bash
uv sync --extra voice
```

### 3. Pull Local Ollama Models

```bash
ollama pull qwen3:8b
ollama pull nomic-embed-text
# Optional: fast router model and multimodal vision model
ollama pull qwen3:4b
ollama pull qwen3-vl:8b
```

### 4. Configure Environment Variables

Copy `.env.example` to `.env` and generate a 256-bit (32+ char) Bearer token:

```bash
cp .env.example .env
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

Set `LITEAGENT_API_TOKEN` in `.env` to the generated token. SQLite (`data/liteagent.db`) and `workspace/` are initialized automatically on startup via `PRAGMA user_version` migrations.

### 5. Build the Tier 2 Docker Sandbox Image (Optional)

```bash
docker build -t liteagent-sandbox:latest -f docker/sandbox.Dockerfile .
```

### 6. Set Up the Flutter Client (Optional)

```bash
cd app
flutter pub get
```

---

## Environment Variables

All Hub settings use the `LITEAGENT_` prefix in `.env` (see `.env.example` and `liteagent/config.py`).

| Variable | Purpose | Default / Example |
|---|---|---|
| `LITEAGENT_HOST` | Bind host (non-loopback rejected unless allowed) | `127.0.0.1` |
| `LITEAGENT_PORT` | Hub HTTP port | `8000` |
| `LITEAGENT_ALLOW_NON_LOOPBACK` | Permit binding outside loopback addresses | `false` |
| `LITEAGENT_API_TOKEN` | **Required.** Minimum 32-char Bearer API token | `<32+-char-random-token>` |
| `LITEAGENT_ADMIN_USERNAME` | Admin dashboard username | `admin` |
| `LITEAGENT_ADMIN_PASSWORD` | Admin dashboard password (optional) | `<admin-password>` |
| `LITEAGENT_DB_PATH` | SQLite WAL database file path | `data/liteagent.db` |
| `LITEAGENT_WORKSPACE_ROOT` | Primary sandboxed workspace directory | `workspace` |
| `LITEAGENT_ALLOWED_ROOTS` | Additional allowed directories (JSON or `;`/`,` list) | `[]` |
| `LITEAGENT_HOST_CONTROL_ENABLED` | Enable host/GUI/browser/mobile MCP servers | `true` |
| `LITEAGENT_BROWSER_HEADLESS` | Run Playwright browser control headlessly | `true` |
| `LITEAGENT_MCP_CONFIG_PATH` | Path to MCP server registry JSON | `mcp_servers.json` |
| `LITEAGENT_LLM_BASE_URL` | OpenAI-compatible local LLM endpoint | `http://127.0.0.1:11434/v1` |
| `LITEAGENT_MODEL` | Primary chat model name | `qwen3:8b` |
| `LITEAGENT_HEAVY_MODEL` | Heavy model override when routing is enabled | `None` |
| `LITEAGENT_FAST_MODEL` | Fast classifier/chat model when routing is enabled | `qwen3:4b` |
| `LITEAGENT_VISION_MODEL` | Local multimodal model for image turns | `qwen3-vl:8b` |
| `LITEAGENT_ROUTING_ENABLED` | Enable two-stage fast/heavy model routing | `false` |
| `LITEAGENT_ROUTER_TIMEOUT_SECONDS` | Timeout before falling back to heavy model | `2.0` |
| `LITEAGENT_EMBED_MODEL` | Embedding model (`LITEAGENT_EMBEDDING_MODEL` alias) | `nomic-embed-text` |
| `LITEAGENT_EMBED_DIMS` | Vector dimensions (`LITEAGENT_EMBEDDING_DIM` alias) | `768` |
| `LITEAGENT_CONTEXT_LIMIT` | Context window size (`LITEAGENT_CONTEXT_WINDOW` alias) | `32768` |
| `LITEAGENT_MAX_STEPS` | Maximum agent reasoning steps per run | `10` |
| `LITEAGENT_TASK_TIMEOUT_SECONDS` | Wall-clock timeout per task run | `180.0` |
| `LITEAGENT_APPROVAL_TIMEOUT_SECONDS` | Auto-reject timeout for pending HITL approvals | `300.0` |
| `LITEAGENT_TIER1_REQUIRE_APPROVAL` | Require HITL approval for Tier 1 tools | `true` |
| `LITEAGENT_CORS_ORIGINS` | Allowed CORS origins (wildcard `*` forbidden) | `["http://127.0.0.1:8000", ...]` |
| `LITEAGENT_NTFY_URL` | Optional self-hosted `ntfy` URL for unattended alerts | `None` |

---

## Running the Application

### Development (Hub + Built-in Web UI)

```bash
uv run liteagent
```

Or directly via Uvicorn with auto-reload:

```bash
uv run uvicorn liteagent.main:app --host 127.0.0.1 --port 8000 --reload
```

Open `http://127.0.0.1:8000/` for the Web UI or `http://127.0.0.1:8000/admin/` for the Admin Console.

### Production (Hub)

```bash
uv run uvicorn liteagent.main:app --host 127.0.0.1 --port 8000
```

### Flutter Client (`app/`)

```bash
cd app
flutter run -d linux    # Desktop: linux | macos | windows
flutter run -d chrome   # Web
flutter run -d android  # Mobile: android | ios
```

### Release Build Commands (Flutter)

```bash
cd app
flutter build linux --debug   # or: --release
flutter build apk --release   # Android APK
```

---

## API Documentation

Interactive OpenAPI docs are served by FastAPI at `http://127.0.0.1:8000/docs` when running.

### Authentication

- `GET /api/v1/health` is public (unauthenticated) for liveness/connectivity probes.
- All other `/api/v1/*` routes require `Authorization: Bearer <LITEAGENT_API_TOKEN>` (validated with `secrets.compare_digest`), except `/api/v1/admin/*` which uses admin session auth.

### Key Endpoints

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/v1/health` | Hub status, `active_model`, `llm_reachable`, `rss_mb`, `active_mcp_servers`, `schema_version` |
| `GET` / `POST` | `/api/v1/sessions` | List or create chat sessions |
| `GET` / `PATCH` / `DELETE` | `/api/v1/sessions/{session_id}` | Read messages/traces (`/messages`), update, or cascade-delete a session |
| `GET` | `/api/v1/sessions/{session_id}/events` | SSE live cross-device sync stream + late-join approval replay |
| `POST` | `/api/v1/chat/stream` | Stream agent response (`status`, `token`, `tool_start`, `approval_required`, `tool_result`, `error`, `done`) |
| `GET` / `POST` | `/api/v1/tasks/{task_run_id}` | Inspect checkpointed state or cancel (`/cancel`) an active task |
| `POST` | `/api/v1/approvals/{approval_id}` | Submit `approve`, `reject`, or `modify` (with re-validated `modified_args`) |
| `GET` / `POST` / `DELETE` | `/api/v1/rag/docs` & `/api/v1/rag/ingest` | Upload/index documents (`POST /ingest`), list status, search (`/search`), or delete |
| `GET` / `PATCH` | `/api/v1/tools` | Inspect MCP tools and hot-toggle enabled state at runtime |
| `GET` / `POST` / `PATCH` / `DELETE` | `/api/v1/memory` | List/search, create, edit/pin, or delete long-term memories |
| `GET` / `POST` / `PATCH` / `DELETE` | `/api/v1/jobs` | Manage scheduled cron jobs and trigger immediately (`POST /jobs/{id}/run`) |
| `POST` | `/api/v1/voice/transcribe` & `/api/v1/voice/speak` | Local STT (10 MB cap) and TTS (2,000-char cap) |
| `GET` | `/api/v1/metrics` | 7-day aggregated TTFT, tokens/sec, schema compliance, and RSS stats |

### Example Requests

**Check Hub Health:**

```bash
curl -s http://127.0.0.1:8000/api/v1/health
```

```json
{
  "status": "ok",
  "active_model": "qwen3:8b",
  "llm_reachable": true,
  "rss_mb": 148.2,
  "active_mcp_servers": 9,
  "schema_version": 1
}
```

**Stream Chat & Approve a Tool Call:**

```bash
curl -N -X POST http://127.0.0.1:8000/api/v1/chat/stream \
  -H "Authorization: Bearer $LITEAGENT_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"prompt": "List files in my workspace"}'
```

```bash
curl -X POST http://127.0.0.1:8000/api/v1/approvals/<approval_id> \
  -H "Authorization: Bearer $LITEAGENT_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"decision": "approve"}'
```

---

## Usage

1. **Connect a Client:** Open `http://127.0.0.1:8000/` in your browser (or launch the Flutter app) and enter your `LITEAGENT_API_TOKEN` from `.env`.
2. **Index Local Knowledge:** Upload `.md`, `.txt`, `.pdf`, or code files in the Knowledge Drawer (or drop them in `workspace/` for automatic `watchfiles` indexing). Ask questions to trigger Tier 0 `search_knowledge_base` with source citations.
3. **Review HITL Approvals:** When LiteAgent invokes a Tier 1 or Tier 2 tool (e.g., `write_file` or `run_shell_command`), review the arguments on any connected device and tap **Approve**, **Edit & Approve**, or **Reject**.
4. **Use Mobile Offline Mode:** In the Flutter Settings sheet, import a local `.gguf` file or download a 2B–4B preset over HTTPS. When the Hub is unreachable for 3 seconds, the app switches to **Offline Local Mode** and queues Hub tasks for automatic sync on reconnect.

---

## Testing

### Python Linter & Unit/Integration Suite

```bash
uv run --no-sync ruff check .
uv run --no-sync pytest -v
```

### Evaluation Harness & Model Upgrade Gate

```bash
# Deterministic CI/mock mode
uv run --no-sync python tests/evals/run_tool_eval.py --mode mock

# Live local Ollama evaluation
uv run --no-sync python tests/evals/run_tool_eval.py --mode live

# Compare baseline vs. candidate model against >=95% schema and >=85% completion/RAG gates
uv run --no-sync python deploy/watch_model_upgrade.py --baseline-model qwen3:8b --candidate-model qwen3:8b --mode mock
```

### Flutter Analyzer & Tests

```bash
cd app
flutter analyze
flutter test
```

---

## Deployment

### 1. Private Tailscale Mesh (Recommended for Mobile)

Expose `127.0.0.1:8000` strictly to your Tailscale tailnet over HTTPS (never use `tailscale funnel`):

```bash
./deploy/setup_tailscale.sh
```

> **Tip for 16 GB+ hosts:** Set `OLLAMA_MAX_LOADED_MODELS=2` in your Ollama environment when `LITEAGENT_ROUTING_ENABLED=true` so both `fast_model` and `heavy_model` remain warm.

### 2. User `systemd` Service (Linux)

```bash
mkdir -p ~/.config/systemd/user
cp deploy/liteagent.service ~/.config/systemd/user/liteagent.service
systemctl --user daemon-reload
systemctl --user enable --now liteagent.service
```

*(Adjust `WorkingDirectory` and `EnvironmentFile` in `deploy/liteagent.service` if your clone path differs.)*

### 3. Docker Compose Mini-Hub

```bash
docker compose -f deploy/docker-compose.hub.yml up -d --build
```

Binds strictly to `127.0.0.1:8000:8000` with persistent volumes for `./data` and `./workspace`.

### 4. Online SQLite WAL Backups

Create a verified online snapshot using SQLite's `.backup` API and `PRAGMA integrity_check` (retains the latest 7 backups):

```bash
./deploy/backup_db.sh data/liteagent.db backups 7
```

---

## Troubleshooting

- **`RuntimeError: LITEAGENT_API_TOKEN is missing or placeholder`:**
  Generate a 32+ character token (`python3 -c "import secrets; print(secrets.token_urlsafe(32))"`) and set `LITEAGENT_API_TOKEN` in `.env`.
- **`[Errno 98] address already in use` on port `8000`:**
  Stop any existing Hub process (`fuser -k 8000/tcp`) or change `LITEAGENT_PORT` in `.env`.
- **`llm_reachable: false` or `404 Not Found` from `/api/embed`:**
  Ensure Ollama is running on `127.0.0.1:11434` and that both `LITEAGENT_MODEL` and `LITEAGENT_EMBED_MODEL` (`nomic-embed-text`) have been pulled.
- **Docker sandbox errors on Tier 2 commands:**
  Verify Docker is running and the sandbox image has been built (`docker build -t liteagent-sandbox:latest -f docker/sandbox.Dockerfile .`).
- **Flutter Linux build missing toolchain:**
  Install required system packages on Ubuntu/Debian:
  ```bash
  sudo apt install clang cmake ninja-build g++ pkg-config libgtk-3-dev
  ```

---

## Future Improvements / Roadmap

- Capture and commit UI screenshots/recordings for Web, Desktop, and Mobile into `docs/`.
- Add a repository `LICENSE` file clarifying open-source licensing terms.
- Expand live CI/CD workflows for automated Python + Flutter regression checks.

---

## Contributing

1. Fork the repository and create a feature branch (`git checkout -b feat/your-feature`).
2. Follow the architectural and security rules in [AGENTS.md](AGENTS.md) (loopback binding, constant-time Bearer auth, canonical path sandboxing, and 3-tier HITL enforcement).
3. Run quality checks before opening a pull request:
   ```bash
   uv run --no-sync ruff check .
   uv run --no-sync pytest -v
   cd app && flutter analyze && flutter test
   ```
4. Open a pull request describing the change and test results.

---

## License

No `LICENSE` file is currently present in this repository. Add an explicit open-source license file (e.g., MIT or Apache-2.0) before public distribution.

---

## Author / Contact

- **Author:** DevTest (`developer@esferasoft.com`) — as configured in [pyproject.toml](pyproject.toml)
