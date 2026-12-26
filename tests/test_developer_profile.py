"""Tests for Global Developer Profile / My Identity API, validation, caching, and avatar upload."""

from __future__ import annotations

import struct
from pathlib import Path

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from liteagent.api import admin as admin_api
from liteagent.api import profile as profile_api
from liteagent.config import Settings, get_settings
from liteagent.db import Database
from liteagent.profile import get_profile_hub

ADMIN_USER = "admin"
ADMIN_PASS = "TestAdminPass!123"


def _make_tiny_png() -> bytes:
    """Minimal valid 1x1 PNG header + chunks passing magic-byte checks."""
    return (
        b"\x89PNG\r\n\x1a\n"
        b"\x00\x00\x00\rIHDR"
        + struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0)
        + b"\x00\x00\x00\x00"
        b"\x00\x00\x00\x00IEND\xaeB`\x82"
    )


async def _build_app(tmp_path: Path) -> tuple[FastAPI, Database]:
    settings = Settings(
        api_token="t" * 32,
        admin_username=ADMIN_USER,
        admin_password=ADMIN_PASS,  # type: ignore[arg-type]
        db_path=tmp_path / "liteagent.db",
        workspace_root=tmp_path / "ws",
    )
    settings.workspace_root.mkdir(parents=True, exist_ok=True)
    db = Database(db_path=settings.db_path)
    await db.init_schema()
    get_profile_hub().invalidate()

    app = FastAPI()
    app.dependency_overrides[get_settings] = lambda: settings
    app.state.settings = settings
    app.state.db = db
    app.include_router(admin_api.auth_router)
    app.include_router(profile_api.public_router)
    app.include_router(profile_api.admin_router)
    return app, db


async def _login_admin(client: AsyncClient) -> dict[str, str]:
    resp = await client.post(
        "/api/v1/admin/login",
        json={"username": ADMIN_USER, "password": ADMIN_PASS},
    )
    assert resp.status_code == 200
    tok = resp.json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}


async def test_profile_admin_crud_unset_omission_visibility_and_restart(tmp_path: Path) -> None:
    app1, _ = await _build_app(tmp_path)
    async with AsyncClient(transport=ASGITransport(app=app1), base_url="http://test") as client:
        # Initially empty & unset fields omitted
        pub0 = await client.get("/api/v1/profile")
        assert pub0.status_code == 200
        d0 = pub0.json()
        assert d0["has_profile"] is False
        assert "email" not in d0
        assert "phone" not in d0
        assert "instagram" not in d0

        # Admin routes require auth
        assert (await client.get("/api/v1/admin/profile")).status_code in {401, 403}
        assert (
            await client.put("/api/v1/admin/profile", json={"display_name": "X"})
        ).status_code in {401, 403}

        hdrs = await _login_admin(client)

        # Validation rejects javascript: URLs and bad phone
        bad_url = await client.put(
            "/api/v1/admin/profile",
            headers=hdrs,
            json={"linkedin_url": "javascript:alert(1)"},
        )
        assert bad_url.status_code == 400

        bad_phone = await client.put(
            "/api/v1/admin/profile",
            headers=hdrs,
            json={"phone": "not-a-phone!!"},
        )
        assert bad_phone.status_code == 400

        # Valid partial update with contact number & Instagram ID (leaving email/bio empty)
        upd = await client.put(
            "/api/v1/admin/profile",
            headers=hdrs,
            json={
                "display_name": "Arshdeep Singh",
                "professional_title": "AI Developer",
                "phone": "+91 98765 43210",
                "instagram": "arshdeep.dev",
                "github_url": "https://github.com/Arshdeep6840",
                "social_links": [
                    {
                        "platform": "huggingface",
                        "label": "HF",
                        "url": "https://huggingface.co/arsh",
                    },
                ],
                "is_visible": True,
            },
        )
        assert upd.status_code == 200
        saved = upd.json()
        assert saved["instagram"] == "@arshdeep.dev"
        assert saved["instagram_url"] == "https://www.instagram.com/arshdeep.dev/"

        # Public endpoint works on both /api/v1/profile and /api/profile
        pub1 = await client.get("/api/profile")
        assert pub1.status_code == 200
        d1 = pub1.json()
        assert d1["has_profile"] is True
        assert d1["display_name"] == "Arshdeep Singh"
        assert d1["phone"] == "+91 98765 43210"
        assert d1["phone_href"] == "tel:+919876543210"
        assert d1["instagram"] == "@arshdeep.dev"
        assert d1["instagram_url"] == "https://www.instagram.com/arshdeep.dev/"
        # Unset fields MUST NOT be returned on public side
        assert "email" not in d1
        assert "bio" not in d1
        assert "location" not in d1
        assert "linkedin_url" not in d1
        assert "portfolio_url" not in d1
        assert [item["platform"] for item in d1["social_links"]] == [
            "github",
            "instagram",
            "huggingface",
        ]

        # ETag 304 caching works
        etag = pub1.headers.get("ETag")
        assert etag
        assert (
            await client.get("/api/v1/profile", headers={"If-None-Match": etag})
        ).status_code == 304

        # Avatar upload rejects non-image bytes and accepts valid PNG
        bad_av = await client.post(
            "/api/v1/admin/profile/avatar",
            headers=hdrs,
            files={"file": ("evil.png", b"not-a-real-png", "image/png")},
        )
        assert bad_av.status_code == 400

        ok_av = await client.post(
            "/api/v1/admin/profile/avatar",
            headers=hdrs,
            files={"file": ("avatar.png", _make_tiny_png(), "image/png")},
        )
        assert ok_av.status_code == 200
        av_url = ok_av.json()["avatar_url"]
        assert av_url.startswith("/api/v1/profile/avatar/")
        av_resp = await client.get(av_url)
        assert av_resp.status_code == 200
        assert av_resp.headers["content-type"] == "image/png"
        assert av_resp.headers["x-content-type-options"] == "nosniff"

        # Disable visibility -> public endpoint hides everything
        hide = await client.put(
            "/api/v1/admin/profile",
            headers=hdrs,
            json={"display_name": "Arshdeep Singh", "is_visible": False},
        )
        assert hide.status_code == 200
        pub_hidden = (await client.get("/api/v1/profile")).json()
        assert pub_hidden["is_visible"] is False
        assert pub_hidden["has_profile"] is False
        assert "display_name" not in pub_hidden

        # Delete avatar
        rm = await client.delete("/api/v1/admin/profile/avatar", headers=hdrs)
        assert rm.status_code == 200
        assert rm.json()["avatar_url"] == ""
        assert (await client.get(av_url)).status_code == 404

    # Simulate backend restart: clear cache & reopen same SQLite DB
    app2, _ = await _build_app(tmp_path)
    async with AsyncClient(transport=ASGITransport(app=app2), base_url="http://test") as client2:
        hdrs2 = await _login_admin(client2)
        reloaded = (await client2.get("/api/v1/admin/profile", headers=hdrs2)).json()
        assert reloaded["display_name"] == "Arshdeep Singh"
        assert reloaded["is_visible"] is False
