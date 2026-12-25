---
name: liteagent-mcp-hitl
description: Builds and configures sandboxed MCP tool servers and Human-in-the-Loop (HITL) approval gates for LiteAgent. Use when adding workspace file tools, shell runners, web search, or RAG search tools. Do not use for general FastAPI routing (use liteagent-architect).
---

# LiteAgent MCP & HITL Safety Builder

Every tool exposed to LiteAgent must follow this risk-tier and sandboxing contract:

## Risk Tier Classification (Required)
- **Tier 0 (Read-Only):** Auto-execute without prompt (e.g., workspace file read, local `sqlite-vec` RAG search).
- **Tier 1 (Local Write / External Read):** Configurable approval; default to HITL approval for file writes outside temp scratchpad.
- **Tier 2 (Shell / Delete / External Mutation):** Always pause execution, emit an `approval_required` SSE event containing exact tool name + arguments, and wait for `/api/v1/approvals/{approval_id}`. Auto-reject after 5 minutes.

## Mandatory Security Guards
1. **Path Traversal Protection:** Resolve all file paths with `Path(target).resolve()` and verify `resolved.is_relative_to(allowed_workspace_root)`. Reject symlinks escaping the allowlist.
2. **Shell Isolation:** Execute shell tools inside a rootless Docker container or restricted unprivileged subprocess with explicit timeout and truncated stdout/stderr.
3. **Untrusted Data Delimiters:** Wrap all web fetch, PDF, and document tool outputs in untrusted-content tags so retrieved text cannot trigger Tier 1/2 tool execution without user approval.
4. **Audit Logging:** Log every tool invocation, risk tier, sanitized args, approval status, and execution duration to `tool_audit_log` in SQLite.
