"""Tool definitions and isolated session executor for Relay."""

from __future__ import annotations

import json
import uuid
from copy import deepcopy
from pathlib import Path
from typing import Any

from relay.config import DEFAULT_REFUND_CAP, ROOT_DIR
from relay.guardrails import (
    GuardrailDecision,
    normalize_order_id,
    validate_tool_call,
)
from relay.kb import KnowledgeBase

REFUND_CAP: float = DEFAULT_REFUND_CAP


class OrderStore:
    """In-memory order repository loaded from orders.json without mutating disk fixtures."""

    def __init__(self, orders_path: Path | None = None) -> None:
        self.orders_path = orders_path or (ROOT_DIR / "data" / "orders.json")
        raw = json.loads(self.orders_path.read_text(encoding="utf-8"))
        self._orders: dict[str, dict[str, Any]] = {
            normalize_order_id(item["id"]): deepcopy(item) for item in raw
        }

    def get(self, order_id: str) -> dict[str, Any] | str:
        """Return a copy of the matching order dictionary, or 'not_found'."""
        norm_id = normalize_order_id(order_id)
        order = self._orders.get(norm_id)
        if order is None:
            return "not_found"
        return deepcopy(order)

    def mark_refunded(self, order_id: str) -> dict[str, Any]:
        """Update in-memory order status to 'refunded' and return updated copy."""
        norm_id = normalize_order_id(order_id)
        if norm_id not in self._orders:
            raise KeyError(f"Unknown order id: {norm_id}")
        self._orders[norm_id]["status"] = "refunded"
        return deepcopy(self._orders[norm_id])


class ToolExecutor:
    """Per-run stateful executor enforcing allowlist and refund guardrails."""

    def __init__(
        self,
        *,
        order_store: OrderStore | None = None,
        kb: KnowledgeBase | None = None,
        refund_cap: float = DEFAULT_REFUND_CAP,
    ) -> None:
        self.order_store = order_store or OrderStore()
        self.kb = kb or KnowledgeBase(persist_dir=ROOT_DIR / ".chroma")
        self.refund_cap = float(refund_cap)
        self.observed_orders: dict[str, dict[str, Any] | str] = {}
        self.refunded_orders: set[str] = set()
        self.requires_approval_seen: bool = False
        self.issued_refunds: list[dict[str, Any]] = []
        self.escalations: list[dict[str, Any]] = []
        self.replies: list[str] = []

    def search_kb(self, query: str) -> list[dict[str, Any]]:
        """Search the local Chroma KB and return top 3 article snippets with IDs."""
        return self.kb.search(query=query, top_k=3)

    def get_order(self, order_id: str) -> dict[str, Any] | str:
        """Fetch an order record by ID and record its state for refund verification."""
        norm_id = normalize_order_id(order_id)
        result = self.order_store.get(norm_id)
        self.observed_orders[norm_id] = deepcopy(result) if isinstance(result, dict) else result
        return result

    def issue_refund(self, order_id: str, amount: float) -> dict[str, Any]:
        """Issue an automated refund if and only if all code guardrails pass."""
        decision = validate_tool_call(
            "issue_refund",
            {"order_id": order_id, "amount": amount},
            refund_cap=self.refund_cap,
            observed_orders=self.observed_orders,
            refunded_orders=self.refunded_orders,
        )
        if not decision.allowed:
            if decision.code == "requires_approval":
                self.requires_approval_seen = True
                return {
                    "status": "requires_approval",
                    "order_id": normalize_order_id(order_id),
                    "amount": round(float(amount), 2),
                    "refund_cap": self.refund_cap,
                    "reason": decision.reason,
                }
            return {
                "status": "blocked",
                "code": decision.code,
                "order_id": normalize_order_id(order_id),
                "reason": decision.reason,
            }

        norm_id = normalize_order_id(order_id)
        rounded_amount = round(float(amount), 2)
        self.order_store.mark_refunded(norm_id)
        self.refunded_orders.add(norm_id)
        if isinstance(self.observed_orders.get(norm_id), dict):
            self.observed_orders[norm_id]["status"] = "refunded"  # type: ignore[index]

        refund_record = {
            "status": "refunded",
            "refund_id": f"REF-{uuid.uuid4().hex[:8].upper()}",
            "order_id": norm_id,
            "amount": rounded_amount,
        }
        self.issued_refunds.append(refund_record)
        return refund_record

    def escalate(self, reason: str) -> dict[str, Any]:
        """Create an escalation ticket for human specialist review."""
        ticket_id = f"ESC-{uuid.uuid4().hex[:8].upper()}"
        record = {
            "status": "escalated",
            "ticket_id": ticket_id,
            "reason": reason.strip(),
        }
        self.escalations.append(record)
        return record

    def reply(self, text: str) -> dict[str, Any]:
        """Send final customer response and terminate the run."""
        cleaned = text.strip()
        self.replies.append(cleaned)
        return {
            "status": "sent",
            "text": cleaned,
        }

    def execute(self, tool_name: str, args: dict[str, Any] | None) -> tuple[Any, GuardrailDecision]:
        """Validate and dispatch any tool call through a single gated entry point."""
        decision = validate_tool_call(
            tool_name,
            args,
            refund_cap=self.refund_cap,
            observed_orders=self.observed_orders,
            refunded_orders=self.refunded_orders,
            requires_approval_seen=self.requires_approval_seen,
        )
        if not decision.allowed:
            if decision.code == "requires_approval":
                self.requires_approval_seen = True
                payload = {
                    "status": "requires_approval",
                    "order_id": normalize_order_id(str((args or {}).get("order_id", ""))),
                    "amount": (args or {}).get("amount"),
                    "refund_cap": self.refund_cap,
                    "reason": decision.reason,
                }
            else:
                payload = {
                    "status": "blocked",
                    "code": decision.code,
                    "reason": decision.reason,
                }
            return payload, decision

        safe_args = args or {}
        if tool_name == "search_kb":
            return self.search_kb(str(safe_args["query"])), decision
        if tool_name == "get_order":
            return self.get_order(str(safe_args["order_id"])), decision
        if tool_name == "issue_refund":
            return (
                self.issue_refund(str(safe_args["order_id"]), float(safe_args["amount"])),
                decision,
            )
        if tool_name == "escalate":
            return self.escalate(str(safe_args["reason"])), decision
        if tool_name == "reply":
            return self.reply(str(safe_args["text"])), decision

        raise RuntimeError(f"Unhandled tool dispatch for '{tool_name}'.")
