---
trigger: always_on
description: Always apply LiteAgent's performance engineering standards when modifying backend, routing, MCP, streaming, admin, web, or Flutter code.
---

## Performance Engineering

When developing, debugging, optimizing, or extending LiteAgent features touching request handling, intent routing, LLM calls, MCP tools, streaming, database queries, caching, or UI updates:

- Read and follow the project skill at `.agents/skills/liteagent-performance-optimization/SKILL.md` (`liteagent-performance-optimization`).
- Preserve Fast Path vs Agent Path separation, persistent connection pooling, scoped MCP toolsets, optimistic UI updates, and all permission/security gates.
- Benchmark affected paths before claiming speed improvements (use `scripts/benchmark_perf.py` and report actual measured numbers).
