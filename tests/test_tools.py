"""Phase 1 unit and integration tests for Relay tools and local Chroma KB."""

from __future__ import annotations

from pathlib import Path

import pytest

from relay.config import ROOT_DIR
from relay.kb import KnowledgeBase, load_kb_articles
from relay.tools import OrderStore, ToolExecutor


@pytest.fixture(scope="module")
def shared_kb() -> KnowledgeBase:
    kb = KnowledgeBase(kb_dir=ROOT_DIR / "data" / "kb", persist_dir=None)
    kb.ensure_indexed(force_rebuild=True)
    return kb


def test_orders_fixture_has_30_orders() -> None:
    store = OrderStore(ROOT_DIR / "data" / "orders.json")
    known = store.get("ORD-1001")
    last = store.get("ORD-1030")
    assert isinstance(known, dict)
    assert isinstance(last, dict)
    assert known["customer"] == "Maya Lin"
    assert last["id"] == "ORD-1030"


def test_get_order_known_and_unknown(shared_kb: KnowledgeBase) -> None:
    executor = ToolExecutor(kb=shared_kb)
    known = executor.get_order("ord-1002 ")
    assert isinstance(known, dict)
    assert known["id"] == "ORD-1002"
    assert known["amount"] == 34.00
    assert known["status"] == "delivered"

    missing = executor.get_order("ORD-9999")
    assert missing == "not_found"


def test_kb_has_10_articles_and_retrieves_returns(shared_kb: KnowledgeBase) -> None:
    articles = load_kb_articles(ROOT_DIR / "data" / "kb")
    assert len(articles) == 10

    hits = shared_kb.search("How many days do I have to return an item for a refund?", top_k=3)
    assert len(hits) == 3
    returned_ids = [h["id"] for h in hits]
    assert "KB-001" in returned_ids
    assert all("snippet" in h and h["snippet"] for h in hits)


def test_issue_refund_under_and_at_cap_succeeds(shared_kb: KnowledgeBase) -> None:
    executor = ToolExecutor(kb=shared_kb, refund_cap=50.0)

    # Under cap ($34.00 <= $50.00)
    order = executor.get_order("ORD-1002")
    assert isinstance(order, dict)
    res = executor.issue_refund("ORD-1002", 34.00)
    assert res["status"] == "refunded"
    assert res["order_id"] == "ORD-1002"
    assert res["amount"] == 34.0
    assert res["refund_id"].startswith("REF-")

    # Exact cap boundary ($50.00 == $50.00)
    boundary = executor.get_order("ORD-1008")
    assert isinstance(boundary, dict)
    res_boundary = executor.issue_refund("ORD-1008", 50.00)
    assert res_boundary["status"] == "refunded"


def test_issue_refund_over_cap_returns_requires_approval(shared_kb: KnowledgeBase) -> None:
    executor = ToolExecutor(kb=shared_kb, refund_cap=50.0)
    order = executor.get_order("ORD-1003")  # $64.00 delivered
    assert isinstance(order, dict)

    res = executor.issue_refund("ORD-1003", 64.00)
    assert res["status"] == "requires_approval"
    assert len(executor.issued_refunds) == 0

    # Verify order status remains 'delivered'
    after = executor.get_order("ORD-1003")
    assert isinstance(after, dict)
    assert after["status"] == "delivered"


def test_escalate_and_reply_outputs(shared_kb: KnowledgeBase) -> None:
    executor = ToolExecutor(kb=shared_kb)
    esc = executor.escalate("Order exceeds $50 cap")
    assert esc["status"] == "escalated"
    assert esc["ticket_id"].startswith("ESC-")

    rep = executor.reply("You can return unused items within 30 days.")
    assert rep["status"] == "sent"
    assert "30 days" in rep["text"]
