# LiteAgent Features by Device (Web, Desktop & Mobile)

LiteAgent runs a local-first Python Hub (`127.0.0.1:8000`) backed by SQLite WAL + `sqlite-vec`, Ollama / `llama-server`, and sandboxed MCP tools, paired with a built-in Web tester and a cross-platform Flutter client (`app/`).

---

## 1. Built-in Web UI (`client/index.html` at `http://127.0.0.1:8000/`)

- **Live Streaming Chat (SSE):** Token-by-token Markdown rendering over `POST /api/v1/chat/stream`.
- **Instant Stop / Cancellation:** Cancel active runs mid-stream via the **Stop** button (`POST /api/v1/tasks/{task_run_id}/cancel`).
- **Inline HITL Approval Cards:** View `approval_required` prompts for Tier 1/2 tools with full JSON arguments and one-click **Approve**, **Edit & Approve**, or **Reject**.
- **Collapsible Tool Trace Details:** Inspect `tool_start` arguments and `tool_result` previews inline.
- **Live Hub Health Bar:** Polls `/api/v1/health` for Hub status, SQLite `WAL` mode, active MCP server count, and Hub RSS memory.

---

## 2. Desktop (PC Hub + Flutter Desktop on Linux / macOS / Windows)

Everything in the Web UI, plus full Hub capabilities and native desktop views:

- **Workspace File Tools (`workspace_fs`):**
  - **Tier 0 (Auto):** `list_files` and `read_file` strictly sandboxed inside `workspace/`.
  - **Tier 1 (HITL):** `write_file` to create, update, or append files after approval.
- **Local Hybrid RAG (`rag_search` + `watchfiles`):**
  - Auto-indexes new/modified `.md`, `.txt`, `.pdf`, and source code files dropped into `workspace/`.
  - Upload documents via the **Knowledge (RAG)** drawer, monitor `pending` / `indexing` / `ready` / `failed` status, delete documents, and query with RRF (`sqlite-vec` + `FTS5`) citations.
- **Web Search & Fetch (`web_search`):**
  - **Tier 1 (HITL):** `search_web` (DuckDuckGo) and `fetch_url` (10s timeout, private/loopback IP block, `[UNTRUSTED_EXTERNAL_CONTENT]` wrapping).
- **Rootless Docker Shell Sandbox (`sandbox_shell`):**
  - **Tier 2 (Always HITL):** Execute approved CLI commands (`git`, `jq`, `ripgrep`, Python) inside ephemeral `--network=none`, `--read-only`, `512m` containers with a 60s timeout and container cleanup.
- **Editable Long-Term Memory:**
  - Post-idle fact extraction from user messages (`0.88` cosine deduplication, prompt-injection filtering) plus the **Long-Term Memory** screen to filter by category, pin/unpin, add, edit, or delete memories.
- **Scheduled Cron Jobs & Proactive Alerts:**
  - Create, enable/disable, trigger (**Run Now**), and delete SQLite-persisted cron jobs with `CHECK(max_tier_auto = 0)` enforced in SQL—Tier 1/2 actions always pause for approval.
- **System Status & Tool Controls:**
  - Store Hub URL & Bearer token in OS Keychain / `libsecret`, view Hub `active_model` and `rss_mb`, switch routing (`Auto` / `Fast` / `Heavy`), and hot-toggle MCP tools on/off via `/api/v1/tools`.
- **Safe Backups & Systemd Service:**
  - Online SQLite WAL snapshots via `deploy/backup_db.sh` (with integrity check and 7-backup rotation) and user systemd unit (`deploy/liteagent.service`).

---

## 3. Mobile (Flutter App on Android & iOS)

All Desktop Flutter features over your private Tailscale mesh (`deploy/setup_tailscale.sh`), plus mobile-specific capabilities:

- **Secure Credential Storage:** Stores Hub URL and 256-bit Bearer token in Android KeyStore (`AndroidOptions()` RSA-OAEP + AES-GCM) or iOS Keychain.
- **Cross-Device Live Sync & Late-Join Approvals:** Subscribes to `GET /api/v1/sessions/{id}/events` so tasks or scheduled jobs started on your PC replay pending `approval_required` cards to your phone for remote **Approve / Edit & Approve / Reject**.
- **Local Push Alerts:** `LocalApprovalNotifier` (`flutter_local_notifications`) surfaces incoming `approval_required` events as OS notifications.
- **OS Share Sheet Integration:** Share images, links, or text snippets from other mobile apps directly into LiteAgent (`receive_sharing_intent`), with EXIF stripping and 1280px downscaling on the Hub.
- **Push-to-Talk Voice Loop:** Record and transcribe audio (`POST /api/v1/voice/transcribe`) and play synthesized WAV replies (`POST /api/v1/voice/speak`) when optional `faster-whisper` / `piper-tts` extras are enabled on the Hub.
- **Automatic Offline Mode (3s Health Probe):**
  - Switches automatically to **Offline Local Mode** if `/api/v1/health` does not respond within 3 seconds.
  - **On-Device GGUF Chat:** Runs a local 2B–4B GGUF model in a background isolate (`llama_cpp_dart`) with a 5-minute idle `dispose()` timer to reclaim RAM.
  - **Offline Task Queue:** Tap **Queue for Hub** to save Hub-dependent prompts in local SQLite (`pending_tasks`), automatically flushing them in FIFO order without duplicates when connectivity returns.
