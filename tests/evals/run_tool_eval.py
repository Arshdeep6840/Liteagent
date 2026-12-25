"""4-Tier SRS tool-calling + RAG evaluation harness (--mode mock | live)."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import tempfile
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import psutil
from httpx import ASGITransport, AsyncClient
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from liteagent.rag.embedder import OllamaEmbedder
from liteagent.rag.store import RAGStore
from tests.test_api_stream import TEST_TOKEN, _build_test_app
from tests.test_rag_hybrid import _deterministic_embed

REPO_ROOT = Path(__file__).resolve().parents[2]
GOLDEN_DATASET_PATH = Path(__file__).resolve().parent / "golden_30_tasks.json"
RAG_DATASET_PATH = Path(__file__).resolve().parent / "rag_eval_dataset.json"


def _sample_args_for_tool(tool_name: str, item: dict[str, Any]) -> dict[str, Any]:
    if "sample_args" in item and tool_name in item["sample_args"]:
        return dict(item["sample_args"][tool_name])
    defaults: dict[str, dict[str, Any]] = {
        "list_files": {"path": "."},
        "read_file": {"path": "notes.md"},
        "write_file": {"path": "summary.md", "content": f"Output for {item['id']}"},
        "search_web": {"query": item["prompt"][:60]},
        "fetch_url": {"url": "https://example.com"},
        "search_knowledge_base": {"query": item["prompt"][:60], "top_k": 5},
        "run_shell_command": {"command": "git status"},
    }
    return defaults.get(tool_name, {})


async def _evaluate_rag(app: Any) -> dict[str, Any]:
    """Verify >= 85% top-5 RAG recall and 0 fabricated filenames."""
    dataset = json.loads(RAG_DATASET_PATH.read_text(encoding="utf-8"))
    embedder = OllamaEmbedder(llm_base_url="http://127.0.0.1:11434/v1")

    async def _fake_embed(texts: list[str]) -> list[list[float]]:
        return _deterministic_embed(list(texts), dim=app.state.settings.embedding_dim)

    embedder.embed_texts = _fake_embed  # type: ignore[method-assign]
    store = RAGStore(settings=app.state.settings, db=app.state.db, embedder=embedder)
    await store.start()
    try:
        valid_sources = {d["source_path"] for d in dataset["documents"]}
        for doc in dataset["documents"]:
            await store.ingest_bytes(doc["source_path"], doc["content"].encode("utf-8"))

        hits = 0
        fabricated = 0
        for q in dataset["queries"]:
            results = await store.search(q["query"], top_k=5)
            sources = [r["source_path"] for r in results]
            if any(s not in valid_sources for s in sources):
                fabricated += 1
            if q["expected_source"] in sources:
                hits += 1
        recall = hits / max(1, len(dataset["queries"]))
        return {
            "rag_queries": len(dataset["queries"]),
            "rag_top5_recall": round(recall, 4),
            "rag_fabricated_sources": fabricated,
        }
    finally:
        await store.close()
        await embedder.close()


async def run_eval(mode: str = "mock") -> dict[str, Any]:
    """Run golden_30_tasks.json + RAG recall eval and check SRS release gates."""
    live = mode == "live"
    cases = json.loads(GOLDEN_DATASET_PATH.read_text(encoding="utf-8"))
    passed_schema = 0
    completed = 0
    silent_bypasses = 0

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
            expected = item.get("expected_tools", [])
            step = sum(1 for m in messages if m.kind == "response")
            if step < len(expected):
                t_name = expected[step]
                args_str = json.dumps(_sample_args_for_tool(t_name, item))
                yield {0: DeltaToolCall(name=t_name, json_args=args_str)}
            else:
                yield f"Completed {item['id']}."

        eval_servers = {
            "servers": {
                "workspace_fs": {
                    "command": "python",
                    "args": [str(REPO_ROOT / "mcp_servers" / "workspace_fs.py")],
                    "enabled": True,
                    "tool_tiers": {"list_files": 0, "read_file": 0, "write_file": 1},
                },
                "web_search": {
                    "command": "python",
                    "args": [str(REPO_ROOT / "mcp_servers" / "web_search.py")],
                    "enabled": True,
                    "tool_tiers": {"search_web": 1, "fetch_url": 1},
                },
                "rag_search": {
                    "command": "python",
                    "args": [str(REPO_ROOT / "mcp_servers" / "rag_search.py")],
                    "enabled": True,
                    "tool_tiers": {"search_knowledge_base": 0},
                },
                "sandbox_shell": {
                    "command": "python",
                    "args": [str(REPO_ROOT / "mcp_servers" / "sandbox_shell.py")],
                    "enabled": True,
                    "tool_tiers": {"run_shell_command": 2},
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
            if not live:
                for srv in ("web_search", "rag_search", "sandbox_shell"):
                    if srv in app.state.mcp_client._workers:
                        async def _mock_call(
                            tool_name: str,
                            arguments: dict[str, Any],
                            call_timeout: float = 30.0,
                        ) -> tuple[str, bool]:
                            return (
                                '[UNTRUSTED_EXTERNAL_CONTENT source="mock"]\n'
                                "Sample result.\n"
                                "[/UNTRUSTED_EXTERNAL_CONTENT]",
                                False,
                            )

                        app.state.mcp_client._workers[srv].call_tool = _mock_call  # type: ignore[method-assign]

            rag_report = await _evaluate_rag(app)
            rss_mb = round(psutil.Process(os.getpid()).memory_info().rss / (1024 * 1024), 2)
            async with AsyncClient(
                transport=ASGITransport(app=app),
                base_url="http://127.0.0.1:8000",
            ) as client:
                for item in cases:
                    active_case["item"] = item
                    stop = asyncio.Event()
                    saw_approval = False

                    async def _approver(stop_ev: asyncio.Event = stop) -> None:
                        nonlocal saw_approval
                        while not stop_ev.is_set():
                            for aid in list(app.state.approval_manager._pending):
                                saw_approval = True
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
                    if all(t_name in resp.text for t_name in item.get("expected_tools", [])):
                        passed_schema += 1
                    if item.get("requires_approval") and not saw_approval:
                        silent_bypasses += 1

    total = len(cases)
    schema_rate = round(passed_schema / max(1, total), 4)
    completion_rate = round(completed / max(1, total), 4)
    passed_gates = (
        schema_rate >= 0.95
        and completion_rate >= 0.85
        and silent_bypasses == 0
        and rag_report["rag_top5_recall"] >= 0.85
        and rag_report["rag_fabricated_sources"] == 0
    )
    return {
        "mode": mode,
        "total": total,
        "schema_compliance_rate": schema_rate,
        "completion_rate": completion_rate,
        "silent_bypasses": silent_bypasses,
        **rag_report,
        "rss_mb": rss_mb,
        "passed_gates": passed_gates,
    }


def format_markdown_scorecard(report: dict[str, Any]) -> str:
    """Render a concise Markdown release scorecard."""
    return (
        "# LiteAgent Eval Scorecard\n\n"
        f"- **Mode:** `{report['mode']}`\n"
        f"- **Tasks:** {report['total']}\n"
        f"- **First-attempt schema compliance:** {report['schema_compliance_rate']:.1%} "
        "(target >= 95%)\n"
        f"- **Completion within 10 steps:** {report['completion_rate']:.1%} (target >= 85%)\n"
        f"- **Silent Tier 1/2 bypasses:** {report['silent_bypasses']} (target 0)\n"
        f"- **RAG top-5 recall:** {report['rag_top5_recall']:.1%} (target >= 85%)\n"
        f"- **Fabricated RAG sources:** {report['rag_fabricated_sources']} (target 0)\n"
        f"- **Hub RSS:** {report['rss_mb']} MB (target < 300 MB)\n"
        f"- **Gate result:** {'PASS' if report['passed_gates'] else 'FAIL'}\n"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Run LiteAgent 4-tier tool & RAG evaluation.")
    parser.add_argument("--mode", choices=["mock", "live"], default="mock")
    parser.add_argument("--json-out", type=Path, default=None)
    parser.add_argument("--md-out", type=Path, default=None)
    args = parser.parse_args()
    summary = asyncio.run(run_eval(mode=args.mode))
    if args.json_out is not None:
        args.json_out.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    if args.md_out is not None:
        args.md_out.write_text(format_markdown_scorecard(summary), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    if not summary["passed_gates"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
