"""Security primitives: constant-time Bearer auth and canonical path sandboxing."""

from __future__ import annotations

import re
import secrets
from pathlib import Path
from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from liteagent.config import Settings, get_settings

_bearer_scheme = HTTPBearer(auto_error=False)


def verify_bearer_token(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> str:
    """Validate Authorization: Bearer <token> using constant-time secrets.compare_digest."""
    expected = settings.api_token.get_secret_value().strip()
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid Bearer token.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not secrets.compare_digest(credentials.credentials, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Bearer token.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return credentials.credentials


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
