# Architecture & Module Walkthrough

Relay models support triage as an explicit, bounded **LangGraph** state machine rather than an unconstrained loop.

## State Machine (`relay/graph.py`)

```text
  Customer Ticket
         │
         ▼
     [ plan ]  ◀─────── continue (not terminated & step_count < 8)
         │                                       │
         ▼                                       │
     [ act ]                                     │
         │                                       │
         ▼                                       │
  [ observe ] ──(ToolExecutor -> validate_tool_call)
         │
         ├── terminated (reply or escalate) ──▶ END
         └── step_count >= 8 ──▶ [ step_limit ] ──▶ escalate("step_limit") ──▶ END
```

### Nodes
- **`plan_node`:** Calls the LLM to write a 1–2 line plan at `step_count == 0` or whenever the previous step was `blocked:*`. On routine unblocked follow-up steps, it reuses `state["plan"]` to avoid redundant LLM calls (saving `28.6%` of baseline `plan + act` calls in the 50-ticket eval at `9810fbd`).
- **`act_node`:** Prompts the LLM in JSON mode (`{"tool": "...", "args": {...}}`). If the output is malformed JSON or missing `"tool"`, runs **one** automatic repair call before falling back to `__malformed_output__` (which the guardrail gate blocks cleanly).
- **`observe_node`:** Executes the proposed tool through `ToolExecutor.execute(tool_name, args)`, records a `TraceStep` to `logs/trace.jsonl`, updates `observations`, `guardrail_blocks`, `refund_record`, and token/cost/latency totals, and marks `terminated = True` when `reply` or `escalate` is allowed.
- **`step_limit_node`:** Triggered when `step_count >= max_steps` (default `8`) without termination; automatically calls `escalate(reason="step_limit")`.

---

## Module Map

| File | Responsibility |
| --- | --- |
| [`relay/config.py`](../relay/config.py) | Loads `.env` / environment variables (`RELAY_PROVIDER`, `GROQ_API_KEY`, `GEMINI_API_KEY`, `RELAY_REFUND_CAP`, `RELAY_MAX_STEPS`) and defines `ALLOWED_TOOLS`. |
| [`relay/graph.py`](../relay/graph.py) | Defines `AgentState`, `AgentRunResult`, system prompts, and `build_relay_graph()` / `run_ticket()`. |
| [`relay/guardrails.py`](../relay/guardrails.py) | Pure validation logic: `validate_tool_call()`, `wrap_untrusted_ticket()`, `normalize_order_id()`. |
| [`relay/tools.py`](../relay/tools.py) | `OrderStore` (per-run in-memory copy of `data/orders.json`) and `ToolExecutor` (stateful per-run tool dispatcher). |
| [`relay/kb.py`](../relay/kb.py) | `KnowledgeBase` backed by local persistent Chroma (`all-MiniLM-L6-v2` ONNX embeddings at runtime; injectable embeddings for offline tests) with corpus-hash rebuilds. |
| [`relay/llm.py`](../relay/llm.py) | `LiveLLMClient` supporting Groq and Gemini, exponential-backoff retries, `json_validate_failed` fallback, cost estimation, and separate `latency_ms` / `wall_latency_ms` / `retry_count` / `backoff_ms` metrics. |
| [`relay/approval.py`](../relay/approval.py) | `ApprovalQueue` and `extract_approval_request()` for human-in-the-loop sign-off on over-cap escalations (`REF-HITL-*`). |
| [`relay/trace.py`](../relay/trace.py) | `TraceStep` and append-only JSONL `TraceLogger`. |
| [`app.py`](../app.py) | Streamlit UI with **Triage Console**, **Approval Queue**, **Orders & Knowledge Base**, and **How It Works (Guide)** tabs. |
| [`eval/run_eval.py`](../eval/run_eval.py) | Smoke suite (`--smoke`) and 50-ticket evaluation runner writing `eval/results.md`. |
