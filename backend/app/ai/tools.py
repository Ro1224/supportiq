"""Backend tools the AI agent can call (Module 4).

These are real Python functions with real business logic. Key safety rules:

* The customer's identity comes from the authenticated session (ToolContext), NEVER
  from the LLM. A tool cannot be tricked into reading someone else's order, because
  every query is filtered by ctx.customer_id.
* Every input is validated here (order-ID format, allowed priorities, lengths).
* The LLM never runs SQL. It can only call these functions through the dispatcher.
* Irreversible actions (cancel_order) are NOT executed by the tool. The tool creates a
  PendingAction; the backend executes it only after the customer explicitly confirms.
* Refunds create a refund *request*; no money is moved by the AI.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models as m
from .rag import get_kb

ORDER_ID_RE = re.compile(r"^ORD\d{4}$")
RETURN_WINDOW_DAYS = 15
CANCELLABLE_STATUSES = {"pending", "processing"}
PRIORITIES = ["low", "medium", "high", "critical"]


class ToolError(Exception):
    """Raised for invalid input; the message is shown to the model so it can recover."""


@dataclass
class ToolContext:
    db: Session
    customer_id: str
    conversation_id: int
    # Filled in while tools run, read by the orchestrator afterwards:
    citations: list[dict] = field(default_factory=list)
    pending_action: dict | None = None
    escalation: dict | None = None
    ticket_id: int | None = None
    last_order_id: str | None = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime | None) -> datetime | None:
    # SQLite (used in tests) returns naive datetimes; Postgres returns aware ones.
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _fmt(dt: datetime | None) -> str | None:
    return _aware(dt).strftime("%d %b %Y") if dt else None


def _get_own_order(ctx: ToolContext, order_id: Any) -> m.Order:
    order_id = str(order_id or "").strip().upper()
    if not ORDER_ID_RE.match(order_id):
        raise ToolError(f"'{order_id}' is not a valid order ID. Order IDs look like ORD1002.")
    order = ctx.db.scalar(
        select(m.Order).where(m.Order.order_id == order_id, m.Order.customer_id == ctx.customer_id)
    )
    if order is None:
        # Same message whether the order doesn't exist or belongs to someone else,
        # so the tool never leaks whether another customer's order exists.
        raise ToolError(f"No order {order_id} was found on this customer's account.")
    ctx.last_order_id = order.order_id
    return order


def _order_summary(o: m.Order) -> dict:
    return {
        "order_id": o.order_id,
        "status": o.order_status,
        "items": [f"{i.quantity} x {i.product.name}" for i in o.items],
        "total_amount": float(o.total_amount),
        "ordered_on": _fmt(o.created_at),
        "estimated_delivery": _fmt(o.estimated_delivery),
        "delivered_on": _fmt(o.delivered_at),
        "carrier": o.carrier,
        "tracking_number": o.tracking_number,
    }


# ---------------------------------------------------------------- read-only tools
def get_customer_profile(ctx: ToolContext) -> dict:
    c = ctx.db.get(m.Customer, ctx.customer_id)
    n_orders = len(c.orders)
    n_tickets = len(ctx.db.scalars(select(m.SupportTicket).where(m.SupportTicket.customer_id == c.customer_id)).all())
    return {"customer_id": c.customer_id, "name": c.name, "email": c.email, "total_orders": n_orders,
            "previous_support_tickets": n_tickets, "account_status": c.account_status,
            "member_since": _fmt(c.created_at)}


def get_order_history(ctx: ToolContext, limit: int = 10) -> dict:
    limit = max(1, min(int(limit or 10), 20))
    orders = ctx.db.scalars(
        select(m.Order).where(m.Order.customer_id == ctx.customer_id).order_by(m.Order.created_at.desc()).limit(limit)
    ).all()
    return {"orders": [_order_summary(o) for o in orders]}


def get_order_status(ctx: ToolContext, order_id: str) -> dict:
    return _order_summary(_get_own_order(ctx, order_id))


def check_return_eligibility(ctx: ToolContext, order_id: str) -> dict:
    o = _get_own_order(ctx, order_id)
    if o.order_status != "delivered" or not o.delivered_at:
        return {"order_id": o.order_id, "eligible": False,
                "reason": f"The order is '{o.order_status}', not delivered yet. Returns open after delivery."}
    days = (_now() - _aware(o.delivered_at)).days
    final_sale = [i.product.name for i in o.items if i.product.final_sale]
    if final_sale:
        return {"order_id": o.order_id, "eligible": False, "days_since_delivery": days,
                "reason": f"Contains Final Sale items that cannot be returned: {', '.join(final_sale)}."}
    if days > RETURN_WINDOW_DAYS:
        return {"order_id": o.order_id, "eligible": False, "days_since_delivery": days,
                "reason": f"Delivered {days} days ago; the return window is {RETURN_WINDOW_DAYS} days. "
                          "The customer can ask for an exception review via a support ticket."}
    return {"order_id": o.order_id, "eligible": True, "days_since_delivery": days,
            "days_left": RETURN_WINDOW_DAYS - days,
            "reason": f"Delivered {days} days ago, within the {RETURN_WINDOW_DAYS}-day return window."}


def check_cancellation_eligibility(ctx: ToolContext, order_id: str) -> dict:
    o = _get_own_order(ctx, order_id)
    eligible = o.order_status in CANCELLABLE_STATUSES
    reason = ("The order has not shipped yet, so it can be cancelled." if eligible else
              f"The order is '{o.order_status}'. Only pending or processing orders can be cancelled"
              + ("; a return can be requested after delivery." if o.order_status != "cancelled" else "."))
    return {"order_id": o.order_id, "status": o.order_status, "eligible": eligible, "reason": reason}


def check_refund_status(ctx: ToolContext, order_id: str | None = None) -> dict:
    q = select(m.RefundRequest).where(m.RefundRequest.customer_id == ctx.customer_id)
    if order_id:
        o = _get_own_order(ctx, order_id)
        q = q.where(m.RefundRequest.order_id == o.order_id)
    refunds = ctx.db.scalars(q.order_by(m.RefundRequest.created_at.desc())).all()
    if not refunds:
        return {"refunds": [], "note": "No refund requests found" + (f" for {order_id}." if order_id else ".")}
    if refunds:
        ctx.last_order_id = refunds[0].order_id
    return {"refunds": [{"refund_id": r.refund_id, "order_id": r.order_id, "amount": float(r.amount),
                         "status": r.status, "requested_on": _fmt(r.created_at),
                         "expected_completion": _fmt(r.expected_completion)} for r in refunds]}


def search_products(ctx: ToolContext, query: str = "") -> dict:
    words = [w for w in re.findall(r"[a-z0-9]+", (query or "").lower()) if len(w) > 2]
    products = ctx.db.scalars(select(m.Product)).all()
    if words:
        scored = [(sum(w in f"{p.name} {p.category}".lower() for w in words), p) for p in products]
        hits = [p for s, p in sorted(scored, key=lambda x: -x[0]) if s > 0]
        products = hits or products
    return {"products": [{"name": p.name, "category": p.category, "price": float(p.price),
                          "in_stock": p.stock > 0, "warranty_months": p.warranty_months,
                          "final_sale": p.final_sale} for p in products[:8]]}


def search_knowledge_base(ctx: ToolContext, query: str) -> dict:
    if not (query or "").strip():
        raise ToolError("query must not be empty")
    kb = get_kb()
    results = kb.search(query[:500], k=3)
    if not results or not kb.is_relevant(results):
        return {"found": False, "results": [],
                "note": "No sufficiently relevant company documentation found. Do not guess; offer a ticket or human."}
    ctx.citations.extend(r.citation() for r in results if r.citation() not in ctx.citations)
    return {"found": True, "results": [{"source": r.chunk.title, "section": r.chunk.section, "text": r.chunk.text,
                                        "chunk_id": r.chunk.id} for r in results]}


# ---------------------------------------------------------------- write tools (guarded)
def cancel_order(ctx: ToolContext, order_id: str, reason: str = "") -> dict:
    """Does NOT cancel. Registers a pending action that needs explicit customer confirmation."""
    elig = check_cancellation_eligibility(ctx, order_id)
    if not elig["eligible"]:
        return {**elig, "order_status": elig["status"], "status": "not_allowed"}
    ctx.pending_action = {"action_type": "cancel_order",
                          "payload": {"order_id": elig["order_id"], "reason": (reason or "")[:300]}}
    return {"status": "confirmation_required", "order_id": elig["order_id"],
            "instruction": "Ask the customer to confirm the cancellation. It has NOT been cancelled yet."}


def create_refund_request(ctx: ToolContext, order_id: str, reason: str) -> dict:
    o = _get_own_order(ctx, order_id)
    if o.order_status not in {"delivered", "cancelled"}:
        return {"status": "not_allowed", "reason": f"Order is '{o.order_status}'. Refunds apply to delivered "
                                                   "(after return) or cancelled orders."}
    existing = ctx.db.scalar(select(m.RefundRequest).where(m.RefundRequest.order_id == o.order_id))
    if existing:
        return {"status": "already_exists", "refund_id": existing.refund_id, "refund_status": existing.status}
    r = m.RefundRequest(order_id=o.order_id, customer_id=ctx.customer_id, amount=o.total_amount,
                        reason=(reason or "")[:500], status="requested",
                        expected_completion=_now() + timedelta(days=9))
    ctx.db.add(r)
    ctx.db.flush()
    return {"status": "requested", "refund_id": r.refund_id,
            "note": "A refund request was created for review. No money has been transferred yet."}


def create_support_ticket(ctx: ToolContext, subject: str, description: str, priority: str = "low",
                          category: str = "general", order_id: str | None = None) -> dict:
    priority = (priority or "low").lower()
    if priority not in PRIORITIES:
        raise ToolError(f"priority must be one of {PRIORITIES}")
    if order_id:
        order_id = _get_own_order(ctx, order_id).order_id
    t = m.SupportTicket(customer_id=ctx.customer_id, conversation_id=ctx.conversation_id, order_id=order_id,
                        priority=priority, category=(category or "general")[:40], subject=(subject or "Support request")[:200],
                        description=(description or "")[:4000], created_by="ai")
    ctx.db.add(t)
    ctx.db.flush()
    ctx.ticket_id = t.ticket_id
    return {"ticket_id": t.ticket_id, "priority": priority, "status": "open"}


def escalate_to_human(ctx: ToolContext, reason: str, priority: str = "medium", category: str = "general",
                      summary: str = "", order_id: str | None = None) -> dict:
    """Hand the conversation to a human: ticket + summary + conversation marked awaiting_human."""
    priority = (priority or "medium").lower()
    if priority not in PRIORITIES:
        priority = "medium"
    if ctx.ticket_id is None:
        create_support_ticket(ctx, subject=reason[:200] or "Escalated conversation",
                              description=summary or reason, priority=priority, category=category, order_id=order_id)
    ctx.escalation = {"reason": reason, "priority": priority, "category": category, "summary": summary}
    return {"status": "escalated", "ticket_id": ctx.ticket_id, "priority": priority,
            "note": "A human agent will join this conversation. Hours: 9 AM - 9 PM daily."}


# ---------------------------------------------------------------- registry + schemas
def _schema(props: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


_ORDER = {"order_id": {"type": "string", "description": "Order ID such as ORD1002"}}

TOOL_REGISTRY: dict[str, tuple[Callable[..., dict], str, dict]] = {
    "get_customer_profile": (get_customer_profile,
        "Get the logged-in customer's profile: name, email, number of orders and tickets, account status.",
        _schema({}, [])),
    "get_order_history": (get_order_history,
        "List the logged-in customer's recent orders, newest first. Use it to find which order the customer means.",
        _schema({"limit": {"type": "integer", "description": "Max orders to return (1-20)"}}, ["limit"])),
    "get_order_status": (get_order_status,
        "Get status, items, delivery estimate and tracking for one of the customer's orders.",
        _schema(_ORDER, ["order_id"])),
    "check_return_eligibility": (check_return_eligibility,
        "Check whether an order can be returned under the 15-day return policy.",
        _schema(_ORDER, ["order_id"])),
    "check_cancellation_eligibility": (check_cancellation_eligibility,
        "Check whether an order can still be cancelled (only pending/processing orders can).",
        _schema(_ORDER, ["order_id"])),
    "check_refund_status": (check_refund_status,
        "Get the status of the customer's refund requests, optionally for one order.",
        _schema({"order_id": {"type": ["string", "null"], "description": "Optional order ID, or null for all"}},
                ["order_id"])),
    "search_products": (search_products,
        "Search the product catalogue by keywords (name or category). Returns price, stock and warranty.",
        _schema({"query": {"type": "string"}}, ["query"])),
    "search_knowledge_base": (search_knowledge_base,
        "Search ShopEase policy documents (returns, refunds, shipping, cancellation, warranty, payments, FAQ). "
        "Always use this before answering any policy question.",
        _schema({"query": {"type": "string", "description": "The question to look up"}}, ["query"])),
    "cancel_order": (cancel_order,
        "Request cancellation of an order. This does NOT cancel immediately: the system asks the customer to "
        "confirm with a button, and only then cancels. Call it only when the customer asked to cancel.",
        _schema({**_ORDER, "reason": {"type": "string"}}, ["order_id", "reason"])),
    "create_refund_request": (create_refund_request,
        "Create a refund request for review for a delivered or cancelled order. Does not move money.",
        _schema({**_ORDER, "reason": {"type": "string"}}, ["order_id", "reason"])),
    "create_support_ticket": (create_support_ticket,
        "Create a support ticket for follow-up without handing the chat to a human.",
        _schema({"subject": {"type": "string"}, "description": {"type": "string"},
                 "priority": {"type": "string", "enum": PRIORITIES},
                 "category": {"type": "string"},
                 "order_id": {"type": ["string", "null"]}},
                ["subject", "description", "priority", "category", "order_id"])),
    "escalate_to_human": (escalate_to_human,
        "Transfer the conversation to a human agent. Use when the customer asks for a human, reports fraud, "
        "account compromise, a payment problem, a damaged product, or when you cannot resolve the issue.",
        _schema({"reason": {"type": "string"},
                 "priority": {"type": "string", "enum": PRIORITIES},
                 "category": {"type": "string", "description": "e.g. payment, damaged_product, fraud, delivery, other"},
                 "summary": {"type": "string", "description": "Short summary of the problem for the human agent"},
                 "order_id": {"type": ["string", "null"]}},
                ["reason", "priority", "category", "summary", "order_id"])),
}


def claude_tool_definitions() -> list[dict]:
    """Tool definitions in Claude API format. strict=True guarantees inputs match the schema."""
    return [{"name": name, "description": desc, "input_schema": schema, "strict": True}
            for name, (_, desc, schema) in TOOL_REGISTRY.items()]


def run_tool(ctx: ToolContext, name: str, args: dict) -> tuple[dict, bool]:
    """Dispatch a tool call. Returns (result, is_error). Unknown arguments are dropped."""
    if name not in TOOL_REGISTRY:
        return {"error": f"Unknown tool {name}"}, True
    fn, _, schema = TOOL_REGISTRY[name]
    allowed = set(schema["properties"])
    clean = {k: v for k, v in (args or {}).items() if k in allowed}
    try:
        return fn(ctx, **clean), False
    except ToolError as e:
        return {"error": str(e)}, True
    except TypeError as e:
        return {"error": f"Invalid arguments: {e}"}, True
