"""Security primitives: multi-user Bearer auth, RBAC guards, and path sandboxing."""

from __future__ import annotations

import base64
import hashlib
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal

from cryptography.fernet import Fernet, InvalidToken
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from liteagent.config import Settings, get_settings

_bearer_scheme = HTTPBearer(auto_error=False)
_ADMIN_SESSIONS: dict[str, tuple[str, datetime]] = {}
_ADMIN_SESSION_TTL = timedelta(hours=24)


def issue_admin_session(username: str) -> tuple[str, str]:
    """Issue a high-entropy expiring admin session token (24h TTL)."""
    raw = f"adm_{secrets.token_urlsafe(32)}"
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    expires = datetime.now(UTC) + _ADMIN_SESSION_TTL
    _ADMIN_SESSIONS[digest] = (username, expires)
    return raw, expires.isoformat()


def revoke_admin_session(raw_token: str) -> bool:
    """Revoke an active admin session token immediately."""
    digest = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    return _ADMIN_SESSIONS.pop(digest, None) is not None


def _lookup_admin_session(raw_token: str) -> str | None:
    digest = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    entry = _ADMIN_SESSIONS.get(digest)
    if entry is None:
        return None
    username, expires = entry
    if datetime.now(UTC) >= expires:
        _ADMIN_SESSIONS.pop(digest, None)
        return None
    return username


@dataclass(slots=True)
class AuthPrincipal:
    """Authenticated caller identity resolved from master token or per-user token."""

    user_id: str
    role: str
    is_admin: bool
    auth_kind: Literal["master", "user_token"]
    token_prefix: str = ""
    token_hash: str = ""


def _unauth(detail: str = "Missing or invalid Bearer token.") -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


async def get_current_principal(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> AuthPrincipal:
    """Validate master .env token or active personal hashed user token."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise _unauth()

    presented = credentials.credentials.strip()
    if not presented:
        raise _unauth()

    expected_master = settings.api_token.get_secret_value().strip()
    if secrets.compare_digest(presented, expected_master):
        principal = AuthPrincipal(
            user_id="local-owner",
            role="super_admin",
            is_admin=True,
            auth_kind="master",
            token_prefix="master",
        )
        request.state.principal = principal
        return principal

    admin_user = _lookup_admin_session(presented)
    if admin_user is not None:
        principal = AuthPrincipal(
            user_id=f"admin:{admin_user}",
            role="super_admin",
            is_admin=True,
            auth_kind="master",
            token_prefix="admin_session",
        )
        request.state.principal = principal
        return principal

    # Check per-user hashed token table (hash-only storage in SQLite).
    db = getattr(request.app.state, "db", None)
    if db is not None:
        token_hash = hashlib.sha256(presented.encode("utf-8")).hexdigest()
        record = await db.lookup_user_token(token_hash)
        if record is not None and secrets.compare_digest(
            str(record["token_hash"]), token_hash
        ):
            role = str(record["role"])
            principal = AuthPrincipal(
                user_id=str(record["user_id"]),
                role=role,
                is_admin=role in {"super_admin", "admin"},
                auth_kind="user_token",
                token_prefix=str(record["token_prefix"]),
                token_hash=token_hash,
            )
            request.state.principal = principal
            return principal

    raise _unauth("Invalid or revoked Bearer token.")


async def verify_bearer_token(
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> str:
    """Backward-compatible Bearer guard accepting master or active personal tokens."""
    return principal.user_id


async def require_admin(
    principal: Annotated[AuthPrincipal, Depends(get_current_principal)],
) -> AuthPrincipal:
    """Restrict /api/v1/admin/* strictly to super_admin / admin callers."""
    if not principal.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin privileges required.",
        )
    return principal


def resolve_safe_path(user_path: str | Path, workspace_root: Path) -> Path:
    """Resolve canonical path and block .., prefix collisions, null bytes, and symlink escapes."""
    raw_str = str(user_path)
    if "\x00" in raw_str:
        raise PermissionError("Access denied: null byte in path.")

    resolved_root = Path(workspace_root).resolve()
    candidate = Path(raw_str)
    if not candidate.is_absolute():
        candidate = resolved_root / candidate

    resolved_target = candidate.resolve(strict=False)
    if not resolved_target.is_relative_to(resolved_root):
        raise PermissionError(
            f"Access denied: '{user_path}' resolves to '{resolved_target}', "
            f"outside workspace '{resolved_root}'."
        )
    return resolved_target


_INVISIBLE_UNICODE_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\ufeff\U000e0000-\U000e007f]")
_EXT_MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\(https?://[^)]+\)", re.IGNORECASE)


def sanitize_untrusted_text(text: str) -> str:
    """Strip invisible Unicode tag/zero-width characters used to hide prompt injections."""
    return _INVISIBLE_UNICODE_RE.sub("", text)


def strip_external_markdown_images(text: str) -> str:
    """Block Markdown image-URL exfiltration links by replacing them with a safe placeholder."""
    return _EXT_MD_IMAGE_RE.sub("[external-image-blocked]", text)


def _derive_fernet_key(master_secret: str) -> bytes:
    digest = hashlib.sha256(f"liteagent-secret-box-v1:{master_secret}".encode()).digest()
    return base64.urlsafe_b64encode(digest)


def encrypt_secret(plaintext: str, master_secret: str) -> str:
    """Encrypt an API key at rest using authenticated Fernet encryption."""
    cleaned = plaintext.strip()
    if not cleaned:
        return ""
    f = Fernet(_derive_fernet_key(master_secret))
    return f.encrypt(cleaned.encode("utf-8")).decode("ascii")


def decrypt_secret(ciphertext: str, master_secret: str) -> str:
    """Decrypt a stored Fernet-encrypted API key, returning '' if empty or invalid."""
    cleaned = ciphertext.strip()
    if not cleaned:
        return ""
    try:
        f = Fernet(_derive_fernet_key(master_secret))
        return f.decrypt(cleaned.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError):
        return ""


def provider_auth_headers(provider_type: str, api_key: str) -> dict[str, str]:
    """Build outbound authentication headers for an AI provider without leaking keys."""
    key = api_key.strip()
    if not key or key == "local-unused":
        return {}
    ptype = provider_type.lower()
    if ptype == "anthropic":
        return {"x-api-key": key, "anthropic-version": "2023-06-01"}
    if ptype == "gemini":
        return {"Authorization": f"Bearer {key}", "x-goog-api-key": key}
    return {"Authorization": f"Bearer {key}"}
