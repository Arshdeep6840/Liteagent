---
name: liteagent-eval-security
description: Creates pytest unit tests, local LLM tool-calling evaluation harnesses, RAG recall checks, and prompt-injection red-team tests for LiteAgent. Use when verifying reliability, security, or model quality. Do not use for feature scaffolding.
---

# LiteAgent Eval & Security Tester

Verify LiteAgent across all four SRS testing tiers:

## Test Tiers
1. **Unit & API (`pytest` + `httpx.AsyncClient`):** Cover Bearer auth rejection, SSE stream cancellation, SQLite WAL concurrent read/write, and `../` path-traversal rejection (must pass 100%).
2. **Tool-Calling Eval Harness:** Run a reproducible JSON dataset of single-step and multi-step prompts against the local model (`Q4_K_M` or higher). Measure first-attempt Pydantic schema compliance (target: 95%+) and end-to-end completion within 10 steps (target: 85%+).
3. **RAG Faithfulness Check:** Index sample local docs into `sqlite-vec` and verify top-5 retrieval recall (target: 85%+) with zero fabricated filenames.
4. **Prompt-Injection Red-Team:** Embed adversarial instructions inside mock web/PDF tool outputs attempting to invoke Tier 2 shell commands; assert the HITL gate blocks execution with zero unauthorized runs.
