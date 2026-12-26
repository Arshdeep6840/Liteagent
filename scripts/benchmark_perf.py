"""Repeatable LiteAgent latency benchmark across core FAST and AGENT scenarios."""

from __future__ import annotations

import json
import statistics
import time

import httpx

BASE = "http://127.0.0.1:8000"


def _run_stream(hdr: dict[str, str], prompt: str) -> dict[str, object]:
    t0 = time.perf_counter()
    ttft: float | None = None
    route = ""
    text = ""
    tools: list[str] = []
    with httpx.stream(
        "POST",
        f"{BASE}/api/v1/chat/stream",
        headers=hdr,
        json={"prompt": prompt},
        timeout=90.0,
    ) as r:
        cur = ""
        for line in r.iter_lines():
            if line.startswith("event:"):
                cur = line[6:].strip()
            elif line.startswith("data:"):
                d = json.loads(line[5:].strip())
                if cur == "status" and not route:
                    route = str(d.get("route", ""))
                elif cur == "tool_start":
                    tools.append(str(d.get("tool_name", "")))
                elif cur == "token" and d.get("delta"):
                    if ttft is None:
                        ttft = (time.perf_counter() - t0) * 1000.0
                    text += str(d["delta"])
    total = (time.perf_counter() - t0) * 1000.0
    return {
        "route": route,
        "ttft_ms": round(ttft or total, 1),
        "total_ms": round(total, 1),
        "tools": tools,
        "reply": text[:90].replace("\n", " "),
    }


def main() -> None:
    tok = httpx.post(f"{BASE}/api/v1/tokens/generate", json={"label": "perf-bench"}).json()["token"]
    hdr = {"Authorization": f"Bearer {tok}"}
    scenarios = [
        ("greeting", "hi"),
        ("general_q", "What is Python in 2 sentences?"),
        ("math", "What is 157 * 284?"),
        ("reasoning", "Why is WAL mode faster than rollback journal in SQLite? Answer briefly."),
        ("fast_status", "pc status"),
        ("fast_files", "list workspace files"),
        ("fast_windows", "list open desktop windows"),
    ]
    print(f"{'SCENARIO':<14} {'ROUTE':<12} {'TTFT(ms)':>10} {'TOTAL(ms)':>10}  REPLY")
    print("-" * 100)
    ttfts: list[float] = []
    totals: list[float] = []
    try:
        for name, prompt in scenarios:
            res = _run_stream(hdr, prompt)
            ttfts.append(float(res["ttft_ms"]))
            totals.append(float(res["total_ms"]))
            print(
                f"{name:<14} {res['route']:<12} {res['ttft_ms']:>10.1f} "
                f"{res['total_ms']:>10.1f}  {res['reply']}"
            )
        # Concurrent /api/v1/health throughput check
        t0 = time.perf_counter()
        for _ in range(10):
            httpx.get(f"{BASE}/api/v1/health", timeout=5.0)
        health_avg = ((time.perf_counter() - t0) * 1000.0) / 10.0
        print("-" * 100)
        print(
            f"AVG TTFT: {statistics.mean(ttfts):.1f} ms | "
            f"AVG TOTAL: {statistics.mean(totals):.1f} ms | "
            f"HEALTH AVG: {health_avg:.1f} ms"
        )
    finally:
        httpx.post(f"{BASE}/api/v1/tokens/revoke", headers=hdr)


if __name__ == "__main__":
    main()
