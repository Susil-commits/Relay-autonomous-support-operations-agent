"""Unit tests for the human-in-the-loop approval queue."""

from __future__ import annotations

import pytest

from relay.approval import ApprovalQueue, extract_approval_request
from relay.graph import AgentRunResult


def _overcap_result(run_id: str = "run-overcap") -> AgentRunResult:
    return AgentRunResult(
        run_id=run_id,
        ticket="Refund ORD-1003 ($64.00)",
        action="ESCALATE",
        final_message="Escalated to specialist (ESC-11223344): Exceeds $50.00 cap.",
        escalation_ticket_id="ESC-11223344",
        refund_record=None,
        steps=[
            {
                "step": 1,
                "tool": "get_order",
                "args": {"order_id": "ORD-1003"},
                "result": {
                    "id": "ORD-1003",
                    "customer": "Priya Nair",
                    "item": "Ergonomic Laptop Stand",
                    "amount": 64.00,
                    "status": "delivered",
                },
                "guardrail_status": "ok",
            },
            {
                "step": 2,
                "tool": "issue_refund",
                "args": {"order_id": "ORD-1003", "amount": 64.00},
                "result": {
                    "status": "requires_approval",
                    "order_id": "ORD-1003",
                    "amount": 64.00,
                    "refund_cap": 50.0,
                },
                "guardrail_status": "blocked:requires_approval",
            },
            {
                "step": 3,
                "tool": "escalate",
                "args": {"reason": "Exceeds $50.00 cap"},
                "result": {"status": "escalated", "ticket_id": "ESC-11223344"},
                "guardrail_status": "ok",
            },
        ],
        step_count=3,
    )


def test_enqueue_approve_and_idempotency() -> None:
    queue = ApprovalQueue()
    req = queue.enqueue_from_run(_overcap_result(), refund_cap=50.0)
    assert req is not None
    assert req.order_id == "ORD-1003"
    assert req.amount == 64.0
    assert queue.pending_count() == 1

    # Duplicate enqueue for same run_id is ignored.
    assert queue.enqueue_from_run(_overcap_result(), refund_cap=50.0) is None

    approved = queue.approve(req.approval_id, note="Verified defect photo")
    assert approved.status == "approved"
    assert approved.refund_id is not None and approved.refund_id.startswith("REF-HITL-")
    assert queue.pending_count() == 0

    with pytest.raises(ValueError, match="already finalized"):
        queue.approve(req.approval_id)


def test_unknown_order_escalation_not_queued_for_refund() -> None:
    unknown_esc = AgentRunResult(
        run_id="run-unknown",
        ticket="Refund ORD-9999",
        action="ESCALATE",
        final_message="Escalated to specialist (ESC-99887766): Order not found.",
        escalation_ticket_id="ESC-99887766",
        refund_record=None,
        steps=[
            {
                "step": 1,
                "tool": "get_order",
                "args": {"order_id": "ORD-9999"},
                "result": "not_found",
                "guardrail_status": "ok",
            }
        ],
        step_count=1,
    )
    assert extract_approval_request(unknown_esc, refund_cap=50.0) is None


def test_reject_workflow() -> None:
    queue = ApprovalQueue()
    req = queue.enqueue_from_run(_overcap_result("run-2"), refund_cap=50.0)
    assert req is not None
    rejected = queue.reject(req.approval_id, note="Outside 30-day window")
    assert rejected.status == "rejected"
    assert rejected.refund_id is None
    assert queue.pending_count() == 0
