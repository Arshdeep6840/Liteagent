"""High-resolution per-request latency instrumentation and in-memory telemetry aggregator."""

from __future__ import annotations

import json
import logging
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

_logger = logging.getLogger("liteagent.perf")


@dataclass(slots=True)
class ToolTiming:
    """Measured duration for a single tool invocation."""

    tool_name: str
    duration_ms: float
    ok: bool = True


@dataclass(slots=True)
class RequestTrace:
    """High-resolution stage-by-stage breakdown for one chat request (zero secrets/prompts)."""

    request_id: str = field(default_factory=lambda: uuid4().hex[:12])
    timestamp: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    model: str = ""
    provider: str = "ollama"
    exec_mode: str = "agent"  # fast | agent | fast_action | message
    intent: str = "general"
    status: str = "ok"  # ok | error | timeout | cancelled

    intent_ms: float = 0.0
    memory_ms: float = 0.0
    rag_ms: float = 0.0
    prompt_ms: float = 0.0
    mcp_prep_ms: float = 0.0
    llm_ms: float = 0.0
    ttft_ms: float | None = None
    generation_ms: float = 0.0
    tool_ms: float = 0.0
    total_ms: float = 0.0

    output_tokens: int = 0
    tokens_per_sec: float = 0.0
    llm_calls: int = 0
    tool_timings: list[dict[str, Any]] = field(default_factory=list)

    def finalize(self, *, t_start: float, status: str | None = None) -> dict[str, Any]:
        """Compute total duration and tokens/sec, then return serializable dict."""
        self.total_ms = round((time.perf_counter() - t_start) * 1000.0, 2)
        if status is not None:
            self.status = status
        if self.generation_ms > 0 and self.output_tokens > 0:
            self.tokens_per_sec = round(self.output_tokens / (self.generation_ms / 1000.0), 2)
        elif self.total_ms > 0 and self.output_tokens > 0:
            self.tokens_per_sec = round(self.output_tokens / (self.total_ms / 1000.0), 2)
        return asdict(self)


class TelemetryStore:
    """Thread-safe bounded ring buffer aggregating real request traces for Admin Dashboard."""

    def __init__(self, maxlen: int = 500) -> None:
        self._lock = threading.Lock()
        self._traces: deque[dict[str, Any]] = deque(maxlen=maxlen)

    def record(self, trace: dict[str, Any]) -> None:
        """Append trace and emit structured JSON log (never logs prompts or secrets)."""
        with self._lock:
            self._traces.append(trace)
        _logger.info("perf_trace %s", json.dumps(trace, separators=(",", ":")))
        try:
            from liteagent.admin_events import publish_admin_event

            publish_admin_event(
                "metrics_updated",
                {
                    "exec_mode": trace.get("exec_mode"),
                    "model": trace.get("model"),
                    "status": trace.get("status"),
                },
                min_interval_seconds=0.5,
            )
        except Exception:
            pass

    def clear(self) -> None:
        with self._lock:
            self._traces.clear()

    def aggregate(
        self,
        *,
        days: int = 7,
        model: str | None = None,
        provider: str | None = None,
        request_type: str | None = None,
    ) -> dict[str, Any]:
        """Compute filtered latency, TTFT, TPS, model/provider/tool/mode breakdowns."""
        cutoff = datetime.now(UTC) - timedelta(days=max(1, days))
        with self._lock:
            snapshot = list(self._traces)

        filtered: list[dict[str, Any]] = []
        for t in snapshot:
            try:
                ts = datetime.fromisoformat(str(t.get("timestamp", "")))
                if ts < cutoff:
                    continue
            except ValueError:
                pass
            if model and t.get("model") != model:
                continue
            if provider and t.get("provider") != provider:
                continue
            if (
                request_type
                and t.get("exec_mode") != request_type
                and t.get("intent") != request_type
            ):
                continue
            filtered.append(t)

        if not filtered:
            return {
                "count": 0,
                "avg_latency_ms": 0.0,
                "avg_ttft_ms": 0.0,
                "avg_tps": 0.0,
                "fastest_ms": 0.0,
                "slowest_ms": 0.0,
                "avg_llm_calls": 0.0,
                "error_rate": 0.0,
                "timeout_rate": 0.0,
                "stage_averages": {},
                "by_model": [],
                "by_provider": [],
                "by_mode": [],
                "by_tool": [],
                "recent": [],
            }

        totals = [float(t.get("total_ms", 0.0)) for t in filtered]
        ttfts = [float(t["ttft_ms"]) for t in filtered if t.get("ttft_ms") is not None]
        tps_vals = [
            float(t["tokens_per_sec"])
            for t in filtered
            if float(t.get("tokens_per_sec", 0)) > 0
        ]
        llm_calls = [int(t.get("llm_calls", 0)) for t in filtered]
        errors = sum(1 for t in filtered if t.get("status") == "error")
        timeouts = sum(1 for t in filtered if t.get("status") == "timeout")
        n = len(filtered)

        def _avg(vals: list[float]) -> float:
            return round(sum(vals) / len(vals), 2) if vals else 0.0

        def _group(key: str) -> list[dict[str, Any]]:
            buckets: dict[str, list[dict[str, Any]]] = {}
            for row in filtered:
                k = str(row.get(key) or "unknown")
                buckets.setdefault(k, []).append(row)
            out: list[dict[str, Any]] = []
            for k, rows in buckets.items():
                r_tot = [float(r.get("total_ms", 0.0)) for r in rows]
                r_ttft = [float(r["ttft_ms"]) for r in rows if r.get("ttft_ms") is not None]
                r_tps = [
                    float(r["tokens_per_sec"])
                    for r in rows
                    if float(r.get("tokens_per_sec", 0)) > 0
                ]
                out.append(
                    {
                        key: k,
                        "count": len(rows),
                        "avg_latency_ms": _avg(r_tot),
                        "avg_ttft_ms": _avg(r_ttft),
                        "avg_tps": _avg(r_tps),
                        "error_rate": round(
                            sum(1 for r in rows if r.get("status") in {"error", "timeout"})
                            / len(rows),
                            4,
                        ),
                    }
                )
            return sorted(out, key=lambda x: x["count"], reverse=True)

        tool_buckets: dict[str, list[float]] = {}
        tool_errors: dict[str, int] = {}
        for row in filtered:
            for item in row.get("tool_timings") or []:
                tname = str(item.get("tool_name", "unknown"))
                tool_buckets.setdefault(tname, []).append(float(item.get("duration_ms", 0.0)))
                if not item.get("ok", True):
                    tool_errors[tname] = tool_errors.get(tname, 0) + 1
        by_tool = [
            {
                "tool_name": k,
                "count": len(v),
                "avg_ms": _avg(v),
                "max_ms": round(max(v), 2),
                "errors": tool_errors.get(k, 0),
            }
            for k, v in sorted(tool_buckets.items(), key=lambda kv: len(kv[1]), reverse=True)
        ]

        stage_keys = (
            "intent_ms",
            "memory_ms",
            "rag_ms",
            "prompt_ms",
            "mcp_prep_ms",
            "llm_ms",
            "tool_ms",
        )
        stage_averages = {
            k: _avg([float(t.get(k, 0.0)) for t in filtered]) for k in stage_keys
        }

        return {
            "count": n,
            "avg_latency_ms": _avg(totals),
            "avg_ttft_ms": _avg(ttfts),
            "avg_tps": _avg(tps_vals),
            "fastest_ms": round(min(totals), 2),
            "slowest_ms": round(max(totals), 2),
            "avg_llm_calls": round(sum(llm_calls) / n, 2),
            "error_rate": round(errors / n, 4),
            "timeout_rate": round(timeouts / n, 4),
            "stage_averages": stage_averages,
            "by_model": _group("model"),
            "by_provider": _group("provider"),
            "by_mode": _group("exec_mode"),
            "by_tool": by_tool,
            "recent": list(reversed(filtered[-20:])),
        }


_GLOBAL_TELEMETRY = TelemetryStore()


def get_telemetry_store() -> TelemetryStore:
    """Return the process-wide TelemetryStore singleton."""
    return _GLOBAL_TELEMETRY


def infer_provider(base_url: str) -> str:
    """Infer provider label from configured OpenAI-compatible base URL."""
    low = (base_url or "").lower()
    if "11434" in low or "ollama" in low:
        return "ollama"
    if "groq" in low:
        return "groq"
    if "generativelanguage" in low or "gemini" in low:
        return "gemini"
    if "anthropic" in low:
        return "anthropic"
    if "openai.com" in low:
        return "openai"
    return "local-openai"
