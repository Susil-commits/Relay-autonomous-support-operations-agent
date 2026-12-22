# Changelog

Notable milestones for **Relay**.

## 2026-12-22 — Console UX, CI & Test Polish
- Eliminated ChromaDB `1.5.9` `EmbeddingFunction.name()` deprecation warnings in [`tests/conftest.py`](tests/conftest.py).
- Added session **Run History**, one-click **JSON trace export**, **Retry / Backoff / Wall Latency** columns, offline **Sample Trace Replay** (`eval/sample_trace.jsonl`), and **Orders / KB search & status filters** in [`app.py`](app.py).
- Expanded sidebar evaluation summary parsing to include wall latency, retry count, and selective re-planning savings.
- Added `compileall` syntax checks to [`.github/workflows/ci.yml`](.github/workflows/ci.yml) and weekly updates in [`.github/dependabot.yml`](.github/dependabot.yml).
- Added unit tests for app helpers, `wrap_untrusted_ticket`, LLM retry/cost utilities, and `sample_trace.jsonl` schema in [`tests/test_app_helpers.py`](tests/test_app_helpers.py).

## 2026-12-10 — Live Deployment, Dependencies & Documentation (`0941d19`)
- Deployed live Streamlit demo on Streamlit Community Cloud and added badge/links to [`README.md`](README.md).
- Upgraded `chromadb`, `langgraph`, `langchain-core`, `google-genai`, and `posthog` in [`requirements.txt`](requirements.txt).
- Added the **How It Works (Guide)** tab in [`app.py`](app.py).
- Added structured documentation under [`docs/`](docs/README.md).

## 2026-12-05 — 2FA Escalation Rule & Evaluation Re-Run (`9810fbd` / `5750b58`)
- Added explicit account-security / 2FA escalation rules to [`relay/graph.py`](relay/graph.py), `KB-005`, and `KB-010`.
- Re-ran the 50-ticket eval at `9810fbd`: `98.0%` (`49/50`) action accuracy, `100.0%` (`14/14`) refund correctness, `0` unsafe actions, `0` retries / `0 ms` backoff, `28.6%` (`68/238`) selective re-planning savings, `$0.000645`/ticket.

## 2026-12-05 — Escalation Lock & Retry/Backoff Timing (`c38b9d4`)
- Implemented `requires_approval -> escalation_required` guardrail blocking `reply()` after an over-cap `issue_refund`.
- Added separate `retry_count`, `backoff_ms`, `wall_latency_ms`, `llm_calls`, and `plan_calls_skipped` instrumentation across [`relay/llm.py`](relay/llm.py), [`relay/trace.py`](relay/trace.py), [`relay/graph.py`](relay/graph.py), and [`eval/run_eval.py`](eval/run_eval.py).
