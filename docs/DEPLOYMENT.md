# LiteAgent Hybrid Cloud Deployment Guide

Target architecture:
- **Frontend & Admin Dashboard:** Vercel Free (`vercel.json`, static `client/` directory, zero serverless FastAPI hacks).
- **Persistent Backend Hub:** FastAPI + MCP servers + APScheduler running in Docker on a persistent host (VPS, Railway, Render, Fly.io, or home server behind TLS/Tailscale).
- **AI Providers:** Local Ollama, remote Ollama over HTTPS/Tailscale, or any OpenAI-compatible cloud provider (Groq, OpenAI, OpenRouter, Gemini OpenAI-compat, etc.) configured globally via env or per-provider in **Admin Dashboard → API Providers** (encrypted at rest with Fernet).
- **Mobile & Desktop Apps:** Connect directly to your production HTTPS backend URL (`https://api.yourdomain.com`).

---

## 1. Prerequisites & Pre-Deploy Checklist

1. **Publish clean code to `origin/main`:** Ensure all resolved merge conflicts are committed and pushed before deploying from GitHub:
   ```powershell
   git add liteagent/ client/ deploy/ scripts/ tests/ vercel.json docker-compose.yml .dockerignore .env.example .gitignore docs/
   git commit -m "chore: hybrid cloud production deployment setup"
   git push origin main
   ```
2. Generate high-entropy secrets (never commit `.env`):
   ```bash
   python3 -c "import secrets; print(secrets.token_urlsafe(32))"
   ```

---

## 2. Backend Deployment (Persistent Docker Host)

### Option A: Docker Compose on a VPS (Recommended)
1. Clone the repo and create `.env` from `.env.example`:
   ```bash
   cp .env.example .env
   ```
2. Configure required backend env vars in `.env`:
   - `LITEAGENT_HOST=0.0.0.0`
   - `LITEAGENT_ALLOW_NON_LOOPBACK=true`
   - `LITEAGENT_API_TOKEN=<32+ char secret>`
   - `LITEAGENT_ADMIN_USERNAME=<admin>`
   - `LITEAGENT_ADMIN_PASSWORD=<strong password>`
   - `LITEAGENT_CORS_ORIGINS=https://your-app.vercel.app,https://your-custom-domain.com`
   - `LITEAGENT_HOST_CONTROL_ENABLED=false` (recommended in headless cloud containers)
   - `LITEAGENT_SCHEDULER_ENABLED=true` (set `false` on any extra replica)
   - `LITEAGENT_LLM_BASE_URL` + `LITEAGENT_LLM_API_KEY` + `LITEAGENT_MODEL`
3. Start the container with persistent volumes:
   ```bash
   docker compose up -d --build
   docker compose ps
   curl -fsS http://127.0.0.1:8000/api/v1/health
   ```
4. Terminate HTTPS in front of `127.0.0.1:8000` using Caddy, Nginx, Traefik, or Tailscale Serve (`./deploy/setup_tailscale.sh`). Ensure SSE buffering is disabled (`proxy_buffering off;` in Nginx) and WebSocket upgrade headers are forwarded for `/api/v1/voice/wakeword`.

### Option B: PaaS (Railway / Render / Fly.io)
- Use Dockerfile: `deploy/Dockerfile.hub`
- Mount a **persistent disk/volume** at `/app/data` and `/app/workspace`.
- Set the same env vars above. The backend automatically honors the platform's `PORT` env var.
- Health check path: `/api/v1/health`.
- Keep replica count at `1` while using SQLite WAL (see Section 5 for scaling beyond 1 replica).

---

## 3. Frontend Deployment (Vercel Free)

1. Import the GitHub repository in Vercel.
2. Vercel auto-detects `vercel.json`:
   - `outputDirectory`: `client`
   - `buildCommand`: `sh scripts/build_vercel_config.sh`
   - `/admin` and `/admin/*` rewrite cleanly to `/admin/index.html` (refresh-safe).
3. In **Vercel Project Settings → Environment Variables**, set:
   - `LITEAGENT_API_BASE_URL` = `https://api.yourdomain.com` (no trailing slash)
4. Deploy. The build writes `client/js/runtime-config.js` with `Cache-Control: no-store`.
5. Add your exact Vercel URL (e.g., `https://liteagent.vercel.app`) to `LITEAGENT_CORS_ORIGINS` on the backend and restart the backend.

> Note: Keep frontend and backend independent — updating `client/` on Vercel does not restart the Hub or drop active sessions.

---

## 4. Mobile & Desktop App Configuration

1. Open **Settings** in the Flutter app (Android/Windows/macOS/Linux).
2. Set **Hub URL** to `https://api.yourdomain.com` (replacing the local dev default `http://127.0.0.1:8000`).
3. Generate or paste your **personal Bearer token** (from the Web UI **Settings → Generate New Token**). Use the same personal token across web, mobile, and desktop to keep private conversations, permissions, and notifications synced.
4. Android APK download on the website points to `<LITEAGENT_API_BASE_URL>/download/android` (place built APK at `client/downloads/LiteAgent-arm64.apk` on the backend host).

---

## 5. Database: SQLite Persistence & PostgreSQL Migration Path

### Current Production Setup (SQLite WAL + Persistent Volumes)
- `liteagent/db.py` uses `aiosqlite` with `PRAGMA journal_mode = WAL`, `PRAGMA foreign_keys = ON`, `PRAGMA busy_timeout = 5000`, `FTS5`, and `sqlite-vec`.
- Schema migrations run automatically and idempotently on startup (currently `schema_version: 10`, including encrypted-at-rest `provider_configurations.api_key_encrypted`).
- **Suitability:** Reliable and low-RAM (<200 MB idle) for **single-instance** persistent Docker deployments serving small-to-medium multi-user teams.

### When & How to Migrate to PostgreSQL
Migrate to PostgreSQL (`asyncpg` + `pgvector`) when you need **horizontal scaling (>1 backend replica)** or heavy concurrent multi-user writes:
1. Provision PostgreSQL 16+ with the `pgvector` extension.
2. Export logical data via `sqlite3 /app/data/liteagent.db .dump` or a Python table-by-table ETL preserving UUIDs, `owner_id`, hashed tokens, and encrypted provider keys (using the same `LITEAGENT_API_TOKEN` so Fernet keys remain decryptable).
3. Replace `aiosqlite` connection pool in `liteagent/db.py` with `asyncpg`, replace `FTS5` with `tsvector` + GIN index, and replace `sqlite-vec` with `pgvector` cosine distance (`<=>`).
4. Set `LITEAGENT_SCHEDULER_ENABLED=true` on **only one** replica (or move APScheduler to a dedicated worker container).

---

## 6. Backup & Recovery Guide

- **Automated SQLite online backup (WAL-safe):** Run `deploy/backup_db.sh` on a cron schedule (uses SQLite online backup API so it never corrupts live WAL writes).
- **Volume backup (Docker):**
  ```bash
  docker run --rm -v liteagent_data:/data -v $(pwd)/backups:/backups alpine \
    tar czf /backups/liteagent-data-$(date +%F).tar.gz -C /data .
  docker run --rm -v liteagent_workspace:/ws -v $(pwd)/backups:/backups alpine \
    tar czf /backups/liteagent-ws-$(date +%F).tar.gz -C /ws .
  ```
- **Recovery:** Stop the container, extract the backup tarball into the named volume, verify `PRAGMA integrity_check;`, and restart `docker compose up -d`.
- **Key Rotation Warning:** `LITEAGENT_API_TOKEN` derives the Fernet key used for `provider_configurations.api_key_encrypted`. If you rotate `LITEAGENT_API_TOKEN`, re-enter saved API provider keys in **Admin Dashboard → API Providers**.

---

## 7. Rollback Guide

1. **Frontend (Vercel):** Open Vercel → **Deployments** → pick the previous green deployment → **Promote to Production** (instant, zero downtime).
2. **Backend (Docker):**
   ```bash
   git checkout <previous-stable-tag-or-commit>
   docker compose up -d --build
   curl -fsS http://127.0.0.1:8000/api/v1/health
   ```
3. **Database:** Because migrations in `liteagent/db.py` are additive (`ALTER TABLE` / `CREATE TABLE IF NOT EXISTS`), rolling back code typically keeps existing data intact. For destructive rollbacks, restore the pre-upgrade snapshot taken in Section 6.
