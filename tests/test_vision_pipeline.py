"""Phase 4 tests for vision preprocessing (EXIF strip, 1280px, 10MB), routing, and metrics."""

from __future__ import annotations

import base64
import io
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from PIL import Image
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, FunctionModel

from deploy.watch_model_upgrade import benchmark_candidate
from liteagent.api import metrics
from liteagent.vision import preprocess_image
from tests.test_api_stream import TEST_TOKEN, _build_test_app


def test_preprocess_image_strips_exif_downscales_and_enforces_10mb() -> None:
    # Invalid MIME / non-image rejected
    with pytest.raises(ValueError, match="Unsupported"):
        preprocess_image(b"not an image")

    gif_buf = io.BytesIO()
    Image.new("RGB", (32, 32), color=(1, 2, 3)).save(gif_buf, format="GIF")
    with pytest.raises(ValueError, match="Unsupported image format"):
        preprocess_image(gif_buf.getvalue())

    # Oversized > 10 MB rejected
    with pytest.raises(ValueError, match="10 MB"):
        preprocess_image(b"x" * (10 * 1024 * 1024 + 1))

    # Build 2560x1600 image with EXIF tag 0x010E (ImageDescription)
    img = Image.new("RGB", (2560, 1600), color=(20, 120, 220))
    exif = Image.Exif()
    exif[0x010E] = "Sensitive GPS / Camera Metadata"
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif)

    cleaned_bytes, mime = preprocess_image(buf.getvalue())
    assert mime == "image/jpeg"

    out_img = Image.open(io.BytesIO(cleaned_bytes))
    assert max(out_img.size) == 1280
    assert len(out_img.getexif()) == 0


async def test_multimodal_chat_routes_to_vision_model_and_records_metrics(tmp_path: Path) -> None:
    seen_models: list[str] = []

    async def vision_fn(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        yield "I see a blue rectangle."

    def _model_factory(model_name: str) -> FunctionModel:
        seen_models.append(model_name)
        return FunctionModel(stream_function=vision_fn)

    app, settings = _build_test_app(tmp_path, model_factory=_model_factory)
    client_mount = next(
        (r for r in app.router.routes if getattr(r, "name", None) == "client"),
        None,
    )
    if client_mount is not None:
        app.router.routes.remove(client_mount)
    app.include_router(metrics.router)
    if client_mount is not None:
        app.router.routes.append(client_mount)
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}

    img = Image.new("RGB", (400, 300), color=(0, 0, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    b64_img = base64.b64encode(buf.getvalue()).decode("ascii")

    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://127.0.0.1:8000",
        ) as client:
            resp = await client.post(
                "/api/v1/chat/stream",
                headers=headers,
                json={"prompt": "What is in this image?", "images": [b64_img]},
            )
            assert resp.status_code == 200
            assert "blue rectangle" in resp.text
            assert seen_models == [settings.vision_model]

            m = await client.get("/api/v1/metrics", headers=headers)
            assert m.status_code == 200
            m_json = m.json()
            assert m_json["total_runs"] >= 1
            assert m_json["rss_mb"] < 300.0

            # Confirm raw base64 image was NOT stored in SQLite messages.content
            sess = (await app.state.db.list_sessions())[0]
            msgs = await app.state.db.get_messages(sess["id"])
            assert all(b64_img not in str(row["content"]) for row in msgs)


async def test_watch_model_upgrade_benchmark() -> None:
    report = await benchmark_candidate("qwen3:8b", mock=True)
    assert report["total_tasks"] == 30
    assert report["schema_compliance_pct"] >= 95.0
    assert report["passed"] is True
