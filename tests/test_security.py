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


def test_llm_api_key_and_docker_networking_config() -> None:
    from liteagent.providers.ollama import OllamaProvider

    local = Settings(api_token=VALID_TOKEN)
    assert local.resolved_llm_api_key == "local-unused"
    assert local.llm_auth_headers == {"Authorization": "Bearer local-unused"}
    local_provider = OllamaProvider(
        base_url=local.llm_base_url,
        api_key=local.resolved_llm_api_key,
    )
    assert local_provider._auth_headers() == {}

    remote = Settings(
        api_token=VALID_TOKEN,
        llm_base_url="https://llm.example.com/v1",
        llm_api_key="sk-test-remote-key",
    )
    assert remote.resolved_llm_api_key == "sk-test-remote-key"
    assert remote.llm_auth_headers == {"Authorization": "Bearer sk-test-remote-key"}
    remote_provider = OllamaProvider(
        base_url=remote.llm_base_url,
        api_key=remote.resolved_llm_api_key,
    )
    assert remote_provider._auth_headers() == {
        "Authorization": "Bearer sk-test-remote-key"
    }

    repo_root = Path(__file__).resolve().parents[1]
    dockerfile = (repo_root / "deploy" / "Dockerfile.hub").read_text(encoding="utf-8")
    assert "LITEAGENT_HOST=0.0.0.0" in dockerfile
    assert "LITEAGENT_ALLOW_NON_LOOPBACK=true" in dockerfile
    assert "--host 127.0.0.1" not in dockerfile
    assert 'CMD ["uv", "run", "--no-sync", "liteagent"]' in dockerfile

    compose = (repo_root / "deploy" / "docker-compose.hub.yml").read_text(encoding="utf-8")
    assert "LITEAGENT_HOST: 0.0.0.0" in compose
    assert 'LITEAGENT_ALLOW_NON_LOOPBACK: "true"' in compose
    assert "host.docker.internal:host-gateway" in compose
    assert '"127.0.0.1:8000:8000"' in compose


def test_production_deployment_configs_and_cors_csv(monkeypatch: pytest.MonkeyPatch) -> None:
    import json

    monkeypatch.setenv("PORT", "9123")
    monkeypatch.setenv(
        "LITEAGENT_CORS_ORIGINS",
        "https://liteagent.vercel.app, https://app.example.com",
    )
    cfg = Settings(api_token=VALID_TOKEN, scheduler_enabled=False)
    assert cfg.port == 9123
    assert cfg.cors_origins == ["https://liteagent.vercel.app", "https://app.example.com"]
    assert cfg.scheduler_enabled is False

    repo_root = Path(__file__).resolve().parents[1]
    vercel = json.loads((repo_root / "vercel.json").read_text(encoding="utf-8"))
    assert vercel["outputDirectory"] == "client"
    assert any(r["source"] == "/admin/(.*)" for r in vercel["rewrites"])
    assert (repo_root / ".dockerignore").is_file()
    assert (repo_root / "docker-compose.yml").is_file()
    assert (repo_root / "client" / "js" / "config.js").is_file()
    assert (repo_root / "client" / "js" / "runtime-config.js").is_file()
    assert (repo_root / "docs" / "DEPLOYMENT.md").is_file()
