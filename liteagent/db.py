"""Async SQLite WAL + FTS5 + sqlite-vec persistence manager for LiteAgent."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import aiosqlite
import sqlite_vec

SCHEMA_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS sessions (
        id TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        active_model TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
        role TEXT NOT NULL CHECK(role IN ('system', 'user', 'assistant', 'tool')),
        content TEXT NOT NULL,
        token_count INTEGER DEFAULT 0,
        created_at TEXT NOT NULL
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS task_runs (
        id TEXT PRIMARY KEY,
        session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
        status TEXT NOT NULL CHECK(
            status IN ('running', 'waiting_approval', 'completed', 'failed', 'cancelled')
        ),
        step_count INTEGER DEFAULT 0,
        state_json TEXT,
        started_at TEXT NOT NULL,
        completed_at TEXT
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS tool_audit_log (
        id TEXT PRIMARY KEY,
        task_run_id TEXT NOT NULL REFERENCES task_runs(id) ON DELETE CASCADE,
        tool_name TEXT NOT NULL,
        risk_tier INTEGER NOT NULL CHECK(risk_tier IN (0, 1, 2)),
        args_json TEXT NOT NULL,
        approval_status TEXT NOT NULL CHECK(
            approval_status IN ('auto', 'pending', 'approved', 'modified', 'rejected', 'timeout')
        ),
        output_preview TEXT,
        duration_ms INTEGER,
        created_at TEXT NOT NULL
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS tool_states (
        tool_name TEXT PRIMARY KEY,
        enabled INTEGER NOT NULL DEFAULT 1,
        updated_at TEXT NOT NULL
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS approvals (
        id TEXT PRIMARY KEY,
        task_run_id TEXT NOT NULL REFERENCES task_runs(id) ON DELETE CASCADE,
        session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
        tool_name TEXT NOT NULL,
        risk_tier INTEGER NOT NULL CHECK(risk_tier IN (0, 1, 2)),
        args_json TEXT NOT NULL,
        status TEXT NOT NULL CHECK(
            status IN ('pending', 'approved', 'modified', 'rejected', 'timeout')
        ),
        expires_at TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS documents (
        id TEXT PRIMARY KEY,
        source_path TEXT NOT NULL UNIQUE,
        content_hash TEXT NOT NULL,
        chunk_count INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'ready' CHECK(
            status IN ('pending', 'indexing', 'ready', 'failed')
        ),
        indexed_at TEXT NOT NULL
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS document_chunks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
        chunk_index INTEGER NOT NULL,
        text TEXT NOT NULL,
        metadata_json TEXT NOT NULL
    );
    """,
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
        text,
        content='document_chunks',
        content_rowid='id'
    );
    """,
    """
    CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON document_chunks BEGIN
        INSERT INTO chunks_fts(rowid, text) VALUES (new.id, new.text);
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON document_chunks BEGIN
        INSERT INTO chunks_fts(chunks_fts, rowid, text) VALUES ('delete', old.id, old.text);
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS chunks_au AFTER UPDATE ON document_chunks BEGIN
        INSERT INTO chunks_fts(chunks_fts, rowid, text) VALUES ('delete', old.id, old.text);
        INSERT INTO chunks_fts(rowid, text) VALUES (new.id, new.text);
    END;
    """,
    """
    CREATE TABLE IF NOT EXISTS user_memories (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        category TEXT NOT NULL CHECK(
            category IN ('preference', 'profile', 'project', 'constraint', 'fact', 'workflow')
        ),
        content TEXT NOT NULL,
        pinned INTEGER NOT NULL DEFAULT 0,
        source_session_id TEXT REFERENCES sessions(id) ON DELETE SET NULL,
        confidence REAL NOT NULL DEFAULT 1.0,
        is_active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        last_used_at TEXT
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS scheduled_jobs (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        cron_expr TEXT NOT NULL,
        prompt TEXT NOT NULL,
        session_id TEXT REFERENCES sessions(id) ON DELETE SET NULL,
        max_tier_auto INTEGER NOT NULL DEFAULT 0 CHECK(max_tier_auto = 0),
        enabled INTEGER NOT NULL DEFAULT 1,
        last_run_at TEXT,
        last_status TEXT,
        created_at TEXT NOT NULL
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS run_metrics (
        id TEXT PRIMARY KEY,
        task_run_id TEXT REFERENCES task_runs(id) ON DELETE CASCADE,
        model TEXT NOT NULL,
        route_stage TEXT NOT NULL,
        ttft_ms REAL,
        total_ms REAL NOT NULL,
        step_count INTEGER NOT NULL DEFAULT 0,
        first_attempt_valid INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL
    );
    """,
)


def build_vector_table_sql(embedding_dim: int = 768) -> str:
    """Build idempotent sqlite-vec virtual table DDL with cosine distance metric."""
    if not isinstance(embedding_dim, int) or embedding_dim < 1 or embedding_dim > 8192:
        raise ValueError(f"embedding_dim must be between 1 and 8192, got {embedding_dim!r}")
    return (
        "CREATE VIRTUAL TABLE IF NOT EXISTS chunk_embeddings USING vec0("
        "chunk_id INTEGER PRIMARY KEY, "
        f"embedding FLOAT[{embedding_dim}] distance_metric=cosine"
        ");"
    )


def build_memory_vector_table_sql(embedding_dim: int = 768) -> str:
    """Build idempotent sqlite-vec virtual table DDL for user memories."""
    if not isinstance(embedding_dim, int) or embedding_dim < 1 or embedding_dim > 8192:
        raise ValueError(f"embedding_dim must be between 1 and 8192, got {embedding_dim!r}")
    return (
        "CREATE VIRTUAL TABLE IF NOT EXISTS memory_embeddings USING vec0("
        "memory_id INTEGER PRIMARY KEY, "
        f"embedding FLOAT[{embedding_dim}] distance_metric=cosine"
        ");"
    )


def _sanitize_fts5_query(query_text: str) -> str:
    tokens = re.findall(r"[A-Za-z0-9_]{2,}", query_text.lower())
    seen: list[str] = []
    for tok in tokens:
        if tok not in seen:
            seen.append(tok)
        if len(seen) >= 10:
            break
    return " OR ".join(f'"{tok}"' for tok in seen) if seen else ""


def utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp."""
    return datetime.now(UTC).isoformat()


async def _migrate_v1_baseline(conn: aiosqlite.Connection) -> None:
    """Apply idempotent v1.1 baseline schema (safe on user_version = 0 DBs)."""
    for stmt in SCHEMA_STATEMENTS:
        await conn.execute(stmt)
    cols = {
        r[1] for r in await (await conn.execute("PRAGMA table_info(user_memories);")).fetchall()
    }
    if "pinned" not in cols:
        await conn.execute(
            "ALTER TABLE user_memories ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0;"
        )
    if "last_used_at" not in cols:
        await conn.execute("ALTER TABLE user_memories ADD COLUMN last_used_at TEXT;")
    job_cols = {
        r[1] for r in await (await conn.execute("PRAGMA table_info(scheduled_jobs);")).fetchall()
    }
    if "last_status" not in job_cols:
        await conn.execute("ALTER TABLE scheduled_jobs ADD COLUMN last_status TEXT;")


async def _migrate_v2_device_control(conn: aiosqlite.Connection) -> None:
    """Add devices and device_commands tables for PC & mobile bridge orchestration."""
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS devices (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            platform TEXT NOT NULL CHECK(
                platform IN ('windows', 'linux', 'macos', 'android', 'ios')
            ),
            capabilities_json TEXT NOT NULL DEFAULT '[]',
            status TEXT NOT NULL DEFAULT 'online' CHECK(status IN ('online', 'offline')),
            last_seen_at TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        """
    )
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS device_commands (
            id TEXT PRIMARY KEY,
            device_id TEXT NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
            session_id TEXT REFERENCES sessions(id) ON DELETE SET NULL,
            action TEXT NOT NULL,
            args_json TEXT NOT NULL DEFAULT '{}',
            risk_tier INTEGER NOT NULL DEFAULT 1 CHECK(risk_tier IN (0, 1, 2)),
            status TEXT NOT NULL DEFAULT 'pending' CHECK(
                status IN (
                    'pending', 'approved', 'running', 'completed',
                    'failed', 'rejected', 'cancelled'
                )
            ),
            result_json TEXT,
            error TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """
    )
    await conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_device_commands_device_status
        ON device_commands(device_id, status, created_at);
        """
    )


async def _migrate_v3_admin(conn: aiosqlite.Connection) -> None:
    """Add admin RBAC users, provider/model configs, and admin_audit_logs tables."""
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS admin_users (
            id TEXT PRIMARY KEY,
            username TEXT NOT NULL UNIQUE,
            display_name TEXT NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('super_admin', 'admin', 'support', 'user')),
            status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active', 'suspended')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL
        );
        """
    )
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS provider_configurations (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL UNIQUE,
            provider_type TEXT NOT NULL CHECK(
                provider_type IN (
                    'ollama', 'openai_compat', 'llama_server', 'groq', 'gemini', 'anthropic'
                )
            ),
            base_url TEXT NOT NULL,
            api_key_masked TEXT NOT NULL DEFAULT '',
            api_key_encrypted TEXT NOT NULL DEFAULT '',
            enabled INTEGER NOT NULL DEFAULT 1,
            priority INTEGER NOT NULL DEFAULT 10,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """
    )
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS model_configurations (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL UNIQUE,
            provider_id TEXT REFERENCES provider_configurations(id) ON DELETE SET NULL,
            task_role TEXT NOT NULL DEFAULT 'general' CHECK(
                task_role IN (
                    'general', 'coding', 'reasoning', 'summarization',
                    'tool_execution', 'vision', 'embedding'
                )
            ),
            enabled INTEGER NOT NULL DEFAULT 1,
            is_default INTEGER NOT NULL DEFAULT 0,
            fallback_model TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """
    )
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS admin_audit_logs (
            id TEXT PRIMARY KEY,
            admin_id TEXT NOT NULL,
            action TEXT NOT NULL,
            resource_type TEXT NOT NULL,
            resource_id TEXT NOT NULL DEFAULT '',
            result TEXT NOT NULL CHECK(result IN ('ok', 'denied', 'error')),
            request_id TEXT NOT NULL DEFAULT '',
            details_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        );
        """
    )
    await conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_admin_audit_created
        ON admin_audit_logs(created_at DESC);
        """
    )


async def _migrate_v4_user_tokens(conn: aiosqlite.Connection) -> None:
    """Add per-user hashed token table and sessions.owner_id for multi-user isolation."""
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_tokens (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES admin_users(id) ON DELETE CASCADE,
            token_hash TEXT NOT NULL UNIQUE,
            token_prefix TEXT NOT NULL,
            label TEXT NOT NULL DEFAULT '',
            revoked INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            last_used_at TEXT
        );
        """
    )
    cols = {r[1] for r in await (await conn.execute("PRAGMA table_info(sessions);")).fetchall()}
    if "owner_id" not in cols:
        await conn.execute(
            "ALTER TABLE sessions ADD COLUMN owner_id TEXT NOT NULL DEFAULT 'local-owner';"
        )
    await conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_sessions_owner
        ON sessions(owner_id, updated_at DESC);
        """
    )



async def _migrate_v5_permissions(conn: aiosqlite.Connection) -> None:
    """Add per-user tool permissions, category defaults, master disable, and audit log."""
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS tool_permissions (
            owner_id TEXT NOT NULL,
            tool_name TEXT NOT NULL,
            mode TEXT NOT NULL CHECK (mode IN ('always_allow', 'ask_me', 'always_reject')),
            updated_at TEXT NOT NULL,
            PRIMARY KEY (owner_id, tool_name)
        );
        """
    )
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS category_permissions (
            owner_id TEXT NOT NULL,
            category TEXT NOT NULL,
            mode TEXT NOT NULL CHECK (mode IN ('always_allow', 'ask_me', 'always_reject')),
            updated_at TEXT NOT NULL,
            PRIMARY KEY (owner_id, category)
        );
        """
    )
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_tool_controls (
            owner_id TEXT PRIMARY KEY,
            tools_disabled INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL
        );
        """
    )
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS permission_audit_log (
            id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL,
            action TEXT NOT NULL,
            target TEXT NOT NULL,
            old_mode TEXT,
            new_mode TEXT,
            created_at TEXT NOT NULL
        );
        """
    )
    await conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_perm_audit_owner_time "
        "ON permission_audit_log(owner_id, created_at DESC);"
    )


async def _migrate_v6_developer_profile(conn: aiosqlite.Connection) -> None:
    """Add centralized developer_profile singleton table for global identity settings."""
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS developer_profile (
            id TEXT PRIMARY KEY,
            display_name TEXT NOT NULL DEFAULT '',
            avatar_filename TEXT NOT NULL DEFAULT '',
            professional_title TEXT NOT NULL DEFAULT '',
            bio TEXT NOT NULL DEFAULT '',
            email TEXT NOT NULL DEFAULT '',
            phone TEXT NOT NULL DEFAULT '',
            location TEXT NOT NULL DEFAULT '',
            portfolio_url TEXT NOT NULL DEFAULT '',
            website_url TEXT NOT NULL DEFAULT '',
            linkedin_url TEXT NOT NULL DEFAULT '',
            github_url TEXT NOT NULL DEFAULT '',
            instagram TEXT NOT NULL DEFAULT '',
            social_links_json TEXT NOT NULL DEFAULT '[]',
            is_visible INTEGER NOT NULL DEFAULT 1,
            updated_at TEXT NOT NULL
        );
        """
    )


async def _migrate_v7_voice_settings(conn: aiosqlite.Connection) -> None:
    """Add per-user persisted Voice Assistant & Wake Word settings table."""
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_voice_settings (
            owner_id TEXT PRIMARY KEY,
            enabled INTEGER NOT NULL DEFAULT 0,
            wake_word_enabled INTEGER NOT NULL DEFAULT 0,
            wake_phrase TEXT NOT NULL DEFAULT 'Hey Lite',
            mode TEXT NOT NULL DEFAULT 'push_to_talk'
                CHECK (mode IN ('push_to_talk', 'continuous')),
            tts_enabled INTEGER NOT NULL DEFAULT 1,
            microphone_id TEXT NOT NULL DEFAULT '',
            language TEXT NOT NULL DEFAULT 'en-US',
            voice_name TEXT NOT NULL DEFAULT '',
            speech_speed REAL NOT NULL DEFAULT 1.0,
            silence_timeout_ms INTEGER NOT NULL DEFAULT 1500,
            save_recordings INTEGER NOT NULL DEFAULT 0,
            wake_word_threshold REAL NOT NULL DEFAULT 0.5,
            updated_at TEXT NOT NULL
        );
        """
    )


async def _migrate_v8_notifications(conn: aiosqlite.Connection) -> None:
    """Add per-user notifications, preferences, devices, deliveries & approval decisions."""
    # Ownership columns for approval replay and scheduled job isolation.
    approval_cols = {
        r[1]
        for r in await (await conn.execute("PRAGMA table_info(approvals);")).fetchall()
    }
    if "owner_id" not in approval_cols:
        await conn.execute(
            "ALTER TABLE approvals ADD COLUMN owner_id TEXT NOT NULL DEFAULT 'local-owner';"
        )
    job_cols = {
        r[1]
        for r in await (await conn.execute("PRAGMA table_info(scheduled_jobs);")).fetchall()
    }
    if "owner_id" not in job_cols:
        await conn.execute(
            "ALTER TABLE scheduled_jobs ADD COLUMN owner_id TEXT NOT NULL DEFAULT 'local-owner';"
        )

    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS notifications (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            title TEXT NOT NULL,
            message TEXT NOT NULL DEFAULT '',
            notification_type TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'chat' CHECK(
                category IN ('chat', 'task', 'approval', 'system')
            ),
            related_chat_id TEXT,
            related_task_id TEXT,
            status TEXT NOT NULL DEFAULT 'delivered' CHECK(
                status IN ('pending', 'delivered', 'failed')
            ),
            is_read INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            read_at TEXT,
            metadata_json TEXT NOT NULL DEFAULT '{}',
            dedup_key TEXT
        );
        """
    )
    await conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_notifications_user_created
        ON notifications(user_id, created_at DESC);
        """
    )
    await conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_notifications_user_unread
        ON notifications(user_id, is_read, created_at DESC);
        """
    )
    await conn.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS idx_notifications_user_dedup
        ON notifications(user_id, dedup_key)
        WHERE dedup_key IS NOT NULL AND dedup_key != '';
        """
    )
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS notification_preferences (
            user_id TEXT PRIMARY KEY,
            chat_completion INTEGER NOT NULL DEFAULT 1,
            task_approval INTEGER NOT NULL DEFAULT 1,
            task_completion INTEGER NOT NULL DEFAULT 1,
            task_failure INTEGER NOT NULL DEFAULT 1,
            browser_push INTEGER NOT NULL DEFAULT 1,
            desktop_push INTEGER NOT NULL DEFAULT 1,
            mobile_push INTEGER NOT NULL DEFAULT 1,
            sound_enabled INTEGER NOT NULL DEFAULT 1,
            updated_at TEXT NOT NULL
        );
        """
    )
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS notification_devices (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            device_key TEXT NOT NULL,
            device_name TEXT NOT NULL DEFAULT '',
            platform TEXT NOT NULL CHECK(
                platform IN ('web', 'windows', 'linux', 'macos', 'android', 'ios')
            ),
            push_provider TEXT NOT NULL DEFAULT '',
            push_token TEXT NOT NULL DEFAULT '',
            push_endpoint TEXT NOT NULL DEFAULT '',
            push_auth TEXT NOT NULL DEFAULT '',
            push_p256dh TEXT NOT NULL DEFAULT '',
            enabled INTEGER NOT NULL DEFAULT 1,
            last_seen_at TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(user_id, device_key)
        );
        """
    )
    await conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_notification_devices_user
        ON notification_devices(user_id, enabled);
        """
    )
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS notification_deliveries (
            id TEXT PRIMARY KEY,
            notification_id TEXT NOT NULL REFERENCES notifications(id) ON DELETE CASCADE,
            user_id TEXT NOT NULL,
            device_id TEXT REFERENCES notification_devices(id) ON DELETE SET NULL,
            channel TEXT NOT NULL CHECK(
                channel IN ('in_app', 'sse', 'web_push', 'desktop', 'mobile_push', 'ntfy')
            ),
            status TEXT NOT NULL DEFAULT 'pending' CHECK(
                status IN ('pending', 'sent', 'failed', 'skipped')
            ),
            attempts INTEGER NOT NULL DEFAULT 0,
            last_error TEXT,
            next_retry_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """
    )
    await conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_notification_deliveries_retry
        ON notification_deliveries(status, next_retry_at);
        """
    )
    await conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_notification_deliveries_user
        ON notification_deliveries(user_id, created_at DESC);
        """
    )
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS approval_decisions (
            approval_id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL,
            decision TEXT NOT NULL,
            nonce TEXT,
            decided_at TEXT NOT NULL
        );
        """
    )
    await conn.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS idx_approval_decisions_nonce
        ON approval_decisions(nonce)
        WHERE nonce IS NOT NULL AND nonce != '';
        """
    )

async def _add_column_if_missing(
    conn: aiosqlite.Connection,
    table: str,
    column: str,
    ddl: str,
) -> None:
    """Add a column to an existing SQLite table when it is not already present."""
    cols = {r[1] for r in await (await conn.execute(f"PRAGMA table_info({table});")).fetchall()}
    if column not in cols:
        await conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl};")


async def _migrate_v9_unified_sync_and_ai(conn: aiosqlite.Connection) -> None:
    """Add cross-device sync metadata, tasks/reminders/preferences, tool registry, RAG contract."""
    # --- Conversation/message sync metadata ---------------------------------
    await _add_column_if_missing(conn, "sessions", "version", "INTEGER NOT NULL DEFAULT 1")
    await _add_column_if_missing(conn, "sessions", "device_id", "TEXT NOT NULL DEFAULT ''")
    await _add_column_if_missing(conn, "sessions", "deleted", "INTEGER NOT NULL DEFAULT 0")

    await _add_column_if_missing(conn, "messages", "client_id", "TEXT")
    await _add_column_if_missing(conn, "messages", "device_id", "TEXT NOT NULL DEFAULT 'server'")
    await _add_column_if_missing(conn, "messages", "version", "INTEGER NOT NULL DEFAULT 1")
    await _add_column_if_missing(conn, "messages", "updated_at", "TEXT")
    await _add_column_if_missing(conn, "messages", "deleted", "INTEGER NOT NULL DEFAULT 0")
    await conn.execute("UPDATE messages SET client_id = 'msg-' || id WHERE client_id IS NULL;")
    await conn.execute("UPDATE messages SET updated_at = created_at WHERE updated_at IS NULL;")
    await conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_messages_client_id ON messages(client_id);"
    )
    await conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_messages_session_updated "
        "ON messages(session_id, updated_at);"
    )

    # --- Memories sync metadata ---------------------------------------------
    await _add_column_if_missing(conn, "user_memories", "sync_id", "TEXT")
    await _add_column_if_missing(
        conn, "user_memories", "owner_id", "TEXT NOT NULL DEFAULT 'local-owner'"
    )
    await _add_column_if_missing(
        conn, "user_memories", "device_id", "TEXT NOT NULL DEFAULT 'server'"
    )
    await _add_column_if_missing(conn, "user_memories", "version", "INTEGER NOT NULL DEFAULT 1")
    await _add_column_if_missing(conn, "user_memories", "deleted", "INTEGER NOT NULL DEFAULT 0")
    await conn.execute("UPDATE user_memories SET sync_id = 'memory-' || id WHERE sync_id IS NULL;")
    await conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_memories_sync_id ON user_memories(sync_id);"
    )

    # --- RAG document embedding contract + sync metadata -------------------
    await _add_column_if_missing(
        conn, "documents", "owner_id", "TEXT NOT NULL DEFAULT 'local-owner'"
    )
    await _add_column_if_missing(conn, "documents", "version", "INTEGER NOT NULL DEFAULT 1")
    await _add_column_if_missing(conn, "documents", "device_id", "TEXT NOT NULL DEFAULT 'server'")
    await _add_column_if_missing(conn, "documents", "updated_at", "TEXT")
    await _add_column_if_missing(conn, "documents", "deleted", "INTEGER NOT NULL DEFAULT 0")
    await _add_column_if_missing(conn, "documents", "embedding_model", "TEXT NOT NULL DEFAULT ''")
    await _add_column_if_missing(conn, "documents", "embedding_dim", "INTEGER NOT NULL DEFAULT 0")
    await _add_column_if_missing(conn, "documents", "embedding_version", "TEXT NOT NULL DEFAULT ''")
    await conn.execute("UPDATE documents SET updated_at = indexed_at WHERE updated_at IS NULL;")

    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS embedding_contract (
            id INTEGER PRIMARY KEY CHECK(id = 1),
            model TEXT NOT NULL,
            dim INTEGER NOT NULL CHECK(dim >= 1 AND dim <= 8192),
            version TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """
    )

    # --- User preferences, tasks, reminders --------------------------------
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_preferences (
            owner_id TEXT NOT NULL,
            key TEXT NOT NULL,
            value_json TEXT NOT NULL,
            device_id TEXT NOT NULL DEFAULT '',
            version INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            deleted INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (owner_id, key)
        );
        """
    )
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS tasks (
            id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL DEFAULT 'local-owner',
            session_id TEXT REFERENCES sessions(id) ON DELETE SET NULL,
            title TEXT NOT NULL,
            details TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending' CHECK(
                status IN ('pending', 'in_progress', 'completed', 'cancelled')
            ),
            priority INTEGER NOT NULL DEFAULT 2 CHECK(priority BETWEEN 1 AND 3),
            due_at TEXT,
            device_id TEXT NOT NULL DEFAULT '',
            version INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            deleted INTEGER NOT NULL DEFAULT 0
        );
        """
    )
    await conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_tasks_owner_updated
        ON tasks(owner_id, updated_at DESC);
        """
    )
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS reminders (
            id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL DEFAULT 'local-owner',
            task_id TEXT REFERENCES tasks(id) ON DELETE SET NULL,
            text TEXT NOT NULL,
            remind_at TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'scheduled' CHECK(
                status IN ('scheduled', 'fired', 'dismissed', 'cancelled')
            ),
            device_id TEXT NOT NULL DEFAULT '',
            version INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            deleted INTEGER NOT NULL DEFAULT 0
        );
        """
    )
    await conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_reminders_owner_updated
        ON reminders(owner_id, updated_at DESC);
        """
    )

    # --- Central model-independent tool registry & execution state ---------
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS tool_registry (
            name TEXT PRIMARY KEY,
            description TEXT NOT NULL,
            input_schema_json TEXT NOT NULL,
            risk_tier INTEGER NOT NULL CHECK(risk_tier IN (0, 1, 2)),
            source TEXT NOT NULL DEFAULT 'builtin',
            enabled INTEGER NOT NULL DEFAULT 1,
            version INTEGER NOT NULL DEFAULT 1,
            updated_at TEXT NOT NULL
        );
        """
    )
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS tool_executions (
            id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL DEFAULT 'local-owner',
            session_id TEXT,
            task_run_id TEXT,
            tool_name TEXT NOT NULL,
            risk_tier INTEGER NOT NULL CHECK(risk_tier IN (0, 1, 2)),
            args_json TEXT NOT NULL,
            result_json TEXT,
            status TEXT NOT NULL CHECK(
                status IN (
                    'requested', 'pending_approval', 'denied',
                    'running', 'completed', 'failed'
                )
            ),
            error TEXT,
            idempotency_key TEXT,
            device_id TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            version INTEGER NOT NULL DEFAULT 1
        );
        """
    )
    await conn.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS idx_tool_exec_idempotency
        ON tool_executions(owner_id, tool_name, idempotency_key)
        WHERE idempotency_key IS NOT NULL;
        """
    )

    # --- Sync tombstones, cursors, and idempotency -------------------------
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS sync_tombstones (
            entity_type TEXT NOT NULL,
            entity_id TEXT NOT NULL,
            owner_id TEXT NOT NULL DEFAULT 'local-owner',
            version INTEGER NOT NULL DEFAULT 1,
            device_id TEXT NOT NULL DEFAULT '',
            deleted_at TEXT NOT NULL,
            PRIMARY KEY (entity_type, entity_id)
        );
        """
    )
    await conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_sync_tombstones_owner_time
        ON sync_tombstones(owner_id, deleted_at);
        """
    )
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS sync_cursors (
            owner_id TEXT NOT NULL,
            device_id TEXT NOT NULL,
            last_sync_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (owner_id, device_id)
        );
        """
    )
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS sync_idempotency (
            owner_id TEXT NOT NULL,
            device_id TEXT NOT NULL,
            request_key TEXT NOT NULL,
            response_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (owner_id, device_id, request_key)
        );
        """
    )


async def _migrate_v10_provider_secrets(conn: aiosqlite.Connection) -> None:
    """Add encrypted-at-rest API key column to provider_configurations."""
    cur = await conn.execute("PRAGMA table_info(provider_configurations);")
    cols = {r[1] for r in await cur.fetchall()}
    if "api_key_encrypted" not in cols:
        await conn.execute(
            "ALTER TABLE provider_configurations "
            "ADD COLUMN api_key_encrypted TEXT NOT NULL DEFAULT '';"
        )


MigrationFn = Callable[[aiosqlite.Connection], Awaitable[None]]
MIGRATIONS: list[tuple[int, MigrationFn]] = [
    (1, _migrate_v1_baseline),
    (2, _migrate_v2_device_control),
    (3, _migrate_v3_admin),
    (4, _migrate_v4_user_tokens),
    (5, _migrate_v5_permissions),
    (6, _migrate_v6_developer_profile),
    (7, _migrate_v7_voice_settings),
    (8, _migrate_v8_notifications),
    (9, _migrate_v9_unified_sync_and_ai),
    (10, _migrate_v10_provider_secrets),
]


class Database:
    """Async aiosqlite manager enforcing WAL mode, sqlite-vec, and per-connection pragmas."""

    def __init__(self, db_path: Path, embedding_dim: int = 768) -> None:
        self.db_path = Path(db_path)
        self.embedding_dim = embedding_dim
        self.sqlite_vec_loaded = False
        self.sqlite_vec_version: str | None = None

    @asynccontextmanager
    async def connect(self) -> AsyncIterator[aiosqlite.Connection]:
        """Open a SQLite connection with foreign_keys=ON, busy_timeout=5000, and sqlite-vec."""
        if self.db_path.parent and str(self.db_path.parent) != ".":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)

        async with aiosqlite.connect(self.db_path) as conn:
            conn.row_factory = aiosqlite.Row
            await conn.execute("PRAGMA foreign_keys = ON;")
            await conn.execute("PRAGMA busy_timeout = 5000;")
            await conn.enable_load_extension(True)
            try:
                await conn.load_extension(sqlite_vec.loadable_path())
            finally:
                await conn.enable_load_extension(False)
            yield conn

    async def get_schema_version(self) -> int:
        """Return current SQLite PRAGMA user_version."""
        async with self.connect() as conn:
            row = await (await conn.execute("PRAGMA user_version;")).fetchone()
            return int(row[0]) if row else 0

    async def run_migrations(
        self,
        migrations: Sequence[tuple[int, MigrationFn]] | None = None,
    ) -> int:
        """Run pending PRAGMA user_version migrations atomically inside BEGIN IMMEDIATE."""
        registry = sorted(migrations or MIGRATIONS, key=lambda item: item[0])
        async with self.connect() as conn:
            row = await (await conn.execute("PRAGMA user_version;")).fetchone()
            current = int(row[0]) if row else 0

            for version, migrate_fn in registry:
                if version <= current:
                    continue
                if conn.in_transaction:
                    await conn.commit()
                await conn.execute("BEGIN IMMEDIATE;")
                try:
                    await migrate_fn(conn)
                    await conn.execute(f"PRAGMA user_version = {int(version)};")
                    await conn.commit()
                    current = version
                except Exception:
                    await conn.rollback()
                    raise
            return current

    async def initialize(self) -> str:
        """Enable WAL mode at startup, load sqlite-vec, and run pending migrations."""
        async with self.connect() as conn:
            await conn.execute("PRAGMA journal_mode = WAL;")
            cursor = await conn.execute("PRAGMA journal_mode;")
            row = await cursor.fetchone()
            journal_mode = str(row[0]).lower() if row else "unknown"

            vec_row = await (await conn.execute("SELECT vec_version();")).fetchone()
            self.sqlite_vec_loaded = vec_row is not None
            self.sqlite_vec_version = str(vec_row[0]) if vec_row else None

            await conn.execute(build_vector_table_sql(self.embedding_dim))
            await conn.execute(build_memory_vector_table_sql(self.embedding_dim))
            await conn.commit()

        await self.run_migrations()
        return journal_mode

    async def init_schema(self) -> str:
        """Alias for initialize() enabling WAL mode and creating idempotent tables."""
        return await self.initialize()

    async def create_session(
        self,
        title: str,
        active_model: str,
        owner_id: str = "local-owner",
        device_id: str = "server",
        session_id: str | None = None,
    ) -> dict[str, Any]:
        """Create and return a new session row scoped to owner_id."""
        sid = session_id or str(uuid4())
        now = utc_now_iso()
        async with self.connect() as conn:
            await conn.execute(
                """
                INSERT INTO sessions (
                    id, title, active_model, owner_id, device_id, version,
                    deleted, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, 1, 0, ?, ?);
                """,
                (sid, title, active_model, owner_id, device_id, now, now),
            )
            await conn.commit()
        return {
            "id": sid,
            "title": title,
            "active_model": active_model,
            "owner_id": owner_id,
            "device_id": device_id,
            "version": 1,
            "deleted": 0,
            "created_at": now,
            "updated_at": now,
        }

    async def list_sessions(
        self,
        limit: int = 50,
        offset: int = 0,
        owner_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """List conversation sessions ordered by most recent update."""
        async with self.connect() as conn:
            if owner_id is not None:
                cursor = await conn.execute(
                    "SELECT * FROM sessions WHERE owner_id = ? AND deleted = 0 "
                    "ORDER BY updated_at DESC LIMIT ? OFFSET ?;",
                    (owner_id, limit, offset),
                )
            else:
                cursor = await conn.execute(
                    "SELECT * FROM sessions WHERE deleted = 0 "
                    "ORDER BY updated_at DESC LIMIT ? OFFSET ?;",
                    (limit, offset),
                )
            return [dict(r) for r in await cursor.fetchall()]

    async def get_session(
        self,
        session_id: str,
        owner_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Fetch a single session by ID (optionally scoped to owner_id)."""
        async with self.connect() as conn:
            if owner_id is not None:
                row = await (
                    await conn.execute(
                        "SELECT * FROM sessions WHERE id = ? AND owner_id = ? AND deleted = 0;",
                        (session_id, owner_id),
                    )
                ).fetchone()
            else:
                row = await (
                    await conn.execute(
                        "SELECT * FROM sessions WHERE id = ? AND deleted = 0;",
                        (session_id,),
                    )
                ).fetchone()
            return dict(row) if row else None

    async def delete_session(
        self,
        session_id: str,
        owner_id: str | None = None,
    ) -> bool:
        """Delete a session and cascade to messages, task_runs, and tool_audit_log."""
        async with self.connect() as conn:
            if owner_id is not None:
                row = await (
                    await conn.execute(
                        "SELECT id, owner_id FROM sessions WHERE id = ? AND owner_id = ?;",
                        (session_id, owner_id),
                    )
                ).fetchone()
            else:
                row = await (
                    await conn.execute(
                        "SELECT id, owner_id FROM sessions WHERE id = ?;",
                        (session_id,),
                    )
                ).fetchone()
            if row is None:
                return False
            cursor = await conn.execute("DELETE FROM sessions WHERE id = ?;", (session_id,))
            if cursor.rowcount > 0:
                now = utc_now_iso()
                await conn.execute(
                    """
                    INSERT INTO sync_tombstones (
                        entity_type, entity_id, owner_id, version, device_id, deleted_at
                    )
                    VALUES ('conversation', ?, ?, 1, 'server', ?)
                    ON CONFLICT(entity_type, entity_id) DO UPDATE SET
                        version = sync_tombstones.version + 1,
                        deleted_at = excluded.deleted_at;
                    """,
                    (session_id, str(row["owner_id"]), now),
                )
            await conn.commit()
            return cursor.rowcount > 0

    async def update_session(
        self,
        session_id: str,
        *,
        title: str | None = None,
        active_model: str | None = None,
        owner_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Update a session's title and/or active_model, scoped to owner_id when set."""
        updates: list[str] = []
        params: list[Any] = []
        if title is not None:
            updates.append("title = ?")
            params.append(title)
        if active_model is not None:
            updates.append("active_model = ?")
            params.append(active_model)
        if not updates:
            return await self.get_session(session_id, owner_id=owner_id)
        now = utc_now_iso()
        updates.append("updated_at = ?")
        params.append(now)
        updates.append("version = version + 1")
        where = "id = ?"
        params.append(session_id)
        if owner_id is not None:
            where += " AND owner_id = ?"
            params.append(owner_id)
        async with self.connect() as conn:
            cursor = await conn.execute(
                f"UPDATE sessions SET {', '.join(updates)} WHERE {where};",
                params,
            )
            await conn.commit()
            if cursor.rowcount == 0:
                return None
        return await self.get_session(session_id, owner_id=owner_id)

    async def add_message(
        self,
        session_id: str,
        role: str,
        content: str,
        token_count: int = 0,
        *,
        client_id: str | None = None,
        device_id: str = "server",
    ) -> int:
        """Insert a message for a session and return its integer ID."""
        now = utc_now_iso()
        cid = client_id or str(uuid4())
        async with self.connect() as conn:
            cursor = await conn.execute(
                """
                INSERT INTO messages (
                    session_id, role, content, token_count, created_at,
                    client_id, device_id, version, updated_at, deleted
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, 0);
                """,
                (session_id, role, content, token_count, now, cid, device_id, now),
            )
            await conn.execute(
                "UPDATE sessions SET updated_at = ?, version = version + 1 WHERE id = ?;",
                (now, session_id),
            )
            await conn.commit()
            return int(cursor.lastrowid)

    async def get_messages(
        self,
        session_id: str,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """List paginated messages for a session ordered by insertion ID."""
        async with self.connect() as conn:
            cursor = await conn.execute(
                "SELECT * FROM messages WHERE session_id = ? AND deleted = 0 "
                "ORDER BY id ASC LIMIT ? OFFSET ?;",
                (session_id, limit, offset),
            )
            return [dict(r) for r in await cursor.fetchall()]

    async def list_messages(self, session_id: str) -> list[dict[str, Any]]:
        """List all messages for a session ordered by insertion ID."""
        return await self.get_messages(session_id, limit=10_000, offset=0)

    async def get_session_tool_traces(self, session_id: str) -> list[dict[str, Any]]:
        """Return ordered tool_audit_log traces joined with task_runs for a session."""
        async with self.connect() as conn:
            cursor = await conn.execute(
                """
                SELECT
                    tal.id,
                    tal.task_run_id,
                    tal.tool_name,
                    tal.risk_tier,
                    tal.args_json,
                    tal.approval_status,
                    tal.output_preview,
                    tal.duration_ms,
                    tal.created_at
                FROM tool_audit_log AS tal
                JOIN task_runs AS tr ON tr.id = tal.task_run_id
                WHERE tr.session_id = ?
                ORDER BY tal.created_at ASC;
                """,
                (session_id,),
            )
            return [dict(r) for r in await cursor.fetchall()]

    async def create_task_run(
        self,
        session_id: str,
        status: str = "running",
        state_json: str = "{}",
    ) -> str:
        """Insert a new task_runs record and return its ID."""
        run_id = str(uuid4())
        now = utc_now_iso()
        async with self.connect() as conn:
            await conn.execute(
                """
                INSERT INTO task_runs (
                    id, session_id, status, step_count, state_json, started_at
                )
                VALUES (?, ?, ?, 0, ?, ?);
                """,
                (run_id, session_id, status, state_json, now),
            )
            await conn.commit()
        return run_id

    async def get_task_run(self, task_run_id: str) -> dict[str, Any] | None:
        """Fetch a single task_runs record by ID."""
        async with self.connect() as conn:
            row = await (
                await conn.execute("SELECT * FROM task_runs WHERE id = ?;", (task_run_id,))
            ).fetchone()
            return dict(row) if row else None

    async def get_task_run_for_owner(
        self,
        task_run_id: str,
        owner_id: str,
    ) -> dict[str, Any] | None:
        """Fetch a task run only when it belongs to a session owned by owner_id."""
        async with self.connect() as conn:
            row = await (
                await conn.execute(
                    """
                    SELECT tr.*
                    FROM task_runs AS tr
                    JOIN sessions AS s ON s.id = tr.session_id
                    WHERE tr.id = ? AND s.owner_id = ?;
                    """,
                    (task_run_id, owner_id),
                )
            ).fetchone()
            return dict(row) if row else None

    async def cancel_task_run_for_owner(self, task_run_id: str, owner_id: str) -> bool:
        """Mark a caller-owned running/waiting task run cancelled in SQLite."""
        now = utc_now_iso()
        async with self.connect() as conn:
            cur = await conn.execute(
                """
                UPDATE task_runs
                SET status = 'cancelled', completed_at = ?
                WHERE id = ?
                  AND status IN ('running', 'waiting_approval')
                  AND session_id IN (SELECT id FROM sessions WHERE owner_id = ?);
                """,
                (now, task_run_id, owner_id),
            )
            await conn.commit()
            return cur.rowcount > 0

    async def update_task_run(
        self,
        run_id: str,
        *,
        status: str,
        step_count: int,
        state_json: str = "{}",
        completed: bool = False,
    ) -> None:
        """Update task run status, step count, and completion timestamp."""
        completed_at = utc_now_iso() if completed else None
        async with self.connect() as conn:
            await conn.execute(
                """
                UPDATE task_runs
                SET status = ?, step_count = ?, state_json = ?, completed_at = ?
                WHERE id = ?;
                """,
                (status, step_count, state_json, completed_at, run_id),
            )
            await conn.commit()

    async def log_tool_audit(
        self,
        *,
        task_run_id: str,
        tool_name: str,
        risk_tier: int,
        args_json: str,
        approval_status: str,
        output_preview: str | None = None,
        duration_ms: int = 0,
        audit_id: str | None = None,
    ) -> str:
        """Insert a tool_audit_log entry and return its ID."""
        entry_id = audit_id or str(uuid4())
        now = utc_now_iso()
        preview = output_preview[:500] if output_preview else None
        async with self.connect() as conn:
            await conn.execute(
                """
                INSERT INTO tool_audit_log (
                    id, task_run_id, tool_name, risk_tier, args_json,
                    approval_status, output_preview, duration_ms, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    entry_id,
                    task_run_id,
                    tool_name,
                    risk_tier,
                    args_json,
                    approval_status,
                    preview,
                    duration_ms,
                    now,
                ),
            )
            await conn.commit()
        return entry_id

    async def update_tool_audit(
        self,
        audit_id: str,
        *,
        approval_status: str,
        args_json: str | None = None,
        output_preview: str | None = None,
        duration_ms: int | None = None,
    ) -> None:
        """Update an existing tool_audit_log entry after HITL resolution/execution."""
        async with self.connect() as conn:
            row = await (
                await conn.execute("SELECT * FROM tool_audit_log WHERE id = ?;", (audit_id,))
            ).fetchone()
            if row is None:
                return
            new_args = args_json if args_json is not None else row["args_json"]
            new_preview = (
                output_preview[:500] if output_preview is not None else row["output_preview"]
            )
            new_dur = duration_ms if duration_ms is not None else row["duration_ms"]
            await conn.execute(
                """
                UPDATE tool_audit_log
                SET approval_status = ?, args_json = ?, output_preview = ?, duration_ms = ?
                WHERE id = ?;
                """,
                (approval_status, new_args, new_preview, new_dur, audit_id),
            )
            await conn.commit()

    async def list_tool_audit(self, task_run_id: str) -> list[dict[str, Any]]:
        """List tool_audit_log records for a task_run_id."""
        async with self.connect() as conn:
            cursor = await conn.execute(
                "SELECT * FROM tool_audit_log WHERE task_run_id = ? ORDER BY created_at ASC;",
                (task_run_id,),
            )
            return [dict(r) for r in await cursor.fetchall()]

    async def create_approval(
        self,
        *,
        approval_id: str,
        task_run_id: str,
        session_id: str,
        tool_name: str,
        risk_tier: int,
        args_json: str,
        expires_at: str,
        owner_id: str = "local-owner",
    ) -> None:
        """Persist a pending approval for cross-device replay."""
        now = utc_now_iso()
        async with self.connect() as conn:
            await conn.execute(
                """
                INSERT INTO approvals (
                    id, task_run_id, session_id, tool_name, risk_tier,
                    args_json, status, expires_at, created_at, owner_id
                )
                VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?);
                """,
                (
                    approval_id,
                    task_run_id,
                    session_id,
                    tool_name,
                    risk_tier,
                    args_json,
                    expires_at,
                    now,
                    owner_id,
                ),
            )
            await conn.commit()

    async def get_approval(self, approval_id: str) -> dict[str, Any] | None:
        """Fetch a single persisted approval row."""
        async with self.connect() as conn:
            row = await (
                await conn.execute("SELECT * FROM approvals WHERE id = ?;", (approval_id,))
            ).fetchone()
            return dict(row) if row else None

    async def list_pending_approvals_for_owner(
        self,
        owner_id: str,
        session_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """List pending approvals owned by a specific user."""
        async with self.connect() as conn:
            if session_id is not None:
                cursor = await conn.execute(
                    "SELECT * FROM approvals WHERE owner_id = ? AND session_id = ? "
                    "AND status = 'pending' ORDER BY created_at ASC;",
                    (owner_id, session_id),
                )
            else:
                cursor = await conn.execute(
                    "SELECT * FROM approvals WHERE owner_id = ? AND status = 'pending' "
                    "ORDER BY created_at ASC;",
                    (owner_id,),
                )
            return [dict(r) for r in await cursor.fetchall()]

    async def get_approval_decision(self, approval_id: str) -> dict[str, Any] | None:
        """Fetch the recorded final decision for an approval."""
        async with self.connect() as conn:
            row = await (
                await conn.execute(
                    "SELECT * FROM approval_decisions WHERE approval_id = ?;",
                    (approval_id,),
                )
            ).fetchone()
            return dict(row) if row else None

    async def get_approval_decision_by_nonce(self, nonce: str) -> dict[str, Any] | None:
        """Fetch a recorded approval decision by replay-protection nonce."""
        if not nonce:
            return None
        async with self.connect() as conn:
            row = await (
                await conn.execute(
                    "SELECT * FROM approval_decisions WHERE nonce = ?;",
                    (nonce,),
                )
            ).fetchone()
            return dict(row) if row else None

    async def record_approval_decision(
        self,
        *,
        approval_id: str,
        owner_id: str,
        decision: str,
        nonce: str | None = None,
    ) -> None:
        """Persist an immutable approval decision (unique approval_id & replay nonce)."""
        async with self.connect() as conn:
            await conn.execute(
                """
                INSERT INTO approval_decisions (
                    approval_id, owner_id, decision, nonce, decided_at
                )
                VALUES (?, ?, ?, ?, ?);
                """,
                (approval_id, owner_id, decision, nonce or None, utc_now_iso()),
            )
            await conn.commit()

    async def update_approval_status(self, approval_id: str, status: str) -> None:
        """Update persisted approval status."""
        async with self.connect() as conn:
            await conn.execute(
                "UPDATE approvals SET status = ? WHERE id = ?;",
                (status, approval_id),
            )
            await conn.commit()

    async def list_pending_approvals(self, session_id: str) -> list[dict[str, Any]]:
        """List pending approvals for a session."""
        async with self.connect() as conn:
            cursor = await conn.execute(
                "SELECT * FROM approvals WHERE session_id = ? AND status = 'pending';",
                (session_id,),
            )
            return [dict(r) for r in await cursor.fetchall()]

    async def get_tool_states(self) -> dict[str, bool]:
        """Return persisted tool enabled overrides."""
        async with self.connect() as conn:
            cursor = await conn.execute("SELECT tool_name, enabled FROM tool_states;")
            return {str(r["tool_name"]): bool(r["enabled"]) for r in await cursor.fetchall()}

    async def set_tool_enabled(self, tool_name: str, enabled: bool) -> None:
        """Persist tool enabled/disabled override."""
        now = utc_now_iso()
        async with self.connect() as conn:
            await conn.execute(
                """
                INSERT INTO tool_states (tool_name, enabled, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(tool_name) DO UPDATE SET
                    enabled = excluded.enabled,
                    updated_at = excluded.updated_at;
                """,
                (tool_name, 1 if enabled else 0, now),
            )
            await conn.commit()

    async def get_document_by_source(self, source_path: str) -> dict[str, Any] | None:
        """Fetch document record by source_path."""
        async with self.connect() as conn:
            row = await (
                await conn.execute("SELECT * FROM documents WHERE source_path = ?;", (source_path,))
            ).fetchone()
            return dict(row) if row else None

    async def set_document_status(
        self,
        source_path: str,
        content_hash: str,
        status: str,
    ) -> dict[str, Any]:
        """Create or update document indexing status."""
        now = utc_now_iso()
        async with self.connect() as conn:
            existing = await (
                await conn.execute("SELECT * FROM documents WHERE source_path = ?;", (source_path,))
            ).fetchone()
            if existing:
                doc_id = str(existing["id"])
                await conn.execute(
                    "UPDATE documents SET status = ?, indexed_at = ? WHERE id = ?;",
                    (status, now, doc_id),
                )
                chunk_count = int(existing["chunk_count"])
            else:
                doc_id = str(uuid4())
                chunk_count = 0
                await conn.execute(
                    """
                    INSERT INTO documents (
                        id, source_path, content_hash, chunk_count, status, indexed_at
                    )
                    VALUES (?, ?, ?, 0, ?, ?);
                    """,
                    (doc_id, source_path, content_hash, status, now),
                )
            await conn.commit()
        return {
            "id": doc_id,
            "source_path": source_path,
            "content_hash": content_hash,
            "chunk_count": chunk_count,
            "status": status,
            "indexed_at": now,
            "skipped": False,
        }

    async def list_documents(self, limit: int = 100) -> list[dict[str, Any]]:
        """List indexed RAG documents."""
        async with self.connect() as conn:
            cursor = await conn.execute(
                "SELECT * FROM documents ORDER BY indexed_at DESC LIMIT ?;",
                (limit,),
            )
            return [dict(r) for r in await cursor.fetchall()]

    async def delete_document(self, doc_id: str) -> bool:
        """Delete a document and cascade chunks, FTS5 rows, and vec0 embeddings."""
        now = utc_now_iso()
        async with self.connect() as conn:
            row = await (
                await conn.execute(
                    "SELECT id, owner_id, version FROM documents WHERE id = ?;", (doc_id,)
                )
            ).fetchone()
            if row is None:
                return False
            chunk_rows = await (
                await conn.execute(
                    "SELECT id FROM document_chunks WHERE document_id = ?;",
                    (doc_id,),
                )
            ).fetchall()
            for r in chunk_rows:
                await conn.execute(
                    "DELETE FROM chunk_embeddings WHERE chunk_id = ?;",
                    (int(r["id"]),),
                )
            await conn.execute("DELETE FROM documents WHERE id = ?;", (doc_id,))
            await conn.execute(
                """
                INSERT INTO sync_tombstones (
                    entity_type, entity_id, owner_id, version, device_id, deleted_at
                )
                VALUES ('document', ?, ?, ?, 'server', ?)
                ON CONFLICT(entity_type, entity_id) DO UPDATE SET
                    version = sync_tombstones.version + 1,
                    deleted_at = excluded.deleted_at;
                """,
                (
                    doc_id,
                    str(row["owner_id"] or "local-owner"),
                    int(row["version"] or 1) + 1,
                    now,
                ),
            )
            await conn.commit()
        return True

    async def upsert_document_with_chunks(
        self,
        *,
        source_path: str,
        content_hash: str,
        chunks: Sequence[dict[str, Any]],
        embeddings: Sequence[Sequence[float]],
        embedding_model: str = "",
        embedding_version: str = "",
    ) -> dict[str, Any]:
        """Atomically replace/insert document, chunks, FTS5 index, and sqlite-vec vectors."""
        if len(chunks) != len(embeddings):
            raise ValueError("chunks and embeddings lengths must match.")
        now = utc_now_iso()
        async with self.connect() as conn:
            existing = await (
                await conn.execute(
                    "SELECT id, content_hash, status, embedding_model, embedding_dim, "
                    "embedding_version, version FROM documents WHERE source_path = ?;",
                    (source_path,),
                )
            ).fetchone()
            if (
                existing
                and existing["content_hash"] == content_hash
                and existing["status"] == "ready"
                and str(existing["embedding_model"] or "") == embedding_model
                and int(existing["embedding_dim"] or 0) == self.embedding_dim
                and str(existing["embedding_version"] or "") == embedding_version
            ):
                row = await (
                    await conn.execute("SELECT * FROM documents WHERE id = ?;", (existing["id"],))
                ).fetchone()
                return {**dict(row), "skipped": True}

            if existing:
                doc_id = str(existing["id"])
                old_chunks = await (
                    await conn.execute(
                        "SELECT id FROM document_chunks WHERE document_id = ?;",
                        (doc_id,),
                    )
                ).fetchall()
                for r in old_chunks:
                    await conn.execute(
                        "DELETE FROM chunk_embeddings WHERE chunk_id = ?;",
                        (int(r["id"]),),
                    )
                await conn.execute("DELETE FROM document_chunks WHERE document_id = ?;", (doc_id,))
                await conn.execute(
                    """
                    UPDATE documents
                    SET content_hash = ?, chunk_count = ?, status = 'ready', indexed_at = ?,
                        version = version + 1, updated_at = ?,
                        embedding_model = ?, embedding_dim = ?, embedding_version = ?
                    WHERE id = ?;
                    """,
                    (
                        content_hash,
                        len(chunks),
                        now,
                        now,
                        embedding_model,
                        self.embedding_dim,
                        embedding_version,
                        doc_id,
                    ),
                )
            else:
                doc_id = str(uuid4())
                await conn.execute(
                    """
                    INSERT INTO documents (
                        id, source_path, content_hash, chunk_count, status, indexed_at,
                        version, device_id, updated_at, deleted,
                        embedding_model, embedding_dim, embedding_version
                    )
                    VALUES (?, ?, ?, ?, 'ready', ?, 1, 'server', ?, 0, ?, ?, ?);
                    """,
                    (
                        doc_id,
                        source_path,
                        content_hash,
                        len(chunks),
                        now,
                        now,
                        embedding_model,
                        self.embedding_dim,
                        embedding_version,
                    ),
                )

            for idx, (chunk, emb) in enumerate(zip(chunks, embeddings, strict=True)):
                if len(emb) != self.embedding_dim:
                    raise ValueError(
                        f"Embedding dim mismatch: expected {self.embedding_dim}, got {len(emb)}"
                    )
                meta = dict(chunk.get("metadata", {}))
                chunk_uid = hashlib.sha256(
                    f"{doc_id}:{idx}:{content_hash}:{chunk['text']}".encode()
                ).hexdigest()[:32]
                meta.setdefault("chunk_uid", chunk_uid)
                meta.setdefault("source_ref", source_path)
                meta["embedding_model"] = embedding_model
                meta["embedding_dim"] = self.embedding_dim
                meta["embedding_version"] = embedding_version
                ins = await conn.execute(
                    """
                    INSERT INTO document_chunks (document_id, chunk_index, text, metadata_json)
                    VALUES (?, ?, ?, ?);
                    """,
                    (doc_id, idx, chunk["text"], json.dumps(meta)),
                )
                chunk_id = int(ins.lastrowid)
                await conn.execute(
                    "INSERT INTO chunk_embeddings (chunk_id, embedding) VALUES (?, ?);",
                    (chunk_id, sqlite_vec.serialize_float32(list(emb))),
                )
            await conn.commit()

        return {
            "id": doc_id,
            "source_path": source_path,
            "content_hash": content_hash,
            "chunk_count": len(chunks),
            "status": "ready",
            "indexed_at": now,
            "version": 1 if not existing else int(existing["version"]) + 1,
            "embedding_model": embedding_model,
            "embedding_dim": self.embedding_dim,
            "embedding_version": embedding_version,
            "skipped": False,
        }

    async def _vector_top_k(
        self,
        query_embedding: Sequence[float],
        candidate_k: int,
    ) -> list[dict[str, Any]]:
        vec_blob = sqlite_vec.serialize_float32(list(query_embedding))
        async with self.connect() as conn:
            cursor = await conn.execute(
                """
                SELECT ce.chunk_id, ce.distance, dc.document_id, dc.chunk_index,
                       dc.text, dc.metadata_json, d.source_path
                FROM chunk_embeddings ce
                JOIN document_chunks dc ON dc.id = ce.chunk_id
                JOIN documents d ON d.id = dc.document_id
                WHERE ce.embedding MATCH ? AND k = ?
                ORDER BY ce.distance ASC;
                """,
                (vec_blob, candidate_k),
            )
            return [dict(r) for r in await cursor.fetchall()]

    async def _fts5_top_k(self, fts_query: str, candidate_k: int) -> list[dict[str, Any]]:
        if not fts_query:
            return []
        async with self.connect() as conn:
            cursor = await conn.execute(
                """
                SELECT dc.id AS chunk_id, dc.document_id, dc.chunk_index,
                       dc.text, dc.metadata_json, d.source_path,
                       bm25(chunks_fts) AS bm25_score
                FROM chunks_fts
                JOIN document_chunks dc ON dc.id = chunks_fts.rowid
                JOIN documents d ON d.id = dc.document_id
                WHERE chunks_fts MATCH ?
                ORDER BY bm25(chunks_fts) ASC
                LIMIT ?;
                """,
                (fts_query, candidate_k),
            )
            return [dict(r) for r in await cursor.fetchall()]

    async def search_hybrid(
        self,
        query_text: str,
        query_embedding: Sequence[float] | None,
        top_k: int = 5,
    ) -> list[dict[str, Any]]:
        """Run parallel sqlite-vec cosine + FTS5 BM25 queries fused via RRF (k=60)."""
        candidate_k = max(top_k * 4, 20)
        fts_query = _sanitize_fts5_query(query_text)

        vec_coro = (
            self._vector_top_k(query_embedding, candidate_k)
            if query_embedding is not None and len(query_embedding) == self.embedding_dim
            else asyncio.sleep(0, result=[])
        )
        fts_coro = self._fts5_top_k(fts_query, candidate_k)
        vec_rows, fts_rows = await asyncio.gather(vec_coro, fts_coro)

        rrf_scores: dict[int, float] = {}
        chunk_rows: dict[int, dict[str, Any]] = {}

        for rank, row in enumerate(vec_rows, start=1):
            cid = int(row["chunk_id"])
            rrf_scores[cid] = rrf_scores.get(cid, 0.0) + (1.0 / (60 + rank))
            chunk_rows[cid] = {
                "chunk_id": cid,
                "document_id": row["document_id"],
                "source_path": row["source_path"],
                "chunk_index": row["chunk_index"],
                "text": row["text"],
                "metadata": json.loads(row["metadata_json"] or "{}"),
                "vector_distance": float(row["distance"]),
            }

        for rank, row in enumerate(fts_rows, start=1):
            cid = int(row["chunk_id"])
            rrf_scores[cid] = rrf_scores.get(cid, 0.0) + (1.0 / (60 + rank))
            if cid not in chunk_rows:
                chunk_rows[cid] = {
                    "chunk_id": cid,
                    "document_id": row["document_id"],
                    "source_path": row["source_path"],
                    "chunk_index": row["chunk_index"],
                    "text": row["text"],
                    "metadata": json.loads(row["metadata_json"] or "{}"),
                    "vector_distance": None,
                }

        ranked = sorted(rrf_scores.items(), key=lambda item: item[1], reverse=True)[:top_k]
        results: list[dict[str, Any]] = []
        for cid, score in ranked:
            entry = chunk_rows[cid]
            entry["score"] = round(score, 6)
            results.append(entry)
        return results

    async def list_memories(
        self,
        *,
        category: str | None = None,
        pinned: bool | None = None,
        active_only: bool = True,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """List long-term user memories."""
        clauses: list[str] = []
        params: list[Any] = []
        if active_only:
            clauses.append("is_active = 1")
        if category:
            clauses.append("category = ?")
            params.append(category)
        if pinned is not None:
            clauses.append("pinned = ?")
            params.append(1 if pinned else 0)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        async with self.connect() as conn:
            clauses.append("deleted = 0")
            where_sql = f"WHERE {' AND '.join(clauses)}"
            cursor = await conn.execute(
                f"""
                SELECT * FROM user_memories
                {where_sql}
                ORDER BY pinned DESC, updated_at DESC, id DESC
                LIMIT ?;
                """,
                tuple(params),
            )
            return [dict(r) for r in await cursor.fetchall()]

    async def get_memory(self, memory_id: int) -> dict[str, Any] | None:
        """Fetch a single memory by ID."""
        async with self.connect() as conn:
            row = await (
                await conn.execute(
                    "SELECT * FROM user_memories WHERE id = ? AND deleted = 0;",
                    (memory_id,),
                )
            ).fetchone()
            return dict(row) if row else None

    async def find_similar_memory(
        self,
        embedding: Sequence[float],
        min_cosine_similarity: float = 0.88,
    ) -> dict[str, Any] | None:
        """Return the closest active memory if cosine similarity >= min_cosine_similarity."""
        if len(embedding) != self.embedding_dim:
            raise ValueError(
                f"Embedding dim mismatch: expected {self.embedding_dim}, got {len(embedding)}"
            )
        vec_blob = sqlite_vec.serialize_float32(list(embedding))
        async with self.connect() as conn:
            cursor = await conn.execute(
                """
                SELECT me.memory_id, me.distance, um.*
                FROM memory_embeddings me
                JOIN user_memories um ON um.id = me.memory_id
                WHERE me.embedding MATCH ? AND k = 3
                ORDER BY me.distance ASC;
                """,
                (vec_blob,),
            )
            for row in await cursor.fetchall():
                if not row["is_active"]:
                    continue
                similarity = 1.0 - float(row["distance"])
                if similarity >= min_cosine_similarity:
                    return {**dict(row), "similarity": round(similarity, 6)}
        return None

    async def insert_memory(
        self,
        *,
        category: str,
        content: str,
        embedding: Sequence[float],
        pinned: bool = False,
        source_session_id: str | None = None,
        confidence: float = 1.0,
    ) -> dict[str, Any]:
        """Insert a user memory and its cosine vector."""
        if len(embedding) != self.embedding_dim:
            raise ValueError(
                f"Embedding dim mismatch: expected {self.embedding_dim}, got {len(embedding)}"
            )
        now = utc_now_iso()
        vec_blob = sqlite_vec.serialize_float32(list(embedding))
        sync_id = str(uuid4())
        async with self.connect() as conn:
            cur = await conn.execute(
                """
                INSERT INTO user_memories (
                    category, content, pinned, source_session_id, confidence,
                    is_active, created_at, updated_at, last_used_at,
                    sync_id, owner_id, device_id, version, deleted
                )
                VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?, ?, 'local-owner', 'server', 1, 0);
                """,
                (
                    category,
                    content,
                    1 if pinned else 0,
                    source_session_id,
                    confidence,
                    now,
                    now,
                    now,
                    sync_id,
                ),
            )
            memory_id = int(cur.lastrowid)
            await conn.execute(
                "INSERT INTO memory_embeddings (memory_id, embedding) VALUES (?, ?);",
                (memory_id, vec_blob),
            )
            await conn.commit()
        return {
            "id": memory_id,
            "sync_id": sync_id,
            "category": category,
            "content": content,
            "pinned": bool(pinned),
            "source_session_id": source_session_id,
            "confidence": confidence,
            "is_active": True,
            "created_at": now,
            "updated_at": now,
            "last_used_at": now,
        }

    async def update_memory(
        self,
        memory_id: int,
        *,
        category: str | None = None,
        content: str | None = None,
        embedding: Sequence[float] | None = None,
        confidence: float | None = None,
        pinned: bool | None = None,
        is_active: bool | None = None,
    ) -> dict[str, Any] | None:
        """Update an existing memory and refresh its vector if embedding is provided."""
        existing = await self.get_memory(memory_id)
        if existing is None:
            return None
        new_cat = category if category is not None else existing["category"]
        new_content = content if content is not None else existing["content"]
        new_conf = confidence if confidence is not None else float(existing["confidence"])
        new_pinned = (1 if pinned else 0) if pinned is not None else int(existing.get("pinned", 0))
        new_active = (
            (1 if is_active else 0) if is_active is not None else int(existing["is_active"])
        )
        now = utc_now_iso()
        async with self.connect() as conn:
            await conn.execute(
                """
                UPDATE user_memories
                SET category = ?, content = ?, confidence = ?, pinned = ?,
                    is_active = ?, updated_at = ?, last_used_at = ?,
                    version = version + 1
                WHERE id = ?;
                """,
                (new_cat, new_content, new_conf, new_pinned, new_active, now, now, memory_id),
            )
            if embedding is not None:
                if len(embedding) != self.embedding_dim:
                    raise ValueError(
                        f"Embedding dim mismatch: expected {self.embedding_dim}, "
                        f"got {len(embedding)}"
                    )
                await conn.execute(
                    "DELETE FROM memory_embeddings WHERE memory_id = ?;",
                    (memory_id,),
                )
                await conn.execute(
                    "INSERT INTO memory_embeddings (memory_id, embedding) VALUES (?, ?);",
                    (memory_id, sqlite_vec.serialize_float32(list(embedding))),
                )
            await conn.commit()
        return await self.get_memory(memory_id)

    async def delete_memory(self, memory_id: int) -> bool:
        """Delete a memory and cascade-remove its sqlite-vec vector."""
        now = utc_now_iso()
        async with self.connect() as conn:
            row = await (
                await conn.execute(
                    "SELECT id, sync_id, owner_id FROM user_memories WHERE id = ?;",
                    (memory_id,),
                )
            ).fetchone()
            if row is None:
                return False
            await conn.execute("DELETE FROM memory_embeddings WHERE memory_id = ?;", (memory_id,))
            await conn.execute("DELETE FROM user_memories WHERE id = ?;", (memory_id,))
            if row["sync_id"]:
                await conn.execute(
                    """
                    INSERT INTO sync_tombstones (
                        entity_type, entity_id, owner_id, version, device_id, deleted_at
                    )
                    VALUES ('memory', ?, ?, 1, 'server', ?)
                    ON CONFLICT(entity_type, entity_id) DO UPDATE SET
                        version = sync_tombstones.version + 1,
                        deleted_at = excluded.deleted_at;
                    """,
                    (str(row["sync_id"]), str(row["owner_id"] or "local-owner"), now),
                )
            await conn.commit()
        return True

    async def search_memories(
        self,
        query_embedding: Sequence[float],
        top_k: int = 5,
    ) -> list[dict[str, Any]]:
        """Retrieve top-K active user memories by cosine similarity."""
        if len(query_embedding) != self.embedding_dim:
            return []
        vec_blob = sqlite_vec.serialize_float32(list(query_embedding))
        async with self.connect() as conn:
            cursor = await conn.execute(
                """
                SELECT me.memory_id, me.distance, um.*
                FROM memory_embeddings me
                JOIN user_memories um ON um.id = me.memory_id
                WHERE me.embedding MATCH ? AND k = ?
                ORDER BY me.distance ASC;
                """,
                (vec_blob, max(top_k * 2, 10)),
            )
            results: list[dict[str, Any]] = []
            for row in await cursor.fetchall():
                if not row["is_active"]:
                    continue
                results.append({**dict(row), "similarity": round(1.0 - float(row["distance"]), 6)})
                if len(results) >= top_k:
                    break
            return results

    async def touch_memories_last_used(self, memory_ids: Sequence[int]) -> None:
        """Refresh last_used_at for recalled memories."""
        ids = [int(mid) for mid in memory_ids]
        if not ids:
            return
        now = utc_now_iso()
        placeholders = ",".join("?" for _ in ids)
        async with self.connect() as conn:
            await conn.execute(
                f"UPDATE user_memories SET last_used_at = ? WHERE id IN ({placeholders});",
                (now, *ids),
            )
            await conn.commit()

    async def create_scheduled_job(
        self,
        *,
        name: str,
        cron_expr: str,
        prompt: str,
        session_id: str | None = None,
        max_tier_auto: int = 0,
        owner_id: str = "local-owner",
    ) -> dict[str, Any]:
        """Persist a scheduled job (SQL CHECK enforces max_tier_auto = 0)."""
        job_id = str(uuid4())
        now = utc_now_iso()
        async with self.connect() as conn:
            await conn.execute(
                """
                INSERT INTO scheduled_jobs (
                    id, name, cron_expr, prompt, session_id, max_tier_auto,
                    enabled, created_at, owner_id
                )
                VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?);
                """,
                (job_id, name, cron_expr, prompt, session_id, max_tier_auto, now, owner_id),
            )
            await conn.commit()
        return {
            "id": job_id,
            "name": name,
            "cron_expr": cron_expr,
            "prompt": prompt,
            "session_id": session_id,
            "max_tier_auto": max_tier_auto,
            "enabled": True,
            "last_run_at": None,
            "last_status": None,
            "created_at": now,
            "owner_id": owner_id,
        }

    async def get_scheduled_job(self, job_id: str) -> dict[str, Any] | None:
        """Fetch a single scheduled job by ID."""
        async with self.connect() as conn:
            row = await (
                await conn.execute("SELECT * FROM scheduled_jobs WHERE id = ?;", (job_id,))
            ).fetchone()
            return dict(row) if row else None

    async def list_scheduled_jobs(self, owner_id: str | None = None) -> list[dict[str, Any]]:
        """List persisted scheduled jobs, optionally scoped to owner_id."""
        async with self.connect() as conn:
            if owner_id is not None:
                cursor = await conn.execute(
                    "SELECT * FROM scheduled_jobs WHERE owner_id = ? "
                    "ORDER BY created_at DESC;",
                    (owner_id,),
                )
            else:
                cursor = await conn.execute(
                    "SELECT * FROM scheduled_jobs ORDER BY created_at DESC;"
                )
            return [dict(r) for r in await cursor.fetchall()]

    async def update_scheduled_job(
        self,
        job_id: str,
        *,
        name: str | None = None,
        cron_expr: str | None = None,
        prompt: str | None = None,
        enabled: bool | None = None,
    ) -> dict[str, Any] | None:
        """Update a scheduled job's fields."""
        existing = await self.get_scheduled_job(job_id)
        if existing is None:
            return None
        new_name = name if name is not None else existing["name"]
        new_cron = cron_expr if cron_expr is not None else existing["cron_expr"]
        new_prompt = prompt if prompt is not None else existing["prompt"]
        new_enabled = (1 if enabled else 0) if enabled is not None else int(existing["enabled"])
        async with self.connect() as conn:
            await conn.execute(
                """
                UPDATE scheduled_jobs
                SET name = ?, cron_expr = ?, prompt = ?, enabled = ?
                WHERE id = ?;
                """,
                (new_name, new_cron, new_prompt, new_enabled, job_id),
            )
            await conn.commit()
        return await self.get_scheduled_job(job_id)

    async def mark_scheduled_job_run(self, job_id: str, status: str = "completed") -> None:
        """Record execution timestamp and status for a scheduled job."""
        now = utc_now_iso()
        async with self.connect() as conn:
            await conn.execute(
                "UPDATE scheduled_jobs SET last_run_at = ?, last_status = ? WHERE id = ?;",
                (now, status, job_id),
            )
            await conn.commit()

    async def delete_scheduled_job(self, job_id: str) -> bool:
        """Delete a scheduled job by ID."""
        async with self.connect() as conn:
            cur = await conn.execute("DELETE FROM scheduled_jobs WHERE id = ?;", (job_id,))
            await conn.commit()
            return cur.rowcount > 0

    async def record_run_metric(
        self,
        *,
        task_run_id: str | None,
        model: str,
        route_stage: str,
        ttft_ms: float | None,
        total_ms: float,
        step_count: int,
        first_attempt_valid: bool = True,
    ) -> str:
        """Record latency and reliability telemetry for a task run."""
        metric_id = str(uuid4())
        now = utc_now_iso()
        async with self.connect() as conn:
            await conn.execute(
                """
                INSERT INTO run_metrics (
                    id, task_run_id, model, route_stage, ttft_ms,
                    total_ms, step_count, first_attempt_valid, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    metric_id,
                    task_run_id,
                    model,
                    route_stage,
                    ttft_ms,
                    total_ms,
                    step_count,
                    1 if first_attempt_valid else 0,
                    now,
                ),
            )
            await conn.commit()
        return metric_id

    async def get_metrics_summary(self, days: int = 7) -> dict[str, Any]:
        """Compute 7-day aggregated run metrics, TTFT percentiles, and route split."""
        cutoff = datetime.now(UTC).timestamp() - (days * 86400)
        cutoff_iso = datetime.fromtimestamp(cutoff, tz=UTC).isoformat()
        async with self.connect() as conn:
            rows = await (
                await conn.execute(
                    """
                    SELECT model, route_stage, ttft_ms, total_ms, step_count, first_attempt_valid
                    FROM run_metrics
                    WHERE created_at >= ?
                    ORDER BY created_at ASC;
                    """,
                    (cutoff_iso,),
                )
            ).fetchall()

        total_runs = len(rows)
        if total_runs == 0:
            return {
                "window_days": days,
                "total_runs": 0,
                "avg_ttft_ms": None,
                "median_ttft_ms": None,
                "p95_ttft_ms": None,
                "avg_total_ms": 0.0,
                "avg_steps": 0.0,
                "schema_valid_rate": 1.0,
                "tool_retry_rate": 0.0,
                "route_split": {},
            }

        ttfts = sorted(float(r["ttft_ms"]) for r in rows if r["ttft_ms"] is not None)
        totals = [float(r["total_ms"]) for r in rows]
        steps = [float(r["step_count"]) for r in rows]
        valid_rate = sum(int(r["first_attempt_valid"]) for r in rows) / total_runs
        route_split: dict[str, int] = {}
        for r in rows:
            stage = str(r["route_stage"] or "default")
            route_split[stage] = route_split.get(stage, 0) + 1

        median_ttft = ttfts[len(ttfts) // 2] if ttfts else None
        p95_idx = min(len(ttfts) - 1, int(0.95 * (len(ttfts) - 1))) if ttfts else 0
        p95_ttft = ttfts[p95_idx] if ttfts else None

        return {
            "window_days": days,
            "total_runs": total_runs,
            "avg_ttft_ms": round(sum(ttfts) / len(ttfts), 2) if ttfts else None,
            "median_ttft_ms": round(median_ttft, 2) if median_ttft is not None else None,
            "p95_ttft_ms": round(p95_ttft, 2) if p95_ttft is not None else None,
            "avg_total_ms": round(sum(totals) / total_runs, 2),
            "avg_steps": round(sum(steps) / total_runs, 2),
            "schema_valid_rate": round(valid_rate, 4),
            "tool_retry_rate": round(1.0 - valid_rate, 4),
            "route_split": route_split,
        }

    # --- Audit Log, Emergency Stop & Device Bridge ---

    async def list_tool_audit_log(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        tool_name: str | None = None,
        approval_status: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return paginated tool_audit_log entries ordered newest first."""
        clauses: list[str] = []
        params: list[Any] = []
        if tool_name:
            clauses.append("tool_name = ?")
            params.append(tool_name)
        if approval_status:
            clauses.append("approval_status = ?")
            params.append(approval_status)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.extend([max(1, min(limit, 500)), max(0, offset)])
        async with self.connect() as conn:
            rows = await (
                await conn.execute(
                    f"""
                    SELECT id, task_run_id, tool_name, risk_tier, args_json,
                           approval_status, output_preview, duration_ms, created_at
                    FROM tool_audit_log
                    {where_sql}
                    ORDER BY created_at DESC
                    LIMIT ? OFFSET ?;
                    """,
                    tuple(params),
                )
            ).fetchall()
        return [dict(r) for r in rows]

    async def cancel_all_active_task_runs(self) -> int:
        """Mark all running/waiting_approval task runs as cancelled."""
        now = utc_now_iso()
        async with self.connect() as conn:
            cur = await conn.execute(
                """
                UPDATE task_runs
                SET status = 'cancelled', completed_at = ?
                WHERE status IN ('running', 'waiting_approval');
                """,
                (now,),
            )
            await conn.commit()
            return cur.rowcount

    async def reject_all_pending_approvals(self) -> int:
        """Mark all pending approvals and tool_audit_log rows as rejected."""
        async with self.connect() as conn:
            cur = await conn.execute(
                "UPDATE approvals SET status = 'rejected' WHERE status = 'pending';"
            )
            await conn.execute(
                """
                UPDATE tool_audit_log
                SET approval_status = 'rejected',
                    output_preview = COALESCE(output_preview, 'Rejected by Emergency Stop.')
                WHERE approval_status = 'pending';
                """
            )
            await conn.commit()
            return cur.rowcount

    async def upsert_device(
        self,
        *,
        device_id: str | None,
        name: str,
        platform: str,
        capabilities: Sequence[str] = (),
        status: str = "online",
    ) -> dict[str, Any]:
        """Register or update a paired PC/mobile device heartbeat without duplicates."""
        clean_id = (device_id or "").strip() or None
        now = utc_now_iso()
        caps_json = json.dumps(list(capabilities), ensure_ascii=False)
        async with self.connect() as conn:
            existing = None
            if clean_id is not None:
                existing = await (
                    await conn.execute(
                        "SELECT id, created_at FROM devices WHERE id = ?;",
                        (clean_id,),
                    )
                ).fetchone()
            else:
                existing = await (
                    await conn.execute(
                        """
                        SELECT id, created_at FROM devices
                        WHERE LOWER(name) = LOWER(?) AND LOWER(platform) = LOWER(?)
                        ORDER BY last_seen_at DESC
                        LIMIT 1;
                        """,
                        (name.strip(), platform.strip()),
                    )
                ).fetchone()
            did = str(existing["id"]) if existing else (clean_id or str(uuid4()))
            created_at = str(existing["created_at"]) if existing else now
            await conn.execute(
                """
                INSERT INTO devices (
                    id, name, platform, capabilities_json, status, last_seen_at, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    platform = excluded.platform,
                    capabilities_json = excluded.capabilities_json,
                    status = excluded.status,
                    last_seen_at = excluded.last_seen_at;
                """,
                (did, name, platform, caps_json, status, now, created_at),
            )
            await conn.commit()
        return {
            "id": did,
            "name": name,
            "platform": platform,
            "capabilities": list(capabilities),
            "status": status,
            "last_seen_at": now,
            "created_at": created_at,
        }

    async def list_devices(self) -> list[dict[str, Any]]:
        """List all registered devices ordered by most recently seen."""
        async with self.connect() as conn:
            rows = await (
                await conn.execute(
                    """
                    SELECT id, name, platform, capabilities_json, status, last_seen_at, created_at
                    FROM devices
                    ORDER BY last_seen_at DESC;
                    """
                )
            ).fetchall()
        result: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            item["capabilities"] = json.loads(item.pop("capabilities_json") or "[]")
            result.append(item)
        return result

    async def get_device(self, device_id: str) -> dict[str, Any] | None:
        """Fetch a single registered device by ID."""
        async with self.connect() as conn:
            row = await (
                await conn.execute(
                    """
                    SELECT id, name, platform, capabilities_json, status, last_seen_at, created_at
                    FROM devices
                    WHERE id = ?;
                    """,
                    (device_id,),
                )
            ).fetchone()
        if not row:
            return None
        item = dict(row)
        item["capabilities"] = json.loads(item.pop("capabilities_json") or "[]")
        return item

    async def delete_device(self, device_id: str) -> bool:
        """Remove a registered device and cascade-delete its commands."""
        async with self.connect() as conn:
            cur = await conn.execute("DELETE FROM devices WHERE id = ?;", (device_id,))
            await conn.commit()
            return cur.rowcount > 0

    async def enqueue_device_command(
        self,
        *,
        device_id: str,
        action: str,
        args: dict[str, Any],
        risk_tier: int = 1,
        session_id: str | None = None,
        status: str = "pending",
    ) -> dict[str, Any]:
        """Queue an authorized command for a remote mobile/PC device to execute."""
        cmd_id = str(uuid4())
        now = utc_now_iso()
        args_json = json.dumps(args, ensure_ascii=False)
        async with self.connect() as conn:
            await conn.execute(
                """
                INSERT INTO device_commands (
                    id, device_id, session_id, action, args_json, risk_tier,
                    status, result_json, error, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?);
                """,
                (cmd_id, device_id, session_id, action, args_json, risk_tier, status, now, now),
            )
            await conn.commit()
        return {
            "id": cmd_id,
            "device_id": device_id,
            "session_id": session_id,
            "action": action,
            "args": args,
            "risk_tier": risk_tier,
            "status": status,
            "result": None,
            "error": None,
            "created_at": now,
            "updated_at": now,
        }

    async def list_device_commands(
        self,
        device_id: str,
        *,
        status: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """List queued or historical commands for a device."""
        if status:
            sql = """
                SELECT id, device_id, session_id, action, args_json, risk_tier,
                       status, result_json, error, created_at, updated_at
                FROM device_commands
                WHERE device_id = ? AND status = ?
                ORDER BY created_at DESC
                LIMIT ?;
            """
            params: tuple[Any, ...] = (device_id, status, max(1, min(limit, 200)))
        else:
            sql = """
                SELECT id, device_id, session_id, action, args_json, risk_tier,
                       status, result_json, error, created_at, updated_at
                FROM device_commands
                WHERE device_id = ?
                ORDER BY created_at DESC
                LIMIT ?;
            """
            params = (device_id, max(1, min(limit, 200)))
        async with self.connect() as conn:
            rows = await (await conn.execute(sql, params)).fetchall()
        items: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            item["args"] = json.loads(item.pop("args_json") or "{}")
            raw_res = item.pop("result_json")
            item["result"] = json.loads(raw_res) if raw_res else None
            items.append(item)
        return items

    async def update_device_command(
        self,
        command_id: str,
        *,
        status: str,
        result: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> dict[str, Any] | None:
        """Update status and result of a device command."""
        now = utc_now_iso()
        res_json = json.dumps(result, ensure_ascii=False) if result is not None else None
        async with self.connect() as conn:
            cur = await conn.execute(
                """
                UPDATE device_commands
                SET status = ?, result_json = COALESCE(?, result_json),
                    error = COALESCE(?, error), updated_at = ?
                WHERE id = ?;
                """,
                (status, res_json, error, now, command_id),
            )
            await conn.commit()
            if cur.rowcount == 0:
                return None
            row = await (
                await conn.execute(
                    """
                    SELECT id, device_id, session_id, action, args_json, risk_tier,
                           status, result_json, error, created_at, updated_at
                    FROM device_commands
                    WHERE id = ?;
                    """,
                    (command_id,),
                )
            ).fetchone()
        if not row:
            return None
        item = dict(row)
        item["args"] = json.loads(item.pop("args_json") or "{}")
        raw_res = item.pop("result_json")
        item["result"] = json.loads(raw_res) if raw_res else None
        return item

    async def cancel_all_pending_device_commands(self) -> int:
        """Cancel all pending/approved/running device commands during emergency stop."""
        now = utc_now_iso()
        async with self.connect() as conn:
            cur = await conn.execute(
                """
                UPDATE device_commands
                SET status = 'cancelled',
                    error = 'Cancelled by Emergency Stop.',
                    updated_at = ?
                WHERE status IN ('pending', 'approved', 'running');
                """,
                (now,),
            )
            await conn.commit()
            return cur.rowcount

    # --- Admin Dashboard (RBAC users, providers, models, audit, analytics) ---

    async def ensure_admin_defaults(
        self,
        *,
        llm_base_url: str,
        default_model: str,
        embedding_model: str,
    ) -> None:
        """Idempotently seed local owner account, active Ollama provider, and default models."""
        now = utc_now_iso()
        async with self.connect() as conn:
            row = await (await conn.execute("SELECT COUNT(*) FROM admin_users;")).fetchone()
            if int(row[0]) == 0:
                await conn.execute(
                    """
                    INSERT OR IGNORE INTO admin_users (
                        id, username, display_name, role, status, notes, created_at, last_seen_at
                    ) VALUES (?, ?, ?, 'super_admin', 'active', ?, ?, ?);
                    """,
                    (
                        "local-owner",
                        "owner",
                        "Local Owner",
                        "Primary LiteAgent administrator",
                        now,
                        now,
                    ),
                )
            p_row = await (
                await conn.execute(
                    "SELECT id FROM provider_configurations WHERE name = 'local-ollama';"
                )
            ).fetchone()
            if p_row is None:
                pid = "provider-local-ollama"
                await conn.execute(
                    """
                    INSERT OR IGNORE INTO provider_configurations (
                        id, name, provider_type, base_url, api_key_masked,
                        enabled, priority, notes, created_at, updated_at
                    ) VALUES (
                        ?, 'local-ollama', 'ollama', ?, '', 1, 1, 'Configured via .env', ?, ?
                    );
                    """,
                    (pid, llm_base_url, now, now),
                )
            else:
                pid = str(p_row[0])

            await conn.execute(
                """
                INSERT OR IGNORE INTO model_configurations (
                    id, name, provider_id, task_role, enabled, is_default,
                    fallback_model, created_at, updated_at
                ) VALUES (?, ?, ?, 'general', 1, 1, NULL, ?, ?);
                """,
                ("model-default-chat", default_model, pid, now, now),
            )
            if embedding_model and embedding_model != default_model:
                await conn.execute(
                    """
                    INSERT OR IGNORE INTO model_configurations (
                        id, name, provider_id, task_role, enabled, is_default,
                        fallback_model, created_at, updated_at
                    ) VALUES (?, ?, ?, 'embedding', 1, 0, NULL, ?, ?);
                    """,
                    ("model-default-embed", embedding_model, pid, now, now),
                )
            await conn.commit()

    async def list_admin_users(
        self,
        *,
        search: str | None = None,
        role: str | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if search:
            clauses.append("(LOWER(username) LIKE ? OR LOWER(display_name) LIKE ?)")
            like = f"%{search.strip().lower()}%"
            params.extend([like, like])
        if role:
            clauses.append("role = ?")
            params.append(role)
        if status:
            clauses.append("status = ?")
            params.append(status)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        async with self.connect() as conn:
            rows = await (
                await conn.execute(
                    f"""
                    SELECT id, username, display_name, role, status, notes, created_at, last_seen_at
                    FROM admin_users
                    {where_sql}
                    ORDER BY created_at ASC;
                    """,
                    tuple(params),
                )
            ).fetchall()
        return [dict(r) for r in rows]

    async def create_admin_user(
        self,
        *,
        username: str,
        display_name: str,
        role: str,
        status: str = "active",
        notes: str = "",
    ) -> dict[str, Any]:
        uid = str(uuid4())
        now = utc_now_iso()
        async with self.connect() as conn:
            await conn.execute(
                """
                INSERT INTO admin_users (
                    id, username, display_name, role, status, notes, created_at, last_seen_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    uid,
                    username.strip().lower(),
                    display_name.strip(),
                    role,
                    status,
                    notes,
                    now,
                    now,
                ),
            )
            await conn.commit()
        return {
            "id": uid,
            "username": username.strip().lower(),
            "display_name": display_name.strip(),
            "role": role,
            "status": status,
            "notes": notes,
            "created_at": now,
            "last_seen_at": now,
        }

    async def update_admin_user(
        self,
        user_id: str,
        *,
        display_name: str | None = None,
        role: str | None = None,
        status: str | None = None,
        notes: str | None = None,
    ) -> dict[str, Any] | None:
        now = utc_now_iso()
        sets: list[str] = ["last_seen_at = ?"]
        params: list[Any] = [now]
        if display_name is not None:
            sets.append("display_name = ?")
            params.append(display_name.strip())
        if role is not None:
            sets.append("role = ?")
            params.append(role)
        if status is not None:
            sets.append("status = ?")
            params.append(status)
        if notes is not None:
            sets.append("notes = ?")
            params.append(notes)
        params.append(user_id)
        async with self.connect() as conn:
            cur = await conn.execute(
                f"UPDATE admin_users SET {', '.join(sets)} WHERE id = ?;",
                tuple(params),
            )
            await conn.commit()
            if cur.rowcount == 0:
                return None
            row = await (
                await conn.execute(
                    "SELECT id, username, display_name, role, status, notes, "
                    "created_at, last_seen_at FROM admin_users WHERE id = ?;",
                    (user_id,),
                )
            ).fetchone()
        return dict(row) if row else None

    async def delete_admin_user(self, user_id: str) -> bool:
        async with self.connect() as conn:
            cur = await conn.execute("DELETE FROM admin_users WHERE id = ?;", (user_id,))
            await conn.commit()
            return cur.rowcount > 0

    async def list_providers(self) -> list[dict[str, Any]]:
        async with self.connect() as conn:
            rows = await (
                await conn.execute(
                    """
                    SELECT id, name, provider_type, base_url, api_key_masked,
                           (api_key_encrypted != '') AS has_api_key,
                           enabled, priority, notes, created_at, updated_at
                    FROM provider_configurations
                    ORDER BY priority ASC, name ASC;
                    """
                )
            ).fetchall()
        return [
            {
                **dict(r),
                "enabled": bool(r["enabled"]),
                "has_api_key": bool(r["has_api_key"]),
            }
            for r in rows
        ]

    async def get_provider(self, provider_id: str) -> dict[str, Any] | None:
        async with self.connect() as conn:
            row = await (
                await conn.execute(
                    """
                    SELECT id, name, provider_type, base_url, api_key_masked,
                           (api_key_encrypted != '') AS has_api_key,
                           enabled, priority, notes, created_at, updated_at
                    FROM provider_configurations WHERE id = ?;
                    """,
                    (provider_id,),
                )
            ).fetchone()
        return (
            {
                **dict(row),
                "enabled": bool(row["enabled"]),
                "has_api_key": bool(row["has_api_key"]),
            }
            if row
            else None
        )

    async def get_provider_with_secret(self, provider_id: str) -> dict[str, Any] | None:
        """Internal-only lookup including api_key_encrypted (never return via REST)."""
        async with self.connect() as conn:
            row = await (
                await conn.execute(
                    """
                    SELECT id, name, provider_type, base_url, api_key_masked,
                           api_key_encrypted, enabled, priority, notes, created_at, updated_at
                    FROM provider_configurations WHERE id = ?;
                    """,
                    (provider_id,),
                )
            ).fetchone()
        return {**dict(row), "enabled": bool(row["enabled"])} if row else None

    async def list_enabled_providers_with_secrets(self) -> list[dict[str, Any]]:
        """Internal-only list of enabled providers with encrypted keys for routing/discovery."""
        async with self.connect() as conn:
            rows = await (
                await conn.execute(
                    """
                    SELECT id, name, provider_type, base_url, api_key_masked,
                           api_key_encrypted, enabled, priority, notes, created_at, updated_at
                    FROM provider_configurations
                    WHERE enabled = 1
                    ORDER BY priority ASC, name ASC;
                    """
                )
            ).fetchall()
        return [{**dict(r), "enabled": bool(r["enabled"])} for r in rows]

    async def resolve_model_provider(self, model_name: str) -> dict[str, Any] | None:
        """Resolve an enabled model configuration bound to an enabled provider."""
        async with self.connect() as conn:
            row = await (
                await conn.execute(
                    """
                    SELECT p.id, p.name, p.provider_type, p.base_url,
                           p.api_key_encrypted, m.name AS model_name
                    FROM model_configurations m
                    JOIN provider_configurations p ON p.id = m.provider_id
                    WHERE m.name = ? AND m.enabled = 1 AND p.enabled = 1
                    LIMIT 1;
                    """,
                    (model_name,),
                )
            ).fetchone()
        return dict(row) if row else None

    async def create_provider(
        self,
        *,
        name: str,
        provider_type: str,
        base_url: str,
        api_key_masked: str = "",
        api_key_encrypted: str = "",
        enabled: bool = True,
        priority: int = 10,
        notes: str = "",
    ) -> dict[str, Any]:
        pid = str(uuid4())
        now = utc_now_iso()
        async with self.connect() as conn:
            await conn.execute(
                """
                INSERT INTO provider_configurations (
                    id, name, provider_type, base_url, api_key_masked,
                    api_key_encrypted, enabled, priority, notes, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    pid,
                    name.strip(),
                    provider_type,
                    base_url.strip(),
                    api_key_masked,
                    api_key_encrypted,
                    1 if enabled else 0,
                    priority,
                    notes,
                    now,
                    now,
                ),
            )
            await conn.commit()
        return {
            "id": pid,
            "name": name.strip(),
            "provider_type": provider_type,
            "base_url": base_url.strip(),
            "api_key_masked": api_key_masked,
            "has_api_key": bool(api_key_encrypted),
            "enabled": enabled,
            "priority": priority,
            "notes": notes,
            "created_at": now,
            "updated_at": now,
        }

    async def update_provider(
        self,
        provider_id: str,
        *,
        base_url: str | None = None,
        api_key_masked: str | None = None,
        api_key_encrypted: str | None = None,
        enabled: bool | None = None,
        priority: int | None = None,
        notes: str | None = None,
    ) -> dict[str, Any] | None:
        now = utc_now_iso()
        sets = ["updated_at = ?"]
        params: list[Any] = [now]
        if base_url is not None:
            sets.append("base_url = ?")
            params.append(base_url.strip())
        if api_key_masked is not None:
            sets.append("api_key_masked = ?")
            params.append(api_key_masked)
        if api_key_encrypted is not None:
            sets.append("api_key_encrypted = ?")
            params.append(api_key_encrypted)
        if enabled is not None:
            sets.append("enabled = ?")
            params.append(1 if enabled else 0)
        if priority is not None:
            sets.append("priority = ?")
            params.append(priority)
        if notes is not None:
            sets.append("notes = ?")
            params.append(notes)
        params.append(provider_id)
        async with self.connect() as conn:
            cur = await conn.execute(
                f"UPDATE provider_configurations SET {', '.join(sets)} WHERE id = ?;",
                tuple(params),
            )
            await conn.commit()
            if cur.rowcount == 0:
                return None
        return await self.get_provider(provider_id)

    async def delete_provider(self, provider_id: str) -> bool:
        async with self.connect() as conn:
            cur = await conn.execute(
                "DELETE FROM provider_configurations WHERE id = ?;",
                (provider_id,),
            )
            await conn.commit()
            return cur.rowcount > 0

    async def list_model_configs(self) -> list[dict[str, Any]]:
        async with self.connect() as conn:
            rows = await (
                await conn.execute(
                    """
                    SELECT m.id, m.name, m.provider_id, p.name AS provider_name,
                           m.task_role, m.enabled, m.is_default, m.fallback_model,
                           m.created_at, m.updated_at
                    FROM model_configurations m
                    LEFT JOIN provider_configurations p ON p.id = m.provider_id
                    ORDER BY m.is_default DESC, m.task_role ASC, m.name ASC;
                    """
                )
            ).fetchall()
        return [
            {
                **dict(r),
                "enabled": bool(r["enabled"]),
                "is_default": bool(r["is_default"]),
            }
            for r in rows
        ]

    async def create_model_config(
        self,
        *,
        name: str,
        provider_id: str | None = None,
        task_role: str = "general",
        enabled: bool = True,
        is_default: bool = False,
        fallback_model: str | None = None,
    ) -> dict[str, Any]:
        mid = str(uuid4())
        now = utc_now_iso()
        async with self.connect() as conn:
            if is_default:
                await conn.execute(
                    "UPDATE model_configurations SET is_default = 0 WHERE task_role = ?;",
                    (task_role,),
                )
            await conn.execute(
                """
                INSERT INTO model_configurations (
                    id, name, provider_id, task_role, enabled, is_default,
                    fallback_model, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    mid,
                    name.strip(),
                    provider_id,
                    task_role,
                    1 if enabled else 0,
                    1 if is_default else 0,
                    fallback_model,
                    now,
                    now,
                ),
            )
            await conn.commit()
        return {
            "id": mid,
            "name": name.strip(),
            "provider_id": provider_id,
            "task_role": task_role,
            "enabled": enabled,
            "is_default": is_default,
            "fallback_model": fallback_model,
            "created_at": now,
            "updated_at": now,
        }

    async def update_model_config(
        self,
        model_id: str,
        *,
        task_role: str | None = None,
        enabled: bool | None = None,
        is_default: bool | None = None,
        fallback_model: str | None = None,
    ) -> dict[str, Any] | None:
        now = utc_now_iso()
        async with self.connect() as conn:
            existing = await (
                await conn.execute(
                    "SELECT id, task_role FROM model_configurations WHERE id = ?;",
                    (model_id,),
                )
            ).fetchone()
            if existing is None:
                return None
            target_role = task_role or str(existing["task_role"])
            if is_default:
                await conn.execute(
                    "UPDATE model_configurations SET is_default = 0 WHERE task_role = ?;",
                    (target_role,),
                )
            sets = ["updated_at = ?"]
            params: list[Any] = [now]
            if task_role is not None:
                sets.append("task_role = ?")
                params.append(task_role)
            if enabled is not None:
                sets.append("enabled = ?")
                params.append(1 if enabled else 0)
            if is_default is not None:
                sets.append("is_default = ?")
                params.append(1 if is_default else 0)
            if fallback_model is not None:
                sets.append("fallback_model = ?")
                params.append(fallback_model or None)
            params.append(model_id)
            await conn.execute(
                f"UPDATE model_configurations SET {', '.join(sets)} WHERE id = ?;",
                tuple(params),
            )
            await conn.commit()
            row = await (
                await conn.execute(
                    """
                    SELECT m.id, m.name, m.provider_id, p.name AS provider_name,
                           m.task_role, m.enabled, m.is_default, m.fallback_model,
                           m.created_at, m.updated_at
                    FROM model_configurations m
                    LEFT JOIN provider_configurations p ON p.id = m.provider_id
                    WHERE m.id = ?;
                    """,
                    (model_id,),
                )
            ).fetchone()
        if not row:
            return None
        return {
            **dict(row),
            "enabled": bool(row["enabled"]),
            "is_default": bool(row["is_default"]),
        }

    async def delete_model_config(self, model_id: str) -> bool:
        async with self.connect() as conn:
            cur = await conn.execute(
                "DELETE FROM model_configurations WHERE id = ?;",
                (model_id,),
            )
            await conn.commit()
            return cur.rowcount > 0

    async def log_admin_audit(
        self,
        *,
        admin_id: str,
        action: str,
        resource_type: str,
        resource_id: str = "",
        result: str = "ok",
        request_id: str = "",
        details: dict[str, Any] | None = None,
    ) -> str:
        aid = str(uuid4())
        now = utc_now_iso()
        async with self.connect() as conn:
            await conn.execute(
                """
                INSERT INTO admin_audit_logs (
                    id, admin_id, action, resource_type, resource_id,
                    result, request_id, details_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    aid,
                    admin_id,
                    action,
                    resource_type,
                    resource_id,
                    result,
                    request_id,
                    json.dumps(details or {}, ensure_ascii=False),
                    now,
                ),
            )
            await conn.commit()
        return aid

    async def list_admin_audit_logs(
        self,
        *,
        limit: int = 100,
        search: str | None = None,
        result_filter: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if search:
            like = f"%{search.strip().lower()}%"
            clauses.append(
                "(LOWER(action) LIKE ? OR LOWER(resource_type) LIKE ? OR LOWER(admin_id) LIKE ?)"
            )
            params.extend([like, like, like])
        if result_filter:
            clauses.append("result = ?")
            params.append(result_filter)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(limit, 500)))
        async with self.connect() as conn:
            rows = await (
                await conn.execute(
                    f"""
                    SELECT id, admin_id, action, resource_type, resource_id,
                           result, request_id, details_json, created_at
                    FROM admin_audit_logs
                    {where_sql}
                    ORDER BY created_at DESC
                    LIMIT ?;
                    """,
                    tuple(params),
                )
            ).fetchall()
        items: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["details"] = json.loads(d.pop("details_json") or "{}")
            items.append(d)
        return items

    async def get_admin_analytics(self, days: int = 7) -> dict[str, Any]:
        """Compute real aggregated SQLite analytics (no private prompt/message text)."""
        cutoff = datetime.now(UTC).timestamp() - (max(1, min(days, 365)) * 86400)
        cutoff_iso = datetime.fromtimestamp(cutoff, tz=UTC).isoformat()
        async with self.connect() as conn:
            users_total = int(
                (await (await conn.execute("SELECT COUNT(*) FROM admin_users;")).fetchone())[0]
            )
            users_active = int(
                (
                    await (
                        await conn.execute(
                            "SELECT COUNT(*) FROM admin_users WHERE status = 'active';"
                        )
                    ).fetchone()
                )[0]
            )
            sessions_total = int(
                (await (await conn.execute("SELECT COUNT(*) FROM sessions;")).fetchone())[0]
            )
            tokens_total = int(
                (
                    await (
                        await conn.execute(
                            "SELECT COALESCE(SUM(token_count), 0) FROM messages "
                            "WHERE created_at >= ?;",
                            (cutoff_iso,),
                        )
                    ).fetchone()
                )[0]
            )
            run_rows = await (
                await conn.execute(
                    """
                    SELECT status, started_at, step_count
                    FROM task_runs
                    WHERE started_at >= ?
                    ORDER BY started_at ASC;
                    """,
                    (cutoff_iso,),
                )
            ).fetchall()
            metric_rows = await (
                await conn.execute(
                    """
                    SELECT model, route_stage, ttft_ms, total_ms, step_count, first_attempt_valid
                    FROM run_metrics
                    WHERE created_at >= ?
                    ORDER BY created_at ASC;
                    """,
                    (cutoff_iso,),
                )
            ).fetchall()
            tool_rows = await (
                await conn.execute(
                    """
                    SELECT tool_name, risk_tier, approval_status, duration_ms
                    FROM tool_audit_log
                    WHERE created_at >= ?;
                    """,
                    (cutoff_iso,),
                )
            ).fetchall()

        total_requests = len(run_rows)
        failed_requests = sum(1 for r in run_rows if r["status"] == "failed")
        daily_requests: dict[str, int] = {}
        for r in run_rows:
            day = str(r["started_at"])[:10]
            daily_requests[day] = daily_requests.get(day, 0) + 1

        model_dist: dict[str, int] = {}
        ttfts: list[float] = []
        totals: list[float] = []
        for m in metric_rows:
            mdl = str(m["model"] or "unknown")
            model_dist[mdl] = model_dist.get(mdl, 0) + 1
            if m["ttft_ms"] is not None:
                ttfts.append(float(m["ttft_ms"]))
            totals.append(float(m["total_ms"]))

        ttfts.sort()
        totals.sort()

        def _pct(vals: list[float], p: float) -> float | None:
            if not vals:
                return None
            idx = min(len(vals) - 1, max(0, int(p * (len(vals) - 1))))
            return round(vals[idx], 2)

        tool_counts: dict[str, int] = {}
        tool_latencies: list[int] = []
        for t in tool_rows:
            tn = str(t["tool_name"])
            tool_counts[tn] = tool_counts.get(tn, 0) + 1
            if t["duration_ms"] is not None:
                tool_latencies.append(int(t["duration_ms"]))

        return {
            "window_days": days,
            "users_total": users_total,
            "users_active": users_active,
            "sessions_total": sessions_total,
            "total_requests": total_requests,
            "failed_requests": failed_requests,
            "error_rate": round(failed_requests / total_requests, 4) if total_requests else 0.0,
            "tokens_consumed": tokens_total,
            "tool_executions": len(tool_rows),
            "avg_tool_ms": (
                round(sum(tool_latencies) / len(tool_latencies), 2) if tool_latencies else 0.0
            ),
            "daily_requests": [{"date": k, "count": v} for k, v in sorted(daily_requests.items())],
            "model_distribution": model_dist,
            "top_tools": sorted(
                [{"tool_name": k, "count": v} for k, v in tool_counts.items()],
                key=lambda item: int(item["count"]),
                reverse=True,
            )[:12],
            "latency": {
                "avg_ttft_ms": round(sum(ttfts) / len(ttfts), 2) if ttfts else None,
                "p50_ms": _pct(totals, 0.50),
                "p95_ms": _pct(totals, 0.95),
                "p99_ms": _pct(totals, 0.99),
                "avg_total_ms": round(sum(totals) / len(totals), 2) if totals else None,
            },
        }

    async def list_recent_task_runs(self, limit: int = 25) -> list[dict[str, Any]]:
        async with self.connect() as conn:
            rows = await (
                await conn.execute(
                    """
                    SELECT id, session_id, status, step_count, started_at, completed_at
                    FROM task_runs
                    ORDER BY started_at DESC
                    LIMIT ?;
                    """,
                    (max(1, min(limit, 100)),),
                )
            ).fetchall()
        return [dict(r) for r in rows]

    # --- Per-User Personal API Tokens (hash-only storage) ---

    async def create_user_token(self, *, label: str = "") -> dict[str, Any]:
        """Create a new isolated 'user' account + hashed token, returning raw token ONCE."""
        user_id = str(uuid4())
        token_id = str(uuid4())
        short_id = user_id.replace("-", "")[:8]
        username = f"user_{short_id}"
        display_name = label.strip()[:80] or f"User {short_id}"
        raw_token = f"la_{secrets.token_urlsafe(32)}"
        token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        token_prefix = f"{raw_token[:10]}…"
        now = utc_now_iso()

        async with self.connect() as conn:
            await conn.execute(
                """
                INSERT INTO admin_users (
                    id, username, display_name, role, status, notes, created_at, last_seen_at
                ) VALUES (?, ?, ?, 'user', 'active', 'Self-generated token', ?, ?);
                """,
                (user_id, username, display_name, now, now),
            )
            await conn.execute(
                """
                INSERT INTO user_tokens (
                    id, user_id, token_hash, token_prefix, label, revoked, created_at, last_used_at
                ) VALUES (?, ?, ?, ?, ?, 0, ?, ?);
                """,
                (token_id, user_id, token_hash, token_prefix, display_name, now, now),
            )
            await conn.commit()

        return {
            "token": raw_token,
            "token_id": token_id,
            "token_prefix": token_prefix,
            "user_id": user_id,
            "username": username,
            "label": display_name,
            "created_at": now,
        }

    async def lookup_user_token(self, token_hash: str) -> dict[str, Any] | None:
        """Resolve an active non-revoked personal token hash to its user record."""
        now = utc_now_iso()
        async with self.connect() as conn:
            row = await (
                await conn.execute(
                    """
                    SELECT t.id AS token_id, t.user_id, t.token_hash, t.token_prefix,
                           t.label, t.revoked, u.role, u.status
                    FROM user_tokens t
                    JOIN admin_users u ON u.id = t.user_id
                    WHERE t.token_hash = ? AND t.revoked = 0 AND u.status = 'active';
                    """,
                    (token_hash,),
                )
            ).fetchone()
            if row is None:
                return None
            await conn.execute(
                "UPDATE user_tokens SET last_used_at = ? WHERE id = ?;",
                (now, str(row["token_id"])),
            )
            await conn.execute(
                "UPDATE admin_users SET last_seen_at = ? WHERE id = ?;",
                (now, str(row["user_id"])),
            )
            await conn.commit()
            return dict(row)

    async def revoke_user_token(self, token_hash: str) -> bool:
        """Revoke a personal user token by its SHA-256 hash."""
        async with self.connect() as conn:
            cur = await conn.execute(
                "UPDATE user_tokens SET revoked = 1 WHERE token_hash = ? AND revoked = 0;",
                (token_hash,),
            )
            await conn.commit()
            return cur.rowcount > 0

    async def count_sessions_for_owner(self, owner_id: str) -> int:
        async with self.connect() as conn:
            row = await (
                await conn.execute(
                    "SELECT COUNT(*) FROM sessions WHERE owner_id = ?;",
                    (owner_id,),
                )
            ).fetchone()
            return int(row[0]) if row else 0

    # --- Global Developer Profile / My Identity (v6) ---

    async def get_developer_profile_row(self, profile_id: str = "default") -> dict[str, Any] | None:
        """Fetch raw persisted developer_profile row if configured."""
        async with self.connect() as conn:
            row = await (
                await conn.execute(
                    "SELECT * FROM developer_profile WHERE id = ?;",
                    (profile_id,),
                )
            ).fetchone()
            return dict(row) if row else None

    async def upsert_developer_profile(
        self,
        data: dict[str, Any],
        profile_id: str = "default",
    ) -> dict[str, Any]:
        """Insert or update the centralized developer profile row."""
        now = utc_now_iso()
        social_json = json.dumps(data.get("social_links") or [], ensure_ascii=False)
        async with self.connect() as conn:
            await conn.execute(
                """
                INSERT INTO developer_profile (
                    id, display_name, avatar_filename, professional_title, bio,
                    email, phone, location, portfolio_url, website_url,
                    linkedin_url, github_url, instagram, social_links_json,
                    is_visible, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    display_name = excluded.display_name,
                    avatar_filename = excluded.avatar_filename,
                    professional_title = excluded.professional_title,
                    bio = excluded.bio,
                    email = excluded.email,
                    phone = excluded.phone,
                    location = excluded.location,
                    portfolio_url = excluded.portfolio_url,
                    website_url = excluded.website_url,
                    linkedin_url = excluded.linkedin_url,
                    github_url = excluded.github_url,
                    instagram = excluded.instagram,
                    social_links_json = excluded.social_links_json,
                    is_visible = excluded.is_visible,
                    updated_at = excluded.updated_at;
                """,
                (
                    profile_id,
                    str(data.get("display_name", "")),
                    str(data.get("avatar_filename", "")),
                    str(data.get("professional_title", "")),
                    str(data.get("bio", "")),
                    str(data.get("email", "")),
                    str(data.get("phone", "")),
                    str(data.get("location", "")),
                    str(data.get("portfolio_url", "")),
                    str(data.get("website_url", "")),
                    str(data.get("linkedin_url", "")),
                    str(data.get("github_url", "")),
                    str(data.get("instagram", "")),
                    social_json,
                    1 if data.get("is_visible", True) else 0,
                    now,
                ),
            )
            await conn.commit()
        saved = await self.get_developer_profile_row(profile_id)
        assert saved is not None
        return saved

    # --- Per-User Voice Assistant & Wake Word Settings (v7) ---

    async def get_voice_settings(self, owner_id: str) -> dict[str, Any]:
        """Return persisted voice settings for one user, falling back to safe defaults."""
        async with self.connect() as conn:
            row = await (
                await conn.execute(
                    "SELECT * FROM user_voice_settings WHERE owner_id = ?;",
                    (owner_id,),
                )
            ).fetchone()
        if row is None:
            return {
                "owner_id": owner_id,
                "enabled": False,
                "wake_word_enabled": False,
                "wake_phrase": "Hey Lite",
                "mode": "push_to_talk",
                "tts_enabled": True,
                "microphone_id": "",
                "language": "en-US",
                "voice_name": "",
                "speech_speed": 1.0,
                "silence_timeout_ms": 1500,
                "save_recordings": False,
                "wake_word_threshold": 0.5,
                "updated_at": "",
            }
        d = dict(row)
        return {
            "owner_id": str(d["owner_id"]),
            "enabled": bool(d["enabled"]),
            "wake_word_enabled": bool(d["wake_word_enabled"]),
            "wake_phrase": str(d["wake_phrase"] or "Hey Lite"),
            "mode": str(d["mode"] or "push_to_talk"),
            "tts_enabled": bool(d["tts_enabled"]),
            "microphone_id": str(d["microphone_id"] or ""),
            "language": str(d["language"] or "en-US"),
            "voice_name": str(d["voice_name"] or ""),
            "speech_speed": float(d["speech_speed"]),
            "silence_timeout_ms": int(d["silence_timeout_ms"]),
            "save_recordings": bool(d["save_recordings"]),
            "wake_word_threshold": float(d["wake_word_threshold"]),
            "updated_at": str(d["updated_at"] or ""),
        }

    async def upsert_voice_settings(
        self,
        owner_id: str,
        data: dict[str, Any],
    ) -> dict[str, Any]:
        """Persist validated voice assistant settings isolated to owner_id."""
        now = utc_now_iso()
        mode = str(data.get("mode", "push_to_talk"))
        if mode not in {"push_to_talk", "continuous"}:
            mode = "push_to_talk"
        async with self.connect() as conn:
            await conn.execute(
                """
                INSERT INTO user_voice_settings (
                    owner_id, enabled, wake_word_enabled, wake_phrase, mode,
                    tts_enabled, microphone_id, language, voice_name,
                    speech_speed, silence_timeout_ms, save_recordings,
                    wake_word_threshold, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(owner_id) DO UPDATE SET
                    enabled = excluded.enabled,
                    wake_word_enabled = excluded.wake_word_enabled,
                    wake_phrase = excluded.wake_phrase,
                    mode = excluded.mode,
                    tts_enabled = excluded.tts_enabled,
                    microphone_id = excluded.microphone_id,
                    language = excluded.language,
                    voice_name = excluded.voice_name,
                    speech_speed = excluded.speech_speed,
                    silence_timeout_ms = excluded.silence_timeout_ms,
                    save_recordings = excluded.save_recordings,
                    wake_word_threshold = excluded.wake_word_threshold,
                    updated_at = excluded.updated_at;
                """,
                (
                    owner_id,
                    1 if data.get("enabled") else 0,
                    1 if data.get("wake_word_enabled") else 0,
                    str(data.get("wake_phrase") or "Hey Lite")[:64],
                    mode,
                    1 if data.get("tts_enabled", True) else 0,
                    str(data.get("microphone_id") or "")[:200],
                    str(data.get("language") or "en-US")[:32],
                    str(data.get("voice_name") or "")[:120],
                    max(0.5, min(float(data.get("speech_speed", 1.0)), 2.0)),
                    max(500, min(int(data.get("silence_timeout_ms", 1500)), 5000)),
                    1 if data.get("save_recordings") else 0,
                    max(0.1, min(float(data.get("wake_word_threshold", 0.5)), 0.95)),
                    now,
                ),
            )
            await conn.commit()
        return await self.get_voice_settings(owner_id)

    # --- Persistent Notifications, Preferences, Devices & Deliveries (v8) ---

    async def create_notification_if_absent(
        self,
        *,
        notification_id: str,
        user_id: str,
        title: str,
        message: str,
        notification_type: str,
        category: str,
        related_chat_id: str | None = None,
        related_task_id: str | None = None,
        metadata_json: str = "{}",
        dedup_key: str | None = None,
        status: str = "delivered",
        created_at: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Persist a notification once per (user_id, dedup_key), returning (row, created)."""
        now = created_at or utc_now_iso()
        dedup = dedup_key.strip() if dedup_key and dedup_key.strip() else None
        async with self.connect() as conn:
            await conn.execute("BEGIN IMMEDIATE;")
            try:
                if dedup is not None:
                    existing = await (
                        await conn.execute(
                            "SELECT * FROM notifications WHERE user_id = ? AND dedup_key = ?;",
                            (user_id, dedup),
                        )
                    ).fetchone()
                    if existing is not None:
                        await conn.rollback()
                        return dict(existing), False
                await conn.execute(
                    """
                    INSERT INTO notifications (
                        id, user_id, title, message, notification_type, category,
                        related_chat_id, related_task_id, status, is_read,
                        created_at, read_at, metadata_json, dedup_key
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, NULL, ?, ?);
                    """,
                    (
                        notification_id,
                        user_id,
                        title,
                        message,
                        notification_type,
                        category,
                        related_chat_id,
                        related_task_id,
                        status,
                        now,
                        metadata_json,
                        dedup,
                    ),
                )
                await conn.commit()
            except aiosqlite.IntegrityError:
                await conn.rollback()
                if dedup is not None:
                    existing = await (
                        await conn.execute(
                            "SELECT * FROM notifications WHERE user_id = ? AND dedup_key = ?;",
                            (user_id, dedup),
                        )
                    ).fetchone()
                    if existing is not None:
                        return dict(existing), False
                raise
        row = await self.get_notification(notification_id, user_id)
        assert row is not None
        return row, True

    async def get_notification(
        self,
        notification_id: str,
        user_id: str,
    ) -> dict[str, Any] | None:
        """Fetch one notification scoped to its authenticated owner."""
        async with self.connect() as conn:
            row = await (
                await conn.execute(
                    "SELECT * FROM notifications WHERE id = ? AND user_id = ?;",
                    (notification_id, user_id),
                )
            ).fetchone()
            return dict(row) if row else None

    async def list_notifications(
        self,
        user_id: str,
        *,
        limit: int = 50,
        offset: int = 0,
        unread_only: bool = False,
        category: str | None = None,
        notification_type: str | None = None,
    ) -> list[dict[str, Any]]:
        """List persisted notifications for one user newest-first with filters."""
        clauses = ["user_id = ?"]
        params: list[Any] = [user_id]
        if unread_only:
            clauses.append("is_read = 0")
        if category:
            clauses.append("category = ?")
            params.append(category)
        if notification_type:
            clauses.append("notification_type = ?")
            params.append(notification_type)
        params.extend([max(1, min(int(limit), 200)), max(0, int(offset))])
        async with self.connect() as conn:
            rows = await (
                await conn.execute(
                    f"SELECT * FROM notifications WHERE {' AND '.join(clauses)} "
                    "ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?;",
                    tuple(params),
                )
            ).fetchall()
            return [dict(r) for r in rows]

    async def count_unread_notifications(self, user_id: str) -> int:
        """Return the unread notification counter for one user."""
        async with self.connect() as conn:
            row = await (
                await conn.execute(
                    "SELECT COUNT(*) AS cnt FROM notifications WHERE user_id = ? AND is_read = 0;",
                    (user_id,),
                )
            ).fetchone()
            return int(row["cnt"]) if row else 0

    async def mark_notification_read(
        self,
        notification_id: str,
        user_id: str,
        *,
        is_read: bool = True,
    ) -> dict[str, Any] | None:
        """Mark one caller-owned notification read/unread and return updated row."""
        now = utc_now_iso() if is_read else None
        async with self.connect() as conn:
            cur = await conn.execute(
                """
                UPDATE notifications
                SET is_read = ?, read_at = ?
                WHERE id = ? AND user_id = ?;
                """,
                (1 if is_read else 0, now, notification_id, user_id),
            )
            await conn.commit()
            if cur.rowcount == 0:
                return None
        return await self.get_notification(notification_id, user_id)

    async def mark_all_notifications_read(self, user_id: str) -> int:
        """Mark every unread notification for user_id read, returning updated count."""
        now = utc_now_iso()
        async with self.connect() as conn:
            cur = await conn.execute(
                """
                UPDATE notifications
                SET is_read = 1, read_at = ?
                WHERE user_id = ? AND is_read = 0;
                """,
                (now, user_id),
            )
            await conn.commit()
            return cur.rowcount

    async def delete_notification(self, notification_id: str, user_id: str) -> bool:
        """Delete one notification only if owned by user_id."""
        async with self.connect() as conn:
            cur = await conn.execute(
                "DELETE FROM notifications WHERE id = ? AND user_id = ?;",
                (notification_id, user_id),
            )
            await conn.commit()
            return cur.rowcount > 0

    async def clear_notifications(self, user_id: str, *, only_read: bool = False) -> int:
        """Clear a user's notification history (all or only already-read rows)."""
        async with self.connect() as conn:
            if only_read:
                cur = await conn.execute(
                    "DELETE FROM notifications WHERE user_id = ? AND is_read = 1;",
                    (user_id,),
                )
            else:
                cur = await conn.execute(
                    "DELETE FROM notifications WHERE user_id = ?;",
                    (user_id,),
                )
            await conn.commit()
            return cur.rowcount

    async def set_notification_status(self, notification_id: str, status: str) -> None:
        """Update delivery status for a notification."""
        async with self.connect() as conn:
            await conn.execute(
                "UPDATE notifications SET status = ? WHERE id = ?;",
                (status, notification_id),
            )
            await conn.commit()

    async def get_notification_preferences(self, user_id: str) -> dict[str, Any]:
        """Return per-user notification toggles (defaults all enabled, no row created)."""
        async with self.connect() as conn:
            row = await (
                await conn.execute(
                    "SELECT * FROM notification_preferences WHERE user_id = ?;",
                    (user_id,),
                )
            ).fetchone()
        defaults: dict[str, Any] = {
            "user_id": user_id,
            "chat_completion": True,
            "task_approval": True,
            "task_completion": True,
            "task_failure": True,
            "browser_push": True,
            "desktop_push": True,
            "mobile_push": True,
            "sound_enabled": True,
            "updated_at": "",
        }
        if row is None:
            return defaults
        data = dict(row)
        return {
            "user_id": str(data["user_id"]),
            "chat_completion": bool(data["chat_completion"]),
            "task_approval": bool(data["task_approval"]),
            "task_completion": bool(data["task_completion"]),
            "task_failure": bool(data["task_failure"]),
            "browser_push": bool(data["browser_push"]),
            "desktop_push": bool(data["desktop_push"]),
            "mobile_push": bool(data["mobile_push"]),
            "sound_enabled": bool(data["sound_enabled"]),
            "updated_at": str(data["updated_at"] or ""),
        }

    async def update_notification_preferences(
        self,
        user_id: str,
        updates: dict[str, Any],
    ) -> dict[str, Any]:
        """Persist partial notification preference toggles isolated per user."""
        current = await self.get_notification_preferences(user_id)
        bool_fields = (
            "chat_completion",
            "task_approval",
            "task_completion",
            "task_failure",
            "browser_push",
            "desktop_push",
            "mobile_push",
            "sound_enabled",
        )
        merged = {
            k: bool(updates[k]) if k in updates and updates[k] is not None else current[k]
            for k in bool_fields
        }
        now = utc_now_iso()
        async with self.connect() as conn:
            await conn.execute(
                """
                INSERT INTO notification_preferences (
                    user_id, chat_completion, task_approval, task_completion,
                    task_failure, browser_push, desktop_push, mobile_push,
                    sound_enabled, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    chat_completion = excluded.chat_completion,
                    task_approval = excluded.task_approval,
                    task_completion = excluded.task_completion,
                    task_failure = excluded.task_failure,
                    browser_push = excluded.browser_push,
                    desktop_push = excluded.desktop_push,
                    mobile_push = excluded.mobile_push,
                    sound_enabled = excluded.sound_enabled,
                    updated_at = excluded.updated_at;
                """,
                (
                    user_id,
                    int(merged["chat_completion"]),
                    int(merged["task_approval"]),
                    int(merged["task_completion"]),
                    int(merged["task_failure"]),
                    int(merged["browser_push"]),
                    int(merged["desktop_push"]),
                    int(merged["mobile_push"]),
                    int(merged["sound_enabled"]),
                    now,
                ),
            )
            await conn.commit()
        return await self.get_notification_preferences(user_id)

    async def upsert_notification_device(
        self,
        *,
        user_id: str,
        device_key: str,
        device_name: str = "",
        platform: str = "web",
        push_provider: str = "",
        push_token: str = "",
        push_endpoint: str = "",
        push_auth: str = "",
        push_p256dh: str = "",
        enabled: bool = True,
    ) -> dict[str, Any]:
        """Bind/update a push-capable device to the authenticated user (never shared)."""
        clean_key = device_key.strip()[:160]
        if not clean_key:
            raise ValueError("device_key is required")
        if platform not in {"web", "windows", "linux", "macos", "android", "ios"}:
            raise ValueError(f"Unsupported platform '{platform}'")
        now = utc_now_iso()
        async with self.connect() as conn:
            row = await (
                await conn.execute(
                    "SELECT * FROM notification_devices WHERE user_id = ? AND device_key = ?;",
                    (user_id, clean_key),
                )
            ).fetchone()
            if row is None:
                device_id = str(uuid4())
                await conn.execute(
                    """
                    INSERT INTO notification_devices (
                        id, user_id, device_key, device_name, platform, push_provider,
                        push_token, push_endpoint, push_auth, push_p256dh, enabled,
                        last_seen_at, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        device_id,
                        user_id,
                        clean_key,
                        device_name[:120],
                        platform,
                        push_provider[:32],
                        push_token[:4000],
                        push_endpoint[:1000],
                        push_auth[:400],
                        push_p256dh[:400],
                        1 if enabled else 0,
                        now,
                        now,
                    ),
                )
            else:
                await conn.execute(
                    """
                    UPDATE notification_devices
                    SET device_name = ?, platform = ?, push_provider = ?,
                        push_token = ?, push_endpoint = ?, push_auth = ?,
                        push_p256dh = ?, enabled = ?, last_seen_at = ?
                    WHERE id = ? AND user_id = ?;
                    """,
                    (
                        device_name[:120] or str(row["device_name"]),
                        platform,
                        push_provider[:32] or str(row["push_provider"]),
                        push_token[:4000] or str(row["push_token"]),
                        push_endpoint[:1000] or str(row["push_endpoint"]),
                        push_auth[:400] or str(row["push_auth"]),
                        push_p256dh[:400] or str(row["push_p256dh"]),
                        1 if enabled else 0,
                        now,
                        str(row["id"]),
                        user_id,
                    ),
                )
            await conn.commit()
            saved = await (
                await conn.execute(
                    "SELECT * FROM notification_devices WHERE user_id = ? AND device_key = ?;",
                    (user_id, clean_key),
                )
            ).fetchone()
        assert saved is not None
        return dict(saved)

    async def list_notification_devices(
        self,
        user_id: str,
        *,
        enabled_only: bool = False,
        platform: str | None = None,
    ) -> list[dict[str, Any]]:
        """List push devices owned by user_id only."""
        clauses = ["user_id = ?"]
        params: list[Any] = [user_id]
        if enabled_only:
            clauses.append("enabled = 1")
        if platform:
            clauses.append("platform = ?")
            params.append(platform)
        async with self.connect() as conn:
            rows = await (
                await conn.execute(
                    f"SELECT * FROM notification_devices WHERE {' AND '.join(clauses)} "
                    "ORDER BY last_seen_at DESC;",
                    tuple(params),
                )
            ).fetchall()
            return [dict(r) for r in rows]

    async def delete_notification_device(self, device_id: str, user_id: str) -> bool:
        """Unbind a push device owned by user_id."""
        async with self.connect() as conn:
            cur = await conn.execute(
                "DELETE FROM notification_devices WHERE id = ? AND user_id = ?;",
                (device_id, user_id),
            )
            await conn.commit()
            return cur.rowcount > 0

    async def record_notification_delivery(
        self,
        *,
        notification_id: str,
        user_id: str,
        channel: str,
        device_id: str | None = None,
        status: str = "pending",
        attempts: int = 0,
        last_error: str | None = None,
        next_retry_at: str | None = None,
    ) -> dict[str, Any]:
        """Insert a delivery attempt record for a notification channel/device."""
        delivery_id = str(uuid4())
        now = utc_now_iso()
        async with self.connect() as conn:
            await conn.execute(
                """
                INSERT INTO notification_deliveries (
                    id, notification_id, user_id, device_id, channel, status,
                    attempts, last_error, next_retry_at, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    delivery_id,
                    notification_id,
                    user_id,
                    device_id,
                    channel,
                    status,
                    attempts,
                    last_error[:500] if last_error else None,
                    next_retry_at,
                    now,
                    now,
                ),
            )
            await conn.commit()
        return {
            "id": delivery_id,
            "notification_id": notification_id,
            "user_id": user_id,
            "device_id": device_id,
            "channel": channel,
            "status": status,
            "attempts": attempts,
            "last_error": last_error[:500] if last_error else None,
            "next_retry_at": next_retry_at,
            "created_at": now,
            "updated_at": now,
        }

    async def update_notification_delivery(
        self,
        delivery_id: str,
        *,
        status: str,
        attempts: int | None = None,
        last_error: str | None = None,
        next_retry_at: str | None = None,
    ) -> dict[str, Any] | None:
        """Update delivery outcome/retry state."""
        now = utc_now_iso()
        async with self.connect() as conn:
            row = await (
                await conn.execute(
                    "SELECT * FROM notification_deliveries WHERE id = ?;",
                    (delivery_id,),
                )
            ).fetchone()
            if row is None:
                return None
            data = dict(row)
            await conn.execute(
                """
                UPDATE notification_deliveries
                SET status = ?, attempts = ?, last_error = ?, next_retry_at = ?, updated_at = ?
                WHERE id = ?;
                """,
                (
                    status,
                    attempts if attempts is not None else int(data["attempts"]),
                    last_error[:500] if last_error else data["last_error"],
                    next_retry_at
                    if next_retry_at is not None
                    else (None if status in {"sent", "skipped"} else data["next_retry_at"]),
                    now,
                    delivery_id,
                ),
            )
            await conn.commit()
        return await self.get_notification_delivery(delivery_id)

    async def get_notification_delivery(self, delivery_id: str) -> dict[str, Any] | None:
        """Fetch one delivery record by ID."""
        async with self.connect() as conn:
            row = await (
                await conn.execute(
                    "SELECT * FROM notification_deliveries WHERE id = ?;",
                    (delivery_id,),
                )
            ).fetchone()
            return dict(row) if row else None

    async def list_notification_deliveries(
        self,
        *,
        user_id: str | None = None,
        notification_id: str | None = None,
        status: str | None = None,
        channel: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """List delivery attempts ordered newest-first (filtered by user/notification)."""
        clauses: list[str] = []
        params: list[Any] = []
        if user_id is not None:
            clauses.append("user_id = ?")
            params.append(user_id)
        if notification_id is not None:
            clauses.append("notification_id = ?")
            params.append(notification_id)
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        if channel is not None:
            clauses.append("channel = ?")
            params.append(channel)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(int(limit), 500)))
        async with self.connect() as conn:
            rows = await (
                await conn.execute(
                    f"SELECT * FROM notification_deliveries {where} "
                    "ORDER BY created_at DESC LIMIT ?;",
                    tuple(params),
                )
            ).fetchall()
            return [dict(r) for r in rows]

    async def touch_notification_device(self, device_id: str, user_id: str) -> None:
        """Refresh last_seen_at for a bound notification device."""
        async with self.connect() as conn:
            await conn.execute(
                "UPDATE notification_devices SET last_seen_at = ? WHERE id = ? AND user_id = ?;",
                (utc_now_iso(), device_id, user_id),
            )
            await conn.commit()

    async def get_preference(self, owner_id: str, key: str) -> dict[str, Any] | None:
        """Fetch one active preference by owner and key."""
        async with self.connect() as conn:
            row = await (
                await conn.execute(
                    "SELECT * FROM user_preferences "
                    "WHERE owner_id = ? AND key = ? AND deleted = 0;",
                    (owner_id, key),
                )
            ).fetchone()
            return dict(row) if row else None

    async def set_preference(
        self,
        owner_id: str,
        key: str,
        value_json: str,
        *,
        device_id: str = "server",
    ) -> dict[str, Any]:
        """Create or update an owner preference with optimistic version bump."""
        now = utc_now_iso()
        async with self.connect() as conn:
            await conn.execute(
                """
                INSERT INTO user_preferences (
                    owner_id, key, value_json, device_id, version,
                    created_at, updated_at, deleted
                )
                VALUES (?, ?, ?, ?, 1, ?, ?, 0)
                ON CONFLICT(owner_id, key) DO UPDATE SET
                    value_json = excluded.value_json,
                    device_id = excluded.device_id,
                    version = user_preferences.version + 1,
                    updated_at = excluded.updated_at,
                    deleted = 0;
                """,
                (owner_id, key, value_json, device_id, now, now),
            )
            await conn.commit()
            row = await (
                await conn.execute(
                    "SELECT * FROM user_preferences WHERE owner_id = ? AND key = ?;",
                    (owner_id, key),
                )
            ).fetchone()
            return dict(row)  # type: ignore[arg-type]

    async def delete_preference(self, owner_id: str, key: str) -> bool:
        """Soft-delete an owner preference so deletion can sync across devices."""
        now = utc_now_iso()
        async with self.connect() as conn:
            cur = await conn.execute(
                """
                UPDATE user_preferences
                SET deleted = 1, version = version + 1, updated_at = ?
                WHERE owner_id = ? AND key = ? AND deleted = 0;
                """,
                (now, owner_id, key),
            )
            await conn.commit()
            return cur.rowcount > 0

    async def create_task(
        self,
        *,
        title: str,
        details: str = "",
        status: str = "pending",
        priority: int = 2,
        due_at: str | None = None,
        session_id: str | None = None,
        owner_id: str = "local-owner",
        device_id: str = "server",
        task_id: str | None = None,
    ) -> dict[str, Any]:
        """Persist a user task with stable UUID and sync metadata."""
        tid = task_id or str(uuid4())
        now = utc_now_iso()
        async with self.connect() as conn:
            await conn.execute(
                """
                INSERT INTO tasks (
                    id, owner_id, session_id, title, details, status, priority,
                    due_at, device_id, version, created_at, updated_at, deleted
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, 0);
                """,
                (
                    tid,
                    owner_id,
                    session_id,
                    title,
                    details,
                    status,
                    priority,
                    due_at,
                    device_id,
                    now,
                    now,
                ),
            )
            await conn.commit()
        return await self.get_task(tid)  # type: ignore[return-value]

    async def get_task(self, task_id: str) -> dict[str, Any] | None:
        """Fetch a task by stable ID."""
        async with self.connect() as conn:
            row = await (
                await conn.execute("SELECT * FROM tasks WHERE id = ? AND deleted = 0;", (task_id,))
            ).fetchone()
            return dict(row) if row else None

    async def list_tasks(
        self,
        owner_id: str,
        *,
        status: str | None = None,
        include_completed: bool = True,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        """List active tasks for an owner."""
        clauses = ["owner_id = ?", "deleted = 0"]
        params: list[Any] = [owner_id]
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        if not include_completed:
            clauses.append("status IN ('pending', 'in_progress')")
        params.append(max(1, min(limit, 500)))
        async with self.connect() as conn:
            cursor = await conn.execute(
                f"SELECT * FROM tasks WHERE {' AND '.join(clauses)} "
                "ORDER BY CASE priority WHEN 1 THEN 0 ELSE 1 END, "
                "COALESCE(due_at, '9999') ASC, updated_at DESC LIMIT ?;",
                params,
            )
            return [dict(r) for r in await cursor.fetchall()]

    async def update_task(
        self,
        task_id: str,
        *,
        owner_id: str | None = None,
        title: str | None = None,
        details: str | None = None,
        status: str | None = None,
        priority: int | None = None,
        due_at: str | None = None,
        device_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Update task fields with optimistic version increment."""
        existing = await self.get_task(task_id)
        if existing is None:
            return None
        if owner_id is not None and existing["owner_id"] != owner_id:
            return None
        updates = ["version = version + 1", "updated_at = ?"]
        params: list[Any] = [utc_now_iso()]
        for field, value in (
            ("title", title),
            ("details", details),
            ("status", status),
            ("priority", priority),
            ("due_at", due_at),
            ("device_id", device_id),
        ):
            if value is not None:
                updates.append(f"{field} = ?")
                params.append(value)
        params.append(task_id)
        async with self.connect() as conn:
            await conn.execute(
                f"UPDATE tasks SET {', '.join(updates)} WHERE id = ?;",
                params,
            )
            await conn.commit()
        return await self.get_task(task_id)

    async def delete_task(self, task_id: str, owner_id: str | None = None) -> bool:
        """Soft-delete a task (tombstone syncs to other devices)."""
        now = utc_now_iso()
        async with self.connect() as conn:
            sql = (
                "UPDATE tasks SET deleted = 1, version = version + 1, updated_at = ? "
                "WHERE id = ? AND deleted = 0"
            )
            params: list[Any] = [now, task_id]
            if owner_id is not None:
                sql += " AND owner_id = ?"
                params.append(owner_id)
            cur = await conn.execute(sql + ";", params)
            await conn.commit()
            return cur.rowcount > 0

    async def create_reminder(
        self,
        *,
        text: str,
        remind_at: str,
        task_id: str | None = None,
        owner_id: str = "local-owner",
        device_id: str = "server",
        reminder_id: str | None = None,
    ) -> dict[str, Any]:
        """Create a reminder linked to an optional task."""
        rid = reminder_id or str(uuid4())
        now = utc_now_iso()
        async with self.connect() as conn:
            await conn.execute(
                """
                INSERT INTO reminders (
                    id, owner_id, task_id, text, remind_at, status,
                    device_id, version, created_at, updated_at, deleted
                )
                VALUES (?, ?, ?, ?, ?, 'scheduled', ?, 1, ?, ?, 0);
                """,
                (rid, owner_id, task_id, text, remind_at, device_id, now, now),
            )
            await conn.commit()
        return await self.get_reminder(rid)  # type: ignore[return-value]

    async def get_reminder(self, reminder_id: str) -> dict[str, Any] | None:
        """Fetch a reminder by stable ID."""
        async with self.connect() as conn:
            row = await (
                await conn.execute(
                    "SELECT * FROM reminders WHERE id = ? AND deleted = 0;",
                    (reminder_id,),
                )
            ).fetchone()
            return dict(row) if row else None

    async def list_reminders(
        self,
        owner_id: str,
        *,
        status: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        """List active reminders ordered by due time."""
        clauses = ["owner_id = ?", "deleted = 0"]
        params: list[Any] = [owner_id]
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        params.append(max(1, min(limit, 500)))
        async with self.connect() as conn:
            cursor = await conn.execute(
                f"SELECT * FROM reminders WHERE {' AND '.join(clauses)} "
                "ORDER BY remind_at ASC, updated_at DESC LIMIT ?;",
                params,
            )
            return [dict(r) for r in await cursor.fetchall()]

    async def update_reminder(
        self,
        reminder_id: str,
        *,
        owner_id: str | None = None,
        text: str | None = None,
        remind_at: str | None = None,
        status: str | None = None,
        device_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Update reminder fields with version increment."""
        existing = await self.get_reminder(reminder_id)
        if existing is None:
            return None
        if owner_id is not None and existing["owner_id"] != owner_id:
            return None
        updates = ["version = version + 1", "updated_at = ?"]
        params: list[Any] = [utc_now_iso()]
        for field, value in (
            ("text", text),
            ("remind_at", remind_at),
            ("status", status),
            ("device_id", device_id),
        ):
            if value is not None:
                updates.append(f"{field} = ?")
                params.append(value)
        params.append(reminder_id)
        async with self.connect() as conn:
            await conn.execute(
                f"UPDATE reminders SET {', '.join(updates)} WHERE id = ?;",
                params,
            )
            await conn.commit()
        return await self.get_reminder(reminder_id)

    async def delete_reminder(self, reminder_id: str, owner_id: str | None = None) -> bool:
        """Soft-delete a reminder."""
        now = utc_now_iso()
        async with self.connect() as conn:
            sql = (
                "UPDATE reminders SET deleted = 1, version = version + 1, updated_at = ? "
                "WHERE id = ? AND deleted = 0"
            )
            params: list[Any] = [now, reminder_id]
            if owner_id is not None:
                sql += " AND owner_id = ?"
                params.append(owner_id)
            cur = await conn.execute(sql + ";", params)
            await conn.commit()
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Model-independent central tool registry & execution persistence
    # ------------------------------------------------------------------

    async def upsert_tool_definition(
        self,
        *,
        name: str,
        description: str,
        input_schema: dict[str, Any],
        risk_tier: int,
        source: str = "builtin",
        enabled: bool | None = None,
    ) -> dict[str, Any]:
        """Register or refresh a tool definition in the central registry."""
        now = utc_now_iso()
        async with self.connect() as conn:
            existing = await (
                await conn.execute(
                    "SELECT enabled, version FROM tool_registry WHERE name = ?;",
                    (name,),
                )
            ).fetchone()
            if existing is None:
                await conn.execute(
                    """
                    INSERT INTO tool_registry (
                        name, description, input_schema_json, risk_tier,
                        source, enabled, version, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, 1, ?);
                    """,
                    (
                        name,
                        description,
                        json.dumps(input_schema),
                        risk_tier,
                        source,
                        1 if enabled is None else int(enabled),
                        now,
                    ),
                )
            else:
                new_enabled = int(existing["enabled"]) if enabled is None else int(enabled)
                await conn.execute(
                    """
                    UPDATE tool_registry
                    SET description = ?, input_schema_json = ?, risk_tier = ?,
                        source = ?, enabled = ?, version = version + 1, updated_at = ?
                    WHERE name = ?;
                    """,
                    (
                        description,
                        json.dumps(input_schema),
                        risk_tier,
                        source,
                        new_enabled,
                        now,
                        name,
                    ),
                )
            await conn.commit()
            row = await (
                await conn.execute("SELECT * FROM tool_registry WHERE name = ?;", (name,))
            ).fetchone()
            return dict(row)  # type: ignore[arg-type]

    async def list_tool_definitions(self) -> list[dict[str, Any]]:
        """List all registered tool definitions."""
        async with self.connect() as conn:
            cursor = await conn.execute("SELECT * FROM tool_registry ORDER BY name ASC;")
            return [dict(r) for r in await cursor.fetchall()]

    async def set_registered_tool_enabled(self, name: str, enabled: bool) -> bool:
        """Enable/disable a registered tool persistently."""
        now = utc_now_iso()
        async with self.connect() as conn:
            cur = await conn.execute(
                """
                UPDATE tool_registry
                SET enabled = ?, version = version + 1, updated_at = ?
                WHERE name = ?;
                """,
                (1 if enabled else 0, now, name),
            )
            await conn.commit()
            return cur.rowcount > 0

    async def create_tool_execution(
        self,
        *,
        owner_id: str,
        tool_name: str,
        risk_tier: int,
        args_json: str,
        status: str = "requested",
        session_id: str | None = None,
        task_run_id: str | None = None,
        idempotency_key: str | None = None,
        device_id: str = "server",
        execution_id: str | None = None,
    ) -> dict[str, Any]:
        """Persist a tool execution record (app-controlled execution state)."""
        eid = execution_id or str(uuid4())
        now = utc_now_iso()
        async with self.connect() as conn:
            await conn.execute(
                """
                INSERT INTO tool_executions (
                    id, owner_id, session_id, task_run_id, tool_name, risk_tier,
                    args_json, status, idempotency_key, device_id,
                    created_at, updated_at, version
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1);
                """,
                (
                    eid,
                    owner_id,
                    session_id,
                    task_run_id,
                    tool_name,
                    risk_tier,
                    args_json,
                    status,
                    idempotency_key,
                    device_id,
                    now,
                    now,
                ),
            )
            await conn.commit()
        return await self.get_tool_execution(eid)  # type: ignore[return-value]

    async def get_tool_execution(self, execution_id: str) -> dict[str, Any] | None:
        """Fetch a persisted tool execution by ID."""
        async with self.connect() as conn:
            row = await (
                await conn.execute("SELECT * FROM tool_executions WHERE id = ?;", (execution_id,))
            ).fetchone()
            return dict(row) if row else None

    async def get_tool_execution_by_idempotency(
        self,
        owner_id: str,
        tool_name: str,
        idempotency_key: str,
    ) -> dict[str, Any] | None:
        """Lookup a prior execution for idempotency/deduplication."""
        async with self.connect() as conn:
            row = await (
                await conn.execute(
                    """
                    SELECT * FROM tool_executions
                    WHERE owner_id = ? AND tool_name = ? AND idempotency_key = ?;
                    """,
                    (owner_id, tool_name, idempotency_key),
                )
            ).fetchone()
            return dict(row) if row else None

    async def list_tool_executions(
        self,
        owner_id: str | None = None,
        *,
        session_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """List persisted tool executions newest first."""
        clauses: list[str] = []
        params: list[Any] = []
        if owner_id is not None:
            clauses.append("owner_id = ?")
            params.append(owner_id)
        if session_id is not None:
            clauses.append("session_id = ?")
            params.append(session_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(limit, 500)))
        async with self.connect() as conn:
            cursor = await conn.execute(
                f"SELECT * FROM tool_executions {where} ORDER BY created_at DESC LIMIT ?;",
                params,
            )
            return [dict(r) for r in await cursor.fetchall()]

    async def update_tool_execution(
        self,
        execution_id: str,
        *,
        status: str,
        result_json: str | None = None,
        error: str | None = None,
    ) -> dict[str, Any] | None:
        """Update execution status/result and increment version."""
        now = utc_now_iso()
        async with self.connect() as conn:
            await conn.execute(
                """
                UPDATE tool_executions
                SET status = ?, result_json = COALESCE(?, result_json),
                    error = ?, version = version + 1, updated_at = ?
                WHERE id = ?;
                """,
                (status, result_json, error, now, execution_id),
            )
            await conn.commit()
        return await self.get_tool_execution(execution_id)

    # ------------------------------------------------------------------
    # Embedding contract (model / dim / version) shared across devices
    # ------------------------------------------------------------------

    async def get_embedding_contract(self) -> dict[str, Any] | None:
        """Return the persisted embedding contract, if any."""
        async with self.connect() as conn:
            row = await (
                await conn.execute("SELECT * FROM embedding_contract WHERE id = 1;")
            ).fetchone()
            return dict(row) if row else None

    async def set_embedding_contract(self, model: str, dim: int, version: str) -> dict[str, Any]:
        """Persist (or refresh) the shared embedding contract."""
        now = utc_now_iso()
        async with self.connect() as conn:
            await conn.execute(
                """
                INSERT INTO embedding_contract (id, model, dim, version, updated_at)
                VALUES (1, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    model = excluded.model,
                    dim = excluded.dim,
                    version = excluded.version,
                    updated_at = excluded.updated_at;
                """,
                (model, dim, version, now),
            )
            await conn.commit()
        return await self.get_embedding_contract()  # type: ignore[return-value]

    async def get_tool_permissions(self, owner_id: str) -> dict[str, str]:
        """Return explicit tool_name -> mode overrides for one owner."""
        async with self.connect() as conn:
            rows = await (
                await conn.execute(
                    "SELECT tool_name, mode FROM tool_permissions WHERE owner_id = ?;",
                    (owner_id,),
                )
            ).fetchall()
            return {str(r[0]): str(r[1]) for r in rows}

    async def set_tool_permission(self, owner_id: str, tool_name: str, mode: str) -> None:
        """Persist an explicit per-user tool permission override."""
        now = utc_now_iso()
        async with self.connect() as conn:
            await conn.execute(
                """
                INSERT INTO tool_permissions (owner_id, tool_name, mode, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(owner_id, tool_name) DO UPDATE SET
                    mode = excluded.mode,
                    updated_at = excluded.updated_at;
                """,
                (owner_id, tool_name, mode, now),
            )
            await conn.commit()

    async def delete_tool_permission(self, owner_id: str, tool_name: str) -> None:
        """Remove an explicit per-tool override so category/default applies."""
        async with self.connect() as conn:
            await conn.execute(
                "DELETE FROM tool_permissions WHERE owner_id = ? AND tool_name = ?;",
                (owner_id, tool_name),
            )
            await conn.commit()

    async def get_category_permissions(self, owner_id: str) -> dict[str, str]:
        """Return category -> default mode mappings for one owner."""
        async with self.connect() as conn:
            rows = await (
                await conn.execute(
                    "SELECT category, mode FROM category_permissions WHERE owner_id = ?;",
                    (owner_id,),
                )
            ).fetchall()
            return {str(r[0]): str(r[1]) for r in rows}

    async def set_category_permission(self, owner_id: str, category: str, mode: str) -> None:
        """Persist a category-level default (does not touch individual tool overrides)."""
        now = utc_now_iso()
        async with self.connect() as conn:
            await conn.execute(
                """
                INSERT INTO category_permissions (owner_id, category, mode, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(owner_id, category) DO UPDATE SET
                    mode = excluded.mode,
                    updated_at = excluded.updated_at;
                """,
                (owner_id, category, mode, now),
            )
            await conn.commit()

    async def reset_user_permissions(self, owner_id: str) -> None:
        """Clear all explicit tool and category overrides for one owner."""
        async with self.connect() as conn:
            await conn.execute("DELETE FROM tool_permissions WHERE owner_id = ?;", (owner_id,))
            await conn.execute(
                "DELETE FROM category_permissions WHERE owner_id = ?;", (owner_id,)
            )
            await conn.commit()

    async def get_user_tools_disabled(self, owner_id: str) -> bool:
        """Check whether this user disabled all tool execution."""
        async with self.connect() as conn:
            row = await (
                await conn.execute(
                    "SELECT tools_disabled FROM user_tool_controls WHERE owner_id = ?;",
                    (owner_id,),
                )
            ).fetchone()
            return bool(row[0]) if row else False

    async def set_user_tools_disabled(self, owner_id: str, disabled: bool) -> None:
        """Toggle master tool execution disable switch for one owner."""
        now = utc_now_iso()
        async with self.connect() as conn:
            await conn.execute(
                """
                INSERT INTO user_tool_controls (owner_id, tools_disabled, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(owner_id) DO UPDATE SET
                    tools_disabled = excluded.tools_disabled,
                    updated_at = excluded.updated_at;
                """,
                (owner_id, 1 if disabled else 0, now),
            )
            await conn.commit()

    async def log_permission_change(
        self,
        *,
        owner_id: str,
        action: str,
        target: str,
        old_mode: str | None = None,
        new_mode: str | None = None,
    ) -> str:
        """Record a permission configuration change in permission_audit_log."""
        entry_id = str(uuid4())
        now = utc_now_iso()
        async with self.connect() as conn:
            await conn.execute(
                """
                INSERT INTO permission_audit_log (
                    id, owner_id, action, target, old_mode, new_mode, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?);
                """,
                (entry_id, owner_id, action, target, old_mode, new_mode, now),
            )
            await conn.commit()
        return entry_id

    async def list_permission_audit_log(
        self,
        owner_id: str,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """List recent permission changes for one owner."""
        async with self.connect() as conn:
            rows = await (
                await conn.execute(
                    """
                    SELECT id, owner_id, action, target, old_mode, new_mode, created_at
                    FROM permission_audit_log
                    WHERE owner_id = ?
                    ORDER BY created_at DESC
                    LIMIT ?;
                    """,
                    (owner_id, limit),
                )
            ).fetchall()
            return [dict(r) for r in rows]

    async def get_last_tool_execution_times(self, owner_id: str) -> dict[str, str]:
        """Return tool_name -> most recent execution timestamp scoped to owner sessions."""
        async with self.connect() as conn:
            rows = await (
                await conn.execute(
                    """
                    SELECT a.tool_name, MAX(a.created_at) AS last_used
                    FROM tool_audit_log a
                    JOIN task_runs t ON t.id = a.task_run_id
                    JOIN sessions s ON s.id = t.session_id
                    WHERE s.owner_id = ?
                    GROUP BY a.tool_name;
                    """,
                    (owner_id,),
                )
            ).fetchall()
            return {str(r[0]): str(r[1]) for r in rows if r[1]}

    async def list_preferences(self, owner_id: str) -> list[dict[str, Any]]:
        """List active key/value preferences for an owner."""
        async with self.connect() as conn:
            cursor = await conn.execute(
                "SELECT * FROM user_preferences WHERE owner_id = ? AND deleted = 0 "
                "ORDER BY key ASC;",
                (owner_id,),
            )
            return [dict(r) for r in await cursor.fetchall()]
