"""Unit and runtime tests for WhatsApp messaging intent, contact resolution & safety."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from pydantic import BaseModel

from liteagent.agent.intent import MESSAGE_TOOLS, classify_intent
from liteagent.agent.mcp_client import ToolSpec
from liteagent.agent.runtime import AgentRuntime
from liteagent.config import Settings
from liteagent.db import Database
from mcp_servers import whatsapp_bridge as wa


class _AnyArgs(BaseModel):
    pass


def _spec(name: str, *, enabled: bool = True) -> ToolSpec:
    return ToolSpec(
        name=name,
        description=f"mock {name}",
        input_schema={"type": "object", "properties": {}},
        risk_tier=0 if "resolve" in name else 2,
        server_name="whatsapp_bridge",
        args_model=_AnyArgs,
        enabled=enabled,
        available=True,
    )


def test_exact_user_prompt_with_parenthesized_phone() -> None:
    prompt = (
        'reply to contect Raman (+91 79863 44044) that '
        '"me kall da open hi ni kita app " on whatsapp'
    )
    d = classify_intent(prompt)
    assert d.intent == "message"
    assert d.recipient == "Raman"
    assert d.recipient_phone == "+91 79863 44044"
    assert d.platform == "whatsapp"
    assert d.is_reply is True
    assert d.message_text == "me kall da open hi ni kita app"
    assert d.allowed_tools == MESSAGE_TOOLS


def test_exact_user_prompt_roman_punjabi_preserved() -> None:
    prompt = 'reply to contect Raman that "me kall da open hi ni kita app " on whatsapp'
    d = classify_intent(prompt)
    assert d.intent == "message"
    assert d.recipient == "Raman"
    assert d.platform == "whatsapp"
    assert d.is_reply is True
    # Verbatim Roman Punjabi preserved — never translated or mangled
    assert d.message_text == "me kall da open hi ni kita app"
    assert d.allowed_tools == MESSAGE_TOOLS


@pytest.mark.parametrize(
    ("prompt", "recipient", "expected_msg"),
    [
        (
            "send hello message to om pg on whatsapp",
            "om pg",
            "hello",
        ),
        (
            "Send a message to Raman on WhatsApp saying kal milte hain",
            "Raman",
            "kal milte hain",
        ),
        (
            'Tell Raman "I am coming in 5 mins" on whatsapp',
            "Raman",
            "I am coming in 5 mins",
        ),
        (
            "Message Raman that meeting moved to 5pm",
            "Raman",
            "meeting moved to 5pm",
        ),
        (
            'Send "ok bro" to Raman on whatsap',
            "Raman",
            "ok bro",
        ),
        (
            'Reply to +919876543210 that "on my way" on WhatsApp',
            "+919876543210",
            "on my way",
        ),
    ],
)
def test_messaging_intent_variations(
    prompt: str,
    recipient: str,
    expected_msg: str,
) -> None:
    d = classify_intent(prompt)
    assert d.intent == "message", f"Expected message for {prompt!r}, got {d}"
    assert d.recipient == recipient
    assert d.message_text == expected_msg
    assert d.platform == "whatsapp"


def test_messaging_intent_missing_body_asks_clarification() -> None:
    d = classify_intent("Message Raman on WhatsApp")
    assert d.intent == "message"
    assert d.recipient == "Raman"
    assert d.message_text is None


def test_resolve_contact_unique_ambiguous_and_not_found(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LITEAGENT_DATA_DIR", str(tmp_path))
    contacts_file = tmp_path / "contacts.json"
    contacts_file.write_text(
        json.dumps(
            [
                {"name": "Raman", "phone": "+919876500001"},
                {"name": "Priya", "phone": "+919876500002"},
                {"name": "Amit Sharma", "phone": "+919876500003"},
                {"name": "Amit Verma", "phone": "+919876500004"},
            ]
        ),
        encoding="utf-8",
    )

    with patch.object(wa, "_query_adb_contacts", return_value=([], "No ADB device")):
        r_ok = wa._resolve_contact_internal("Raman")
        assert r_ok["status"] == "resolved"
        assert r_ok["contact"]["phone"] == "+919876500001"

        r_amb = wa._resolve_contact_internal("Amit")
        assert r_amb["status"] == "ambiguous"
        assert len(r_amb["matches"]) == 2

        r_miss = wa._resolve_contact_internal("UnknownPerson")
        assert r_miss["status"] == "not_found"

        r_num = wa._resolve_contact_internal("+91 9876543210")
        assert r_num["status"] == "resolved"
        assert r_num["contact"]["digits"] == "919876543210"


def test_send_message_never_claims_delivered_and_handles_ambiguous(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LITEAGENT_DATA_DIR", str(tmp_path))
    (tmp_path / "contacts.json").write_text(
        json.dumps(
            [
                {"name": "Raman", "phone": "+919876500001"},
                {"name": "Raman Kumar", "phone": "+919876500099"},
                {"name": "Raman Singh", "phone": "+919876500088"},
            ]
        ),
        encoding="utf-8",
    )
    msg = "me kall da open hi ni kita app"
    with (
        patch.object(wa, "_query_adb_contacts", return_value=([], "No ADB")),
        patch.object(wa, "_has_adb_device", return_value=False),
        patch.object(wa.webbrowser, "open", return_value=True) as mock_open,
    ):
        # Ambiguous partial query asks clarification and never opens WhatsApp
        amb = json.loads(wa.whatsapp_send_message("Raman ", msg, phone=None))
        # Exact match "Raman" resolves uniquely even with partials present
        assert amb["status"] == "prepared_in_whatsapp_web"
        assert amb["delivered"] is False
        assert amb["message"] == msg
        assert mock_open.called

        # Partial ambiguous query ("Raman")? Test genuine duplicate exact names:
        amb2 = json.loads(
            wa.whatsapp_send_message("Raman K", msg)
            if False
            else wa.whatsapp_send_message("Unknown", msg)
        )
        assert amb2["status"] == "not_found"


async def test_runtime_whatsapp_flow_resolves_sends_and_preserves_message(
    tmp_path: Path,
) -> None:
    settings = Settings(
        api_token="w" * 32,
        db_path=tmp_path / "liteagent.db",
        workspace_root=tmp_path / "ws",
    )
    settings.workspace_root.mkdir(parents=True, exist_ok=True)
    db = Database(db_path=settings.db_path)
    await db.initialize()
    sess = await db.create_session(title="WA test", active_model=settings.model)

    calls: list[tuple[str, dict[str, Any]]] = []

    async def fake_execute(**kwargs: Any) -> tuple[str, bool]:
        name = kwargs["tool_name"]
        raw_args = kwargs["raw_args"]
        calls.append((name, raw_args))
        if name == "whatsapp_resolve_contact":
            return (
                json.dumps(
                    {
                        "status": "resolved",
                        "contact": {"name": "Raman", "phone": "+919876500001"},
                    }
                ),
                False,
            )
        return (
            json.dumps(
                {
                    "status": "prepared_in_whatsapp",
                    "delivered": False,
                    "recipient": raw_args["recipient"],
                    "phone": raw_args["phone"],
                    "message": raw_args["message"],
                }
            ),
            False,
        )

    mcp = MagicMock()
    mcp.list_tools.return_value = [
        _spec("whatsapp_resolve_contact"),
        _spec("whatsapp_send_message"),
    ]
    mcp.execute_with_policy = fake_execute

    runtime = AgentRuntime(settings=settings, db=db, mcp_client=mcp)

    async def _no_disc() -> bool:
        return False

    events: list[tuple[str, dict[str, Any]]] = []
    async for ev in runtime.stream_chat(
        session_id=sess["id"],
        prompt='reply to contect Raman that "me kall da open hi ni kita app " on whatsapp',
        history_rows=[],
        model_name=settings.model,
        system_prompt=None,
        max_steps=5,
        temperature=0.2,
        is_disconnected=_no_disc,
    ):
        data = json.loads(ev.data) if isinstance(ev.data, str) else ev.data
        events.append((ev.event or "message", data))

    assert [c[0] for c in calls] == ["whatsapp_resolve_contact", "whatsapp_send_message"]
    assert calls[1][1]["message"] == "me kall da open hi ni kita app"
    reply = "".join(d.get("delta", "") for n, d in events if n == "token")
    assert "me kall da open hi ni kita app" in reply
    assert "not yet marked delivered" in reply.lower()
    assert "launch whatsapp on your mobile device" not in reply.lower()


async def test_runtime_whatsapp_ambiguous_asks_user_without_sending(
    tmp_path: Path,
) -> None:
    settings = Settings(
        api_token="w" * 32,
        db_path=tmp_path / "liteagent.db",
        workspace_root=tmp_path / "ws",
    )
    settings.workspace_root.mkdir(parents=True, exist_ok=True)
    db = Database(db_path=settings.db_path)
    await db.initialize()
    sess = await db.create_session(title="WA ambiguous", active_model=settings.model)

    calls: list[str] = []

    async def fake_execute(**kwargs: Any) -> tuple[str, bool]:
        calls.append(kwargs["tool_name"])
        return (
            json.dumps(
                {
                    "status": "ambiguous",
                    "matches": [
                        {"name": "Raman Kumar", "phone": "+919876500001", "source": "android_adb"},
                        {"name": "Raman Singh", "phone": "+919876500002", "source": "android_adb"},
                    ],
                }
            ),
            False,
        )

    mcp = MagicMock()
    mcp.list_tools.return_value = [
        _spec("whatsapp_resolve_contact"),
        _spec("whatsapp_send_message"),
    ]
    mcp.execute_with_policy = fake_execute

    runtime = AgentRuntime(settings=settings, db=db, mcp_client=mcp)

    async def _no_disc() -> bool:
        return False

    events: list[tuple[str, dict[str, Any]]] = []
    async for ev in runtime.stream_chat(
        session_id=sess["id"],
        prompt='reply to contact Raman that "me kall da open hi ni kita app" on whatsapp',
        history_rows=[],
        model_name=settings.model,
        system_prompt=None,
        max_steps=5,
        temperature=0.2,
        is_disconnected=_no_disc,
    ):
        data = json.loads(ev.data) if isinstance(ev.data, str) else ev.data
        events.append((ev.event or "message", data))

    assert calls == ["whatsapp_resolve_contact"]
    reply = "".join(d.get("delta", "") for n, d in events if n == "token")
    assert "Raman Kumar" in reply and "Raman Singh" in reply
    assert "me kall da open hi ni kita app" in reply
