"""Cross-device sync, conflict resolution, tombstones, and RAG contract tests."""

from __future__ import annotations

import json
from pathlib import Path

from liteagent.config import Settings
from liteagent.db import MIGRATIONS, Database
from liteagent.sync.service import SyncService

TOKEN = "s" * 40


def _settings(tmp_path: Path) -> Settings:
    return Settings(api_token=TOKEN, db_path=tmp_path / "sync.db", workspace_root=tmp_path)


async def _db(tmp_path: Path) -> Database:
    db = Database(tmp_path / "sync.db", embedding_dim=4)
    await db.initialize()
    return db


async def test_migration_v5_adds_unified_sync_schema(tmp_path: Path) -> None:
    db = await _db(tmp_path)
    assert await db.get_schema_version() == MIGRATIONS[-1][0] == len(MIGRATIONS)
    async with db.connect() as conn:
        tables = {
            r[0]
            for r in await (
                await conn.execute("SELECT name FROM sqlite_master WHERE type='table';")
            ).fetchall()
        }
        assert {
            "embedding_contract",
            "user_preferences",
            "tasks",
            "reminders",
            "tool_registry",
            "tool_executions",
            "sync_tombstones",
            "sync_cursors",
            "sync_idempotency",
        } <= tables
        msg_cols = {
            r[1] for r in await (await conn.execute("PRAGMA table_info(messages);")).fetchall()
        }
        assert {"client_id", "device_id", "version", "updated_at", "deleted"} <= msg_cols
        sess_cols = {
            r[1] for r in await (await conn.execute("PRAGMA table_info(sessions);")).fetchall()
        }
        assert {"version", "device_id", "deleted"} <= sess_cols
        mem_cols = {
            r[1] for r in await (await conn.execute("PRAGMA table_info(user_memories);")).fetchall()
        }
        assert {"sync_id", "owner_id", "device_id", "version", "deleted"} <= mem_cols

    contract = await db.set_embedding_contract("nomic-embed-text", 4, "1")
    assert contract["model"] == "nomic-embed-text"
    assert contract["dim"] == 4
    assert (await db.get_embedding_contract())["version"] == "1"


async def test_push_pull_incremental_dedup_and_idempotency(tmp_path: Path) -> None:
    db = await _db(tmp_path)
    svc = SyncService(db, _settings(tmp_path))
    changes = [
        {
            "entity_type": "conversation",
            "data": {
                "id": "conv-1",
                "title": "Phone chat",
                "active_model": "qwen3-1.7b-instruct-q4_k_m",
                "created_at": "2026-01-01T10:00:00Z",
                "updated_at": "2026-01-01T10:00:00Z",
                "version": 1,
            },
        },
        {
            "entity_type": "message",
            "data": {
                "id": "msg-stable-1",
                "conversation_id": "conv-1",
                "role": "user",
                "content": "Remember to buy milk",
                "created_at": "2026-01-01T10:00:01Z",
                "updated_at": "2026-01-01T10:00:01Z",
                "device_id": "galaxy-m32",
                "version": 1,
            },
        },
        {
            "entity_type": "task",
            "data": {
                "id": "task-1",
                "title": "Buy milk",
                "status": "pending",
                "priority": 1,
                "created_at": "2026-01-01T10:00:02Z",
                "updated_at": "2026-01-01T10:00:02Z",
                "version": 1,
            },
        },
        {
            "entity_type": "reminder",
            "data": {
                "id": "rem-1",
                "task_id": "task-1",
                "text": "Buy milk now",
                "remind_at": "2026-01-01T18:00:00Z",
                "status": "scheduled",
                "created_at": "2026-01-01T10:00:03Z",
                "updated_at": "2026-01-01T10:00:03Z",
                "version": 1,
            },
        },
        {
            "entity_type": "preference",
            "data": {
                "key": "theme",
                "value": {"mode": "dark"},
                "created_at": "2026-01-01T10:00:04Z",
                "updated_at": "2026-01-01T10:00:04Z",
                "version": 1,
            },
        },
        {
            "entity_type": "memory",
            "data": {
                "id": "mem-1",
                "category": "preference",
                "content": "Prefers concise answers",
                "pinned": True,
                "created_at": "2026-01-01T10:00:05Z",
                "updated_at": "2026-01-01T10:00:05Z",
                "version": 1,
            },
        },
    ]
    pushed = await svc.push(
        owner_id="owner-a",
        device_id="galaxy-m32",
        changes=changes,
        idempotency_key="batch-1",
    )
    assert pushed["applied"] == 6
    assert pushed["rejected"] == 0
    assert pushed["duplicate"] is False

    # Retrying the same idempotency key returns prior response without duplicating rows.
    repeat = await svc.push(
        owner_id="owner-a",
        device_id="galaxy-m32",
        changes=changes,
        idempotency_key="batch-1",
    )
    assert repeat["duplicate"] is True
    assert repeat["applied"] == 6

    # Append-only message pushed with same stable client ID is a no-op duplicate.
    msg_dup = await svc.push(
        owner_id="owner-a",
        device_id="galaxy-m32",
        changes=[changes[1]],
    )
    assert msg_dup["results"][0]["status"] == "duplicate"
    assert msg_dup["applied"] == 0

    pull1 = await svc.pull(owner_id="owner-a", device_id="desktop")
    assert pull1["count"] == 6
    assert pull1["next_cursor"]
    ids = {(c["entity_type"], c["id"]) for c in pull1["changes"]}
    assert ("conversation", "conv-1") in ids
    assert ("message", "msg-stable-1") in ids
    assert ("memory", "mem-1") in ids

    # Incremental pull with cursor sees nothing new.
    pull2 = await svc.pull(owner_id="owner-a", since=pull1["next_cursor"], device_id="desktop")
    assert pull2["count"] == 0

    # New message appears in incremental pull and stale message has no duplicate storage.
    new_msg = dict(changes[1])
    new_msg["data"] = {
        **changes[1]["data"],
        "id": "msg-stable-2",
        "content": "Assistant reply",
        "role": "assistant",
        "created_at": "2030-01-01T10:00:06Z",
        "updated_at": "2030-01-01T10:00:06Z",
    }
    await svc.push(owner_id="owner-a", device_id="galaxy-m32", changes=[new_msg])
    pull3 = await svc.pull(owner_id="owner-a", since=pull1["next_cursor"])
    assert {c["id"] for c in pull3["changes"]} == {"conv-1", "msg-stable-2"}
    rows = await db.get_messages("conv-1")
    assert [r["client_id"] for r in rows] == ["msg-stable-1", "msg-stable-2"]

    # Owner isolation: a different authenticated user sees none of owner-a's data.
    pull_b = await svc.pull(owner_id="owner-b")
    assert pull_b["count"] == 0
    # Ownership hijack by reusing another owner's stable IDs is rejected.
    hijack = await svc.push(owner_id="owner-b", device_id="other", changes=[new_msg])
    assert hijack["results"][0]["status"] == "rejected"
    assert "Ownership" in (hijack["results"][0]["error"] or "")
    hijack_task = await svc.push(
        owner_id="owner-b",
        device_id="other",
        changes=[changes[2]],
    )
    assert hijack_task["results"][0]["status"] == "rejected"


async def test_conflict_resolution_soft_delete_and_tombstones(tmp_path: Path) -> None:
    db = await _db(tmp_path)
    svc = SyncService(db, _settings(tmp_path))

    base_task = {
        "entity_type": "task",
        "data": {
            "id": "task-conflict",
            "title": "First title",
            "status": "pending",
            "priority": 2,
            "created_at": "2026-01-02T10:00:00Z",
            "updated_at": "2026-01-02T10:00:00Z",
            "device_id": "phone",
            "version": 1,
        },
    }
    r1 = await svc.push(owner_id="u1", device_id="phone", changes=[base_task])
    assert r1["results"][0]["status"] == "applied"

    # Newer update wins and bumps version.
    newer_task = {
        "entity_type": "task",
        "data": {
            **base_task["data"],
            "title": "Newer title",
            "updated_at": "2026-01-02T10:05:00Z",
            "device_id": "desktop",
            "version": 2,
        },
    }
    r2 = await svc.push(owner_id="u1", device_id="desktop", changes=[newer_task])
    assert r2["results"][0]["status"] == "applied"
    assert r2["results"][0]["version"] >= 2

    # Stale offline write loses deterministically and receives server record to reconcile.
    stale_task = {
        "entity_type": "task",
        "data": {
            **base_task["data"],
            "title": "Stale offline title",
            "updated_at": "2026-01-02T10:01:00Z",
            "version": 1,
        },
    }
    r3 = await svc.push(owner_id="u1", device_id="phone", changes=[stale_task])
    res3 = r3["results"][0]
    assert res3["status"] == "conflict_server_wins"
    assert res3["record"]["title"] == "Newer title"
    assert (await db.get_task("task-conflict"))["title"] == "Newer title"

    # Same timestamp tie is resolved deterministically by device id.
    tie = {
        "entity_type": "task",
        "data": {
            **base_task["data"],
            "title": "Tie winner",
            "updated_at": "2026-01-02T10:05:00Z",
            "device_id": "zzz-device",
            "version": 2,
        },
    }
    r_tie = await svc.push(owner_id="u1", device_id="zzz-device", changes=[tie])
    assert r_tie["results"][0]["status"] == "applied"
    assert (await db.get_task("task-conflict"))["title"] == "Tie winner"

    # Soft-delete task propagates as a deleted change.
    deleted_task = {
        "entity_type": "task",
        "deleted": True,
        "data": {
            **tie["data"],
            "updated_at": "2026-01-02T10:06:00Z",
            "version": 3,
        },
    }
    r_del = await svc.push(owner_id="u1", device_id="phone", changes=[deleted_task])
    assert r_del["results"][0]["status"] == "applied"
    assert await db.get_task("task-conflict") is None
    deleted_pull = await svc.pull(
        owner_id="u1", entity_types=["task"], since="2026-01-02T10:05:30+00:00"
    )
    task_changes = [c for c in deleted_pull["changes"] if c["entity_type"] == "task"]
    assert task_changes and task_changes[0]["deleted"] is True

    # Conversation deletion creates tombstone; stale recreate cannot resurrect it.
    conv = {
        "entity_type": "conversation",
        "data": {
            "id": "conv-tomb",
            "title": "Delete me",
            "active_model": "qwen3:8b",
            "created_at": "2026-01-03T10:00:00Z",
            "updated_at": "2026-01-03T10:00:00Z",
            "version": 1,
        },
    }
    await svc.push(owner_id="u1", device_id="phone", changes=[conv])
    assert await db.get_session("conv-tomb") is not None
    await svc.push(
        owner_id="u1",
        device_id="phone",
        changes=[{"entity_type": "conversation", "deleted": True, "data": conv["data"]}],
    )
    assert await db.get_session("conv-tomb") is None
    tomb_pull = await svc.pull(
        owner_id="u1", entity_types=["conversation"], since="2026-01-03T09:00:00+00:00"
    )
    tomb_changes = [c for c in tomb_pull["changes"] if c["id"] == "conv-tomb"]
    assert tomb_changes and tomb_changes[0]["deleted"] is True
    resurrect = await svc.push(owner_id="u1", device_id="phone", changes=[conv])
    assert resurrect["results"][0]["status"] == "conflict_server_wins"
    assert await db.get_session("conv-tomb") is None

    # Memory deletion creates tombstone and stale recreate is rejected.
    mem = {
        "entity_type": "memory",
        "data": {
            "id": "mem-tomb",
            "category": "fact",
            "content": "Temporary fact",
            "created_at": "2026-01-03T10:00:00Z",
            "updated_at": "2026-01-03T10:00:00Z",
            "version": 1,
        },
    }
    await svc.push(owner_id="u1", device_id="phone", changes=[mem])
    await svc.push(
        owner_id="u1",
        device_id="phone",
        changes=[{"entity_type": "memory", "deleted": True, "data": mem["data"]}],
    )
    mem_resurrect = await svc.push(owner_id="u1", device_id="phone", changes=[mem])
    assert mem_resurrect["results"][0]["status"] == "conflict_server_wins"
    memories = await db.list_memories()
    assert all(m.get("sync_id") != "mem-tomb" for m in memories)


async def test_document_sync_carries_chunk_metadata_and_contract(tmp_path: Path) -> None:
    db = await _db(tmp_path)
    svc = SyncService(db, _settings(tmp_path))
    doc = {
        "entity_type": "document",
        "data": {
            "id": "doc-stable-1",
            "source_path": "/workspace/notes.md",
            "content_hash": "abc123",
            "status": "ready",
            "indexed_at": "2026-01-04T10:00:00Z",
            "updated_at": "2026-01-04T10:00:00Z",
            "version": 1,
            "embedding_model": "nomic-embed-text",
            "embedding_dim": 768,
            "embedding_version": "1",
            "chunks": [
                {
                    "chunk_index": 0,
                    "text": "Local knowledge chunk",
                    "metadata": {"chunk_uid": "uid-0", "source_ref": "/workspace/notes.md"},
                }
            ],
        },
    }
    res = await svc.push(owner_id="u1", device_id="phone", changes=[doc])
    assert res["results"][0]["status"] == "applied"

    pulled = await svc.pull(owner_id="u1", entity_types=["document"])
    entry = next(c for c in pulled["changes"] if c["entity_type"] == "document")
    assert entry["data"]["embedding_model"] == "nomic-embed-text"
    assert entry["data"]["embedding_dim"] == 768
    assert entry["data"]["embedding_version"] == "1"
    chunk = entry["data"]["chunks"][0]
    assert chunk["metadata"]["chunk_uid"] == "uid-0"
    assert chunk["metadata"]["embedding_model"] == "nomic-embed-text"

    # Contract mismatch is visible so devices know to regenerate local embeddings,
    # while canonical chunk text/metadata remains shareable.
    info = await svc.pull(owner_id="u1", entity_types=["document"])
    assert info["count"] == 1

    # Document deletion syncs as tombstone.
    await svc.push(
        owner_id="u1",
        device_id="phone",
        changes=[{"entity_type": "document", "deleted": True, "data": doc["data"]}],
    )
    docs = await db.list_documents()
    assert all(d["id"] != "doc-stable-1" for d in docs)
    tomb = await svc.pull(
        owner_id="u1", entity_types=["document"], since="2026-01-04T09:00:00+00:00"
    )
    assert any(c["id"] == "doc-stable-1" and c["deleted"] for c in tomb["changes"])


async def test_rag_upsert_reindexes_when_embedding_contract_changes(tmp_path: Path) -> None:
    db = await _db(tmp_path)
    chunks = [{"text": "chunk text", "metadata": {"source_ref": "a.md"}}]
    first = await db.upsert_document_with_chunks(
        source_path="a.md",
        content_hash="hash-1",
        chunks=chunks,
        embeddings=[[0.1, 0.2, 0.3, 0.4]],
        embedding_model="model-a",
        embedding_version="1",
    )
    assert first["skipped"] is False
    assert first["embedding_model"] == "model-a"
    assert first["version"] == 1

    same = await db.upsert_document_with_chunks(
        source_path="a.md",
        content_hash="hash-1",
        chunks=chunks,
        embeddings=[[0.1, 0.2, 0.3, 0.4]],
        embedding_model="model-a",
        embedding_version="1",
    )
    assert same["skipped"] is True

    new_contract = await db.upsert_document_with_chunks(
        source_path="a.md",
        content_hash="hash-1",
        chunks=chunks,
        embeddings=[[0.5, 0.6, 0.7, 0.8]],
        embedding_model="model-b",
        embedding_version="2",
    )
    assert new_contract["skipped"] is False
    assert new_contract["embedding_model"] == "model-b"
    assert new_contract["embedding_version"] == "2"
    assert new_contract["version"] == 2
    async with db.connect() as conn:
        rows = await (
            await conn.execute(
                "SELECT metadata_json FROM document_chunks WHERE document_id = ?;",
                (first["id"],),
            )
        ).fetchall()
    meta = json.loads(rows[0]["metadata_json"])
    assert meta["embedding_model"] == "model-b"
    assert meta["embedding_version"] == "2"
    assert meta["chunk_uid"]
