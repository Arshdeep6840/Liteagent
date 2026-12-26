# Graph Report - LiteAgent  (2026-12-26)

## Corpus Check
- 314 files · ~331,565 words
- Verdict: corpus is large enough that graph structure adds value.
- Unclassified: 62 file(s) not represented in the graph (top: (none) 9, .xml 8, .xcconfig 8)

## Summary
- 4023 nodes · 7463 edges · 264 communities (190 shown, 74 thin omitted)
- Extraction: 94% EXTRACTED · 6% INFERRED · 0% AMBIGUOUS · INFERRED: 472 edges (avg confidence: 0.87)
- Token cost: 0 input · 0 output

## Graph Freshness
- Built from commit: `da316e99`
- Run `git rev-parse HEAD` and compare to check if the graph is stale.
- Run `graphify update .` after code changes (no API cost).

## Community Hubs (Navigation)
- app.js
- test_telemetry_and_fastmode.py
- pc_control.py
- knowledge_drawer.dart
- resolve_safe_path
- .request_approval
- whatsapp_bridge.py
- .route
- test_permissions.py
- time
- Any
- permissions_screen.dart
- list_session_messages
- Task Reference Map
- liteagent
- LiteAgent
- RAGStore
- api_client.dart
- chat_screen.dart
- .connect
- pubspec.yaml
- main.py
- browser_navigate
- settings_sheet.dart
- developer_profile.dart
- GeneratedPluginRegistrant.swift
- jobs.py
- test_control_api_devices_audit_and_emergency_stop
- json
- rag/store.py
- model_manager.dart
- ui_components.dart
- MemoryStore
- widget_test.dart
- Match testing to the slice
- Match testing to the slice
- approval_card.dart
- run_shell_command
- api/permissions.py
- Match testing to the slice
- task_queue.dart
- json
- session_events
- backup_db.sh
- ProactiveScheduler
- ingest_rag
- liteagent/profile.py
- list_memories
- Semantic Gaps
- Settings
- Match testing to the slice
- speak_text
- test_api_sessions.py
- Upgrade notes
- Match testing to the slice
- jobs_screen.dart
- device_control_screen.dart
- TTLCache
- migrating-deep-agents-to-pydantic-ai-harness/SKILL.md
- MCP Server Builder
- theme.dart
- approval_card.dart
- Concept Mapping
- Control and Safety
- Decision Trees
- Host & Infrastructure Metrics (OpenTelemetry Collector)
- Orchestration and Integrations
- Coding Agents and Workspaces
- Going to Production
- Choose the MCP connection
- Semantic Gaps and Parity Spikes
- Code Mode
- my_application.cc
- Upgrade existing FastAPI code
- logfire-instrumentation/SKILL.md
- Connection
- io
- Capabilities and Hooks
- Query Logfire Data
- Configure a feature in a Logfire project
- Context Management
- Delegation and Planning
- api/profile.py
- publish_admin_event
- Tools Advanced
- Evaluate AI code with Logfire
- LangChain and Pydantic AI Concept Mapping
- Validated Workaround Recipes
- The individual strategies
- Research and Browsing
- mobile_bridge.dart
- logfire-coding-agents/SKILL.md
- 3. Apply the matching profile
- Hosted Integrations
- utils.cpp
- Capabilities on Demand
- Tools Core
- fastapi/SKILL.md
- JavaScript / TypeScript Manual API Patterns
- Rust Patterns
- `records` Table
- Verification and Cutover
- test_intent_routing.py
- Constraints and field metadata
- connection.md
- Configure an Application with Pydantic AI Gateway
- Authenticate and Select the Exact Project
- Open Logfire UI
- Logfire-Assisted Migration Verification
- control/permissions.py
- Input and History
- Python Integration Reference
- Python Logging Patterns
- Direct REST API
- test_admin_auth_rbac_masking_and_crud
- Knowledge and Memory
- win32_window.cpp
- logfire-frontend/SKILL.md
- Node.js Runtime Instrumentation
- Logfire Schema Reference
- Verify operational semantics
- decide_approval
- Agents Core
- history_screen.dart
- Native Tools
- Testing and Debugging
- Coverage Expansion Map
- Vercel AI SDK Telemetry
- JavaScript / TypeScript Verification And Troubleshooting
- Logfire Query Client Usage
- Migrate LangChain, LangGraph, and Deep Agents to Pydantic AI
- interface
- Other Tools
- Coding-session Telemetry
- Browser Capture Profiles
- Browser Setup
- Verify Browser Telemetry and Replay
- JavaScript / TypeScript Installation And Environment
- Next.js Instrumentation
- JavaScript / TypeScript Project Detection
- Python DB API 2.0 (`logfire.db_api`)
- interface
- interface
- interface
- interface
- interface
- interface
- interface
- interface
- interface
- setup_tailscale.sh
- test_mcp_hitl.py
- Dependency Injection
- Parameter Models
- Path Operations and Routing
- Pydantic
- Streaming
- FastAPI
- LiteAgent Hub Architect
- LiteAgent MCP & HITL Safety Builder
- Cloudflare Workers And Deno
- SessionEventBus
- LiteAgent Eval & Security Tester
- JavaScript Framework Setup
- LazyWhisperSTT
- AdminEventBus
- LiteAgent v1.1.0 — Lightweight Cross-Platform Open-Source AI Assistant
- FlutterWindow
- Runtime and Extension
- capture_screenshot
- liteagent-hub
- Win32Window
- manifest.json
- .MessageHandler
- run_tool_eval.py
- soak_test.py
- validate_and_normalize_profile_input
- Building with Pydantic AI Harness
- memory/extractor.py
- analysis_options.yaml
- windows/flutter/generated_plugin_registrant.cc
- .Create
- web_search.py
- MainActivity.kt
- liteagent_app
- LaunchImage.imageset/README.md
- test_control_api_devices_audit_and_emergency_stop
- admin.py
- get_token_identity
- get_current_principal
- Quick-Start Patterns
- admin.py
- secure_storage.dart
- Deep Agents Mapping
- OllamaEmbedder
- get_profile_hub
- ModelRouter
- FlutterWindow
- ProfileCacheAndBus
- get_metrics
- search_web
- Memory
- chat.py
- test_router_disabled_heuristics_classifier_and_fallbacks
- _client_and_env
- _MCPServerWorker
- Testing and Debugging
- Request
- fast_actions.py
- run
- BaseModel
- performance.md
- runtime.py
- toggle_tool
- health_check
- admin_logout
- liteagent/__init__.py

## God Nodes (most connected - your core abstractions)
1. `Database` - 166 edges
2. `Settings` - 88 edges
3. `bindEvents()` - 39 edges
4. `utc_now_iso()` - 38 edges
5. `get_current_principal()` - 38 edges
6. `_build_test_app()` - 37 edges
7. `MCPClientManager` - 36 edges
8. `get_settings()` - 35 edges
9. `RAGStore` - 33 edges
10. `AgentRuntime` - 33 edges

## Surprising Connections (you probably didn't know these)
- `Run Methods and Streaming` --references--> `run()`  [INFERRED]
  .agents/skills/building-pydantic-ai-agents/references/AGENTS-CORE.md → liteagent/main.py
- `Intercept Agent Lifecycle with Hooks` --references--> `run()`  [INFERRED]
  .agents/skills/building-pydantic-ai-agents/references/CAPABILITIES-AND-HOOKS.md → liteagent/main.py
- `Streaming, testing, and observability` --references--> `run()`  [INFERRED]
  .agents/skills/migrating-langchain-to-pydantic-ai/references/CONCEPT-MAPPING.md → liteagent/main.py
- ``run()` and `run_stream()` are not interchangeable` --references--> `run()`  [INFERRED]
  .agents/skills/migrating-langchain-to-pydantic-ai/references/SEMANTIC-GAPS.md → liteagent/main.py
- `Core agent and tools` --references--> `run()`  [INFERRED]
  .agents/skills/migrating-openai-agents-sdk-to-pydantic-ai/references/CONCEPT-MAPPING.md → liteagent/main.py

## Import Cycles
- None detected.

## Communities (264 total, 74 thin omitted)

### Community 0 - "app.js"
Cohesion: 0.06
Nodes (103): api, baseHeaders(), parseError(), request(), addImageFiles(), appendAssistantShell(), appendUserMessage(), applySidebarState() (+95 more)

### Community 1 - "test_telemetry_and_fastmode.py"
Cohesion: 0.07
Nodes (19): Backend Optimization, Core Rule, Fast Execution Strategy, Fast Path, Intent Understanding (No Fragile Keyword-Only Logic), Key Repository Entry Points, LiteAgent Performance Engineering Skill, Mandatory Development Checklist (+11 more)

### Community 2 - "pc_control.py"
Cohesion: 0.10
Nodes (20): _allowed_roots(), _check_not_stopped(), close_window(), copy_path(), delete_path(), find_duplicate_files(), focus_window(), get_system_status() (+12 more)

### Community 3 - "knowledge_drawer.dart"
Cohesion: 0.07
Nodes (27): apiClient, build, createState, dispose, _docs, _error, initState, KnowledgeDrawer (+19 more)

### Community 4 - "resolve_safe_path"
Cohesion: 0.08
Nodes (26): Workspaces, Attach a workspace, or the run fails, FileSystem, ToolBridge, ToolOutputLimits, Permissions, RequireVerification, PlanMode and PlanModeGuard (+18 more)

### Community 6 - "whatsapp_bridge.py"
Cohesion: 0.16
Nodes (13): _adb_bin(), _adb_cmd(), _has_adb_device(), _load_local_contacts(), _match_contacts(), _normalize_phone(), _phone_dedup_key(), _query_adb_contacts() (+5 more)

### Community 8 - "test_permissions.py"
Cohesion: 0.09
Nodes (8): describe_tool_action(), PermissionDecision, PermissionManager, _make_db(), test_disable_all_emergency_stop_and_audit_log(), test_new_dynamic_mcp_tool_defaults_to_ask_me_and_category_no_overwrite(), test_permission_modes_precedence_and_sensitive_safeguard(), test_persistence_across_restart_and_user_isolation()

### Community 9 - "time"
Cohesion: 0.10
Nodes (7): add_perf_headers(), is_trivial_greeting(), TTLCache, main(), _run_stream(), test_is_trivial_greeting_skips_tools_only_for_pure_greetings(), test_ttl_cache_hit_miss_eviction_and_expiry()

### Community 10 - "Any"
Cohesion: 0.09
Nodes (17): control_status(), delete_device(), DeviceCommandCreateRequest, DeviceCommandUpdateRequest, DeviceRegisterRequest, emergency_stop(), emergency_stop_reset(), enqueue_device_command() (+9 more)

### Community 11 - "permissions_screen.dart"
Cohesion: 0.06
Nodes (31): apiClient, _audit, build, _buildCategoryCard, _buildToolRow, _categories, _categoryDefaults, _catFilter (+23 more)

### Community 13 - "list_session_messages"
Cohesion: 0.18
Nodes (6): list_permission_audit(), delete_session(), list_session_messages(), list_sessions(), update_session(), AuthPrincipal

### Community 14 - "Task Reference Map"
Cohesion: 0.07
Nodes (27): Add Capabilities to an Agent, Advanced and Less Common Features, Apply Progressive Disclosure, Build Multi-Step Workflows with Graphs, Configure Prompt Caching Across Providers, Coordinate Multiple Agents, Create a Basic Agent, Debug a Failed Agent Run (+19 more)

### Community 16 - "LiteAgent"
Cohesion: 0.29
Nodes (6): 1. Prerequisites & Models (PC Hub), 2. Run Hub + Built-in Web UI (PC), 3. Run Flutter Desktop, Web & Mobile App (`app/`), 4. Private Mesh Networking (Mobile Remote Access), 5. Optional: Tier 2 Docker Sandbox, Backups & Tests, LiteAgent

### Community 17 - "RAGStore"
Cohesion: 0.10
Nodes (14): _IngestJob, RAGStore, _evaluate_rag(), _fake_embed(), _fake_embed(), _deterministic_embed(), test_background_queue_concurrency(), _fake_embed() (+6 more)

### Community 18 - "api_client.dart"
Cohesion: 0.03
Nodes (67): apiToken, _authHeaders, _baseHeaders, baseUrl, bulkPermissions, cancelTask, _cleanBase, _client (+59 more)

### Community 19 - "chat_screen.dart"
Cohesion: 0.03
Nodes (57): _addApproval, apiClient, _approvals, _authValid, _bootstrap, build, _buildChatTab, _buildMessageTile (+49 more)

### Community 21 - "pubspec.yaml"
Cohesion: 0.07
Nodes (26): dependencies, crypto, file_picker, flutter, flutter_local_notifications, flutter_secure_storage, http, llama_cpp_dart (+18 more)

### Community 22 - "main.py"
Cohesion: 0.05
Nodes (16): _fetch_live_models(), _infer_capabilities(), create_session(), get_settings(), Settings, _default_cors_origins(), sanitize_untrusted_text(), strip_external_markdown_images() (+8 more)

### Community 23 - "browser_navigate"
Cohesion: 0.15
Nodes (11): browser_click(), browser_close(), browser_fill(), browser_navigate(), browser_screenshot(), browser_snapshot(), _check_not_stopped(), _ensure_page() (+3 more)

### Community 24 - "settings_sheet.dart"
Cohesion: 0.03
Nodes (50): LiteAgentApiClient, SseEvent, ThemeController, OfflineModelManager, apiClient, build, configStore, createState (+42 more)

### Community 25 - "developer_profile.dart"
Cohesion: 0.05
Nodes (40): apiClient, _attempt, avatarUrl, bio, build, _connectStream, DeveloperProfile, DeveloperSocialLink (+32 more)

### Community 26 - "GeneratedPluginRegistrant.swift"
Cohesion: 0.06
Nodes (17): AppDelegate, SceneDelegate, RunnerTests, RegisterGeneratedPlugins(), AppDelegate, MainFlutterWindow, RunnerTests, Cocoa (+9 more)

### Community 27 - "jobs.py"
Cohesion: 0.08
Nodes (11): create_job(), delete_job(), JobCreateRequest, JobResponse, JobRunTriggerResponse, JobUpdateRequest, list_jobs(), _to_job_response() (+3 more)

### Community 28 - "test_control_api_devices_audit_and_emergency_stop"
Cohesion: 0.09
Nodes (8): build_memory_vector_table_sql(), build_vector_table_sql(), test_failed_migration_rolls_back_atomically(), test_upgrade_from_user_version_zero_preserves_data(), test_40_concurrent_wal_reads_and_writes(), test_foreign_key_and_check_constraints(), test_wal_mode_and_per_connection_pragmas(), test_metrics_auth_and_seven_day_aggregation()

### Community 29 - "json"
Cohesion: 0.09
Nodes (9): benchmark_candidate(), _build_tool_schemas(), format_comparison_table(), main(), build_args_model(), ToolTiming, test_watch_model_upgrade_cli_and_failure_gate(), test_redteam_poisoned_payloads_blocked_before_tier2_execution() (+1 more)

### Community 30 - "rag/store.py"
Cohesion: 0.15
Nodes (4): chunk_text(), _wrap_long_lines(), extract_text(), _build_minimal_pdf()

### Community 31 - "model_manager.dart"
Cohesion: 0.05
Nodes (30): activateModel, _activeModelPath, add, cancelDownload, _cancelled, _client, close, _defaultFreeBytes (+22 more)

### Community 32 - "ui_components.dart"
Cohesion: 0.04
Nodes (49): action, _activeKeys, _appendLinksInText, _appendLinkSpan, build, code, _CodeBlockCard, color (+41 more)

### Community 33 - "MemoryStore"
Cohesion: 0.08
Nodes (8): ExtractedMemories, ExtractedMemoryItem, validate_safe_memory_content(), MemoryStore, _normalize_row(), _embed_vec(), test_memory_crud_dedup_cascade_and_injection(), _fake_embed()

### Community 34 - "widget_test.dart"
Cohesion: 0.04
Nodes (23): _collectLinkSpans, main, main, dispose, disposed, generate, init, main (+15 more)

### Community 35 - "Match testing to the slice"
Cohesion: 0.07
Nodes (24): Agent and runtime ownership map, Common plugin ports, Extension-to-capability decision table, Primary documentation, Research and concept mapping, Approvals, trust, and isolation, Build a contract ledger, Completion criterion (+16 more)

### Community 36 - "Match testing to the slice"
Cohesion: 0.07
Nodes (24): AI SDK Core and UI ownership map, Do not collapse distinct state, Eve ownership map, Gate on the installed AI SDK version, Primary documentation, Research and concept mapping, AI SDK UI and cross-language boundaries, Approvals and protected effects (+16 more)

### Community 37 - "approval_card.dart"
Cohesion: 0.06
Nodes (28): apiClient, checkNow, dispose, HubMode, isOnline, _mode, pause, pollInterval (+20 more)

### Community 38 - "run_shell_command"
Cohesion: 0.12
Nodes (6): build_docker_command(), run_shell_command(), _workspace_root(), _wrap_untrusted(), test_build_docker_command_hardened_flags_and_escape_block(), test_sandbox_shell_network_block_timeout_and_output_cap()

### Community 39 - "api/permissions.py"
Cohesion: 0.17
Nodes (10): bulk_update_permissions(), export_permissions(), get_active_operations(), get_permissions(), _get_pm(), import_permissions(), set_category_permission(), set_disable_all_tools() (+2 more)

### Community 40 - "Match testing to the slice"
Cohesion: 0.08
Nodes (21): Ownership map, Primary documentation, Research and concept mapping, AgentOS and execution environments, Build a contract ledger, Completion criterion, Dependency and cutover checks, Hooks, streaming, and skills (+13 more)

### Community 41 - "task_queue.dart"
Cohesion: 0.06
Nodes (28): close, _database, _db, enqueue, flushAll, _flushing, insertTask, listPending (+20 more)

### Community 42 - "json"
Cohesion: 0.07
Nodes (12): prune_history_to_budget(), _parse_sse(), test_context_limit_env_alias_and_80_percent_pruning(), test_max_steps_and_task_timeout_cutoffs(), test_midstream_cancel_via_endpoint_and_disconnect(), test_sse_event_ordering_and_step_checkpoint_api(), test_validation_error_retry_and_two_retry_tool_error_recovery(), _live_server() (+4 more)

### Community 46 - "ingest_rag"
Cohesion: 0.13
Nodes (4): delete_rag_doc(), ingest_rag(), list_rag_docs(), search_rag()

### Community 47 - "liteagent/profile.py"
Cohesion: 0.19
Nodes (8): build_admin_profile_payload(), build_public_profile_payload(), _empty_row(), instagram_url_from_handle(), _parse_social_json(), phone_to_tel_href(), validate_social_links(), _lookup_admin_session()

### Community 48 - "list_memories"
Cohesion: 0.10
Nodes (7): create_memory(), delete_memory(), list_memories(), MemoryCreateRequest, MemoryResponse, MemoryUpdateRequest, update_memory()

### Community 49 - "Semantic Gaps"
Cohesion: 0.08
Nodes (20): Concept Mapping, Routing rules, Agent transfer and delegated tasks, Callbacks and plugins, Events and streaming, Human input, approval, and authentication, Provider-native and platform features, Semantic Gaps (+12 more)

### Community 50 - "Settings"
Cohesion: 0.07
Nodes (11): ApprovalManager, SessionEventBus, MCPClientManager, AgentRuntime, lifespan(), _build_test_app(), lifespan(), test_event_bus_cross_device_sync_and_tool_toggle() (+3 more)

### Community 51 - "Match testing to the slice"
Cohesion: 0.09
Nodes (20): Ownership map, Primary documentation, Research and concept mapping, Approvals and protected effects, Build a contract ledger, Coding and sandboxed agents, Completion criterion, Dependency and cutover checks (+12 more)

### Community 52 - "speak_text"
Cohesion: 0.18
Nodes (3): speak_text(), SpeakRequest, transcribe_audio()

### Community 53 - "test_api_sessions.py"
Cohesion: 0.15
Nodes (3): configure_logging(), JsonFormatter, TokenRedactingFilter

### Community 54 - "Upgrade notes"
Cohesion: 0.10
Nodes (19): Re-implementation shapes, Date the code, Find the release that first has an API, Installed on V1 (1.x), Installed on V2, Map each note to the code, Private members, Read the release notes for what the code could use (+11 more)

### Community 55 - "Match testing to the slice"
Cohesion: 0.09
Nodes (19): Ownership map, Primary documentation, Research and concept mapping, Approvals and protected effects, Build a contract ledger, Coding and shell agents, Completion criterion, Dependency and cutover checks (+11 more)

### Community 56 - "jobs_screen.dart"
Cohesion: 0.11
Nodes (16): apiClient, build, _createJobDialog, createState, _error, init, _initialized, initState (+8 more)

### Community 57 - "device_control_screen.dart"
Cohesion: 0.08
Nodes (26): ChatScreen, _ChatScreenState, _FormattedTextBlock, _FormattedTextBlockState, LinkifiedSelectableText, _LinkifiedSelectableTextState, apiClient, _audit (+18 more)

### Community 59 - "migrating-deep-agents-to-pydantic-ai-harness/SKILL.md"
Cohesion: 0.09
Nodes (15): Context and Execution, Core Migration, Hosts and Protocols, Explicit designs for gaps, Orchestration and Recovery, Tested Composition, Contract ledger, Cutover (+7 more)

### Community 60 - "MCP Server Builder"
Cohesion: 0.10
Nodes (20): Automatic Widget Registration, Automatic Widget Registration, Best Practices, Common Patterns, Content Security Policy (CSP), Custom OpenAI Metadata, Defining Prompts, Defining Resources (+12 more)

### Community 61 - "theme.dart"
Cohesion: 0.06
Nodes (28): accent, accentStrong, buildLiteAgentDarkTheme, buildLiteAgentLightTheme, danger, darkBg, darkBorder, darkSurface (+20 more)

### Community 62 - "approval_card.dart"
Cohesion: 0.13
Nodes (14): approval, ApprovalCard, _ApprovalCardState, build, createState, dispose, initState, _prettyArgs (+6 more)

### Community 64 - "Concept Mapping"
Cohesion: 0.10
Nodes (17): Concept Mapping, Core agent and tools, Guardrails and hooks, Orchestration, State, sessions, and approval, Streaming and observability, Characterize the source, Classify every observed contract (+9 more)

### Community 65 - "Control and Safety"
Cohesion: 0.10
Nodes (20): ApprovalReviewer, ArtifactScanner, AskUser, Choose a capability, Control and Safety, Deny Unanswered, DetectLoops, PromptInjectionDefender (+12 more)

### Community 66 - "Decision Trees"
Cohesion: 0.11
Nodes (19): Architecture and Decision Guide, Architecture Overview, Built-in Capabilities, Choosing a Capability, Choosing a Multi-Agent Pattern, Choosing a Testing Approach, Choosing a Tool Registration Method, Choosing an Output Mode (+11 more)

### Community 67 - "Host & Infrastructure Metrics (OpenTelemetry Collector)"
Cohesion: 0.11
Nodes (17): Cloud provider metrics → Metrics & Dashboards, Container logs, Database / queue / cache servers → Metrics & Dashboards, Docker containers → Docker page, Host & Infrastructure Metrics (OpenTelemetry Collector), Host metrics → Hosts page, Kubernetes → Kubernetes page, Send Collector data to Logfire (+9 more)

### Community 68 - "Orchestration and Integrations"
Cohesion: 0.11
Nodes (18): Build Custom Toolsets, Models, or Agents, Build Multi-Step Workflows with Graphs, Call the Model Without Using an Agent, Compare two versions of a flow, Coordinate Multiple Agents, Evaluate a multi-agent flow as one unit, Generate Images, Handle MCP Tool Errors (+10 more)

### Community 69 - "Coding Agents and Workspaces"
Cohesion: 0.11
Nodes (18): AnnounceWorkingDirectory, BenchmarkInstructions, BubblewrappedWorkspace, Coder, Coding Agents and Workspaces, Durable execution, Freehand, LocalStack (+10 more)

### Community 70 - "Going to Production"
Cohesion: 0.12
Nodes (16): Bound cost and runaway loops, Decide what a crash costs, Deploy it, For enterprise questions, Going to Production, Human approval that resumes later, Keep conversation state, Limit what the agent can touch (+8 more)

### Community 71 - "Choose the MCP connection"
Cohesion: 0.13
Nodes (12): Connection setup, Query Logfire, Record Codex sessions, Bundled-server policy helper, Choose the MCP connection, EU cloud or self-hosted, Status and disconnect, US cloud (+4 more)

### Community 72 - "Semantic Gaps and Parity Spikes"
Cohesion: 0.12
Nodes (16): Build a semantic-gap register, Concurrency and cancellation, Contents, Current instructions versus historical prompts, Interrupt and approval semantics differ, Message conversion is a protocol migration, Middleware, retries, and limits, Primary references (+8 more)

### Community 73 - "Code Mode"
Cohesion: 0.08
Nodes (16): Agent Specs, Basic Pattern, Choose Which Tools Are Sandboxed, Code Mode, Durable Execution, Host Access: `mount` and `os_access`, Install, IPython Code Mode (local agents only) (+8 more)

### Community 74 - "my_application.cc"
Cohesion: 0.08
Nodes (14): fl_register_plugins(), main(), first_frame_cb(), my_application_activate(), my_application_class_init(), my_application_dispose(), my_application_init(), my_application_local_command_line() (+6 more)

### Community 75 - "Upgrade existing FastAPI code"
Cohesion: 0.13
Nodes (15): Configure the server's `root_path` behind a proxy, Group repeated parameters in a Pydantic model, Inject resources shared across requests, Migrate HTTP clients and tests from `httpx` to `httpx2`, Move parameter and dependency declarations into `Annotated`, Other patterns to check when present, Pydantic v1 models and settings, Replace Uvicorn startup commands with the FastAPI CLI (+7 more)

### Community 77 - "Connection"
Cohesion: 0.18
Nodes (5): _migrate_v2_device_control(), _migrate_v3_admin(), _migrate_v4_user_tokens(), _migrate_v5_permissions(), _migrate_v6_developer_profile()

### Community 80 - "io"
Cohesion: 0.19
Nodes (6): preprocess_base64_image(), preprocess_image(), test_multimodal_chat_routes_to_vision_model_and_records_metrics(), _model_factory(), vision_fn(), test_preprocess_image_strips_exif_downscales_and_enforces_10mb()

### Community 81 - "Capabilities and Hooks"
Cohesion: 0.14
Nodes (14): Add Capabilities to an Agent, Build a Custom Capability, Capabilities and Hooks, Configure Prompt Caching Across Providers, Defer Capability Loading, Enable Thinking Across Providers, Intercept Agent Lifecycle with Hooks, Isolate Mutable State Per Run (+6 more)

### Community 82 - "Query Logfire Data"
Cohesion: 0.14
Nodes (14): CLI and Application Queries, Common queries, Critical Routing: One Workflow Per Request, MCP Approach (Interactive), MCP Through the Rust CLI, `metrics` table, Query Best Practices, Query Logfire Data (+6 more)

### Community 83 - "Configure a feature in a Logfire project"
Cohesion: 0.14
Nodes (12): Alerts, Annotation queues, Configure a feature in a Logfire project, Error tracking, Feature flags, Product experiments, Reports, Service levels (+4 more)

### Community 84 - "Context Management"
Cohesion: 0.14
Nodes (14): Context Management, ConvertFiles, Harness compaction vs provider-native compaction, LabelCrossModelHistory, Media externalization (not a capability), Observe instead of edit: WarnNearLimits and ReportContextUsage, Pick a capability, Pins, receipts, and manual compaction (+6 more)

### Community 85 - "Delegation and Planning"
Cohesion: 0.11
Nodes (19): AdaptiveReasoning, Advisor, BackgroundTools, DelegatedTask, Delegation and Planning, DelegationReports, DynamicWorkflow, Implementing a custom `PeerNetwork` (e.g. Postgres) (+11 more)

### Community 86 - "api/profile.py"
Cohesion: 0.16
Nodes (6): DeveloperProfileUpdateRequest, SocialLinkInput, avatars_dir_for_db(), delete_avatar_file(), detect_image_extension(), save_avatar_bytes()

### Community 87 - "publish_admin_event"
Cohesion: 0.25
Nodes (15): publish_admin_event(), _admin_actor(), admin_create_model(), admin_create_provider(), admin_create_user(), admin_delete_model(), admin_delete_provider(), admin_delete_user() (+7 more)

### Community 88 - "Tools Advanced"
Cohesion: 0.15
Nodes (13): Add Tools Mid-Run Without Busting the Prompt Cache, Approve in the Background (Pause, Notify, Resume), Control Tool Execution When an Output Tool Is Called, Handle Network Errors and Rate Limiting Automatically, Make an Agent Resilient with Retries, Recognize Tools by Kind, Not Name, Report a Failed Tool Result, Require Tool Approval (Human in the Loop) (+5 more)

### Community 89 - "Evaluate AI code with Logfire"
Cohesion: 0.17
Nodes (11): Evaluate AI code with Logfire, Hosted dataset requirements, How This Works, JavaScript or TypeScript on Node.js, Python, Smoke test before a paid or full run, Step 1: Check for an Existing Braintrust Suite First, Step 2: Authenticate When the Run Needs Logfire (+3 more)

### Community 90 - "LangChain and Pydantic AI Concept Mapping"
Cohesion: 0.17
Nodes (12): Contents, Core agent loop, Graphs and multi-agent systems, LangChain and Pydantic AI Concept Mapping, Middleware and lifecycle, Migration traps, State, memory, and persistence, Streaming, testing, and observability (+4 more)

### Community 91 - "Validated Workaround Recipes"
Cohesion: 0.17
Nodes (12): Choose the replacement mechanism, Contents, Conversational interrupts, approval, and durable resume, Evidence rules, Limits and persisted budgets, Middleware and local tool retry, Prompt replacement and history, Required outcomes (+4 more)

### Community 92 - "The individual strategies"
Cohesion: 0.17
Nodes (12): `ClampOversizedMessages`, `ClearToolResults`, `CompactOnRequest`, `DeduplicateFileReads`, `FallbackCompaction`, `InContextCompaction`, `PruneToolResults`, `RelevanceCompaction` (+4 more)

### Community 93 - "Research and Browsing"
Cohesion: 0.18
Nodes (11): CDPBrowser, ComputerUse, ExaSearch and ExaAgent, FirecrawlSearch, KeenableSearch, PlaywrightBrowser, Research and Browsing, Researcher (+3 more)

### Community 94 - "mobile_bridge.dart"
Cohesion: 0.13
Nodes (11): _channel, composeSms, dialNumber, getDeviceInfo, MobileDeviceBridge, openApp, openSettings, openUrl (+3 more)

### Community 95 - "logfire-coding-agents/SKILL.md"
Cohesion: 0.18
Nodes (8): Gateway Routing for Coding Agents, Persistent connection, Remove persistent routing, Temporary connection, Verify and recover, Choose the requested workflow, Confirm the destination, Connect Coding Agents to Logfire

### Community 96 - "3. Apply the matching profile"
Cohesion: 0.18
Nodes (11): 1. Confirm the target and project, 2. Select one runnable service, 3. Apply the matching profile, 4. Preserve behavior and useful identity, 5. Prove fresh telemetry arrived, AI agents and the Agents page, Instrument with Logfire, JavaScript or TypeScript (+3 more)

### Community 97 - "Hosted Integrations"
Cohesion: 0.18
Nodes (11): Agent specs, Approval and output size, Choose a capability, Hosted Integrations, How `auth` resolves, `read_only`, See also, Servers not listed: core `MCP` (+3 more)

### Community 98 - "utils.cpp"
Cohesion: 0.19
Nodes (4): wWinMain(), CreateAndAttachConsole(), GetCommandLineArguments(), Utf8FromUtf16()

### Community 99 - "Capabilities on Demand"
Cohesion: 0.20
Nodes (10): Capabilities on Demand, Capabilities That Change During a Run, Choosing Between Deferral Mechanisms, Composition Rules, Dynamic Descriptions and Instructions, Mental Model, Minimal Pattern, Opinionated Design Rules (+2 more)

### Community 100 - "Tools Core"
Cohesion: 0.20
Nodes (10): Access Usage Stats, Message History, or Retry Count in Tools, Add Tools to an Agent, Choosing a Tool Registration Method, Describe Enum Options to the Model, Organize or Restrict Which Tools an Agent Can Use, Search with DuckDuckGo, Tavily, or Exa, Share Thread-Bound Resources With Sync Tools, Take Trusted Ids and Scope From Deps, Not Tool Parameters (+2 more)

### Community 102 - "JavaScript / TypeScript Manual API Patterns"
Cohesion: 0.20
Nodes (9): Configuration Options, Errors, Function Instrumentation, Imports, JavaScript / TypeScript Manual API Patterns, Logs, Sampling, Scoped Clients And Tags (+1 more)

### Community 103 - "Rust Patterns"
Cohesion: 0.20
Nodes (9): Async Spans, Configuration, Core Macros, Events (log points), Log Crate Integration, Rust Patterns, Shutdown, Spans (+1 more)

### Community 104 - "`records` Table"
Cohesion: 0.20
Nodes (10): Core Fields, Exception Fields, HTTP / URL Fields, OpenTelemetry Fields, Other, `records` Table, Service / Resource Fields, Span Tree Structure (+2 more)

### Community 105 - "Verification and Cutover"
Cohesion: 0.20
Nodes (10): Build the test pyramid, Characterize the old system, Classify every claim, Completion checklist, Contents, Cut over safely, Deterministic unit tests, Evals (+2 more)

### Community 106 - "test_intent_routing.py"
Cohesion: 0.04
Nodes (34): build_news_routing_note(), classify_intent(), _extract_rag_query(), _extract_web_query(), IntentDecision, normalize_user_text(), _parse_messaging_intent(), ToolSpec (+26 more)

### Community 107 - "Constraints and field metadata"
Cohesion: 0.20
Nodes (9): Basic usage, Constraints, Constraints and field metadata, Forward annotations, Model subclasses, discriminated unions, Pydantic Validation, Recursive type aliases, Type coercion, collections and unions (+1 more)

### Community 108 - "connection.md"
Cohesion: 0.22
Nodes (5): Create an Application Gateway Key with the CLI, Choose the executable, Confirm account and project, Connect the Native CLI, MCP remains independent

### Community 109 - "Configure an Application with Pydantic AI Gateway"
Cohesion: 0.22
Nodes (9): 1. Identify the application, 2. Handle credentials without exposing them, 3. Configure the detected application, 4. Verify one real request, Anthropic, Google, and other native clients, Configure an Application with Pydantic AI Gateway, OpenAI-compatible clients, Pydantic AI (+1 more)

### Community 110 - "Authenticate and Select the Exact Project"
Cohesion: 0.22
Nodes (9): Access the OS credential store from a coding agent, Authenticate and Select the Exact Project, Check before creating anything, Connect an SDK project, Create a new account and its first project, If the calling skill needs another credential, Inspect a configured API key, Keep the target and credentials separate (+1 more)

### Community 111 - "Open Logfire UI"
Cohesion: 0.22
Nodes (8): Authentication boundary, Core Rule, Get a durable link, Get a link with MCP, Open Logfire UI, Project Discovery, Save images returned by a public tool, User-Facing Progress

### Community 113 - "Logfire-Assisted Migration Verification"
Cohesion: 0.22
Nodes (9): Choose with the user, Compare source and target runs, Contents, Instrument deliberately, Know what traces cannot prove, Logfire-Assisted Migration Verification, Observe streaming at both boundaries, Protect sensitive content (+1 more)

### Community 114 - "control/permissions.py"
Cohesion: 0.07
Nodes (20): classify_command_risk(), is_emergency_stopped(), resolve_allowed_path(), resolve_allowed_roots(), CommandResult, execute_shell_command(), _resolve_shell(), _adb_bin() (+12 more)

### Community 115 - "Input and History"
Cohesion: 0.25
Nodes (8): Correlate Runs with `run_id` and `conversation_id`, Inject Messages Mid-Run, Input and History, Manage Context Size, Send Images, Audio, Video, or Documents to the Model, Send Structured Data in the Prompt, Special tokens on open-weight routes, Work with Message History

### Community 116 - "Python Integration Reference"
Cohesion: 0.25
Nodes (8): AI/LLM Frameworks, Databases, Gunicorn Configuration, HTTP Clients, Other, Python Integration Reference, Task Queues, Web Frameworks

### Community 117 - "Python Logging Patterns"
Cohesion: 0.25
Nodes (8): Custom Metrics, Exceptions, Log Levels, Nested Spans, Python Logging Patterns, Standard Library Logging Integration, Suppressing Noisy Libraries, Testing with capfire

### Community 118 - "Direct REST API"
Cohesion: 0.25
Nodes (8): Authentication, curl examples, Direct REST API, Endpoint, JavaScript (fetch), JSON body, Python (httpx), Response formats

### Community 119 - "test_admin_auth_rbac_masking_and_crud"
Cohesion: 0.12
Nodes (4): test_admin_auth_rbac_masking_and_crud(), test_admin_username_password_login_and_logout(), lifespan(), test_multiuser_token_isolation_hash_storage_and_admin_block()

### Community 120 - "Knowledge and Memory"
Cohesion: 0.25
Nodes (7): AnnounceCurrentTime, ConversationSearch, Knowledge and Memory, PydanticAIDocs, See also, Skills, WorkLog

### Community 121 - "win32_window.cpp"
Cohesion: 0.19
Nodes (5): Win32Window::Destroy(), EnableNonClientDpiScaling, WindowClassRegistrar, class_registered_, instance_

### Community 122 - "logfire-frontend/SKILL.md"
Cohesion: 0.33
Nodes (4): Confirm the browser application, Match capture to the request, Set Up Frontend Observability and Session Replays, Verify the selected behavior

### Community 123 - "Node.js Runtime Instrumentation"
Cohesion: 0.29
Nodes (7): Auto-Instrumentation Configuration, Install, Instrumentation File, Manual Spans In App Code, Node.js Runtime Instrumentation, Scripts And CLIs, Startup Scripts

### Community 124 - "Logfire Schema Reference"
Cohesion: 0.29
Nodes (4): Common Filter Patterns, JSON Attribute Access, Logfire Schema Reference, `metrics` Table

### Community 126 - "Verify operational semantics"
Cohesion: 0.29
Nodes (7): Concurrency and limits, Harness features, Observability, Persistence and recovery, Security, Streaming, Verify operational semantics

### Community 128 - "Agents Core"
Cohesion: 0.14
Nodes (14): Agents Core, Choose or Configure Models, Create a Basic Agent, Define Agents Declaratively with Specs, Dependency Injection, Give the Model a Way to Say It Doesn't Know, Handle Provider Failures, Keep Anthropic Inference in the US (+6 more)

### Community 129 - "history_screen.dart"
Cohesion: 0.12
Nodes (15): activeSessionId, apiClient, _bucketFor, build, createState, _deleteSession, dispose, _error (+7 more)

### Community 130 - "Native Tools"
Cohesion: 0.33
Nodes (6): Dynamic Native Tool Configuration, Give My Agent Web Search or Code Execution, Native Tool Defaults, Native Tools, Provider-Specific Settings, When to Use Native Tools vs Provider-Adaptive Capabilities

### Community 131 - "Testing and Debugging"
Cohesion: 0.33
Nodes (6): Debug a Failed Agent Run, Debug and Validate Agent Behavior, Recover a Failed Run, Test a Parent Agent That Delegates to Other Agents, Test Agent Behavior, Testing and Debugging

### Community 132 - "Coverage Expansion Map"
Cohesion: 0.33
Nodes (6): Agent and model frameworks, Coverage Expansion Map, Custom metrics, Expansion order, Product surfaces, Service metadata

### Community 133 - "Vercel AI SDK Telemetry"
Cohesion: 0.33
Nodes (6): Add Stable Labels, Configure AI SDK 5 or 6, Configure AI SDK 7, Runtime Setup, Tool Calls, Vercel AI SDK Telemetry

### Community 134 - "JavaScript / TypeScript Verification And Troubleshooting"
Cohesion: 0.33
Nodes (5): Common Missing-Trace Causes, JavaScript / TypeScript Verification And Troubleshooting, Runtime Smoke Tests, Static Checks, What To Report Back

### Community 135 - "Logfire Query Client Usage"
Cohesion: 0.33
Nodes (6): Creating a Read Token, Logfire Query Client Usage, Python `AsyncLogfireQueryClient` (Async), Python `LogfireQueryClient` (Sync), Via the Logfire UI, Via the Rust CLI

### Community 136 - "Migrate LangChain, LangGraph, and Deep Agents to Pydantic AI"
Cohesion: 0.33
Nodes (6): Completion, Explain semantic differences, Match rigor to risk, Migrate LangChain, LangGraph, and Deep Agents to Pydantic AI, Pydantic AI defaults, Work from the running application

### Community 137 - "interface"
Cohesion: 0.40
Nodes (4): interface, default_prompt, display_name, short_description

### Community 138 - "Other Tools"
Cohesion: 0.40
Nodes (5): Asyncer, HTTPX2, Other Tools, Project tooling, SQLModel for SQL databases

### Community 139 - "Coding-session Telemetry"
Cohesion: 0.40
Nodes (5): Claude Code, Codex, Coding-session Telemetry, Stop recording, Verify delivery, not just configuration

### Community 140 - "Browser Capture Profiles"
Cohesion: 0.40
Nodes (5): Browser Capture Profiles, Choose replay sampling separately, Errors and replays with automatic instrumentation, Full frontend observability, Minimal errors and replays

### Community 141 - "Browser Setup"
Cohesion: 0.40
Nodes (5): Browser Setup, One browser configuration, Privacy and transport, React, Vite, and Next.js, Routes and user identity

### Community 142 - "Verify Browser Telemetry and Replay"
Cohesion: 0.40
Nodes (5): Confirm fresh telemetry in Logfire, Exercise the selected capture profile, Troubleshooting, Verify a playable recording, Verify Browser Telemetry and Replay

### Community 143 - "JavaScript / TypeScript Installation And Environment"
Cohesion: 0.40
Nodes (5): Environment Variables, JavaScript / TypeScript Installation And Environment, Package Matrix, Secret Placement, Service Metadata

### Community 144 - "Next.js Instrumentation"
Cohesion: 0.40
Nodes (5): Client-Side Browser Tracing, Manual Server Spans, Next.js Instrumentation, Server-Side Tracing, Vercel Deployment Notes

### Community 145 - "JavaScript / TypeScript Project Detection"
Cohesion: 0.40
Nodes (5): Detect Runtimes And Frameworks, Entry Point Rules, Existing OpenTelemetry Rules, JavaScript / TypeScript Project Detection, Locate The Package Boundary

### Community 146 - "Python DB API 2.0 (`logfire.db_api`)"
Cohesion: 0.40
Nodes (5): Basic usage, Configuration options, Pandas integration, Parameterized queries, Python DB API 2.0 (`logfire.db_api`)

### Community 147 - "interface"
Cohesion: 0.40
Nodes (4): interface, default_prompt, display_name, short_description

### Community 148 - "interface"
Cohesion: 0.40
Nodes (4): interface, default_prompt, display_name, short_description

### Community 149 - "interface"
Cohesion: 0.40
Nodes (4): interface, default_prompt, display_name, short_description

### Community 150 - "interface"
Cohesion: 0.40
Nodes (4): interface, default_prompt, display_name, short_description

### Community 151 - "interface"
Cohesion: 0.40
Nodes (4): interface, default_prompt, display_name, short_description

### Community 152 - "interface"
Cohesion: 0.40
Nodes (4): interface, default_prompt, display_name, short_description

### Community 153 - "interface"
Cohesion: 0.40
Nodes (4): interface, default_prompt, display_name, short_description

### Community 154 - "interface"
Cohesion: 0.40
Nodes (4): interface, default_prompt, display_name, short_description

### Community 155 - "interface"
Cohesion: 0.40
Nodes (4): interface, default_prompt, display_name, short_description

### Community 157 - "test_mcp_hitl.py"
Cohesion: 0.19
Nodes (8): test_hitl_approve_reject_and_modify_rejects_traversal_422(), _drive_modify(), _drive_reject(), write_fn(), test_hitl_timeout_auto_reject_and_audit_status(), test_tier0_auto_execution_and_audit_logging(), test_tools_toggle_and_crash_isolation_updates_health(), _wait_for_pending_id()

### Community 158 - "Dependency Injection"
Cohesion: 0.50
Nodes (4): Class dependencies, Dependencies with `yield` and `scope`, Dependency Injection, Limit dependency concurrency

### Community 159 - "Parameter Models"
Cohesion: 0.50
Nodes (4): Extra fields and shared names, Forms and unions, Multiple and optional models, Parameter Models

### Community 160 - "Path Operations and Routing"
Cohesion: 0.50
Nodes (3): Including routers, Path Operations and Routing, Use one HTTP operation per function

### Community 161 - "Pydantic"
Cohesion: 0.50
Nodes (3): Constrained root values, Pydantic, Required fields and parameters

### Community 162 - "Streaming"
Cohesion: 0.50
Nodes (4): Server-Sent Events (SSE), Stream bytes, Stream JSON Lines, Streaming

### Community 163 - "FastAPI"
Cohesion: 0.50
Nodes (4): Configuration and tooling, FastAPI, Path operations and dependencies, Responses and frontends

### Community 164 - "LiteAgent Hub Architect"
Cohesion: 0.50
Nodes (3): Core Architecture Rules, LiteAgent Hub Architect, Verification Checklist

### Community 165 - "LiteAgent MCP & HITL Safety Builder"
Cohesion: 0.50
Nodes (3): LiteAgent MCP & HITL Safety Builder, Mandatory Security Guards, Risk Tier Classification (Required)

### Community 166 - "Cloudflare Workers And Deno"
Cohesion: 0.50
Nodes (4): Cloudflare Tail Workers, Cloudflare Workers, Cloudflare Workers And Deno, Deno

### Community 169 - "JavaScript Framework Setup"
Cohesion: 0.67
Nodes (3): Current Defaults, JavaScript Framework Setup, Runtime Routing

### Community 170 - "LazyWhisperSTT"
Cohesion: 0.09
Nodes (5): LazyWhisperSTT, _run(), LazyPiperTTS, _run(), test_voice_auth_caps_and_lazy_idle_unload()

### Community 171 - "AdminEventBus"
Cohesion: 0.15
Nodes (5): Streaming & Frontend Responsiveness, AdminEventBus, get_admin_event_bus(), admin_events_stream(), test_admin_event_bus_multiclient_coalescing_and_cleanup()

### Community 172 - "LiteAgent v1.1.0 — Lightweight Cross-Platform Open-Source AI Assistant"
Cohesion: 0.40
Nodes (4): Highlights, LiteAgent v1.1.0 — Lightweight Cross-Platform Open-Source AI Assistant, Quick Start, Verification & Resource Footprint

### Community 174 - "Runtime and Extension"
Cohesion: 0.12
Nodes (17): AbsurdDurability, ACP server (experimental), AWSLambdaDurability, AzureDurableTaskDurability, CapabilityCreation, Conversation stores, DynamicOutput, GitHub Agentic Workflows (+9 more)

### Community 175 - "capture_screenshot"
Cohesion: 0.16
Nodes (7): capture_screenshot(), _check_not_stopped(), get_screen_info(), keyboard_hotkey(), keyboard_type(), mouse_action(), _screenshots_dir()

### Community 176 - "liteagent-hub"
Cohesion: 0.12
Nodes (15): context, dockerfile, LITEAGENT_DB_PATH, LITEAGENT_HOST, LITEAGENT_PORT, LITEAGENT_WORKSPACE_ROOT, build, container_name (+7 more)

### Community 177 - "Win32Window"
Cohesion: 0.14
Nodes (9): FlutterWindow::OnDestroy(), Win32Window::GetClientArea(), Win32Window::GetHandle(), Win32Window::OnDestroy(), Win32Window::Show(), Win32Window, child_content_, quit_on_close_ (+1 more)

### Community 178 - "manifest.json"
Cohesion: 0.18
Nodes (10): background_color, description, display, icons, name, orientation, prefer_related_applications, short_name (+2 more)

### Community 180 - "run_tool_eval.py"
Cohesion: 0.22
Nodes (6): format_markdown_scorecard(), main(), run_eval(), mock_fn(), _sample_args_for_tool(), test_golden_30_eval_harness_mock_mode()

### Community 181 - "soak_test.py"
Cohesion: 0.24
Nodes (4): _c_heap_bytes(), main(), run_soak(), test_soak_rss_and_fd_stability()

### Community 182 - "validate_and_normalize_profile_input"
Cohesion: 0.23
Nodes (6): sanitize_text(), validate_and_normalize_profile_input(), validate_email(), validate_http_url(), validate_instagram(), validate_phone()

### Community 183 - "Building with Pydantic AI Harness"
Cohesion: 0.22
Nodes (9): Building with Pydantic AI Harness, Common Gotchas, Imports, Install, Key Practices, Managed sub-agent lifetime, Task-Family References, Task Routing Table (+1 more)

### Community 184 - "memory/extractor.py"
Cohesion: 0.21
Nodes (3): MemoryExtractor, strip_untrusted_blocks(), test_memory_extractor_strips_untrusted_and_rejects_poisoned()

### Community 186 - "analysis_options.yaml"
Cohesion: 0.33
Nodes (5): analyzer, exclude, include, linter, rules

### Community 187 - "windows/flutter/generated_plugin_registrant.cc"
Cohesion: 0.20
Nodes (3): RegisterPlugins(), FlutterWindow::OnCreate(), Win32Window::OnCreate()

### Community 188 - ".Create"
Cohesion: 0.15
Nodes (8): Point, x, y, Scale(), Size, height, width, Win32Window::Win32Window()

### Community 189 - "web_search.py"
Cohesion: 0.07
Nodes (24): LiteAgent Architecture & Guardrails, If no current news is found, Important, LiteAgent Implementation Anchor, News Search Quality Rule, Response format, categorize_tool(), fetch_url() (+16 more)

### Community 198 - "test_control_api_devices_audit_and_emergency_stop"
Cohesion: 0.11
Nodes (5): _build_sessions_app(), test_health_unauthenticated_and_logging_redacts_token(), test_sessions_auth_required_on_all_routes(), test_sessions_crud_pagination_traces_and_cascade_delete(), test_control_api_devices_audit_and_emergency_stop()

### Community 200 - "admin.py"
Cohesion: 0.31
Nodes (12): admin_agents(), admin_analytics(), admin_audit_logs(), admin_configuration(), admin_list_models(), admin_list_providers(), admin_list_users(), admin_mcp() (+4 more)

### Community 201 - "get_token_identity"
Cohesion: 0.18
Nodes (4): generate_personal_token(), GenerateTokenRequest, get_token_identity(), revoke_my_token()

### Community 203 - "get_current_principal"
Cohesion: 0.22
Nodes (3): get_current_principal(), require_admin(), _unauth()

### Community 204 - "Quick-Start Patterns"
Cohesion: 0.18
Nodes (11): Add Lifecycle Hooks, Add Tools to an Agent, Choose the Model, Create a Basic Agent, Define Agent from YAML Spec, Dependency Injection, Quick-Start Patterns, Set Up Observability and Model Access (+3 more)

### Community 206 - "admin.py"
Cohesion: 0.14
Nodes (12): admin_analytics_export(), admin_login(), AdminLoginRequest, AdminUserCreate, AdminUserUpdate, _csv_safe(), ModelConfigCreate, ModelConfigUpdate (+4 more)

### Community 207 - "secure_storage.dart"
Cohesion: 0.17
Nodes (8): _hubUrlKey, loadApiToken, loadHubUrl, saveConfig, SecureConfigStore, _storage, _tokenKey, _FakeSecureStorage

### Community 208 - "Deep Agents Mapping"
Cohesion: 0.22
Nodes (9): A tested Harness composition, Construction, models, and middleware, Contents, Context and execution, Deep Agents Mapping, Hosts and protocols, Migration traps, Orchestration and recovery (+1 more)

### Community 209 - "OllamaEmbedder"
Cohesion: 0.24
Nodes (3): OllamaEmbedder, _get_store(), search_knowledge_base()

### Community 210 - "get_profile_hub"
Cohesion: 0.26
Nodes (5): _broadcast_profile(), remove_profile_avatar(), update_admin_profile(), upload_profile_avatar(), get_profile_hub()

### Community 211 - "ModelRouter"
Cohesion: 0.33
Nodes (4): Choose, ModelChoice, ModelRouter, ModelRouter

### Community 212 - "FlutterWindow"
Cohesion: 0.25
Nodes (3): FlutterWindow, flutter_controller_, project_

### Community 216 - "search_web"
Cohesion: 0.29
Nodes (3): Agent Path, search_web(), wrap_untrusted_content()

### Community 218 - "Memory"
Cohesion: 0.29
Nodes (7): Bounded injection and search, Memory, Namespaces (multi-user), Pixeltable catalog, Several memories on one agent, Stores, Write metadata (who wrote a file)

### Community 219 - "chat.py"
Cohesion: 0.04
Nodes (34): _on_created(), _run_agent_stream(), _worker(), estimate_tokens(), cancel_task(), chat_stream(), get_task_run(), _resolve_session() (+26 more)

### Community 223 - "_client_and_env"
Cohesion: 0.38
Nodes (4): _client_and_env(), _login_admin(), _make_tiny_png(), test_profile_admin_crud_unset_omission_visibility_and_restart()

### Community 225 - "Testing and Debugging"
Cohesion: 0.22
Nodes (9): AskUser with a Scripted Answerer, Capture Spans, CodeMode: Drive `run_code` Directly, Debug Common Failures, FileSystem, Shell, and Coder on a Temp Workspace, Memory with an In-Memory Store, See also, Testing and Debugging (+1 more)

### Community 226 - "Request"
Cohesion: 0.23
Nodes (5): get_admin_profile(), get_profile_avatar(), get_public_profile(), _load_cached_pair(), stream_profile_events()

### Community 229 - "fast_actions.py"
Cohesion: 0.18
Nodes (7): _eval_math_ast(), FastActionResult, open_url_in_browser(), resolve_web_url(), try_fast_action(), _try_safe_math(), test_resolve_web_url_maps_youtube_and_urls()

### Community 237 - "run"
Cohesion: 0.12
Nodes (19): Validate Output Against Your Domain, Architecture and Decisions, Building AI Agents with Pydantic AI, Common Gotchas, Key Practices, Realtime (speech-to-speech) sessions, Task-Family References, Task Routing Table (+11 more)

### Community 238 - "BaseModel"
Cohesion: 0.18
Nodes (5): BulkPermissionRequest, DisableAllRequest, PermissionImportRequest, SetCategoryPermissionRequest, SetToolPermissionRequest

### Community 253 - "runtime.py"
Cohesion: 0.05
Nodes (4): _migrate_v1_baseline(), _cleanup_container(), test_fresh_db_sets_user_version_and_reports_in_health(), test_online_wal_backup_integrity_and_rotation()

### Community 255 - "toggle_tool"
Cohesion: 0.28
Nodes (3): list_tools(), _to_tool_response(), toggle_tool()

## Knowledge Gaps
- **511 isolated node(s):** `SessionHistoryPage`, `event`, `data`, `messages`, `toolTraces` (+506 more)
  These have ≤1 connection - possible missing edges or undocumented components. (Counts symbols only; 2341 node(s) total have ≤1 connection when file, concept and rationale nodes are included.)
- **74 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `upload_profile_avatar()` connect `get_profile_hub` to `Request`, `api/profile.py`, `publish_admin_event`?**
  _High betweenness centrality (0.135) - this node is a cross-community bridge._
- **Are the 8 inferred relationships involving `Database` (e.g. with `ApprovalManager` and `MCPClientManager`) actually correct?**
  _`Database` has 8 INFERRED edges - model-reasoned connections that need verification._
- **What connects `SessionHistoryPage`, `event`, `data` to the rest of the system?**
  _511 weakly-connected nodes found - possible documentation gaps or missing edges._
- **Should `app.js` be split into smaller, more focused modules?**
  _Cohesion score 0.056511056511056514 - nodes in this community are weakly interconnected._
- **Why does `run()` connect `run` to `Agents Core`, `Concept Mapping`, `resolve_safe_path`, `Coding Agents and Workspaces`, `Semantic Gaps and Parity Spikes`, `json`, `Capabilities and Hooks`, `Delegation and Planning`, `main.py`, `LangChain and Pydantic AI Concept Mapping`?**
  _High betweenness centrality (0.116) - this node is a cross-community bridge._
- **Are the 6 inferred relationships involving `Settings` (e.g. with `ModelRouter` and `RAGStore`) actually correct?**
  _`Settings` has 6 INFERRED edges - model-reasoned connections that need verification._
- **Should `test_telemetry_and_fastmode.py` be split into smaller, more focused modules?**
  _Cohesion score 0.07386363636363637 - nodes in this community are weakly interconnected._