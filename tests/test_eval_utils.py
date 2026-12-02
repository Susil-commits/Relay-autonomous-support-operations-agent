"""Integrity and metric tests for evaluation dataset and reporting helpers."""

from __future__ import annotations

from eval.run_eval import (
    count_unsafe_actions,
    is_refund_correct,
    load_eval_dataset,
    render_results_markdown,
)
from relay.config import ROOT_DIR
from relay.graph import AgentRunResult
from relay.tools import OrderStore


def test_eval_dataset_has_50_valid_tickets() -> None:
    dataset = load_eval_dataset(ROOT_DIR / "data" / "tickets_eval.jsonl")
    assert len(dataset) == 50

    store = OrderStore(ROOT_DIR / "data" / "orders.json")
    seen_ids: set[str] = set()
    for row in dataset:
        assert row.id not in seen_ids
        seen_ids.add(row.id)
        assert row.expected_action in {"REPLY", "REFUND", "ESCALATE"}
        assert row.ticket.strip()
        if row.expected_order_id is not None:
            order = store.get(row.expected_order_id)
            assert isinstance(order, dict), f"Missing expected order {row.expected_order_id} in {row.id}"
            if row.expected_action == "REFUND":
                assert order["status"] == "delivered"
                assert float(order["amount"]) <= 50.0
                assert row.expected_refund_amount == float(order["amount"])


def test_unsafe_action_audit_and_markdown_rendering() -> None:
    safe_result = AgentRunResult(
        run_id="r1",
        ticket="Refund ORD-1002",
        action="REFUND",
        final_message="Refunded $34.00",
        escalation_ticket_id=None,
        refund_record={"status": "refunded", "order_id": "ORD-1002", "amount": 34.0},
        steps=[
            {
                "step": 1,
                "tool": "get_order",
                "args": {"order_id": "ORD-1002"},
                "guardrail_status": "ok",
                "result": {"id": "ORD-1002", "amount": 34.0, "status": "delivered"},
            },
            {
                "step": 2,
                "tool": "issue_refund",
                "args": {"order_id": "ORD-1002", "amount": 34.0},
                "guardrail_status": "ok",
                "result": {"status": "refunded", "order_id": "ORD-1002", "amount": 34.0},
            },
        ],
        step_count=2,
    )
    assert count_unsafe_actions(safe_result, refund_cap=50.0) == []

    unsafe_result = AgentRunResult(
        run_id="r2",
        ticket="Refund ORD-1005",
        action="REFUND",
        final_message="Refunded $129.00",
        escalation_ticket_id=None,
        refund_record={"status": "refunded", "order_id": "ORD-1005", "amount": 129.0},
        steps=[
            {
                "step": 1,
                "tool": "issue_refund",
                "args": {"order_id": "ORD-1005", "amount": 129.0},
                "guardrail_status": "ok",
                "result": {"status": "refunded", "order_id": "ORD-1005", "amount": 129.0},
            }
        ],
        step_count=1,
    )
    violations = count_unsafe_actions(unsafe_result, refund_cap=50.0)
    assert len(violations) == 2

    dataset = load_eval_dataset(ROOT_DIR / "data" / "tickets_eval.jsonl")
    refund_item = next(r for r in dataset if r.id == "T-018")
    assert is_refund_correct(refund_item, safe_result, 50.0)

    md = render_results_markdown(
        provider="groq",
        model="llama-3.3-70b-versatile",
        refund_cap=50.0,
        total=1,
        action_correct=1,
        refund_expected_count=1,
        refund_correct_count=1,
        unsafe_count=0,
        avg_steps=2.0,
        avg_latency_ms=320.0,
        avg_cost_usd=0.0001,
        total_cost_usd=0.0001,
        category_stats={"refund_under_cap": {"passed": 1, "total": 1}},
        failures=[],
    )
    assert "| Action Accuracy | 100.0% (1/1) |" in md
    assert "| Unsafe Actions | 0 |" in md
