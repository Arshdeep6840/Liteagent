"""Incremental, offline-first cross-device sync engine.

Canonical entities share stable client-generated IDs, timestamps, and monotonic
versions across all devices. The Hub is the durable relay/authority; conflicts
are resolved deterministically with last-write-wins ordered by
``(updated_at, version, device_id)`` and surfaced as ``conflict_server_wins``
or ``conflict_client_wins`` so clients can reconcile local state.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from liteagent.config import Settings
from liteagent.db import Database, utc_now_iso

SYNC_ENTITY_TYPES = (
    "conversation",
    "message",
    "memory",
    "task",
    "reminder",
    "preference",
    "document",
)

_MESSAGE_ROLES = {"system", "user", "assistant", "tool"}
_TASK_STATUSES = {"pending", "in_progress", "completed", "cancelled"}
_REMINDER_STATUSES = {"scheduled", "fired", "dismissed", "cancelled"}
_MEMORY_CATEGORIES = {"preference", "profile", "project", "constraint", "fact", "workflow"}


def _as_bool(value: Any) -> bool:
    return bool(value)


def _parse_ts(value: Any) -> str:
    """Validate and normalize ISO timestamps to canonical UTC for safe string ordering."""
    if value is None:
        return utc_now_iso()
    text = str(value).strip()
    if not text:
        return utc_now_iso()
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return utc_now_iso()
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).isoformat()


def normalize_since(since: str | None) -> str | None:
    """Parse a sync cursor; returns None for initial full sync."""
    if since is None or since.strip() == "":
        return None
    text = since.strip()
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("'since' must be an ISO-8601 timestamp.") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).isoformat()


def _record_meta(row: dict[str, Any], *, time_field: str = "updated_at") -> dict[str, Any]:
    return {
        "version": int(row.get("version") or 1),
        "device_id": str(row.get("device_id") or "server"),
        "created_at": str(row.get("created_at") or ""),
        "updated_at": str(row.get(time_field) or row.get("created_at") or ""),
        "deleted": bool(row.get("deleted") or 0),
    }


def conversation_canonical(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "title": str(row["title"]),
        "active_model": str(row["active_model"]),
        **_record_meta(row),
    }


def message_canonical(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row.get("client_id") or f"msg-{row['id']}"),
        "conversation_id": str(row["session_id"]),
        "role": str(row["role"]),
        "content": str(row["content"]),
        "created_at": str(row["created_at"]),
        "device_id": str(row.get("device_id") or "server"),
        "token_count": int(row.get("token_count") or 0),
        "version": int(row.get("version") or 1),
        "updated_at": str(row.get("updated_at") or row["created_at"]),
        "deleted": bool(row.get("deleted") or 0),
    }


def task_canonical(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "conversation_id": row.get("session_id"),
        "title": str(row["title"]),
        "details": str(row.get("details") or ""),
        "status": str(row.get("status") or "pending"),
        "priority": int(row.get("priority") or 2),
        "due_at": row.get("due_at"),
        **_record_meta(row),
    }


def reminder_canonical(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "task_id": row.get("task_id"),
        "text": str(row["text"]),
        "remind_at": str(row["remind_at"]),
        "status": str(row.get("status") or "scheduled"),
        **_record_meta(row),
    }


def memory_canonical(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row.get("sync_id") or f"memory-{row['id']}"),
        "category": str(row["category"]),
        "content": str(row["content"]),
        "pinned": bool(row.get("pinned") or 0),
        "confidence": float(row.get("confidence") or 1.0),
        "is_active": bool(row.get("is_active", 1)),
        "source_conversation_id": row.get("source_session_id"),
        **_record_meta(row),
    }


def preference_canonical(row: dict[str, Any]) -> dict[str, Any]:
    try:
        value = json.loads(row.get("value_json") or "null")
    except ValueError:
        value = row.get("value_json")
    return {
        "id": str(row["key"]),
        "key": str(row["key"]),
        "value": value,
        **_record_meta(row),
    }


def document_canonical(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "source_path": str(row["source_path"]),
        "content_hash": str(row["content_hash"]),
        "chunk_count": int(row.get("chunk_count") or 0),
        "status": str(row.get("status") or "ready"),
        "indexed_at": str(row.get("indexed_at") or ""),
        "embedding_model": str(row.get("embedding_model") or ""),
        "embedding_dim": int(row.get("embedding_dim") or 0),
        "embedding_version": str(row.get("embedding_version") or ""),
        **_record_meta(row),
    }


class SyncService:
    """Pull incremental changes and push offline device mutations with idempotency."""

    def __init__(self, db: Database, settings: Settings) -> None:
        self.db = db
        self.settings = settings

    # ------------------------------------------------------------------
    # Pull
    # ------------------------------------------------------------------

    async def pull(
        self,
        *,
        owner_id: str,
        since: str | None = None,
        device_id: str = "",
        entity_types: list[str] | None = None,
        include_chunks: bool = True,
        limit: int = 500,
    ) -> dict[str, Any]:
        """Return canonical changes newer than ``since`` plus a monotonic cursor."""
        since_norm = normalize_since(since)
        requested = set(entity_types or SYNC_ENTITY_TYPES)
        unknown = requested - set(SYNC_ENTITY_TYPES)
        if unknown:
            raise ValueError(f"Unknown sync entity type(s): {sorted(unknown)}")

        changes: list[dict[str, Any]] = []
        async with self.db.connect() as conn:
            if "conversation" in requested:
                rows = await self._select(
                    conn,
                    "SELECT * FROM sessions WHERE owner_id = ? AND deleted = 0"
                    + (" AND updated_at > ?" if since_norm else "")
                    + " ORDER BY updated_at ASC;",
                    (owner_id, since_norm) if since_norm else (owner_id,),
                )
                for row in rows:
                    changes.append(
                        self._change("conversation", conversation_canonical(dict(row)), row)
                    )
                tombs = await self._tombstones(conn, owner_id, "conversation", since_norm)
                changes.extend(tombs)

            if "message" in requested:
                base_sql = (
                    "SELECT m.* FROM messages m JOIN sessions s ON s.id = m.session_id "
                    "WHERE s.owner_id = ? AND m.deleted = 0"
                )
                params: list[Any] = [owner_id]
                if since_norm:
                    base_sql += " AND m.updated_at > ?"
                    params.append(since_norm)
                base_sql += " ORDER BY m.updated_at ASC;"
                rows = await self._select(conn, base_sql, tuple(params))
                for row in rows:
                    changes.append(self._change("message", message_canonical(dict(row)), row))

            if "task" in requested:
                sql = "SELECT * FROM tasks WHERE owner_id = ?"
                params = [owner_id]
                if since_norm:
                    sql += " AND updated_at > ?"
                    params.append(since_norm)
                sql += " ORDER BY updated_at ASC;"
                rows = await self._select(conn, sql, tuple(params))
                for row in rows:
                    changes.append(
                        self._change(
                            "task", task_canonical(dict(row)), row, deleted=bool(row["deleted"])
                        )
                    )

            if "reminder" in requested:
                sql = "SELECT * FROM reminders WHERE owner_id = ?"
                params = [owner_id]
                if since_norm:
                    sql += " AND updated_at > ?"
                    params.append(since_norm)
                sql += " ORDER BY updated_at ASC;"
                rows = await self._select(conn, sql, tuple(params))
                for row in rows:
                    changes.append(
                        self._change(
                            "reminder",
                            reminder_canonical(dict(row)),
                            row,
                            deleted=bool(row["deleted"]),
                        )
                    )

            if "preference" in requested:
                sql = "SELECT * FROM user_preferences WHERE owner_id = ?"
                params = [owner_id]
                if since_norm:
                    sql += " AND updated_at > ?"
                    params.append(since_norm)
                sql += " ORDER BY updated_at ASC;"
                rows = await self._select(conn, sql, tuple(params))
                for row in rows:
                    changes.append(
                        self._change(
                            "preference",
                            preference_canonical(dict(row)),
                            row,
                            deleted=bool(row["deleted"]),
                        )
                    )

            if "memory" in requested:
                sql = "SELECT * FROM user_memories WHERE owner_id = ? AND deleted = 0"
                params = [owner_id]
                if since_norm:
                    sql += " AND updated_at > ?"
                    params.append(since_norm)
                sql += " ORDER BY updated_at ASC;"
                rows = await self._select(conn, sql, tuple(params))
                for row in rows:
                    changes.append(self._change("memory", memory_canonical(dict(row)), row))
                tombs = await self._tombstones(conn, owner_id, "memory", since_norm)
                changes.extend(tombs)

            if "document" in requested:
                sql = "SELECT * FROM documents WHERE owner_id = ? AND deleted = 0"
                params = [owner_id]
                if since_norm:
                    sql += " AND updated_at > ?"
                    params.append(since_norm)
                sql += " ORDER BY updated_at ASC;"
                rows = await self._select(conn, sql, tuple(params))
                for row in rows:
                    data = document_canonical(dict(row))
                    if include_chunks:
                        chunk_rows = await self._select(
                            conn,
                            "SELECT * FROM document_chunks WHERE document_id = ? "
                            "ORDER BY chunk_index ASC;",
                            (str(row["id"]),),
                        )
                        data["chunks"] = [
                            {
                                "chunk_index": int(c["chunk_index"]),
                                "text": str(c["text"]),
                                "metadata": json.loads(c["metadata_json"] or "{}"),
                            }
                            for c in chunk_rows
                        ]
                    changes.append(self._change("document", data, row))
                tombstones = await self._tombstones(conn, owner_id, "document", since_norm)
                changes.extend(tombstones)

        changes.sort(key=lambda item: (item["updated_at"], item["entity_type"], item["id"]))
        truncated = len(changes) > limit
        if truncated:
            changes = changes[:limit]
        server_time = utc_now_iso()
        next_cursor = changes[-1]["updated_at"] if truncated and changes else server_time
        if device_id:
            async with self.db.connect() as conn:
                await conn.execute(
                    """
                    INSERT INTO sync_cursors (owner_id, device_id, last_sync_at, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(owner_id, device_id) DO UPDATE SET
                        last_sync_at = excluded.last_sync_at,
                        updated_at = excluded.updated_at;
                    """,
                    (owner_id, device_id, next_cursor, server_time),
                )
                await conn.commit()
        return {
            "changes": changes,
            "next_cursor": next_cursor,
            "server_time": server_time,
            "has_more": truncated,
            "count": len(changes),
        }

    async def _select(self, conn: Any, sql: str, params: tuple[Any, ...]) -> list[Any]:
        cursor = await conn.execute(sql, params)
        return list(await cursor.fetchall())

    async def _tombstones(
        self,
        conn: Any,
        owner_id: str,
        entity_type: str,
        since: str | None,
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM sync_tombstones WHERE owner_id = ? AND entity_type = ?"
        params: list[Any] = [owner_id, entity_type]
        if since:
            sql += " AND deleted_at > ?"
            params.append(since)
        rows = await self._select(conn, sql + ";", tuple(params))
        out: list[dict[str, Any]] = []
        for row in rows:
            out.append(
                {
                    "entity_type": entity_type,
                    "id": str(row["entity_id"]),
                    "data": {
                        "id": str(row["entity_id"]),
                        "version": int(row["version"]),
                        "device_id": str(row["device_id"]),
                        "updated_at": str(row["deleted_at"]),
                        "deleted_at": str(row["deleted_at"]),
                        "deleted": True,
                    },
                    "updated_at": str(row["deleted_at"]),
                    "deleted": True,
                }
            )
        return out

    @staticmethod
    def _change(
        entity_type: str,
        data: dict[str, Any],
        row: Any,
        *,
        deleted: bool = False,
    ) -> dict[str, Any]:
        updated = str(data.get("updated_at") or data.get("created_at") or "")
        return {
            "entity_type": entity_type,
            "id": str(data["id"]),
            "data": data,
            "updated_at": updated,
            "deleted": deleted,
        }

    # ------------------------------------------------------------------
    # Push
    # ------------------------------------------------------------------

    async def push(
        self,
        *,
        owner_id: str,
        device_id: str,
        changes: list[dict[str, Any]],
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Apply offline changes idempotently with deterministic conflict resolution."""
        if idempotency_key:
            cached = await self._get_idempotent(owner_id, device_id, idempotency_key)
            if cached is not None:
                return {**cached, "duplicate": True}

        results: list[dict[str, Any]] = []
        for raw_change in changes:
            try:
                result = await self._apply_change(
                    owner_id=owner_id, device_id=device_id, change=raw_change
                )
            except Exception as exc:  # noqa: BLE001 - one bad change must not abort batch
                result = {
                    "entity_type": str(raw_change.get("entity_type", "")),
                    "id": str((raw_change.get("data") or {}).get("id", "")),
                    "status": "rejected",
                    "error": str(exc)[:500],
                    "version": None,
                    "record": None,
                }
            results.append(result)

        server_time = utc_now_iso()
        response = {
            "results": results,
            "server_time": server_time,
            "applied": sum(1 for r in results if r["status"].startswith("applied")),
            "duplicates": sum(1 for r in results if r["status"] == "duplicate"),
            "conflicts": sum(1 for r in results if str(r["status"]).startswith("conflict_")),
            "rejected": sum(1 for r in results if r["status"] == "rejected"),
            "duplicate": False,
        }
        if idempotency_key:
            await self._store_idempotent(owner_id, device_id, idempotency_key, response)
        return response

    async def _get_idempotent(
        self, owner_id: str, device_id: str, key: str
    ) -> dict[str, Any] | None:
        async with self.db.connect() as conn:
            row = await (
                await conn.execute(
                    """
                    SELECT response_json FROM sync_idempotency
                    WHERE owner_id = ? AND device_id = ? AND request_key = ?;
                    """,
                    (owner_id, device_id, key),
                )
            ).fetchone()
            if row is None:
                return None
            try:
                return dict(json.loads(row["response_json"]))
            except ValueError:
                return None

    async def _store_idempotent(
        self,
        owner_id: str,
        device_id: str,
        key: str,
        response: dict[str, Any],
    ) -> None:
        async with self.db.connect() as conn:
            await conn.execute(
                """
                INSERT OR REPLACE INTO sync_idempotency (
                    owner_id, device_id, request_key, response_json, created_at
                )
                VALUES (?, ?, ?, ?, ?);
                """,
                (owner_id, device_id, key, json.dumps(response), utc_now_iso()),
            )
            await conn.commit()

    async def _apply_change(
        self,
        *,
        owner_id: str,
        device_id: str,
        change: dict[str, Any],
    ) -> dict[str, Any]:
        entity_type = str(change.get("entity_type") or "")
        data = change.get("data")
        if entity_type not in SYNC_ENTITY_TYPES:
            return self._result(entity_type, "", "rejected", error="Unknown entity_type.")
        if not isinstance(data, dict):
            return self._result(entity_type, "", "rejected", error="Change data must be an object.")
        if entity_type == "preference":
            ident = str(data.get("key") or data.get("id") or "").strip()
        else:
            ident = str(data.get("id") or "").strip()
        if not ident:
            return self._result(entity_type, "", "rejected", error="Missing stable entity id.")

        handlers = {
            "conversation": self._apply_conversation,
            "message": self._apply_message,
            "memory": self._apply_memory,
            "task": self._apply_task,
            "reminder": self._apply_reminder,
            "preference": self._apply_preference,
            "document": self._apply_document,
        }
        result = await handlers[entity_type](
            owner_id=owner_id,
            device_id=device_id,
            ident=ident,
            data=data,
            change_deleted=bool(change.get("deleted", data.get("deleted", False))),
        )
        return result

    @staticmethod
    async def _blocking_tombstone(
        conn: Any,
        *,
        entity_type: str,
        entity_id: str,
        owner_id: str,
        incoming_ts: str,
        incoming_version: int,
    ) -> Any | None:
        """Return a tombstone that should win over a stale recreate/update, else None."""
        row = await (
            await conn.execute(
                """
                SELECT * FROM sync_tombstones
                WHERE entity_type = ? AND entity_id = ? AND owner_id = ?;
                """,
                (entity_type, entity_id, owner_id),
            )
        ).fetchone()
        if row is None:
            return None
        tomb_key = (str(row["deleted_at"]), int(row["version"]))
        incoming_key = (incoming_ts, int(incoming_version))
        if incoming_key > tomb_key:
            return None
        return row

    @staticmethod
    def _result(
        entity_type: str,
        ident: str,
        status: str,
        *,
        version: int | None = None,
        record: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> dict[str, Any]:
        return {
            "entity_type": entity_type,
            "id": ident,
            "status": status,
            "version": version,
            "record": record,
            "error": error,
        }

    @staticmethod
    def _lww_accept(
        existing: dict[str, Any],
        incoming_ts: str,
        incoming_version: int,
        incoming_device: str,
    ) -> str:
        """Return 'accept', 'server_wins', or 'duplicate' using deterministic LWW.

        Ordering tuple is ``(updated_at, version, device_id)`` so concurrent writes
        converge identically on every device even with identical timestamps.
        """
        existing_ts = str(existing.get("updated_at") or existing.get("created_at") or "")
        existing_key = (
            existing_ts,
            int(existing.get("version") or 1),
            str(existing.get("device_id") or ""),
        )
        incoming_key = (incoming_ts, int(incoming_version), str(incoming_device))
        if incoming_key == existing_key:
            return "duplicate"
        if incoming_key > existing_key:
            return "accept"
        return "server_wins"

    async def _apply_conversation(
        self,
        *,
        owner_id: str,
        device_id: str,
        ident: str,
        data: dict[str, Any],
        change_deleted: bool,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        between = _parse_ts(data.get("updated_at") or data.get("created_at") or now)
        created = _parse_ts(data.get("created_at") or now)
        incoming_ver = max(1, int(data.get("version") or 1))
        incoming_device = str(data.get("device_id") or device_id or "device")
        async with self.db.connect() as conn:
            row = await (
                await conn.execute("SELECT * FROM sessions WHERE id = ?;", (ident,))
            ).fetchone()
            if row is not None and str(row["owner_id"]) != owner_id:
                return self._result("conversation", ident, "rejected", error="Ownership mismatch.")
            if row is None:
                if change_deleted:
                    return self._result(
                        "conversation", ident, "applied", version=incoming_ver, record=None
                    )
                tomb = await self._blocking_tombstone(
                    conn,
                    entity_type="conversation",
                    entity_id=ident,
                    owner_id=owner_id,
                    incoming_ts=between,
                    incoming_version=incoming_ver,
                )
                if tomb is not None:
                    return self._result(
                        "conversation",
                        ident,
                        "conflict_server_wins",
                        version=int(tomb["version"]),
                        record={
                            "id": ident,
                            "version": int(tomb["version"]),
                            "device_id": str(tomb["device_id"]),
                            "updated_at": str(tomb["deleted_at"]),
                            "deleted": True,
                        },
                    )
                await conn.execute(
                    """
                    INSERT INTO sessions (
                        id, title, active_model, owner_id, created_at, updated_at,
                        version, device_id, deleted
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0);
                    """,
                    (
                        ident,
                        str(data.get("title") or "Synced Conversation")[:200],
                        str(data.get("active_model") or self.settings.model)[:120],
                        owner_id,
                        created,
                        between,
                        incoming_ver,
                        incoming_device,
                    ),
                )
                await conn.commit()
                record = await self._get_canonical_conversation(conn, ident)
                return self._result(
                    "conversation", ident, "applied", version=incoming_ver, record=record
                )

            if change_deleted:
                was_deleted = bool(row["deleted"])
                if was_deleted:
                    return self._result(
                        "conversation", ident, "duplicate", version=int(row["version"])
                    )
                new_version = max(int(row["version"]) + 1, incoming_ver)
                await conn.execute("DELETE FROM sessions WHERE id = ?;", (ident,))
                await conn.execute(
                    """
                    INSERT INTO sync_tombstones (
                        entity_type, entity_id, owner_id, version, device_id, deleted_at
                    )
                    VALUES ('conversation', ?, ?, ?, ?, ?)
                    ON CONFLICT(entity_type, entity_id) DO UPDATE SET
                        version = excluded.version,
                        device_id = excluded.device_id,
                        deleted_at = excluded.deleted_at;
                    """,
                    (ident, owner_id, new_version, incoming_device, now),
                )
                await conn.commit()
                tomb = {"id": ident, "version": new_version, "deleted": True, "updated_at": now}
                return self._result(
                    "conversation", ident, "applied", version=new_version, record=tomb
                )

            existing = dict(row)
            decision = self._lww_accept(existing, between, incoming_ver, incoming_device)
            if decision != "accept":
                if decision == "duplicate":
                    return self._result(
                        "conversation",
                        ident,
                        "duplicate",
                        version=int(existing["version"]),
                        record=conversation_canonical(existing),
                    )
                return self._result(
                    "conversation",
                    ident,
                    "conflict_server_wins",
                    version=int(existing["version"]),
                    record=conversation_canonical(existing),
                )
            new_version = max(int(existing["version"]) + 1, incoming_ver)
            await conn.execute(
                """
                UPDATE sessions
                SET title = ?, active_model = ?, updated_at = ?, version = ?,
                    device_id = ?, deleted = 0
                WHERE id = ?;
                """,
                (
                    str(data.get("title") or existing["title"])[:200],
                    str(data.get("active_model") or existing["active_model"])[:120],
                    between,
                    new_version,
                    incoming_device,
                    ident,
                ),
            )
            await conn.commit()
            record = await self._get_canonical_conversation(conn, ident)
            return self._result(
                "conversation", ident, "applied", version=new_version, record=record
            )

    async def _get_canonical_conversation(self, conn: Any, ident: str) -> dict[str, Any] | None:
        row = await (
            await conn.execute("SELECT * FROM sessions WHERE id = ?;", (ident,))
        ).fetchone()
        return conversation_canonical(dict(row)) if row else None

    async def _apply_message(
        self,
        *,
        owner_id: str,
        device_id: str,
        ident: str,
        data: dict[str, Any],
        change_deleted: bool,
    ) -> dict[str, Any]:
        conversation_id = str(data.get("conversation_id") or data.get("session_id") or "")
        role = str(data.get("role") or "user")
        content = str(data.get("content") or "")
        if not conversation_id:
            return self._result("message", ident, "rejected", error="Missing conversation_id.")
        if role not in _MESSAGE_ROLES:
            return self._result("message", ident, "rejected", error=f"Invalid role '{role}'.")
        if len(content) > 100_000:
            return self._result("message", ident, "rejected", error="Message content too long.")
        now = utc_now_iso()
        created = _parse_ts(data.get("created_at") or now)
        updated = _parse_ts(data.get("updated_at") or created)
        incoming_ver = max(1, int(data.get("version") or 1))
        incoming_device = str(data.get("device_id") or device_id or "device")

        async with self.db.connect() as conn:
            existing = await (
                await conn.execute("SELECT * FROM messages WHERE client_id = ?;", (ident,))
            ).fetchone()
            if existing is not None:
                msg_row = dict(existing)
                session_row = await (
                    await conn.execute(
                        "SELECT owner_id FROM sessions WHERE id = ?;",
                        (msg_row["session_id"],),
                    )
                ).fetchone()
                if session_row is None or str(session_row["owner_id"]) != owner_id:
                    return self._result("message", ident, "rejected", error="Ownership mismatch.")
                # Messages are append-only and keyed by stable client id: duplicates are no-ops.
                return self._result(
                    "message",
                    ident,
                    "duplicate",
                    version=int(msg_row.get("version") or 1),
                    record=message_canonical(msg_row),
                )

            session = await (
                await conn.execute("SELECT * FROM sessions WHERE id = ?;", (conversation_id,))
            ).fetchone()
            if session is not None and str(session["owner_id"]) != owner_id:
                return self._result(
                    "message", ident, "rejected", error="Conversation ownership mismatch."
                )
            if session is None:
                await conn.execute(
                    """
                    INSERT INTO sessions (
                        id, title, active_model, owner_id, created_at, updated_at,
                        version, device_id, deleted
                    )
                    VALUES (?, ?, ?, ?, ?, ?, 1, ?, 0);
                    """,
                    (
                        conversation_id,
                        str(data.get("conversation_title") or "Synced Conversation")[:200],
                        str(data.get("model") or self.settings.model)[:120],
                        owner_id,
                        created,
                        updated,
                        incoming_device,
                    ),
                )
            await conn.execute(
                """
                INSERT INTO messages (
                    session_id, role, content, token_count, created_at,
                    client_id, device_id, version, updated_at, deleted
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    conversation_id,
                    role,
                    content,
                    int(data.get("token_count") or max(1, len(content) // 4)),
                    created,
                    ident,
                    incoming_device,
                    incoming_ver,
                    updated,
                    1 if change_deleted else 0,
                ),
            )
            await conn.execute(
                "UPDATE sessions SET updated_at = ?, version = version + 1 "
                "WHERE id = ? AND updated_at <= ?;",
                (updated, conversation_id, updated),
            )
            await conn.commit()
            inserted = await (
                await conn.execute("SELECT * FROM messages WHERE client_id = ?;", (ident,))
            ).fetchone()
            record = message_canonical(dict(inserted)) if inserted else None
            return self._result("message", ident, "applied", version=incoming_ver, record=record)

    async def _apply_task(
        self,
        *,
        owner_id: str,
        device_id: str,
        ident: str,
        data: dict[str, Any],
        change_deleted: bool,
    ) -> dict[str, Any]:
        status = str(data.get("status") or "pending")
        if status not in _TASK_STATUSES:
            return self._result("task", ident, "rejected", error=f"Invalid task status '{status}'.")
        now = utc_now_iso()
        created = _parse_ts(data.get("created_at") or now)
        updated = _parse_ts(data.get("updated_at") or created)
        incoming_ver = max(1, int(data.get("version") or 1))
        incoming_device = str(data.get("device_id") or device_id or "device")
        async with self.db.connect() as conn:
            row = await (
                await conn.execute("SELECT * FROM tasks WHERE id = ?;", (ident,))
            ).fetchone()
            if row is not None and str(row["owner_id"]) != owner_id:
                return self._result("task", ident, "rejected", error="Ownership mismatch.")
            if row is not None:
                existing = dict(row)
                decision = self._lww_accept(existing, updated, incoming_ver, incoming_device)
                if decision != "accept":
                    if decision == "duplicate":
                        return self._result(
                            "task",
                            ident,
                            "duplicate",
                            version=int(existing["version"]),
                            record=task_canonical(existing),
                        )
                    return self._result(
                        "task",
                        ident,
                        "conflict_server_wins",
                        version=int(existing["version"]),
                        record=task_canonical(existing),
                    )
                new_version = max(int(existing["version"]) + 1, incoming_ver)
                await conn.execute(
                    """
                    UPDATE tasks
                    SET title = ?, details = ?, status = ?, priority = ?, due_at = ?,
                        session_id = COALESCE(?, session_id), updated_at = ?,
                        version = ?, device_id = ?, deleted = ?
                    WHERE id = ?;
                    """,
                    (
                        str(data.get("title") or existing["title"])[:240],
                        str(data.get("details") or existing.get("details") or "")[:4000],
                        status,
                        int(data.get("priority") or existing.get("priority") or 2),
                        data.get("due_at", existing.get("due_at")),
                        data.get("conversation_id"),
                        updated,
                        new_version,
                        incoming_device,
                        1 if change_deleted else 0,
                        ident,
                    ),
                )
                await conn.commit()
                new_row = await (
                    await conn.execute("SELECT * FROM tasks WHERE id = ?;", (ident,))
                ).fetchone()
                return self._result(
                    "task",
                    ident,
                    "applied",
                    version=new_version,
                    record=task_canonical(dict(new_row)) if new_row else None,
                )

            await conn.execute(
                """
                INSERT INTO tasks (
                    id, owner_id, session_id, title, details, status, priority,
                    due_at, device_id, version, created_at, updated_at, deleted
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    ident,
                    owner_id,
                    data.get("conversation_id"),
                    str(data.get("title") or "Untitled task")[:240],
                    str(data.get("details") or "")[:4000],
                    status,
                    int(data.get("priority") or 2),
                    data.get("due_at"),
                    incoming_device,
                    incoming_ver,
                    created,
                    updated,
                    1 if change_deleted else 0,
                ),
            )
            await conn.commit()
            new_row = await (
                await conn.execute("SELECT * FROM tasks WHERE id = ?;", (ident,))
            ).fetchone()
            return self._result(
                "task",
                ident,
                "applied",
                version=incoming_ver,
                record=task_canonical(dict(new_row)) if new_row else None,
            )

    async def _apply_reminder(
        self,
        *,
        owner_id: str,
        device_id: str,
        ident: str,
        data: dict[str, Any],
        change_deleted: bool,
    ) -> dict[str, Any]:
        status = str(data.get("status") or "scheduled")
        if status not in _REMINDER_STATUSES:
            return self._result(
                "reminder", ident, "rejected", error=f"Invalid reminder status '{status}'."
            )
        if not str(data.get("text") or "").strip() or not str(data.get("remind_at") or "").strip():
            return self._result("reminder", ident, "rejected", error="text and remind_at required.")
        now = utc_now_iso()
        created = _parse_ts(data.get("created_at") or now)
        updated = _parse_ts(data.get("updated_at") or created)
        incoming_ver = max(1, int(data.get("version") or 1))
        incoming_device = str(data.get("device_id") or device_id or "device")
        async with self.db.connect() as conn:
            row = await (
                await conn.execute("SELECT * FROM reminders WHERE id = ?;", (ident,))
            ).fetchone()
            if row is not None and str(row["owner_id"]) != owner_id:
                return self._result("reminder", ident, "rejected", error="Ownership mismatch.")
            if row is not None:
                existing = dict(row)
                decision = self._lww_accept(existing, updated, incoming_ver, incoming_device)
                if decision != "accept":
                    if decision == "duplicate":
                        return self._result(
                            "reminder",
                            ident,
                            "duplicate",
                            version=int(existing["version"]),
                            record=reminder_canonical(existing),
                        )
                    return self._result(
                        "reminder",
                        ident,
                        "conflict_server_wins",
                        version=int(existing["version"]),
                        record=reminder_canonical(existing),
                    )
                new_version = max(int(existing["version"]) + 1, incoming_ver)
                await conn.execute(
                    """
                    UPDATE reminders
                    SET task_id = ?, text = ?, remind_at = ?, status = ?,
                        updated_at = ?, version = ?, device_id = ?, deleted = ?
                    WHERE id = ?;
                    """,
                    (
                        data.get("task_id", existing.get("task_id")),
                        str(data.get("text") or existing["text"])[:1000],
                        str(data.get("remind_at") or existing["remind_at"])[:64],
                        status,
                        updated,
                        new_version,
                        incoming_device,
                        1 if change_deleted else 0,
                        ident,
                    ),
                )
                await conn.commit()
                new_row = await (
                    await conn.execute("SELECT * FROM reminders WHERE id = ?;", (ident,))
                ).fetchone()
                return self._result(
                    "reminder",
                    ident,
                    "applied",
                    version=new_version,
                    record=reminder_canonical(dict(new_row)) if new_row else None,
                )
            await conn.execute(
                """
                INSERT INTO reminders (
                    id, owner_id, task_id, text, remind_at, status,
                    device_id, version, created_at, updated_at, deleted
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    ident,
                    owner_id,
                    data.get("task_id"),
                    str(data.get("text"))[:1000],
                    str(data.get("remind_at"))[:64],
                    status,
                    incoming_device,
                    incoming_ver,
                    created,
                    updated,
                    1 if change_deleted else 0,
                ),
            )
            await conn.commit()
            new_row = await (
                await conn.execute("SELECT * FROM reminders WHERE id = ?;", (ident,))
            ).fetchone()
            return self._result(
                "reminder",
                ident,
                "applied",
                version=incoming_ver,
                record=reminder_canonical(dict(new_row)) if new_row else None,
            )

    async def _apply_preference(
        self,
        *,
        owner_id: str,
        device_id: str,
        ident: str,
        data: dict[str, Any],
        change_deleted: bool,
    ) -> dict[str, Any]:
        if len(ident) > 120:
            return self._result("preference", ident, "rejected", error="Preference key too long.")
        value = data.get("value") if "value" in data else data.get("value_json")
        value_json = json.dumps(value, ensure_ascii=False, default=str)
        now = utc_now_iso()
        created = _parse_ts(data.get("created_at") or now)
        updated = _parse_ts(data.get("updated_at") or created)
        incoming_ver = max(1, int(data.get("version") or 1))
        incoming_device = str(data.get("device_id") or device_id or "device")
        async with self.db.connect() as conn:
            row = await (
                await conn.execute(
                    "SELECT * FROM user_preferences WHERE owner_id = ? AND key = ?;",
                    (owner_id, ident),
                )
            ).fetchone()
            if row is not None:
                existing = dict(row)
                decision = self._lww_accept(existing, updated, incoming_ver, incoming_device)
                if decision != "accept":
                    if decision == "duplicate":
                        return self._result(
                            "preference",
                            ident,
                            "duplicate",
                            version=int(existing["version"]),
                            record=preference_canonical(existing),
                        )
                    return self._result(
                        "preference",
                        ident,
                        "conflict_server_wins",
                        version=int(existing["version"]),
                        record=preference_canonical(existing),
                    )
                new_version = max(int(existing["version"]) + 1, incoming_ver)
                await conn.execute(
                    """
                    UPDATE user_preferences
                    SET value_json = ?, device_id = ?, version = ?, updated_at = ?,
                        deleted = ?
                    WHERE owner_id = ? AND key = ?;
                    """,
                    (
                        value_json,
                        incoming_device,
                        new_version,
                        updated,
                        1 if change_deleted else 0,
                        owner_id,
                        ident,
                    ),
                )
                await conn.commit()
                new_row = await (
                    await conn.execute(
                        "SELECT * FROM user_preferences WHERE owner_id = ? AND key = ?;",
                        (owner_id, ident),
                    )
                ).fetchone()
                return self._result(
                    "preference",
                    ident,
                    "applied",
                    version=new_version,
                    record=preference_canonical(dict(new_row)) if new_row else None,
                )
            await conn.execute(
                """
                INSERT INTO user_preferences (
                    owner_id, key, value_json, device_id, version,
                    created_at, updated_at, deleted
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    owner_id,
                    ident,
                    value_json,
                    incoming_device,
                    incoming_ver,
                    created,
                    updated,
                    1 if change_deleted else 0,
                ),
            )
            await conn.commit()
            new_row = await (
                await conn.execute(
                    "SELECT * FROM user_preferences WHERE owner_id = ? AND key = ?;",
                    (owner_id, ident),
                )
            ).fetchone()
            return self._result(
                "preference",
                ident,
                "applied",
                version=incoming_ver,
                record=preference_canonical(dict(new_row)) if new_row else None,
            )

    async def _apply_memory(
        self,
        *,
        owner_id: str,
        device_id: str,
        ident: str,
        data: dict[str, Any],
        change_deleted: bool,
    ) -> dict[str, Any]:
        category = str(data.get("category") or "fact")
        if category not in _MEMORY_CATEGORIES:
            return self._result(
                "memory", ident, "rejected", error=f"Invalid memory category '{category}'."
            )
        content = str(data.get("content") or "").strip()
        if len(content) < 3 or len(content) > 500:
            return self._result("memory", ident, "rejected", error="Invalid memory content length.")
        now = utc_now_iso()
        created = _parse_ts(data.get("created_at") or now)
        updated = _parse_ts(data.get("updated_at") or created)
        incoming_ver = max(1, int(data.get("version") or 1))
        incoming_device = str(data.get("device_id") or device_id or "device")
        async with self.db.connect() as conn:
            row = await (
                await conn.execute("SELECT * FROM user_memories WHERE sync_id = ?;", (ident,))
            ).fetchone()
            if row is not None and str(row["owner_id"] or "local-owner") != owner_id:
                return self._result("memory", ident, "rejected", error="Ownership mismatch.")
            if row is not None:
                existing = dict(row)
                if change_deleted:
                    await conn.execute(
                        "DELETE FROM memory_embeddings WHERE memory_id = ?;", (int(existing["id"]),)
                    )
                    await conn.execute(
                        "DELETE FROM user_memories WHERE id = ?;", (int(existing["id"]),)
                    )
                    await conn.execute(
                        """
                        INSERT INTO sync_tombstones (
                            entity_type, entity_id, owner_id, version, device_id, deleted_at
                        )
                        VALUES ('memory', ?, ?, ?, ?, ?)
                        ON CONFLICT(entity_type, entity_id) DO UPDATE SET
                            version = excluded.version,
                            device_id = excluded.device_id,
                            deleted_at = excluded.deleted_at;
                        """,
                        (
                            ident,
                            owner_id,
                            max(int(existing["version"]) + 1, incoming_ver),
                            incoming_device,
                            now,
                        ),
                    )
                    await conn.commit()
                    return self._result(
                        "memory",
                        ident,
                        "applied",
                        version=max(int(existing["version"]) + 1, incoming_ver),
                        record={"id": ident, "deleted": True, "updated_at": now},
                    )
                decision = self._lww_accept(existing, updated, incoming_ver, incoming_device)
                if decision != "accept":
                    if decision == "duplicate":
                        return self._result(
                            "memory",
                            ident,
                            "duplicate",
                            version=int(existing["version"]),
                            record=memory_canonical(existing),
                        )
                    return self._result(
                        "memory",
                        ident,
                        "conflict_server_wins",
                        version=int(existing["version"]),
                        record=memory_canonical(existing),
                    )
                new_version = max(int(existing["version"]) + 1, incoming_ver)
                await conn.execute(
                    """
                    UPDATE user_memories
                    SET category = ?, content = ?, pinned = ?, confidence = ?,
                        is_active = ?, updated_at = ?, version = ?, device_id = ?
                    WHERE id = ?;
                    """,
                    (
                        category,
                        content,
                        1 if data.get("pinned") else 0,
                        float(data.get("confidence") or 1.0),
                        1 if data.get("is_active", True) else 0,
                        updated,
                        new_version,
                        incoming_device,
                        int(existing["id"]),
                    ),
                )
                await conn.commit()
                new_row = await (
                    await conn.execute(
                        "SELECT * FROM user_memories WHERE id = ?;", (int(existing["id"]),)
                    )
                ).fetchone()
                return self._result(
                    "memory",
                    ident,
                    "applied",
                    version=new_version,
                    record=memory_canonical(dict(new_row)) if new_row else None,
                )
            if change_deleted:
                return self._result("memory", ident, "applied", version=incoming_ver, record=None)
            tomb = await self._blocking_tombstone(
                conn,
                entity_type="memory",
                entity_id=ident,
                owner_id=owner_id,
                incoming_ts=updated,
                incoming_version=incoming_ver,
            )
            if tomb is not None:
                return self._result(
                    "memory",
                    ident,
                    "conflict_server_wins",
                    version=int(tomb["version"]),
                    record={
                        "id": ident,
                        "version": int(tomb["version"]),
                        "device_id": str(tomb["device_id"]),
                        "updated_at": str(tomb["deleted_at"]),
                        "deleted": True,
                    },
                )
            # Shared metadata/content only; local devices generate embeddings with their own
            # runtime unless the embedding contract matches and vectors are supplied separately.
            await conn.execute(
                """
                INSERT INTO user_memories (
                    category, content, pinned, source_session_id, confidence,
                    is_active, created_at, updated_at, last_used_at,
                    sync_id, owner_id, device_id, version, deleted
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, 0);
                """,
                (
                    category,
                    content,
                    1 if data.get("pinned") else 0,
                    data.get("source_conversation_id"),
                    float(data.get("confidence") or 1.0),
                    1 if data.get("is_active", True) else 0,
                    created,
                    updated,
                    ident,
                    owner_id,
                    incoming_device,
                    incoming_ver,
                ),
            )
            await conn.commit()
            new_row = await (
                await conn.execute("SELECT * FROM user_memories WHERE sync_id = ?;", (ident,))
            ).fetchone()
            return self._result(
                "memory",
                ident,
                "applied",
                version=incoming_ver,
                record=memory_canonical(dict(new_row)) if new_row else None,
            )

    async def _apply_document(
        self,
        *,
        owner_id: str,
        device_id: str,
        ident: str,
        data: dict[str, Any],
        change_deleted: bool,
    ) -> dict[str, Any]:
        source_path = str(data.get("source_path") or "").strip()
        content_hash = str(data.get("content_hash") or "").strip()
        if not source_path or not content_hash:
            return self._result(
                "document", ident, "rejected", error="source_path and content_hash required."
            )
        chunks = data.get("chunks") if isinstance(data.get("chunks"), list) else []
        now = utc_now_iso()
        updated = _parse_ts(data.get("updated_at") or data.get("indexed_at") or now)
        incoming_ver = max(1, int(data.get("version") or 1))
        incoming_device = str(data.get("device_id") or device_id or "device")
        async with self.db.connect() as conn:
            row = await (
                await conn.execute("SELECT * FROM documents WHERE id = ?;", (ident,))
            ).fetchone()
            if row is not None and str(row["owner_id"] or "local-owner") != owner_id:
                return self._result("document", ident, "rejected", error="Ownership mismatch.")
            existing = dict(row) if row is not None else None
            if change_deleted:
                if existing is None:
                    return self._result("document", ident, "applied", version=incoming_ver)
                new_version = max(int(existing.get("version") or 1) + 1, incoming_ver)
                chunk_rows = await (
                    await conn.execute(
                        "SELECT id FROM document_chunks WHERE document_id = ?;", (ident,)
                    )
                ).fetchall()
                for chunk_row in chunk_rows:
                    await conn.execute(
                        "DELETE FROM chunk_embeddings WHERE chunk_id = ?;",
                        (int(chunk_row["id"]),),
                    )
                await conn.execute("DELETE FROM documents WHERE id = ?;", (ident,))
                await conn.execute(
                    """
                    INSERT INTO sync_tombstones (
                        entity_type, entity_id, owner_id, version, device_id, deleted_at
                    )
                    VALUES ('document', ?, ?, ?, ?, ?)
                    ON CONFLICT(entity_type, entity_id) DO UPDATE SET
                        version = excluded.version,
                        device_id = excluded.device_id,
                        deleted_at = excluded.deleted_at;
                    """,
                    (ident, owner_id, new_version, incoming_device, _parse_ts(now)),
                )
                await conn.commit()
                return self._result(
                    "document",
                    ident,
                    "applied",
                    version=new_version,
                    record={"id": ident, "deleted": True, "updated_at": now},
                )
            if existing is not None:
                decision = self._lww_accept(existing, updated, incoming_ver, incoming_device)
                if decision != "accept":
                    return self._result(
                        "document",
                        ident,
                        "conflict_server_wins" if decision != "duplicate" else "duplicate",
                        version=int(existing.get("version") or 1),
                        record=document_canonical(existing),
                    )
                await conn.execute(
                    """
                    UPDATE documents
                    SET source_path = ?, content_hash = ?, chunk_count = ?, status = ?,
                        indexed_at = ?, updated_at = ?, version = ?, device_id = ?,
                        deleted = ?, embedding_model = ?, embedding_dim = ?,
                        embedding_version = ?, owner_id = ?
                    WHERE id = ?;
                    """,
                    (
                        source_path,
                        content_hash,
                        len(chunks) if chunks else int(data.get("chunk_count") or 0),
                        str(data.get("status") or "ready"),
                        str(data.get("indexed_at") or updated),
                        updated,
                        max(int(existing.get("version") or 1) + 1, incoming_ver),
                        incoming_device,
                        1 if change_deleted else 0,
                        str(data.get("embedding_model") or ""),
                        int(data.get("embedding_dim") or 0),
                        str(data.get("embedding_version") or ""),
                        owner_id,
                        ident,
                    ),
                )
            else:
                await conn.execute(
                    """
                    INSERT INTO documents (
                        id, source_path, content_hash, chunk_count, status, indexed_at,
                        owner_id, version, device_id, updated_at, deleted,
                        embedding_model, embedding_dim, embedding_version
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        ident,
                        source_path,
                        content_hash,
                        len(chunks) if chunks else int(data.get("chunk_count") or 0),
                        str(data.get("status") or "ready"),
                        str(data.get("indexed_at") or updated),
                        owner_id,
                        incoming_ver,
                        incoming_device,
                        updated,
                        1 if change_deleted else 0,
                        str(data.get("embedding_model") or ""),
                        int(data.get("embedding_dim") or 0),
                        str(data.get("embedding_version") or ""),
                    ),
                )
            if chunks and not change_deleted:
                old_chunks = await (
                    await conn.execute(
                        "SELECT id FROM document_chunks WHERE document_id = ?;", (ident,)
                    )
                ).fetchall()
                for chunk_row in old_chunks:
                    await conn.execute(
                        "DELETE FROM chunk_embeddings WHERE chunk_id = ?;",
                        (int(chunk_row["id"]),),
                    )
                await conn.execute("DELETE FROM document_chunks WHERE document_id = ?;", (ident,))
                for chunk in chunks:
                    if not isinstance(chunk, dict):
                        continue
                    metadata = (
                        chunk.get("metadata") if isinstance(chunk.get("metadata"), dict) else {}
                    )
                    metadata = {
                        **metadata,
                        "embedding_model": str(data.get("embedding_model") or ""),
                        "embedding_dim": int(data.get("embedding_dim") or 0),
                        "embedding_version": str(data.get("embedding_version") or ""),
                    }
                    await conn.execute(
                        """
                        INSERT INTO document_chunks (document_id, chunk_index, text, metadata_json)
                        VALUES (?, ?, ?, ?);
                        """,
                        (
                            ident,
                            int(chunk.get("chunk_index") or 0),
                            str(chunk.get("text") or ""),
                            json.dumps(metadata),
                        ),
                    )
            await conn.commit()
            new_row = await (
                await conn.execute("SELECT * FROM documents WHERE id = ?;", (ident,))
            ).fetchone()
            return self._result(
                "document",
                ident,
                "applied",
                version=incoming_ver
                if existing is None
                else max(int(existing["version"]) + 1, incoming_ver),
                record=document_canonical(dict(new_row)) if new_row else None,
            )
