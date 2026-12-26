"""WhatsApp Bridge MCP server: contact resolution & safe message dispatch (ADB / Web).

Security & honesty guarantees:
- whatsapp_resolve_contact (Tier 0): read-only lookup from local data/contacts.json
  and/or authorized connected Android device contacts via ADB.
- whatsapp_send_message (Tier 2): ALWAYS requires HITL approval before opening
  WhatsApp or WhatsApp Web. Preserves message text verbatim (Roman Punjabi,
  Hinglish, Hindi, English, etc.). NEVER claims a message was "delivered" unless
  actual delivery was verified; reports `prepared_in_whatsapp` /
  `prepared_in_whatsapp_web` / `clarification_required` / `not_found` /
  `unavailable` honestly.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import webbrowser
from pathlib import Path
from typing import Any
from urllib.parse import quote

from mcp.server.mcpserver import MCPServer

from liteagent.control.permissions import is_emergency_stopped

mcp = MCPServer("whatsapp_bridge")

_PHONE_ONLY_RE = re.compile(r"^\+?[\d\s\-()]{7,20}$")
_ROW_NAME_RE = re.compile(r"display_name=([^,\r\n]+)")
_ROW_NUM_RE = re.compile(r"data1=([^,\r\n]+)")


def _adb_bin() -> str | None:
    found = shutil.which("adb")
    if found:
        return found
    for fallback in (
        r"D:\Android\Sdk\platform-tools\adb.exe",
        str(Path.home() / "AppData/Local/Android/Sdk/platform-tools/adb.exe"),
    ):
        if Path(fallback).is_file():
            return fallback
    return None


_PLACEHOLDER_SERIALS = frozenset(
    {"", "none", "null", "serial", "device_serial", "your_device_serial", "<serial>"}
)


def _adb_cmd(
    args: list[str],
    serial: str | None = None,
    timeout: float = 15.0,
) -> subprocess.CompletedProcess[bytes] | None:
    adb = _adb_bin()
    if not adb:
        return None
    base = [adb]
    clean_serial = (serial or "").strip()
    if clean_serial and clean_serial.lower() not in _PLACEHOLDER_SERIALS:
        base.extend(["-s", clean_serial])
    base.extend(args)
    return subprocess.run(base, capture_output=True, timeout=timeout, shell=False)


def _has_adb_device(serial: str | None = None) -> bool:
    clean_serial = (serial or "").strip()
    filter_serial = (
        clean_serial
        if clean_serial and clean_serial.lower() not in _PLACEHOLDER_SERIALS
        else None
    )
    proc = _adb_cmd(["devices"], timeout=8.0)
    if proc is None or proc.returncode != 0:
        return False
    lines = proc.stdout.decode("utf-8", errors="replace").splitlines()[1:]
    for line in lines:
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            if filter_serial is None or parts[0] == filter_serial:
                return True
    return False


def _normalize_phone(raw: str) -> str:
    digits = re.sub(r"\D+", "", raw or "")
    return digits


def _phone_dedup_key(digits: str) -> str:
    # Treat "+91 9876543210" and "9876543210" as the same number when deduping.
    return digits[-10:] if len(digits) >= 10 else digits


def _load_local_contacts() -> list[dict[str, str]]:
    data_dir = Path(os.environ.get("LITEAGENT_DATA_DIR", "data")).resolve()
    path = data_dir / "contacts.json"
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    items: list[dict[str, str]] = []
    if isinstance(raw, dict):
        for name, phone in raw.items():
            if isinstance(phone, str):
                items.append({"name": str(name).strip(), "phone": phone.strip(), "source": "local"})
    elif isinstance(raw, list):
        for entry in raw:
            if isinstance(entry, dict) and entry.get("name") and entry.get("phone"):
                items.append(
                    {
                        "name": str(entry["name"]).strip(),
                        "phone": str(entry["phone"]).strip(),
                        "source": "local",
                    }
                )
    return items


def _query_adb_contacts(serial: str | None = None) -> tuple[list[dict[str, str]], str | None]:
    if not _has_adb_device(serial=serial):
        return [], "No authorized Android device connected via ADB."
    proc = _adb_cmd(
        [
            "shell",
            "content",
            "query",
            "--uri",
            "content://com.android.contacts/data/phones",
            "--projection",
            "display_name:data1",
        ],
        serial=serial,
        timeout=15.0,
    )
    if proc is None:
        return [], "ADB binary not found."
    stdout = proc.stdout.decode("utf-8", errors="replace")
    stderr = proc.stderr.decode("utf-8", errors="replace")
    combined = (stdout + "\n" + stderr).strip()
    if proc.returncode != 0 or "SecurityException" in combined or "Permission Denial" in combined:
        return [], f"Android denied reading contacts via ADB: {combined[:180]}"

    contacts: list[dict[str, str]] = []
    for line in stdout.splitlines():
        if not line.startswith("Row:"):
            continue
        m_name = _ROW_NAME_RE.search(line)
        m_num = _ROW_NUM_RE.search(line)
        if not m_name or not m_num:
            continue
        cname = m_name.group(1).strip()
        cnum = m_num.group(1).strip()
        if cname and cnum and cname.upper() != "NULL" and cnum.upper() != "NULL":
            contacts.append({"name": cname, "phone": cnum, "source": "android_adb"})
    return contacts, None


def _match_contacts(query: str, all_contacts: list[dict[str, str]]) -> list[dict[str, str]]:
    q = query.strip().lower()
    exact: list[dict[str, str]] = []
    partial: list[dict[str, str]] = []
    seen_exact: set[str] = set()
    seen_partial: set[str] = set()

    for c in all_contacts:
        name = c["name"]
        digits = _normalize_phone(c["phone"])
        if len(digits) < 7:
            continue
        key = f"{name.lower()}|{_phone_dedup_key(digits)}"
        nlow = name.lower()
        if nlow == q:
            if key not in seen_exact:
                seen_exact.add(key)
                exact.append({**c, "digits": digits})
        elif q in nlow or (len(q) >= 3 and q in nlow.split()):
            if key not in seen_partial:
                seen_partial.add(key)
                partial.append({**c, "digits": digits})

    # If multiple contacts share exact name, return all of them for disambiguation.
    if exact:
        return exact
    return partial


def _resolve_contact_internal(
    name: str,
    serial: str | None = None,
) -> dict[str, Any]:
    target = name.strip()
    if not target:
        return {"status": "not_found", "query": name, "matches": [], "reason": "Empty recipient."}

    # Direct phone number supplied by the user.
    if _PHONE_ONLY_RE.match(target):
        digits = _normalize_phone(target)
        return {
            "status": "resolved",
            "query": target,
            "contact": {"name": target, "phone": target, "digits": digits, "source": "direct"},
            "matches": [{"name": target, "phone": target, "digits": digits, "source": "direct"}],
        }

    local_contacts = _load_local_contacts()
    adb_contacts, adb_err = _query_adb_contacts(serial=serial)
    combined = [*local_contacts, *adb_contacts]

    if not combined:
        reason = adb_err or "No local contacts file (data/contacts.json) or ADB contacts available."
        return {
            "status": "unavailable",
            "query": target,
            "matches": [],
            "reason": reason,
        }

    matches = _match_contacts(target, combined)
    # Deduplicate same phone number appearing in both local & ADB.
    deduped: list[dict[str, str]] = []
    seen_nums: set[str] = set()
    for m in matches:
        nk = _phone_dedup_key(m["digits"])
        if nk not in seen_nums:
            seen_nums.add(nk)
            deduped.append(m)

    if len(deduped) == 1:
        return {
            "status": "resolved",
            "query": target,
            "contact": deduped[0],
            "matches": deduped,
        }
    if len(deduped) > 1:
        return {
            "status": "ambiguous",
            "query": target,
            "matches": deduped[:10],
            "reason": (
                f"Found {len(deduped)} matching contacts for '{target}'. Clarification needed."
            ),
        }
    return {
        "status": "not_found",
        "query": target,
        "matches": [],
        "reason": (
            f"No contact matching '{target}' found in "
            f"{len(local_contacts)} local and {len(adb_contacts)} Android contacts."
            + (f" ({adb_err})" if adb_err else "")
        ),
    }


@mcp.tool()
def whatsapp_resolve_contact(name: str, serial: str | None = None) -> str:
    """Resolve a WhatsApp contact name to a phone number (Tier 0, read-only).

    Checks local `data/contacts.json` and authorized Android device contacts via ADB.
    Returns JSON with status: `resolved`, `ambiguous`, `not_found`, or `unavailable`.
    """
    return json.dumps(_resolve_contact_internal(name, serial=serial), ensure_ascii=False, indent=2)


@mcp.tool()
def whatsapp_send_message(
    recipient: str,
    message: str,
    phone: str | None = None,
    serial: str | None = None,
    open_web_fallback: bool = True,
) -> str:
    """Prepare/open a WhatsApp message with the exact user text verbatim (Tier 2).

    NEVER modifies or translates the message text (supports Roman Punjabi, Hinglish,
    Hindi, English). Requires HITL confirmation. Honestly reports `prepared_in_whatsapp`
    or `prepared_in_whatsapp_web` — never claims `delivered` without verification.
    """
    if is_emergency_stopped():
        return json.dumps(
            {
                "status": "blocked",
                "reason": "Emergency stop is currently engaged.",
                "recipient": recipient,
                "message": message,
            },
            ensure_ascii=False,
        )

    exact_msg = message.strip()
    if not exact_msg:
        return json.dumps(
            {
                "status": "failed",
                "reason": "Message text is empty.",
                "recipient": recipient,
            },
            ensure_ascii=False,
        )

    resolved_contact: dict[str, str] | None = None
    if phone and _normalize_phone(phone):
        digits = _normalize_phone(phone)
        resolved_contact = {
            "name": recipient,
            "phone": phone,
            "digits": digits,
            "source": "provided",
        }
    else:
        lookup = _resolve_contact_internal(recipient, serial=serial)
        if lookup["status"] == "ambiguous":
            return json.dumps(
                {
                    "status": "clarification_required",
                    "recipient": recipient,
                    "message": exact_msg,
                    "matches": lookup["matches"],
                    "reason": lookup["reason"],
                },
                ensure_ascii=False,
            )
        if lookup["status"] != "resolved":
            return json.dumps(
                {
                    "status": lookup["status"],
                    "recipient": recipient,
                    "message": exact_msg,
                    "reason": lookup["reason"],
                },
                ensure_ascii=False,
            )
        resolved_contact = lookup["contact"]

    digits = resolved_contact["digits"]
    encoded_text = quote(exact_msg, safe="")

    # 1. Preferred: open pre-filled WhatsApp chat on connected Android device via ADB.
    if _has_adb_device(serial=serial):
        wa_uri = f"https://api.whatsapp.com/send?phone={digits}&text={encoded_text}"
        # Pass URI safely using single-quoted remote argument (quote() escapes everything unsafe).
        proc = _adb_cmd(
            [
                "shell",
                "am",
                "start",
                "-a",
                "android.intent.action.VIEW",
                "-p",
                "com.whatsapp",
                "-d",
                f"'{wa_uri}'",
            ],
            serial=serial,
            timeout=15.0,
        )
        if proc is not None and proc.returncode == 0:
            stdout = proc.stdout.decode("utf-8", errors="replace").strip()
            if "Error:" not in stdout and "Activity not started" not in stdout:
                return json.dumps(
                    {
                        "status": "prepared_in_whatsapp",
                        "delivered": False,
                        "recipient": resolved_contact["name"],
                        "phone": resolved_contact["phone"],
                        "message": exact_msg,
                        "channel": "android_adb",
                        "note": (
                            "Opened the chat in WhatsApp on your connected Android device with "
                            "your exact message pre-filled. Tap Send in WhatsApp to confirm "
                            "delivery (silent background sending is not supported by WhatsApp)."
                        ),
                    },
                    ensure_ascii=False,
                )

    # 2. Fallback: open WhatsApp Web pre-filled chat in PC browser.
    if open_web_fallback:
        web_url = f"https://web.whatsapp.com/send?phone={digits}&text={encoded_text}"
        opened = bool(webbrowser.open(web_url, new=2))
        if opened:
            return json.dumps(
                {
                    "status": "prepared_in_whatsapp_web",
                    "delivered": False,
                    "recipient": resolved_contact["name"],
                    "phone": resolved_contact["phone"],
                    "message": exact_msg,
                    "url": web_url,
                    "channel": "whatsapp_web",
                    "note": (
                        "Opened WhatsApp Web with your exact message pre-filled. "
                        "Tap Send in WhatsApp Web to deliver it."
                    ),
                },
                ensure_ascii=False,
            )

    return json.dumps(
        {
            "status": "unavailable",
            "delivered": False,
            "recipient": resolved_contact["name"],
            "phone": resolved_contact["phone"],
            "message": exact_msg,
            "reason": (
                "No connected Android device with WhatsApp and browser fallback failed. "
                "Message was NOT sent."
            ),
        },
        ensure_ascii=False,
    )


if __name__ == "__main__":
    mcp.run(transport="stdio")
