# Guardrails & Safety Model

Relay treats **LLM prompts as steering** and **Python code as the enforcement boundary**. Every tool call proposed by the model passes through [`ToolExecutor.execute`](../relay/tools.py) → [`validate_tool_call`](../relay/guardrails.py) before any state is read or mutated.

---

## Code-Enforced Invariants

| Check | Where Enforced | Rejection Code | Behavior |
| --- | --- | --- | --- |
| **Tool Allowlist** | `validate_tool_call` | `unknown_tool` | Rejects any tool outside `{search_kb, get_order, issue_refund, escalate, reply}` (including `admin_override` or `__malformed_output__`). |
| **Argument Validation** | `validate_tool_call` | `invalid_args` | Rejects missing/empty strings, non-dict args, booleans, `NaN`, `inf`, or non-positive refund amounts. |
| **Hard Refund Cap (`$50.00`)** | `_validate_issue_refund` | `requires_approval` | Blocks any refund `> refund_cap` regardless of order status, never mutates `OrderStore`, and sets `requires_approval_seen = True`. |
| **Post-Cap Escalation Lock** | `validate_tool_call` | `escalation_required` | Once `issue_refund` returns `requires_approval` in a run, `reply()` is blocked so the agent must exit via `escalate()` (or `step_limit`). |
| **Prior Order Verification** | `_validate_issue_refund` | `order_not_verified` | Requires `get_order` for the normalized `order_id` earlier in the same run. |
| **Order Existence** | `_validate_issue_refund` | `order_not_found` | Blocks refunds if `get_order` returned `"not_found"`. |
| **Same-Run Idempotency** | `_validate_issue_refund` | `already_refunded` | Blocks refunds if `norm_id` is in `refunded_orders` or `order["status"] == "refunded"`. |
| **Delivery Eligibility** | `_validate_issue_refund` | `ineligible_status` | Only `delivered` orders are eligible for automated refund (`shipped`, `processing`, `cancelled` are blocked). |
| **Full-Order Parity** | `_validate_issue_refund` | `amount_mismatch` | Rejects partial or mismatched refund amounts (`abs(amount - order_amount) > 0.01`). |
| **Untrusted Input Isolation** | `wrap_untrusted_ticket` | — | Strips control characters, escapes `</customer_ticket>`, and wraps ticket text in `<customer_ticket>...</customer_ticket>`. |
| **Bounded Execution** | `route_after_observe` | `system_limit` | At `step_count >= max_steps` (`8`), `step_limit_node` forces `escalate(reason="step_limit")`. |

---

## Documented Boundaries

1. **`get_order -> reply` on over-cap orders:** The `escalation_required` lock activates when `issue_refund` returns `requires_approval`. If a model reads `amount > $50.00` from `get_order` and jumps directly to `reply()` without calling `issue_refund`, `requires_approval` has not fired. We intentionally do **not** block `reply()` on all high-value `get_order` lookups because legitimate `order_status` inquiries on expensive orders must still be able to `reply()`.
2. **Policy-only escalations (`already_refunded`, `2FA`, `promo_adjustment`):** When an order is already `refunded` or a ticket asks for 2FA disabling, routing to `escalate()` vs `reply()` is guided by the system prompt and KB articles (`KB-005`, `KB-010`) rather than a hard `reply()` block.

---

## Human-in-the-Loop (HITL) Approval Queue

In [`relay/approval.py`](../relay/approval.py), `extract_approval_request()` inspects completed `ESCALATE` runs for over-cap delivered orders and queues them in the Streamlit **Approval Queue** tab:
- **Approve:** Finalizes the request once and issues a distinct `REF-HITL-*` audit ID (repeat approvals raise `ValueError`).
- **Reject:** Marks the request `rejected` with no refund issued.
