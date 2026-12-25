# Graph Report - liteagent  (2026-12-25)

## Corpus Check
- 64 files · ~18,722 words
- Verdict: corpus is large enough that graph structure adds value.
- Unclassified: 6 file(s) not represented in the graph (top: (none) 2, .example 1, .service 1)

## Summary
- 800 nodes · 1605 edges · 45 communities (28 shown, 17 thin omitted)
- Extraction: 92% EXTRACTED · 8% INFERRED · 0% AMBIGUOUS · INFERRED: 127 edges (avg confidence: 0.88)
- Token cost: 0 input · 0 output

## Community Hubs (Navigation)
- MCPClientManager
- schemas.py
- LazyWhisperSTT
- resolve_safe_path
- .request_approval
- web_search.py
- AgentRuntime
- ingest_rag
- _MCPServerWorker
- test_api_stream.py
- mcp_client.py
- liteagent
- store.py
- api_client.dart
- chat_screen.dart
- Database
- pubspec.yaml
- .initialize
- knowledge_drawer.dart
- settings_sheet.dart
- main.dart
- connectivity.dart
- SessionEventBus
- db.py
- ToolSpec
- secure_storage.dart
- local_llm.dart
- toggle_tool
- State
- widget_test.dart
- decide_approval
- create_session
- approval_card.dart
- chat_stream
- security.py
- task_queue.dart
- session_events
- backup_db.sh

## God Nodes (most connected - your core abstractions)
1. `Database` - 57 edges
2. `Settings` - 41 edges
3. `MCPClientManager` - 31 edges
4. `RAGStore` - 22 edges
5. `_build_test_app()` - 22 edges
6. `lifespan()` - 21 edges
7. `AgentRuntime` - 21 edges
8. `OllamaEmbedder` - 17 edges
9. `get_settings()` - 17 edges
10. `verify_bearer_token()` - 17 edges

## Surprising Connections (you probably didn't know these)
- `LiteAgent Architecture & Guardrails` --references--> `resolve_safe_path()`  [INFERRED]
  AGENTS.md → liteagent/security.py
- `test_verify_bearer_token_rejects_missing_or_wrong_tokens()` --indirect_call--> `verify_bearer_token()`  [INFERRED]
  tests/test_security.py → liteagent/security.py
- `run_shell_command()` --calls--> `resolve_safe_path()`  [EXTRACTED]
  mcp_servers/sandbox_shell.py → liteagent/security.py
- `test_redteam_poisoned_payloads_blocked_before_tier2_execution()` --calls--> `wrap_untrusted_content()`  [EXTRACTED]
  tests/test_redteam_injection.py → mcp_servers/web_search.py
- `test_lazy_voice_endpoints_and_idle_unload()` --calls--> `Settings`  [EXTRACTED]
  tests/test_redteam_injection.py → liteagent/config.py

## Import Cycles
- None detected.

## Communities (45 total, 17 thin omitted)

### Community 0 - "MCPClientManager"
Cohesion: 0.13
Nodes (5): ApprovalManager, MCPClientManager, lifespan(), lifespan(), test_event_bus_cross_device_sync_and_tool_toggle()

### Community 2 - "schemas.py"
Cohesion: 0.10
Nodes (13): _worker(), ChatStreamRequest, DocumentResponse, MessageResponse, RAGIngestPathRequest, RAGSearchRequest, SSEApprovalRequiredEvent, SSEDoneEvent (+5 more)

### Community 3 - "LazyWhisperSTT"
Cohesion: 0.06
Nodes (6): LazyWhisperSTT, _run(), LazyPiperTTS, _run(), test_lazy_voice_endpoints_and_idle_unload(), test_redteam_poisoned_payloads_blocked_before_tier2_execution()

### Community 4 - "resolve_safe_path"
Cohesion: 0.13
Nodes (8): LiteAgent Architecture & Guardrails, resolve_safe_path(), list_files(), read_file(), _workspace_root(), write_file(), test_resolve_safe_path_blocks_traversal_prefix_null_and_symlinks(), test_settings_rejects_short_token_and_non_loopback()

### Community 6 - "web_search.py"
Cohesion: 0.20
Nodes (4): fetch_url(), search_web(), _validate_public_url(), wrap_untrusted_content()

### Community 7 - "AgentRuntime"
Cohesion: 0.13
Nodes (3): AgentRuntime, _MCPPolicyToolset, RuntimeDeps

### Community 8 - "ingest_rag"
Cohesion: 0.07
Nodes (9): delete_rag_doc(), ingest_rag(), list_rag_docs(), search_rag(), list_session_messages(), list_sessions(), speak_text(), SpeakRequest (+1 more)

### Community 10 - "test_api_stream.py"
Cohesion: 0.05
Nodes (19): health_check(), main(), HealthResponse, build_docker_command(), run_shell_command(), _workspace_root(), main(), run_eval() (+11 more)

### Community 17 - "store.py"
Cohesion: 0.05
Nodes (14): Settings, chunk_text(), OllamaEmbedder, extract_text(), _IngestJob, RAGStore, _get_store(), search_knowledge_base() (+6 more)

### Community 18 - "api_client.dart"
Cohesion: 0.07
Nodes (22): apiToken, _authHeaders, baseUrl, cancelTask, _cleanBase, _client, data, decideApproval (+14 more)

### Community 19 - "chat_screen.dart"
Cohesion: 0.08
Nodes (18): apiClient, _approvals, _bootstrap, build, _chatSub, configStore, createState, dispose (+10 more)

### Community 21 - "pubspec.yaml"
Cohesion: 0.09
Nodes (21): dependencies, file_picker, flutter, flutter_secure_storage, http, llama_cpp_dart, path, sqflite (+13 more)

### Community 22 - ".initialize"
Cohesion: 0.12
Nodes (4): utc_now_iso(), test_40_concurrent_wal_reads_and_writes(), test_foreign_key_and_check_constraints(), test_wal_mode_and_per_connection_pragmas()

### Community 23 - "knowledge_drawer.dart"
Cohesion: 0.17
Nodes (8): apiClient, build, createState, _docs, initState, _loading, _refresh, _upload

### Community 24 - "settings_sheet.dart"
Cohesion: 0.13
Nodes (14): apiClient, build, configStore, createState, dispose, _health, initState, _load (+6 more)

### Community 25 - "main.dart"
Cohesion: 0.13
Nodes (11): LiteAgentApiClient, SseEvent, apiClient, build, client, configStore, LiteAgentApp, main (+3 more)

### Community 26 - "connectivity.dart"
Cohesion: 0.12
Nodes (10): apiClient, checkNow, dispose, HubConnectivityWatcher, HubMode, isOnline, _mode, pollInterval (+2 more)

### Community 28 - "db.py"
Cohesion: 0.07
Nodes (8): ApprovalOutcome, _PendingEntry, ModelRouter, RouteDecision, RouteOutput, build_vector_table_sql(), _sanitize_fts5_query(), test_router_heuristics_classifier_and_fallback()

### Community 30 - "secure_storage.dart"
Cohesion: 0.18
Nodes (7): _hubUrlKey, loadApiToken, loadHubUrl, saveConfig, SecureConfigStore, _storage, _tokenKey

### Community 31 - "local_llm.dart"
Cohesion: 0.12
Nodes (11): disposeWeights, ensureLoaded, generate, idleTimeout, _idleTimer, isLoaded, _llama, _loaded (+3 more)

### Community 32 - "toggle_tool"
Cohesion: 0.21
Nodes (4): list_tools(), toggle_tool(), ToolResponse, ToolToggleRequest

### Community 33 - "State"
Cohesion: 0.32
Nodes (6): ApprovalCard, _ApprovalCardState, ChatScreen, _ChatScreenState, KnowledgeDrawer, _KnowledgeDrawerState

### Community 35 - "decide_approval"
Cohesion: 0.24
Nodes (3): decide_approval(), ApprovalDecisionRequest, ApprovalDecisionResponse

### Community 36 - "create_session"
Cohesion: 0.24
Nodes (3): create_session(), SessionCreate, SessionResponse

### Community 37 - "approval_card.dart"
Cohesion: 0.13
Nodes (11): approval, _argsCtrl, build, createState, dispose, initState, _remaining, _submit (+3 more)

### Community 38 - "chat_stream"
Cohesion: 0.18
Nodes (5): estimate_tokens(), prune_history_to_budget(), cancel_task(), chat_stream(), _resolve_session()

### Community 40 - "security.py"
Cohesion: 0.18
Nodes (3): get_settings(), run(), verify_bearer_token()

### Community 41 - "task_queue.dart"
Cohesion: 0.17
Nodes (7): close, _database, _db, enqueue, flushAll, listPending, OfflineTaskQueue

## Knowledge Gaps
- **113 isolated node(s):** `HubMode`, `apiClient`, `pollInterval`, `_mode`, `_timer` (+108 more)
  These have ≤1 connection - possible missing edges or undocumented components. (Counts symbols only; 444 node(s) total have ≤1 connection when file, concept and rationale nodes are included.)
- **17 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `Database` connect `Database` to `MCPClientManager`, `main.py`, `.request_approval`, `AgentRuntime`, `runtime.py`, `mcp_client.py`, `test_api_stream.py`, `store.py`, `.initialize`, `db.py`, `ToolSpec`?**
  _High betweenness centrality (0.100) - this node is a cross-community bridge._
- **Are the 4 inferred relationships involving `Database` (e.g. with `ApprovalManager` and `MCPClientManager`) actually correct?**
  _`Database` has 4 INFERRED edges - model-reasoned connections that need verification._
- **What connects `HubMode`, `apiClient`, `pollInterval` to the rest of the system?**
  _113 weakly-connected nodes found - possible documentation gaps or missing edges._
- **Should `MCPClientManager` be split into smaller, more focused modules?**
  _Cohesion score 0.13043478260869565 - nodes in this community are weakly interconnected._
- **Why does `Settings` connect `store.py` to `MCPClientManager`, `main.py`, `LazyWhisperSTT`, `create_session`, `resolve_safe_path`, `chat_stream`, `AgentRuntime`, `security.py`, `runtime.py`, `mcp_client.py`, `test_api_stream.py`, `db.py`?**
  _High betweenness centrality (0.064) - this node is a cross-community bridge._
- **Are the 8 inferred relationships involving `Settings` (e.g. with `MCPClientManager` and `ModelRouter`) actually correct?**
  _`Settings` has 8 INFERRED edges - model-reasoned connections that need verification._
- **Should `schemas.py` be split into smaller, more focused modules?**
  _Cohesion score 0.10317460317460317 - nodes in this community are weakly interconnected._