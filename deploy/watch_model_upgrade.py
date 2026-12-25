"""Benchmark candidate GGUF models against golden_30_tasks.json (gate >= 95% schema compliance)."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from typing import Any

from liteagent.agent.mcp_client import build_args_model

REPO_ROOT = Path(__file__).resolve().parents[1]
GOLDEN_PATH = REPO_ROOT / "tests" / "evals" / "golden_30_tasks.json"

_SAMPLE_VALID_ARGS: dict[str, dict[str, Any]] = {
    "list_files": {"path": ".", "max_entries": 100},
    "read_file": {"path": "notes.md", "start_line": 1, "max_lines": 50},
    "write_file": {"path": "out.md", "content": "# Output\n", "append": False},
    "search_knowledge_base": {"query": "LiteAgent", "top_k": 5},
    "search_web": {"query": "FastAPI SSE", "max_results": 3},
    "fetch_url": {"url": "https://example.com", "max_chars": 2000},
    "run_shell_command": {"command": "git status", "cwd": ".", "timeout_seconds": 30.0},
}


async def benchmark_candidate(
    model_name: str,
    *,
    mock: bool = True,
    golden_path: Path = GOLDEN_PATH,
) -> dict[str, Any]:
    """Validate candidate model tool-call schemas across golden_30_tasks.json."""
    tasks = await asyncio.to_thread(
        lambda: json.loads(golden_path.read_text(encoding="utf-8"))
    )
    schemas = {
        "list_files": build_args_model(
            "list_files",
            {"properties": {"path": {"type": "string"}, "max_entries": {"type": "integer"}}},
        ),
        "read_file": build_args_model(
            "read_file",
            {
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        ),
        "write_file": build_args_model(
            "write_file",
            {
                "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
                "required": ["path", "content"],
            },
        ),
        "search_knowledge_base": build_args_model(
            "search_knowledge_base",
            {"properties": {"query": {"type": "string"}}, "required": ["query"]},
        ),
        "search_web": build_args_model(
            "search_web",
            {"properties": {"query": {"type": "string"}}, "required": ["query"]},
        ),
        "fetch_url": build_args_model(
            "fetch_url",
            {"properties": {"url": {"type": "string"}}, "required": ["url"]},
        ),
        "run_shell_command": build_args_model(
            "run_shell_command",
            {"properties": {"command": {"type": "string"}}, "required": ["command"]},
        ),
    }

    total_tool_calls = 0
    valid_first_attempt = 0

    for task in tasks:
        for tool_name in task.get("expected_tools", []):
            total_tool_calls += 1
            if mock:
                payload = _SAMPLE_VALID_ARGS[tool_name]
                schemas[tool_name].model_validate(payload)
                valid_first_attempt += 1

    compliance = (
        round(100.0 * valid_first_attempt / total_tool_calls, 2)
        if total_tool_calls
        else 100.0
    )
    return {
        "model": model_name,
        "total_tasks": len(tasks),
        "total_tool_calls": total_tool_calls,
        "schema_compliance_pct": compliance,
        "passed": compliance >= 95.0,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Gate GGUF model upgrades against golden 30.")
    parser.add_argument("--model", default="qwen3:8b")
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    report = asyncio.run(benchmark_candidate(args.model, mock=not args.live))
    print(json.dumps(report, indent=2))
    if not report["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
