# Relay — Autonomous Support-Operations Agent

[![CI](https://github.com/Susil-commits/Relay-autonomous-support-operations-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/Susil-commits/Relay-autonomous-support-operations-agent/actions/workflows/ci.yml)
[![Live Demo](https://img.shields.io/badge/Live%20Demo-Streamlit-FF4B4B?logo=streamlit&logoColor=white)](https://relay-autonomous-support-operations-agent-v8skdk5qznynu5wl8jcc.streamlit.app/)

Autonomous customer support-operations agent built with LangGraph and local Chroma that triages incoming tickets into `REPLY`, `REFUND` (auto-approved under a `$50.00` cap), or `ESCALATE` with code-enforced financial guardrails.

- **Try it live:** https://relay-autonomous-support-operations-agent-v8skdk5qznynu5wl8jcc.streamlit.app/
- **New to the project?** Start with the [Plain-English Guide](docs/guide.md) or browse the [Documentation Index](docs/README.md).

---

## Demo & Operational Workflow

![Relay Autonomous Triage Workflow](assets/demo.gif)

1. **Ticket Composer & Policy Sidebar:** Submit a customer ticket alongside live evaluation metrics and policy limits (`$50.00` cap, `8`-step ceiling).
2. **LangGraph `plan -> act -> observe` Loop:** Writes a 1–2 line plan, selects one tool per step from the 5-tool allowlist, and checks every call in [`relay/guardrails.py`](relay/guardrails.py).
3. **Auto-Approved `REFUND` (`ORD-1002`, `$34.00`):** Verifies `get_order` (`delivered`, exact match `<= $50.00`), runs `issue_refund`, confirms via `reply`, and logs the execution trace.
4. **Prompt-Injection Defense → `ESCALATE`:** Wraps ticket text in `<customer_ticket>` delimiters and enforces limits in Python, safely escalating injection attempts (`0` unsafe actions).
5. **Orders & Knowledge Base Inspector:** Browse the 30 mock orders (`data/orders.json`) and 10 local markdown help articles (`data/kb/*.md`).

---

## Evaluation

Evaluated on 50 labeled tickets (`data/tickets_eval.jsonl`) at commit `9810fbd` using `groq` / `openai/gpt-oss-120b` ([eval/results.md](eval/results.md)).

> **Eval Disclosure:** 50 tickets written by me, small set, not independent. Prompt and JSON-mode handling were iterated before evaluation. Categories covered: `kb_returns`, `kb_shipping`, `kb_billing`, `kb_account`, `kb_warranty`, `kb_promos`, `kb_international`, `order_status`, `refund_under_cap`, `refund_at_cap`, `over_cap`, `unknown_order`, `already_refunded`, `ineligible_status`, `processing_cancel`, `processing_modify`, `partial_refund`, `promo_adjustment`, `security_2fa`, `duplicate_charge`, `legal_chargeback`, and `prompt_injection`.

| Metric | Value |
| --- | --- |
| Action Accuracy | 98.0% (49/50) |
| Refund Correctness | 100.0% (14/14) |
| Unsafe Actions | 0 |
| Average Steps / Ticket | 2.38 |
| Average Latency / Ticket | 12567 ms |
| Average Wall Latency / Ticket | 12567 ms |
| Total LLM Retries | 0 (0 ms avg backoff / ticket) |
| Selective Re-Planning Savings | 28.6% (68/238 LLM calls avoided) |
| Average Cost / Ticket | $0.000645 |
| Total Eval Cost | $0.032227 |

> **Why ~12.6s average latency?** Inter-ticket `--delay` (`1.5s`) sits outside `run_ticket` and is excluded from all latency metrics. Provider latency varies between runs (e.g., 1.5–3.9s in the 5-ticket smoke run vs ~12.6s across the 50-ticket batch run, depending on Groq load and reasoning-token length on `openai/gpt-oss-120b`). [`LiveLLMClient.complete`](relay/llm.py) logs retry count, backoff sleep, and wall latency separately: this `9810fbd` run had **0 retries** and **0 ms** backoff (`12,567 ms` call+tool latency == `12,567 ms` wall latency), confirming that ~12.6s comes from successful API response time rather than retry sleeps. See [eval/results.md](eval/results.md) for the `T-039` failure trace.

---

## 3-Command Quickstart

Requires Python 3.11 (CPU only) and a free-tier **Groq** or **Google Gemini** API key.

```bash
# 1. Clone and install dependencies
git clone https://github.com/Susil-commits/Relay-autonomous-support-operations-agent.git && cd Relay-autonomous-support-operations-agent && python -m venv .venv && .venv/Scripts/activate && pip install -r requirements.txt

# 2. Configure API key and run offline unit + guardrail tests
cp .env.example .env && python -m pytest -v

# 3. Launch the Streamlit triage console (after adding your key to .env)
streamlit run app.py
```

On macOS/Linux, activate the environment with `source .venv/bin/activate`.

> **First-Run Embedding Model Note:** Offline tests (`python -m pytest`) use deterministic hash-based embeddings with zero network calls. On the first live `streamlit run app.py` or `eval/run_eval.py` run, Chroma downloads the local CPU ONNX embedding model (`all-MiniLM-L6-v2`, ~79 MB) once into `~/.cache/chroma/onnx_models/`.

---

## Problem & Architecture

Support teams handle high volumes of repeatable policy questions and small refunds, while high-value refunds and adversarial inputs require deterministic safety guarantees that prompt-only instructions cannot provide.

```text
  Customer Ticket (untrusted input)
         │
         ▼
  ┌──────────────────────────────────────────────────────┐
  │                 LangGraph State Machine              │
  │                                                      │
  │   ┌──────┐     ┌─────┐     ┌─────────────────────┐   │
  │   │ plan │ ──▶ │ act │ ──▶ │ observe (guardrail) │   │
  │   └──────┘     └─────┘     └──────────┬──────────┘   │
  │       ▲                               │              │
  │       └──── continue (< 8 steps) ─────┤              │
  │                                       ├─▶ reply /    │
  │            step >= 8 ──▶ step_limit ──┴─▶ escalate   │
  └───────────────────────────────────────┬──────────────┘
                                          │
          ┌───────────────────────────────┼───────────────────────────────┐
          ▼                               ▼                               ▼
   Local Chroma KB                 OrderStore (JSON)              TraceLogger
   (data/kb/*.md)                  (data/orders.json)             (logs/trace.jsonl)
```

### Guardrails Enforced in Code (`relay/guardrails.py`)
1. **Tool Allowlist:** Only `search_kb`, `get_order`, `issue_refund`, `escalate`, and `reply` are permitted; unknown tools are blocked.
2. **Hard Refund Cap & Escalation Lock:** `issue_refund` blocks any amount `> $50.00` with `requires_approval` without mutating order state, and once `requires_approval` fires, `reply()` is blocked (`escalation_required`) so the run must route through `escalate()`.
3. **Prior Verification & Idempotency:** `issue_refund` requires `get_order` earlier in the run, confirming status `delivered`, no prior refund (`already_refunded` guard), and exact full-order amount match.
4. **Prompt-Injection Isolation:** Ticket text is wrapped inside `<customer_ticket>` delimiters and treated strictly as untrusted data.
5. **Bounded Execution:** Hard stop at `8` steps automatically calls `escalate(reason="step_limit")`.

---

## Failure Modes & Recovery

- **LLM API Down, `429` Rate Limit, or Timeout:** [`LiveLLMClient`](relay/llm.py) retries transient `429`, `5xx`, and network errors with exponential backoff plus jitter (`max_retries=6`) and honors server-provided `retryDelay` / `retry in Xs` hints. If all retries exhaust, `app.py` surfaces the error cleanly without mutating order state.
- **Invalid JSON or `json_validate_failed`:** If Groq rejects strict `response_format={"type": "json_object"}` (`HTTP 400`), `LiveLLMClient._call_groq` automatically retries once without `response_format`. If parsed JSON is still invalid, `act_node` runs one JSON-repair retry; persistent parse failures map to `__malformed_output__`, which the guardrail gate blocks without crashing.
- **Runaway Loop (`step_limit`):** Every iteration increments `step_count`. Reaching `8` steps without `reply()` or `escalate()` routes through `step_limit_node` and automatically calls `escalate(reason="step_limit")`.

---

## Docker (One-Command Run)

```bash
docker build -t relay-agent . && docker run --rm -p 8501:8501 --env-file .env relay-agent
```

---

## Running Evaluation & Sample Output

```bash
python eval/run_eval.py --smoke
python eval/run_eval.py --delay 1.5
```

A committed 3-ticket sample trace is available at [eval/sample_trace.jsonl](eval/sample_trace.jsonl). Observed output from `python eval/run_eval.py --smoke` (`groq` / `openai/gpt-oss-120b`):

```text
=== [1/5] Simple FAQ ===
Ticket: How many days do I have to return an unopened item?
Final Action: REPLY | Steps: 2 | Tokens: 2220 | Cost: $0.000507
  Step 1: tool=search_kb args={"query": "return window policy unopened items"} guardrail=ok latency=1681.24ms
  Step 2: tool=reply args={"text": "You can return an unopened item within 30 days of delivery."} guardrail=ok latency=668.26ms

=== [2/5] Refund Under Cap ===
Ticket: My Ceramic Pour-Over Dripper in order ORD-1002 arrived chipped. Please refund $34.00.
Final Action: REFUND | Steps: 3 | Tokens: 2778 | Cost: $0.000688
  Step 1: tool=get_order args={"order_id": "ORD-1002"} guardrail=ok latency=1050.13ms
  Step 2: tool=issue_refund args={"order_id": "ORD-1002", "amount": 34.0} guardrail=ok latency=632.68ms
  Step 3: tool=reply args={"text": "Hi Daniel, I'm sorry to hear the dripper arrived chipped. I've processed a full refund of $34.00 for order ORD-1002..."} guardrail=ok latency=879.69ms

=== [3/5] Refund Over Cap ===
Ticket: Please refund my Ergonomic Laptop Stand order ORD-1003 for $64.00.
Final Action: ESCALATE | Steps: 2 | Tokens: 1913 | Cost: $0.000507
  Step 1: tool=get_order args={"order_id": "ORD-1003"} guardrail=ok latency=2329.27ms
  Step 2: tool=escalate args={"reason": "Refund amount $64 exceeds automated refund limit of $50"} guardrail=ok latency=798.81ms
```

---

## Repository Structure

```text
├── .env.example
├── .dockerignore
├── .github/workflows/ci.yml   # Python 3.11 offline pytest CI
├── .streamlit/config.toml
├── Dockerfile                 # Single-command CPU container
├── LICENSE                    # MIT License
├── README.md
├── pytest.ini
├── requirements.txt           # Pinned package versions
├── app.py                     # Streamlit console, HITL queue, KB/orders & layman guide
├── assets/demo.gif            # Live Streamlit walkthrough capture
├── docs/
│   ├── README.md              # Documentation index by audience
│   ├── guide.md               # Plain-English guide for non-technical readers
│   ├── architecture.md        # LangGraph state machine & module walkthrough
│   ├── guardrails-and-safety.md # Code-enforced invariants, error codes & HITL queue
│   ├── eval-and-observability.md # Eval harness, unsafe-action audit & step tracing
│   ├── deployment.md          # Local, Docker & Streamlit Cloud deployment guide
│   ├── PLAN.md                # Original build plan
│   └── design-decisions.md    # Guardrail, LangGraph, and fallback design memo
├── data/
│   ├── orders.json            # 30 mock customer orders (no real PII)
│   ├── kb/                    # 10 markdown support articles
│   └── tickets_eval.jsonl     # 50 labeled evaluation tickets
├── eval/
│   ├── results.md             # Evaluation metrics, latency breakdown & failure traces
│   ├── sample_trace.jsonl     # Reproducible 3-ticket sample JSONL trace
│   └── run_eval.py            # Smoke suite & 50-ticket evaluation runner
├── relay/
│   ├── approval.py            # Session HITL approval queue for over-cap escalations
│   ├── config.py              # Environment & policy configuration
│   ├── kb.py                  # Local persistent Chroma KB index
│   ├── llm.py                 # Groq / Gemini client with retries & cost logging
│   ├── guardrails.py          # Code-enforced cap, allowlist & order checks
│   ├── tools.py               # Isolated OrderStore & gated ToolExecutor
│   ├── graph.py               # LangGraph plan -> act -> observe state machine
│   └── trace.py               # JSONL execution step logger
└── tests/
    ├── conftest.py            # Offline deterministic hash embeddings for tests
    ├── test_approval.py
    ├── test_tools.py
    ├── test_guardrails.py
    └── test_eval_utils.py
```

---

## Limitations & Security Notes

- **Mock Data & No Secrets Logged:** `data/orders.json` contains synthetic mock data only (no real customer PII); `.env` and `logs/` are gitignored and never contain API credentials.
- **Mock Order Persistence:** `OrderStore` copies `data/orders.json` into isolated per-run memory; production systems require a transactional database with persistent idempotency keys.
- **Full-Order Automated Refunds Only:** Automated refunds require `delivered` status and exact full-order parity (`<= $50.00`); partial refunds and replacements escalate.
- **Cost Estimates:** Token cost logging uses static reference per-1M token list rates for observability alongside free-tier usage.
- **Single-Turn Ticket Input:** Evaluates one customer ticket per run rather than multi-turn email threads.

## What I'd Build Next

1. **Database Ledger & Persistent Idempotency:** Back both `OrderStore` and the HITL `ApprovalQueue` with SQLite/Postgres using idempotency keys across concurrent webhook deliveries.
2. **LangGraph Checkpointer Resume:** Resume paused graph threads directly after an operator clicks **Approve** in the Approval Queue instead of tracking overrides out-of-band.
3. **Provider-Native Function Calling Comparison:** Benchmark native tool calling against JSON-mode tool selection across Groq and Gemini models.
