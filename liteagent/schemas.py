"""Pydantic v2 schemas for LiteAgent Phase 1 REST endpoints and SSE events."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


class HealthResponse(BaseModel):
    """Public /api/v1/health response."""

    status: Literal["ok", "degraded"]
    active_model: str = ""
    llm_reachable: bool = False
    rss_mb: float
    active_mcp_servers: int = 0
    schema_version: int = 0
    version: str = ""
    journal_mode: str = "unknown"
    mcp_servers: dict[str, str] = Field(default_factory=dict)


class SessionCreate(BaseModel):
    """Create session request."""

    title: str = Field(default="New Session", min_length=1, max_length=200)
    active_model: str | None = Field(default=None, max_length=120)


class SessionUpdate(BaseModel):
    """Update session metadata (rename or switch active model)."""

    title: str | None = Field(default=None, min_length=1, max_length=200)
    active_model: str | None = Field(default=None, min_length=1, max_length=120)


class SessionResponse(BaseModel):
    """Session metadata response."""

    id: str
    title: str
    active_model: str
    created_at: str
    updated_at: str
    owner_id: str | None = None
    version: int = 1
    device_id: str | None = None


class MessageResponse(BaseModel):
    """Persisted message response (adds standardized cross-device fields)."""

    id: int
    session_id: str
    conversation_id: str | None = None
    client_id: str | None = None
    role: Literal["system", "user", "assistant", "tool"]
    content: str
    token_count: int
    created_at: str
    device_id: str | None = None
    version: int = 1
    updated_at: str | None = None


class ToolTraceResponse(BaseModel):
    """Tool execution trace from tool_audit_log for cross-device sync."""

    id: str
    task_run_id: str
    tool_name: str
    risk_tier: int
    args_json: str
    approval_status: str
    output_preview: str | None = None
    duration_ms: int | None = None
    created_at: str


class SessionMessagesResponse(BaseModel):
    """Paginated session messages and associated tool traces."""

    session_id: str
    messages: list[MessageResponse]
    tool_traces: list[ToolTraceResponse]
    limit: int
    offset: int


class TaskRunResponse(BaseModel):
    """Task run state & checkpoint response for GET /api/v1/tasks/{task_run_id}."""

    id: str
    session_id: str
    status: Literal["running", "waiting_approval", "completed", "failed", "cancelled"]
    step_count: int
    state_json: str | None = None
    started_at: str
    completed_at: str | None = None


class ChatStreamRequest(BaseModel):
    """POST /api/v1/chat/stream request payload."""

    prompt: str = Field(min_length=1, max_length=100_000)
    session_id: str | None = None
    model_override: str | None = Field(default=None, max_length=120)
    system_prompt: str | None = Field(default=None, max_length=16_000)
    images: list[str] = Field(default_factory=list, max_length=4)
    max_steps: int = Field(default=10, ge=1, le=10)
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)


class ApprovalDecisionRequest(BaseModel):
    """POST /api/v1/approvals/{approval_id} payload."""

    decision: Literal["approve", "reject", "modify"]
    modified_args: dict[str, Any] | None = None
    remember_mode: Literal["always_allow", "ask_me", "always_reject"] | None = None
    nonce: str | None = Field(default=None, max_length=160)


class ApprovalDecisionResponse(BaseModel):
    """Resolved HITL approval status response."""

    approval_id: str
    status: Literal["approved", "modified", "rejected", "timeout"]
    tool_name: str


class NotificationResponse(BaseModel):
    """Persistent per-user notification returned by the Notification Center API."""

    id: str
    user_id: str
    title: str
    message: str
    notification_type: str
    category: Literal["chat", "task", "approval", "system"]
    related_chat_id: str | None = None
    related_task_id: str | None = None
    status: Literal["pending", "delivered", "failed"] = "delivered"
    is_read: bool
    created_at: str
    read_at: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    actions: list[str] = Field(default_factory=list)


class NotificationListResponse(BaseModel):
    """Filtered notification history plus authoritative unread counter."""

    items: list[NotificationResponse]
    unread_count: int
    limit: int
    offset: int


class UnreadCountResponse(BaseModel):
    """Unread notification counter used for cross-device badge sync."""

    unread_count: int


class NotificationPreferencesResponse(BaseModel):
    """Synced per-user notification preference toggles."""

    user_id: str
    chat_completion: bool = True
    task_approval: bool = True
    task_completion: bool = True
    task_failure: bool = True
    browser_push: bool = True
    desktop_push: bool = True
    mobile_push: bool = True
    sound_enabled: bool = True
    updated_at: str = ""


class NotificationPreferencesUpdate(BaseModel):
    """Partial PATCH /api/v1/notifications/preferences payload."""

    chat_completion: bool | None = None
    task_approval: bool | None = None
    task_completion: bool | None = None
    task_failure: bool | None = None
    browser_push: bool | None = None
    desktop_push: bool | None = None
    mobile_push: bool | None = None
    sound_enabled: bool | None = None


class NotificationReadRequest(BaseModel):
    """Optional read-state toggle payload."""

    is_read: bool = True


class NotificationDeviceRegisterRequest(BaseModel):
    """Bind a browser/desktop/mobile push subscription to the authenticated user."""

    device_key: str = Field(min_length=1, max_length=160)
    device_name: str = Field(default="", max_length=120)
    platform: Literal["web", "windows", "linux", "macos", "android", "ios"] = "web"
    push_provider: str = Field(default="", max_length=32)
    push_token: str = Field(default="", max_length=4000)
    push_endpoint: str = Field(default="", max_length=1000)
    push_auth: str = Field(default="", max_length=400)
    push_p256dh: str = Field(default="", max_length=400)
    enabled: bool = True


class NotificationDeviceResponse(BaseModel):
    """Sanitized push device metadata (secrets never returned to clients)."""

    id: str
    device_key: str
    device_name: str = ""
    platform: str
    push_provider: str = ""
    enabled: bool = True
    has_push_token: bool = False
    has_web_subscription: bool = False
    last_seen_at: str = ""
    created_at: str = ""


class NotificationDevicesResponse(BaseModel):
    """Bound push devices for the authenticated user."""

    devices: list[NotificationDeviceResponse]


class DeliveryRetryResponse(BaseModel):
    """Result summary for failed-delivery retry sweeps."""

    processed: int = 0
    sent: int = 0
    failed: int = 0
    skipped: int = 0


class SSEStatusEvent(BaseModel):
    """SSE 'status' event payload."""

    task_run_id: str
    session_id: str
    stage: Literal["planning", "calling_tool", "waiting_approval"]
    step: int = 0
    model: str = ""
    route: str = "default"


class SSETokenEvent(BaseModel):
    """SSE 'token' event payload."""

    delta: str


class SSEToolStartEvent(BaseModel):
    """SSE 'tool_start' event payload."""

    tool_name: str
    risk_tier: int
    args: dict[str, Any]


class SSEApprovalRequiredEvent(BaseModel):
    """SSE 'approval_required' event payload."""

    approval_id: str
    tool_name: str
    risk_tier: int
    args: dict[str, Any]
    expires_at: str
    description: str = ""
    category: str = ""
    server_name: str = ""
    target_resource: str = ""
    consequences: str = ""
    current_mode: str = "ask_me"
    sensitive_safeguard: bool = False


class SSEToolResultEvent(BaseModel):
    """SSE 'tool_result' event payload."""

    tool_name: str
    ok: bool
    output_preview: str
    duration_ms: int


class SSEErrorEvent(BaseModel):
    """SSE 'error' event payload."""

    code: str
    message: str
    recoverable: bool = True


class SSEDoneEvent(BaseModel):
    """SSE 'done' event payload."""

    task_run_id: str
    session_id: str
    total_steps: int
    status: str


StatusEvent = SSEStatusEvent
TokenEvent = SSETokenEvent
ToolStartEvent = SSEToolStartEvent
ApprovalRequiredEvent = SSEApprovalRequiredEvent
ToolResultEvent = SSEToolResultEvent
ErrorEvent = SSEErrorEvent
DoneEvent = SSEDoneEvent


class DocumentResponse(BaseModel):
    """Indexed RAG document metadata including embedding contract info."""

    id: str
    source_path: str
    content_hash: str
    chunk_count: int
    status: str
    indexed_at: str
    skipped: bool = False
    version: int = 1
    embedding_model: str = ""
    embedding_dim: int = 0
    embedding_version: str = ""


class RAGIngestPathRequest(BaseModel):
    """JSON {path} request for local RAG ingestion."""

    path: str = Field(min_length=1)


class RAGSearchRequest(BaseModel):
    """Query payload for hybrid RAG search."""

    query: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=20)


class ToolResponse(BaseModel):
    """Discovered MCP or built-in tool metadata."""

    name: str
    tool_name: str = ""
    description: str
    risk_tier: int
    server_name: str
    enabled: bool
    available: bool
    healthy: bool = True
    source: str = "mcp"
    input_schema: dict[str, Any] | None = None


class ToolToggleRequest(BaseModel):
    """PATCH /api/v1/tools payload (supports tool name or server_name)."""

    name: str | None = Field(default=None, min_length=1)
    tool_name: str | None = Field(default=None, min_length=1)
    server_name: str | None = Field(default=None, min_length=1)
    enabled: bool

    @model_validator(mode="after")
    def _require_target(self) -> ToolToggleRequest:
        if not (self.name or self.tool_name or self.server_name):
            raise ValueError("Provide 'name', 'tool_name', or 'server_name'.")
        return self
