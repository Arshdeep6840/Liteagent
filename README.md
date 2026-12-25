# LiteAgent

100% local, open-source AI assistant Hub (FastAPI, SQLite WAL + `sqlite-vec`, Ollama/`llama-server`, MCP + 3-tier HITL) with a cross-platform Flutter client (`app/`).

## 1. Prerequisites & Models (PC Hub)

Pull the local chat and embedding models in Ollama:

```bash
ollama pull llama3.1:8b
ollama pull qwen2.5:3b
ollama pull nomic-embed-text
```

*(Optional for vision turns: `ollama pull qwen3-vl:8b`)*

Generate a 256-bit Bearer token if `.env` does not already have one:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

## 2. Run Hub + Built-in Web UI (PC)

From `/home/esfera/Desktop/Arshdeep/Others/pa`:

```bash
deactivate 2>/dev/null || true
fuser -k 8000/tcp 2>/dev/null || true
uv run liteagent
```

Open **http://127.0.0.1:8000/** in your browser and paste your `LITEAGENT_API_TOKEN` from `.env`.

## 3. Run Flutter Desktop, Web & Mobile App (`app/`)

On a machine with the **Flutter SDK** installed, generate the platform runner directories once:

```bash
cd /home/esfera/Desktop/Arshdeep/Others/pa/app
flutter create .
flutter pub get
```

Then run on your target platform:

- **Linux / macOS / Windows Desktop:**
  ```bash
  flutter run -d linux      # or: -d macos / -d windows
  ```
- **Flutter Web:**
  ```bash
  flutter run -d chrome
  ```
- **Android / iOS Mobile:**
  ```bash
  flutter run -d android    # or: -d ios
  ```

## 4. Private Mesh Networking (Mobile Remote Access)

Expose the Hub privately to your Tailscale devices (never public internet):

```bash
./deploy/setup_tailscale.sh
```

In the Flutter app's **Status & Tool Controls** screen, enter your `https://<machine>.<tailnet>.ts.net` URL and Bearer token.

## 5. Optional: Tier 2 Docker Sandbox, Backups & Tests

- **Build Docker sandbox image:**
  ```bash
  docker build -t liteagent-sandbox:latest -f docker/sandbox.Dockerfile .
  ```
- **Safe online SQLite WAL backup (keeps last 7):**
  ```bash
  ./deploy/backup_db.sh
  ```
- **Run linter & Python test suite:**
  ```bash
  uv run --no-sync ruff check .
  uv run --no-sync pytest -v
  ```
- **Run Flutter analyzer & tests:**
  ```bash
  cd app && flutter analyze && flutter test
  ```
