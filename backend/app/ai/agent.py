"""Entry points of the agent and the helpers its graph nodes share.

* handle_message()     – one customer message in, one reply out. The workflow itself is the
                         LangGraph StateGraph in graph.py (nodes + conditional edges).
* respond_to_action()  – the Confirm / Keep buttons for pending actions.
* perform_cancellation / execute_pending_action – the only code that really cancels an order.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy.orm import Session

from .. import models as m

log = logging.getLogger(__name__)


@dataclass
class AgentReply:
    conversation_id: int
    message_id: int
    text: str
    sender: str = "ai"
    intent: str | None = None
    engine: str = "offline"
    tools_used: list[str] = field(default_factory=list)
    citations: list[dict] = field(default_factory=list)
    pending_action: dict | None = None
    escalated: bool = False
    ticket_id: int | None = None
    conversation_status: str = "active"
    latency_ms: float = 0.0


# ------------------------------------------------------------------ helpers
def get_or_create_conversation(db: Session, customer_id: str, conversation_id: int | None) -> m.Conversation:
    if conversation_id is not None:
        conv = db.get(m.Conversation, conversation_id)
        if conv is None or conv.customer_id != customer_id:  # authorisation: own conversations only
            raise HTTPException(404, "Conversation not found")
        if conv.status != "resolved":
            return conv
    conv = m.Conversation(customer_id=customer_id, status="active", context={})
    db.add(conv)
    db.flush()
    return conv


def _save(db: Session, conv: m.Conversation, sender: str, text: str, intent: str | None = None,
          meta: dict | None = None, latency_ms: float | None = None) -> m.Message:
    msg = m.Message(conversation_id=conv.conversation_id, sender=sender, message=text, intent=intent,
                    meta=meta or {}, latency_ms=latency_ms)
    db.add(msg)
    db.flush()
    return msg


def _set_context(conv: m.Conversation, **updates) -> None:
    # Re-assign a new dict so SQLAlchemy notices the JSON column changed.
    conv.context = {**(conv.context or {}), **updates}


def _summarise(conv: m.Conversation) -> str:
    """Cheap extractive summary used for long conversations and for escalation tickets."""
    customer_lines = [x.message for x in conv.messages if x.sender == "customer"][-6:]
    intents = sorted({x.intent for x in conv.messages if x.intent and x.intent not in {"greeting", "thanks"}})
    ctx = conv.context or {}
    parts = [f"Topics: {', '.join(intents) or 'general'}."]
    if ctx.get("last_order_id"):
        parts.append(f"Order discussed: {ctx['last_order_id']}.")
    parts.append("Recent customer messages: " + " | ".join(customer_lines))
    return " ".join(parts)[:1500]


def perform_cancellation(db: Session, order: m.Order) -> str:
    """The single place where an order is actually cancelled (used by chat confirmation and the UI button)."""
    order.order_status = "cancelled"
    refund_note = ""
    if any(p.status == "captured" for p in order.payments):
        db.add(m.RefundRequest(order_id=order.order_id, customer_id=order.customer_id, amount=order.total_amount,
                               reason="Order cancelled before shipping", status="approved",
                               expected_completion=datetime.now(timezone.utc) + timedelta(days=7)))
        refund_note = (f" A refund of ${float(order.total_amount):.2f} has been approved to your original "
                       "payment method (usually 5-7 business days for cards).")
    return f"Done: order {order.order_id} has been cancelled.{refund_note}"


def execute_pending_action(db: Session, action: m.PendingAction) -> str:
    """Runs ONLY after explicit customer confirmation. Re-checks everything (state may have changed)."""
    if action.action_type == "cancel_order":
        order = db.get(m.Order, action.payload["order_id"])
        if order is None or order.customer_id != action.customer_id:
            action.status = "expired"
            return "I couldn't find that order any more, so nothing was cancelled."
        if order.order_status not in {"pending", "processing"}:
            action.status = "expired"
            return f"Order {order.order_id} has already moved to '{order.order_status}', so it can no longer be cancelled."
        action.status = "confirmed"
        return perform_cancellation(db, order)
    action.status = "expired"
    return "That action is no longer available."


# ------------------------------------------------------------------ main entry point
def handle_message(db: Session, customer: m.Customer, text: str, conversation_id: int | None = None,
                   claude_client=None) -> AgentReply:
    """Run one customer message through the LangGraph workflow defined in graph.py."""
    from .graph import support_graph  # imported here: graph.py imports the helpers from this module
    final = support_graph.invoke({
        "db": db, "customer": customer, "text": text.strip()[:2000], "conversation_id": conversation_id,
        "claude_client": claude_client, "started": time.perf_counter(),
    })
    return final["reply"]


def respond_to_action(db: Session, customer: m.Customer, action_id: int, confirm: bool) -> AgentReply:
    """Called by the Confirm / Keep buttons in the chat UI."""
    started = time.perf_counter()
    action = db.get(m.PendingAction, action_id)
    if action is None or action.customer_id != customer.customer_id:
        raise HTTPException(404, "Action not found")
    conv = db.get(m.Conversation, action.conversation_id)
    if action.status != "pending":
        text = "That request has already been handled or has expired."
    elif confirm:
        text = execute_pending_action(db, action)
    else:
        action.status = "declined"
        text = "No problem, I've left your order as it is. Anything else I can help with?"
    _save(db, conv, "customer", "Yes, confirm." if confirm else "No, keep my order.", intent="cancel_order")
    msg = _save(db, conv, "ai", text, intent="cancel_order",
                meta={"engine": "rules", "tools_used": ["cancel_order(confirmed)"] if confirm else []},
                latency_ms=(time.perf_counter() - started) * 1000)
    db.commit()
    return AgentReply(conv.conversation_id, msg.message_id, text, intent="cancel_order", engine="rules",
                      conversation_status=conv.status, latency_ms=msg.latency_ms or 0)
