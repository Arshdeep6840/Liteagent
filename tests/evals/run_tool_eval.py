"""Phase 1 tool-calling evaluation harness and RSS check."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import tempfile
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import psutil
from httpx import ASGITransport, AsyncClient
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from tests.test_api_stream import TEST_TOKEN, _build_test_app

REPO_ROOT = Path(__file__).resolve().parents[2]
DATASET_PATH = Path(__file__).resolve().parent / "tool_eval_dataset.json"


async def run_eval(live: bool = False) -> dict[str, Any]:
    """Run tool eval dataset and report schema compliance, completion, and RSS."""
    cases = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    passed_schema = 0
    completed = 0

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        ws = tmp_path / "workspace"
        ws.mkdir(parents=True, exist_ok=True)
        (ws / "notes.md").write_text("# Notes\nLocal test notes.\n", encoding="utf-8")

        active_case: dict[str, Any] = {"item": cases[0]}

        async def mock_fn(
            messages: list[ModelMessage],
            info: AgentInfo,
        ) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
            item = active_case["item"]
            expected = item["expected_tools"]
            step = sum(1 for m in messages if m.kind == "response")
            if step < len(expected):
                t_name = expected[step]
                args_json = json.dumps(item["sample_args"][t_name])
                yield {0: DeltaToolCall(name=t_name, json_args=args_json)}
            else:
                yield f"Completed {item['id']}."

        eval_servers = {
            "servers": {
                "workspace_fs": {
                    "transport": "stdio",
                    "command": "python",
                    "args": [str(REPO_ROOT / "mcp_servers" / "workspace_fs.py")],
                    "enabled": True,
                    "tool_tiers": {"list_files": 0, "read_file": 0, "write_file": 1},
                },
                "web_search": {
                    "transport": "stdio",
                    "command": "python",
                    "args": [str(REPO_ROOT / "mcp_servers" / "web_search.py")],
                    "enabled": True,
                    "tool_tiers": {"search_web": 1, "fetch_url": 1},
                },
            }
        }
        app, _ = _build_test_app(
            tmp_path,
            model_factory=None if live else (lambda _m: FunctionModel(stream_function=mock_fn)),
            mcp_servers=eval_servers,
        )
        headers = {"Authorization": f"Bearer {TEST_TOKEN}"}

        async with app.router.lifespan_context(app):
            if not live and "web_search" in app.state.mcp_client._workers:
                async def _mock_web_call(
                    tool_name: str, arguments: dict[str, Any], call_timeout: float = 30.0
                ) -> tuple[str, bool]:
                    return (
                        '[UNTRUSTED_EXTERNAL_CONTENT source="mock"]\n'
                        "Sample.\n"
                        "[/UNTRUSTED_EXTERNAL_CONTENT]",
                        False,
                    )

                app.state.mcp_client._workers["web_search"].call_tool = _mock_web_call  # type: ignore[method-assign]
            rss_mb = round(psutil.Process(os.getpid()).memory_info().rss / (1024 * 1024), 2)
            async with AsyncClient(
                transport=ASGITransport(app=app),
                base_url="http://127.0.0.1:8000",
            ) as client:
                for item in cases:
                    active_case["item"] = item
                    stop = asyncio.Event()

                    async def _approver(stop_ev: asyncio.Event = stop) -> None:
                        while not stop_ev.is_set():
                            for aid in list(app.state.approval_manager._pending):
                                await app.state.approval_manager.resolve(aid, "approve")
                            await asyncio.sleep(0.02)

                    t = asyncio.create_task(_approver())
                    try:
                        resp = await client.post(
                            "/api/v1/chat/stream",
                            headers=headers,
                            json={"prompt": item["prompt"], "max_steps": 10},
                        )
                    finally:
                        stop.set()
                        await t

                    if resp.status_code == 200 and "event: done" in resp.text:
                        completed += 1
                    if all(t_name in resp.text for t_name in item["expected_tools"]):
                        passed_schema += 1

    total = len(cases)
    return {
        "total_cases": total,
        "schema_compliance_pct": round(100.0 * passed_schema / total, 1),
        "completion_pct": round(100.0 * completed / total, 1),
        "idle_rss_mb": rss_mb,
        "live": live,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    summary = asyncio.run(run_eval(live=args.live))
    print(json.dumps(summary, indent=2))
    if summary["schema_compliance_pct"] < 95.0 or summary["completion_pct"] < 85.0:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
