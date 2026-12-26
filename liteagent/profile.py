"""Centralized Developer Profile validation, caching, avatar handling, and SSE pub/sub."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from uuid import uuid4

from fastapi.sse import ServerSentEvent

MAX_AVATAR_BYTES = 2 * 1024 * 1024  # 2 MB
MAX_SOCIAL_LINKS = 12
AVATAR_FILENAME_RE = re.compile(r"^[a-f0-9]{32}\.(png|jpg|webp)$")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE_ALLOWED_RE = re.compile(r"^[+\d][\d\s\-()]{5,23}$")
_IG_HANDLE_RE = re.compile(r"^[A-Za-z0-9._]{1,30}$")

ALLOWED_PLATFORMS: dict[str, str] = {
    "linkedin": "LinkedIn",
    "github": "GitHub",
    "instagram": "Instagram",
    "twitter": "X / Twitter",
    "x": "X / Twitter",
    "youtube": "YouTube",
    "medium": "Medium",
    "huggingface": "Hugging Face",
    "website": "Website",
    "portfolio": "Portfolio",
    "other": "Link",
}


def sanitize_text(value: str | None, *, max_len: int, multiline: bool = False) -> str:
    """Strip control characters and normalize whitespace safely."""
    raw = _CONTROL_CHARS_RE.sub("", str(value or ""))
    if multiline:
        lines = [line.rstrip() for line in raw.replace("\r\n", "\n").split("\n")]
        cleaned = "\n".join(lines).strip()
    else:
        cleaned = " ".join(raw.split()).strip()
    return cleaned[:max_len]


def validate_http_url(value: str | None, field_label: str) -> str:
    """Allow empty or valid http/https URLs only (blocks javascript:/file:/data:)."""
    cleaned = sanitize_text(value, max_len=500)
    if not cleaned:
        return ""
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise ValueError(f"{field_label} must be a valid http:// or https:// URL.")
    if any(ch.isspace() for ch in cleaned):
        raise ValueError(f"{field_label} must not contain spaces.")
    return cleaned


def validate_email(value: str | None) -> str:
    """Validate optional email address."""
    cleaned = sanitize_text(value, max_len=160)
    if not cleaned:
        return ""
    if not _EMAIL_RE.match(cleaned):
        raise ValueError("Email address is invalid.")
    return cleaned


def validate_phone(value: str | None) -> str:
    """Validate optional contact phone number."""
    cleaned = sanitize_text(value, max_len=32)
    if not cleaned:
        return ""
    if not _PHONE_ALLOWED_RE.match(cleaned):
        raise ValueError(
            "Contact number must contain 6–24 digits and optional +, spaces, dashes, or ()."
        )
    return cleaned


def phone_to_tel_href(phone: str) -> str:
    """Convert a display phone number into a safe tel: URI."""
    cleaned = (phone or "").strip()
    if not cleaned:
        return ""
    digits = re.sub(r"[^\d+]", "", cleaned)
    return f"tel:{digits}" if digits else ""


def validate_instagram(value: str | None) -> str:
    """Accept an empty value, @handle, handle, or valid instagram.com URL."""
    cleaned = sanitize_text(value, max_len=200)
    if not cleaned:
        return ""
    if cleaned.lower().startswith(("http://", "https://")):
        parsed = urlparse(cleaned)
        host = (parsed.hostname or "").lower()
        if host not in {"instagram.com", "www.instagram.com", "m.instagram.com"}:
            raise ValueError("Instagram URL must point to instagram.com or be an @username.")
        handle = parsed.path.strip("/").split("/")[0].lstrip("@")
        if not handle or not _IG_HANDLE_RE.match(handle):
            raise ValueError("Instagram profile handle in URL is invalid.")
        return f"@{handle}"
    handle = cleaned.lstrip("@")
    if not _IG_HANDLE_RE.match(handle):
        raise ValueError(
            "Instagram ID may contain only letters, numbers, dots, and underscores (max 30 chars)."
        )
    return f"@{handle}"


def instagram_url_from_handle(handle: str) -> str:
    """Convert stored @handle into canonical clickable Instagram URL."""
    clean = (handle or "").strip().lstrip("@")
    return f"https://www.instagram.com/{clean}/" if clean else ""


def validate_social_links(raw_links: list[dict[str, Any]] | None) -> list[dict[str, str]]:
    """Validate and normalize flexible custom social link entries."""
    out: list[dict[str, str]] = []
    for item in (raw_links or [])[:MAX_SOCIAL_LINKS]:
        if not isinstance(item, dict):
            continue
        platform_raw = sanitize_text(str(item.get("platform", "other")), max_len=32).lower()
        platform = platform_raw if platform_raw in ALLOWED_PLATFORMS else "other"
        raw_url = str(item.get("url", "")).strip()
        raw_label = sanitize_text(str(item.get("label", "")), max_len=40)
        if not raw_url:
            continue
        if platform == "instagram" and not raw_url.lower().startswith(("http://", "https://")):
            ig = validate_instagram(raw_url)
            url = instagram_url_from_handle(ig)
            label = raw_label or ig
        else:
            url = validate_http_url(raw_url, raw_label or ALLOWED_PLATFORMS[platform])
            label = raw_label or ALLOWED_PLATFORMS[platform]
        out.append({"platform": platform, "label": label, "url": url})
    return out


def validate_and_normalize_profile_input(payload: dict[str, Any]) -> dict[str, Any]:
    """Validate all profile fields before persisting."""
    return {
        "display_name": sanitize_text(payload.get("display_name"), max_len=80),
        "professional_title": sanitize_text(payload.get("professional_title"), max_len=100),
        "bio": sanitize_text(payload.get("bio"), max_len=600, multiline=True),
        "email": validate_email(payload.get("email")),
        "phone": validate_phone(payload.get("phone")),
        "location": sanitize_text(payload.get("location"), max_len=100),
        "portfolio_url": validate_http_url(payload.get("portfolio_url"), "Portfolio URL"),
        "website_url": validate_http_url(payload.get("website_url"), "Personal Website URL"),
        "linkedin_url": validate_http_url(payload.get("linkedin_url"), "LinkedIn URL"),
        "github_url": validate_http_url(payload.get("github_url"), "GitHub URL"),
        "instagram": validate_instagram(payload.get("instagram")),
        "social_links": validate_social_links(payload.get("social_links")),
        "is_visible": bool(payload.get("is_visible", True)),
    }


def detect_image_extension(data: bytes) -> str | None:
    """Verify uploaded avatar file type strictly by magic bytes."""
    if len(data) < 12:
        return None
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def avatars_dir_for_db(db_path: Path) -> Path:
    """Keep uploaded avatars inside data/uploads/avatars beside liteagent.db."""
    path = db_path.parent / "uploads" / "avatars"
    path.mkdir(parents=True, exist_ok=True)
    return path


def save_avatar_bytes(db_path: Path, data: bytes, old_filename: str = "") -> str:
    """Persist validated avatar image and clean up the previous file if any."""
    if not data:
        raise ValueError("Avatar image file is empty.")
    if len(data) > MAX_AVATAR_BYTES:
        raise ValueError("Avatar image must be 2 MB or smaller.")
    ext = detect_image_extension(data)
    if ext is None:
        raise ValueError("Only PNG, JPEG, and WebP images are supported.")
    folder = avatars_dir_for_db(db_path)
    filename = f"{uuid4().hex}.{ext}"
    (folder / filename).write_bytes(data)
    if old_filename and AVATAR_FILENAME_RE.match(old_filename):
        old_path = folder / old_filename
        try:
            if old_path.is_file() and old_path.resolve().parent == folder.resolve():
                old_path.unlink()
        except OSError:
            pass
    return filename


def delete_avatar_file(db_path: Path, filename: str) -> None:
    """Safely remove an existing avatar file."""
    if not filename or not AVATAR_FILENAME_RE.match(filename):
        return
    folder = avatars_dir_for_db(db_path)
    path = folder / filename
    try:
        if path.is_file() and path.resolve().parent == folder.resolve():
            path.unlink()
    except OSError:
        pass


def _empty_row() -> dict[str, Any]:
    return {
        "display_name": "",
        "avatar_filename": "",
        "professional_title": "",
        "bio": "",
        "email": "",
        "phone": "",
        "location": "",
        "portfolio_url": "",
        "website_url": "",
        "linkedin_url": "",
        "github_url": "",
        "instagram": "",
        "social_links_json": "[]",
        "is_visible": 1,
        "updated_at": "",
    }


def _parse_social_json(raw: Any) -> list[dict[str, str]]:
    if isinstance(raw, list):
        return [x for x in raw if isinstance(x, dict)]
    try:
        parsed = json.loads(str(raw or "[]"))
        return [x for x in parsed if isinstance(x, dict)] if isinstance(parsed, list) else []
    except Exception:
        return []


def build_admin_profile_payload(row: dict[str, Any] | None) -> dict[str, Any]:
    """Full editable payload returned to authorized admins."""
    src = row or _empty_row()
    avatar_fn = str(src.get("avatar_filename", "") or "")
    avatar_url = f"/api/v1/profile/avatar/{avatar_fn}" if avatar_fn else ""
    ig = str(src.get("instagram", "") or "")
    return {
        "display_name": str(src.get("display_name", "") or ""),
        "avatar_url": avatar_url,
        "professional_title": str(src.get("professional_title", "") or ""),
        "bio": str(src.get("bio", "") or ""),
        "email": str(src.get("email", "") or ""),
        "phone": str(src.get("phone", "") or ""),
        "location": str(src.get("location", "") or ""),
        "portfolio_url": str(src.get("portfolio_url", "") or ""),
        "website_url": str(src.get("website_url", "") or ""),
        "linkedin_url": str(src.get("linkedin_url", "") or ""),
        "github_url": str(src.get("github_url", "") or ""),
        "instagram": ig,
        "instagram_url": instagram_url_from_handle(ig),
        "social_links": _parse_social_json(src.get("social_links_json")),
        "is_visible": bool(src.get("is_visible", 1)),
        "updated_at": str(src.get("updated_at", "") or ""),
    }


def build_public_profile_payload(row: dict[str, Any] | None) -> dict[str, Any]:
    """Public payload omitting unset fields entirely and hiding everything when disabled."""
    if not row or not bool(row.get("is_visible", 1)):
        return {
            "is_visible": False,
            "has_profile": False,
            "updated_at": str((row or {}).get("updated_at", "") or ""),
            "etag": "hidden",
        }

    display_name = str(row.get("display_name", "") or "").strip()
    avatar_fn = str(row.get("avatar_filename", "") or "").strip()
    professional_title = str(row.get("professional_title", "") or "").strip()
    bio = str(row.get("bio", "") or "").strip()
    email = str(row.get("email", "") or "").strip()
    phone = str(row.get("phone", "") or "").strip()
    location = str(row.get("location", "") or "").strip()
    portfolio_url = str(row.get("portfolio_url", "") or "").strip()
    website_url = str(row.get("website_url", "") or "").strip()
    linkedin_url = str(row.get("linkedin_url", "") or "").strip()
    github_url = str(row.get("github_url", "") or "").strip()
    instagram = str(row.get("instagram", "") or "").strip()
    custom_links = _parse_social_json(row.get("social_links_json"))

    # Unified social links array containing ONLY configured entries.
    links: list[dict[str, str]] = []
    seen_urls: set[str] = set()

    def _add_link(platform: str, label: str, url: str) -> None:
        clean = (url or "").strip()
        if not clean or clean in seen_urls:
            return
        seen_urls.add(clean)
        links.append({"platform": platform, "label": label, "url": clean})

    if linkedin_url:
        _add_link("linkedin", "LinkedIn", linkedin_url)
    if github_url:
        _add_link("github", "GitHub", github_url)
    if instagram:
        _add_link("instagram", instagram, instagram_url_from_handle(instagram))
    if portfolio_url:
        _add_link("portfolio", "Portfolio", portfolio_url)
    if website_url:
        _add_link("website", "Website", website_url)
    for item in custom_links:
        p = str(item.get("platform", "other")).lower()
        lbl = str(item.get("label") or ALLOWED_PLATFORMS.get(p, "Link"))
        _add_link(p, lbl, str(item.get("url", "")))

    # Only include keys that are actually set by the admin.
    out: dict[str, Any] = {
        "is_visible": True,
        "updated_at": str(row.get("updated_at", "") or ""),
    }
    if display_name:
        out["display_name"] = display_name
    if avatar_fn:
        out["avatar_url"] = f"/api/v1/profile/avatar/{avatar_fn}"
    if professional_title:
        out["professional_title"] = professional_title
    if bio:
        out["bio"] = bio
    if email:
        out["email"] = email
    if phone:
        out["phone"] = phone
        out["phone_href"] = phone_to_tel_href(phone)
    if location:
        out["location"] = location
    if portfolio_url:
        out["portfolio_url"] = portfolio_url
    if website_url:
        out["website_url"] = website_url
    if linkedin_url:
        out["linkedin_url"] = linkedin_url
    if github_url:
        out["github_url"] = github_url
    if instagram:
        out["instagram"] = instagram
        out["instagram_url"] = instagram_url_from_handle(instagram)
    if links:
        out["social_links"] = links

    has_any = any(
        k in out
        for k in (
            "display_name",
            "avatar_url",
            "professional_title",
            "bio",
            "email",
            "phone",
            "location",
            "social_links",
        )
    )
    out["has_profile"] = has_any
    digest = hashlib.sha256(
        json.dumps(out, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()[:16]
    out["etag"] = digest
    return out


class ProfileCacheAndBus:
    """In-memory profile cache with invalidation and live public SSE broadcast."""

    def __init__(self, max_queue_size: int = 32) -> None:
        self._public_cache: dict[str, Any] | None = None
        self._admin_cache: dict[str, Any] | None = None
        self._max_queue_size = max_queue_size
        self._subscribers: set[asyncio.Queue[ServerSentEvent]] = set()

    def get_public(self) -> dict[str, Any] | None:
        return self._public_cache

    def get_admin(self) -> dict[str, Any] | None:
        return self._admin_cache

    def set_from_row(self, row: dict[str, Any] | None) -> tuple[dict[str, Any], dict[str, Any]]:
        pub = build_public_profile_payload(row)
        adm = build_admin_profile_payload(row)
        self._public_cache = pub
        self._admin_cache = adm
        return pub, adm

    def invalidate(self) -> None:
        self._public_cache = None
        self._admin_cache = None

    def publish_update(self, public_payload: dict[str, Any]) -> None:
        if not self._subscribers:
            return
        sse = ServerSentEvent(event="profile_changed", data=public_payload)
        for queue in list(self._subscribers):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(sse)
            except asyncio.QueueFull:
                pass

    async def subscribe(
        self,
        *,
        keepalive_seconds: float = 20.0,
    ) -> AsyncIterator[ServerSentEvent]:
        queue: asyncio.Queue[ServerSentEvent] = asyncio.Queue(maxsize=self._max_queue_size)
        self._subscribers.add(queue)
        try:
            yield ServerSentEvent(event="connected", data={"ok": True})
            while True:
                try:
                    yield await asyncio.wait_for(queue.get(), timeout=keepalive_seconds)
                except TimeoutError:
                    yield ServerSentEvent(comment="keepalive")
        finally:
            self._subscribers.discard(queue)


_PROFILE_HUB = ProfileCacheAndBus()


def get_profile_hub() -> ProfileCacheAndBus:
    """Return process-wide profile cache & SSE broadcast hub."""
    return _PROFILE_HUB
