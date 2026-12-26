"""Tests for TelemetryStore, FAST vs AGENT mode routing, and AST-safe math fast-path."""

from __future__ import annotations

import time

from liteagent.agent.runtime import should_use_fast_mode
from liteagent.control.fast_actions import try_fast_action
from liteagent.telemetry import RequestTrace, TelemetryStore


def test_safe_math_fast_path() -> None:
    res = try_fast_action("What is 157 * 284?")
    assert res is not None
    assert res.tool_name == "calculator"
    assert "44,588" in res.reply

    res2 = try_fast_action("157 × 284")
    assert res2 is not None and "44,588" in res2.reply

    # Rejects code injection attempts safely
    assert try_fast_action("__import__('os').system('echo hi')") is None


def test_fast_vs_agent_mode_classification() -> None:
    assert should_use_fast_mode("hi", "general", False) is True
    assert should_use_fast_mode("What is Python in 2 sentences?", "general", False) is True
    assert should_use_fast_mode("Explain recursion simply", "general", False) is True

    # Tool-oriented prompts MUST stay in AGENT MODE
    assert should_use_fast_mode("Search Python tutorials", "web_search", False) is False
    assert should_use_fast_mode("Search my uploaded PDF", "rag_search", False) is False
    assert should_use_fast_mode("Open YouTube", "device_action", False) is False
    assert should_use_fast_mode("Create a file hello.py", "general", False) is False
    assert should_use_fast_mode("Run terminal command dir", "general", False) is False
    assert should_use_fast_mode("Take a screenshot", "general", False) is False
    assert should_use_fast_mode("Describe this image", "vision", True) is False


def test_telemetry_store_aggregation_and_filters() -> None:
    store = TelemetryStore(maxlen=50)

    t0 = time.perf_counter()
    tr1 = RequestTrace(
        model="qwen3:1.7b",
        provider="ollama",
        exec_mode="fast",
        intent="general",
        ttft_ms=480.0,
        generation_ms=600.0,
        output_tokens=24,
        llm_calls=1,
    )
    store.record(tr1.finalize(t_start=t0 - 1.1, status="ok"))

    tr2 = RequestTrace(
        model="qwen3:1.7b",
        provider="ollama",
        exec_mode="agent",
        intent="web_search",
        ttft_ms=2200.0,
        generation_ms=1000.0,
        output_tokens=50,
        tool_ms=1500.0,
        llm_calls=2,
        tool_timings=[{"tool_name": "search_web", "duration_ms": 1500.0, "ok": True}],
    )
    store.record(tr2.finalize(t_start=t0 - 4.0, status="ok"))

    all_agg = store.aggregate(days=7)
    assert all_agg["count"] == 2
    assert all_agg["avg_llm_calls"] == 1.5
    assert all_agg["by_tool"][0]["tool_name"] == "search_web"
    assert len(all_agg["by_mode"]) == 2

    fast_only = store.aggregate(days=7, request_type="fast")
    assert fast_only["count"] == 1
    assert fast_only["avg_ttft_ms"] == 480.0
    assert fast_only["avg_tps"] > 0
