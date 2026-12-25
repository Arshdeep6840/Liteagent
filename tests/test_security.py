"""Security tests for config validation, Bearer auth, and canonical path sandboxing."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from liteagent.config import Settings, get_settings
from liteagent.security import resolve_safe_path, verify_bearer_token

VALID_TOKEN = "a" * 32


def test_settings_rejects_short_token_and_non_loopback() -> None:
    with pytest.raises(ValidationError):
        Settings(api_token="too-short")

    with pytest.raises(ValidationError):
        Settings(api_token=VALID_TOKEN, host="0.0.0.0")

    allowed = Settings(api_token=VALID_TOKEN, host="0.0.0.0", allow_non_loopback=True)
    assert allowed.host == "0.0.0.0"

    default_ok = Settings(api_token=VALID_TOKEN)
    assert default_ok.host == "127.0.0.1"


def test_verify_bearer_token_rejects_missing_or_wrong_tokens() -> None:
    app = FastAPI()
    test_settings = Settings(api_token=VALID_TOKEN)
    app.dependency_overrides[get_settings] = lambda: test_settings

    @app.get("/api/v1/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/v1/protected", dependencies=[Depends(verify_bearer_token)])
    def protected() -> dict[str, bool]:
        return {"ok": True}

    client = TestClient(app)
    assert client.get("/api/v1/health").status_code == 200
    assert client.get("/api/v1/protected").status_code == 401
    assert (
        client.get(
            "/api/v1/protected",
            headers={"Authorization": "Bearer " + ("b" * 32)},
        ).status_code
        == 401
    )
    assert (
        client.get(
            "/api/v1/protected",
            headers={"Authorization": f"Bearer {VALID_TOKEN}"},
        ).status_code
        == 200
    )


def test_resolve_safe_path_blocks_traversal_prefix_null_and_symlinks(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    prefix_sibling = tmp_path / "workspace_evil"
    prefix_sibling.mkdir()
    secret = prefix_sibling / "secret.txt"
    secret.write_text("top-secret", encoding="utf-8")

    # Traversal with ..
    with pytest.raises(PermissionError):
        resolve_safe_path("../workspace_evil/secret.txt", workspace)

    # Prefix collision (workspace_evil starts with workspace)
    with pytest.raises(PermissionError):
        resolve_safe_path(secret, workspace)

    # Null byte injection
    with pytest.raises(PermissionError):
        resolve_safe_path("notes.txt\x00.md", workspace)

    # Symlink escape
    symlink_path = workspace / "leak"
    symlink_path.symlink_to(secret)
    with pytest.raises(PermissionError):
        resolve_safe_path("leak", workspace)

    # Valid path inside workspace
    safe = resolve_safe_path("sub/notes.md", workspace)
    assert safe == (workspace / "sub" / "notes.md").resolve()
