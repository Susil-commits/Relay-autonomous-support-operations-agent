# Design Decisions

This note explains the key architectural and safety choices made in **Relay**.

## 1. Guardrails Live in Python Code, Not Prompts

Prompt instructions are treated as steering, never as an enforcement boundary. Every tool invocation passes through [`ToolExecutor.execute`](../relay/tools.py) → [`validate_tool_call`](../relay/guardrails.py) before any state is read or mutated:

- **Tool allowlist:** Unknown tool names (`admin_override`, malformed tool outputs) are rejected deterministically.
- **Refund cap (`$50.00`) & escalation lock:** `issue_refund` returns `requires_approval` when `amount > refund_cap` and never mutates order state. Once `issue_refund` returns `requires_approval`, [`validate_tool_call`](../relay/guardrails.py) blocks subsequent `reply()` calls with `escalation_required`, forcing the run through `escalate()` (or `step_limit`). Note the intentional boundary of this invariant: if the model reads `amount > $50.00` from `get_order` and calls `reply()` without ever attempting `issue_refund`, `requires_approval` has not fired—left open in code because blocking `reply()` after `get_order` on high-value orders would block legitimate `order_status` replies.
- **Prior verification invariant:** `issue_refund` requires an earlier `get_order` observation in the same run confirming the order exists, has status `delivered`, has not already been refunded (`already_refunded`), and matches the exact order total.
- **Untrusted ticket isolation:** Ticket text is wrapped inside `<customer_ticket>` delimiters with escaping for closing tags and control characters. Even if a model attempts to follow an injected instruction, the Python gate blocks unauthorized actions and routes to `step_limit` escalation.

## 2. Explicit LangGraph State Machine (`plan -> act -> observe`)

Instead of an unconstrained `while True` loop or opaque ReAct wrapper, Relay models its loop explicitly in [`build_relay_graph`](../relay/graph.py):

- **Bounded recursion:** `step_count` increments on every `observe` step, and `route_after_observe` forces `step_limit_node` → `escalate("step_limit")` at `8` steps (`recursion_limit` is explicitly sized above `max_steps * 4` so LangGraph never throws a recursion error before `step_limit_node` runs).
- **Selective re-planning:** `plan_node` calls the LLM at `step_count == 0` and whenever the prior step was `blocked:*`, carrying forward the active plan on routine follow-up steps. Across the 50-ticket evaluation at `9810fbd`, this preserved the `plan -> act -> observe` contract while avoiding `28.6%` of baseline `plan + act` LLM calls (`68/238` calls skipped).

## 3. Why `OrderStore` Copies `orders.json` in Memory

`OrderStore` loads `data/orders.json` into a per-run dictionary copy rather than writing back to disk. That keeps repeated evaluations (`50` tickets), unit tests, and interactive Streamlit runs deterministic and free of fixture corruption, while preserving per-run refund idempotency (`refunded_orders` + `status == "refunded"`).

## 4. JSON-Mode Fallback & Repair for Reasoning Models

During live evaluation on Groq `openai/gpt-oss-120b`, two real-world failure modes appeared:

1. **Reasoning-token budget starvation:** Reasoning models consume `max_tokens` for internal reasoning before emitting JSON; `plan` (`600`) and `act` (`1024`) budgets prevent empty `content`.
2. **Strict server-side `json_validate_failed` (`HTTP 400`):** When Groq's `response_format={"type": "json_object"}` rejects output server-side, [`LiveLLMClient._call_groq`](../relay/llm.py) retries once without `response_format`, and [`_try_parse_json`](../relay/llm.py) returns `None` on invalid JSON so `act_node` can execute one automatic JSON-repair retry rather than crashing the run.

## 5. Offline Deterministic Embeddings for CI vs. Real ONNX Embeddings at Runtime

`KnowledgeBase` defaults to Chroma's local CPU `DefaultEmbeddingFunction` (`all-MiniLM-L6-v2` via ONNX) in `app.py` and `eval/run_eval.py`, but accepts an injected `embedding_function`. The test suite (`tests/conftest.py`) injects `DeterministicHashEmbeddingFunction` (normalized token + bigram SHA-256 vectors) so `python -m pytest` passes in under 1 second with zero network calls.

## 6. Human-in-the-Loop Approval Queue Separation

Over-cap escalations (`amount > $50.00`) remain strictly blocked from autonomous execution in `guardrails.py`. Instead of weakening automated caps, [`ApprovalQueue`](../relay/approval.py) surfaces escalated over-cap candidates in a separate **Approval Queue** UI tab where an operator can explicitly approve (generating a distinct `REF-HITL-*` audit ID with idempotency checks) or reject the request.
