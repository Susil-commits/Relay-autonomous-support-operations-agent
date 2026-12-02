"""Human-in-the-loop approval queue for over-cap and requires_approval escalations."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal

from relay.graph import AgentRunResult

ApprovalStatus = Literal["pending", "approved", "rejected"]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(slots=True)
class ApprovalRequest:
    """Queued escalation requiring explicit human operator review."""

    approval_id: str
    run_id: str
    order_id: str
    customer: str
    item: str
    amount: float
    reason: str
    status: ApprovalStatus = "pending"
    resolution_note: str = ""
    refund_id: str | None = None
    created_at: str = field(default_factory=_utc_now)
    resolved_at: str | None = None


def extract_approval_request(
    result: AgentRunResult,
    refund_cap: float,
) -> ApprovalRequest | None:
    """Create an ApprovalRequest if the run escalated an over-cap refund candidate."""
    if result.action != "ESCALATE" or result.refund_record is not None:
        return None

    observed_orders: dict[str, dict[str, Any]] = {}
    requires_approval_order: str | None = None
    requires_approval_amount: float | None = None

    for step in result.steps:
        tool = step.get("tool")
        res = step.get("result")
        if tool == "get_order" and isinstance(res, dict) and "id" in res:
            observed_orders[str(res["id"]).upper()] = res
        elif tool == "issue_refund" and isinstance(res, dict) and res.get("status") == "requires_approval":
            requires_approval_order = str(res.get("order_id", "")).upper() or None
            raw_amt = res.get("amount")
            if isinstance(raw_amt, (int, float)):
                requires_approval_amount = float(raw_amt)

    candidate: dict[str, Any] | None = None
    if requires_approval_order and requires_approval_order in observed_orders:
        order = observed_orders[requires_approval_order]
        if str(order.get("status", "")).lower() == "delivered":
            candidate = order
    else:
        for order in observed_orders.values():
            if (
                str(order.get("status", "")).lower() == "delivered"
                and float(order.get("amount", 0.0)) > refund_cap
            ):
                candidate = order
                break

    if candidate is None:
        return None

    amount = float(candidate.get("amount", requires_approval_amount or 0.0))
    if amount <= refund_cap:
        return None

    approval_id = result.escalation_ticket_id or f"ESC-{uuid.uuid4().hex[:8].upper()}"
    return ApprovalRequest(
        approval_id=approval_id,
        run_id=result.run_id,
        order_id=str(candidate["id"]),
        customer=str(candidate.get("customer", "Customer")),
        item=str(candidate.get("item", "Order Item")),
        amount=round(amount, 2),
        reason=result.final_message,
    )


class ApprovalQueue:
    """Session-scoped queue managing human approvals with idempotency checks."""

    def __init__(self) -> None:
        self._items: dict[str, ApprovalRequest] = {}
        self._seen_runs: set[str] = set()

    def enqueue_from_run(
        self,
        result: AgentRunResult,
        refund_cap: float,
    ) -> ApprovalRequest | None:
        """Enqueue a pending approval request if eligible and not yet queued."""
        if result.run_id in self._seen_runs:
            return None
        req = extract_approval_request(result, refund_cap)
        if req is None:
            return None
        self._seen_runs.add(result.run_id)
        self._items[req.approval_id] = req
        return req

    def approve(self, approval_id: str, note: str = "Approved by operator") -> ApprovalRequest:
        """Approve a pending request once and generate a human-override refund ID."""
        req = self._get_pending(approval_id)
        req.status = "approved"
        req.resolution_note = note.strip() or "Approved by operator"
        req.refund_id = f"REF-HITL-{uuid.uuid4().hex[:6].upper()}"
        req.resolved_at = _utc_now()
        return req

    def reject(self, approval_id: str, note: str = "Kept escalated by operator") -> ApprovalRequest:
        """Reject a pending request and keep it closed without refunding."""
        req = self._get_pending(approval_id)
        req.status = "rejected"
        req.resolution_note = note.strip() or "Kept escalated by operator"
        req.resolved_at = _utc_now()
        return req

    def _get_pending(self, approval_id: str) -> ApprovalRequest:
        if approval_id not in self._items:
            raise KeyError(f"Unknown approval_id: {approval_id}")
        req = self._items[approval_id]
        if req.status != "pending":
            raise ValueError(
                f"Approval '{approval_id}' is already finalized with status '{req.status}'."
            )
        return req

    def items(self) -> list[ApprovalRequest]:
        """Return all queued requests newest-first."""
        return list(reversed(list(self._items.values())))

    def pending_count(self) -> int:
        """Count requests currently awaiting operator decision."""
        return sum(1 for item in self._items.values() if item.status == "pending")
