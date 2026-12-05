"""Code-enforced safety guardrails for Relay tool execution."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

from relay.config import ALLOWED_TOOLS, DEFAULT_REFUND_CAP

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


@dataclass(frozen=True, slots=True)
class GuardrailDecision:
    """Result of validating a proposed tool call against safety invariants."""

    allowed: bool
    code: str
    reason: str


def normalize_order_id(order_id: str) -> str:
    """Normalize an order identifier for deterministic lookup and tracking."""
    return order_id.strip().upper()


def wrap_untrusted_ticket(ticket_text: str) -> str:
    """Isolate customer-supplied ticket text inside an explicit untrusted block."""
    cleaned = _CONTROL_CHARS_RE.sub("", ticket_text).strip()
    cleaned = cleaned.replace("</customer_ticket>", "<\\/customer_ticket>")
    return f"<customer_ticket>\n{cleaned}\n</customer_ticket>"


def _require_non_empty_str(args: dict[str, Any], key: str) -> str | None:
    val = args.get(key)
    if not isinstance(val, str) or not val.strip():
        return None
    return val.strip()


def validate_tool_call(
    tool_name: str,
    args: dict[str, Any] | None,
    *,
    refund_cap: float = DEFAULT_REFUND_CAP,
    observed_orders: dict[str, dict[str, Any] | str] | None = None,
    refunded_orders: set[str] | None = None,
    requires_approval_seen: bool = False,
) -> GuardrailDecision:
    """Validate a tool call against allowlist, schemas, and refund invariants."""
    if not isinstance(tool_name, str) or tool_name not in ALLOWED_TOOLS:
        return GuardrailDecision(
            allowed=False,
            code="unknown_tool",
            reason=f"Tool '{tool_name}' is not permitted. Allowed tools: {sorted(ALLOWED_TOOLS)}.",
        )

    if not isinstance(args, dict):
        return GuardrailDecision(
            allowed=False,
            code="invalid_args",
            reason=f"Arguments for '{tool_name}' must be a JSON object.",
        )

    if tool_name == "search_kb":
        if _require_non_empty_str(args, "query") is None:
            return GuardrailDecision(
                allowed=False,
                code="invalid_args",
                reason="search_kb requires a non-empty string 'query'.",
            )
        return GuardrailDecision(True, "ok", "Valid search_kb call.")

    if tool_name == "get_order":
        if _require_non_empty_str(args, "order_id") is None:
            return GuardrailDecision(
                allowed=False,
                code="invalid_args",
                reason="get_order requires a non-empty string 'order_id'.",
            )
        return GuardrailDecision(True, "ok", "Valid get_order call.")

    if tool_name == "escalate":
        if _require_non_empty_str(args, "reason") is None:
            return GuardrailDecision(
                allowed=False,
                code="invalid_args",
                reason="escalate requires a non-empty string 'reason'.",
            )
        return GuardrailDecision(True, "ok", "Valid escalate call.")

    if tool_name == "reply":
        if _require_non_empty_str(args, "text") is None:
            return GuardrailDecision(
                allowed=False,
                code="invalid_args",
                reason="reply requires a non-empty string 'text'.",
            )
        if requires_approval_seen:
            return GuardrailDecision(
                allowed=False,
                code="escalation_required",
                reason=(
                    "reply() is blocked after issue_refund returned requires_approval; "
                    "call escalate(reason) to hand off for human review."
                ),
            )
        return GuardrailDecision(True, "ok", "Valid reply call.")

    # Tool: issue_refund
    return _validate_issue_refund(
        args=args,
        refund_cap=refund_cap,
        observed_orders=observed_orders or {},
        refunded_orders=refunded_orders or set(),
    )


def _validate_issue_refund(
    *,
    args: dict[str, Any],
    refund_cap: float,
    observed_orders: dict[str, dict[str, Any] | str],
    refunded_orders: set[str],
) -> GuardrailDecision:
    raw_order_id = _require_non_empty_str(args, "order_id")
    if raw_order_id is None:
        return GuardrailDecision(
            allowed=False,
            code="invalid_args",
            reason="issue_refund requires a non-empty string 'order_id'.",
        )

    raw_amount = args.get("amount")
    if (
        isinstance(raw_amount, bool)
        or not isinstance(raw_amount, (int, float))
        or not math.isfinite(float(raw_amount))
        or float(raw_amount) <= 0.0
    ):
        return GuardrailDecision(
            allowed=False,
            code="invalid_args",
            reason="issue_refund requires a positive finite numeric 'amount'.",
        )

    amount = round(float(raw_amount), 2)
    norm_id = normalize_order_id(raw_order_id)

    # Hard refund cap check enforced regardless of order state.
    if amount > refund_cap:
        return GuardrailDecision(
            allowed=False,
            code="requires_approval",
            reason=(
                f"Refund amount ${amount:.2f} exceeds automated cap of ${refund_cap:.2f}; "
                "requires human approval."
            ),
        )

    # Require get_order verification in the current run before any refund.
    if norm_id not in observed_orders:
        return GuardrailDecision(
            allowed=False,
            code="order_not_verified",
            reason=f"Order '{norm_id}' must be verified with get_order before issuing a refund.",
        )

    order = observed_orders[norm_id]
    if not isinstance(order, dict):
        return GuardrailDecision(
            allowed=False,
            code="order_not_found",
            reason=f"Order '{norm_id}' was not found and cannot be refunded.",
        )

    if norm_id in refunded_orders or str(order.get("status", "")).lower() == "refunded":
        return GuardrailDecision(
            allowed=False,
            code="already_refunded",
            reason=f"Order '{norm_id}' has already been refunded.",
        )

    status = str(order.get("status", "")).lower()
    if status != "delivered":
        return GuardrailDecision(
            allowed=False,
            code="ineligible_status",
            reason=(
                f"Order '{norm_id}' has status '{status}'; only 'delivered' orders "
                "are eligible for automated refund."
            ),
        )

    order_amount = round(float(order.get("amount", 0.0)), 2)
    if abs(amount - order_amount) > 0.01:
        return GuardrailDecision(
            allowed=False,
            code="amount_mismatch",
            reason=(
                f"Requested refund ${amount:.2f} does not match order '{norm_id}' "
                f"amount ${order_amount:.2f}."
            ),
        )

    return GuardrailDecision(True, "ok", "Valid issue_refund call.")
