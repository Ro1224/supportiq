"""The agent workflow as a LangGraph StateGraph.

Each step of handling one customer message is a NODE; the decisions between steps are
CONDITIONAL EDGES. Deterministic nodes (handoff, confirmation, guardrails, escalation) are plain
Python, so safety never depends on the LLM. Only `run_engine` is "intelligent".

    START → load_conversation → check_handoff ─┬─(human owns chat)────────────────► finalize
                                               └─► check_pending ─┬─(yes/no reply)► finalize
                                                                  └─► guardrails ─┬─(injection)──► finalize
                                                                                  ├─(must escalate)► escalate ─► finalize
                                                                                  └─► run_engine ─► post_process ─► finalize ─► END

Every node receives the whole state and returns only the keys it changes.
Print the diagram with:  python -m app.ai.graph
"""
from __future__ import annotations

import logging
import time
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models as m
from .agent import (AgentReply, _save, _set_context, _summarise, execute_pending_action,
                    get_or_create_conversation)
from ..config import get_settings
from .intent import (AFFIRMATIVE_RE, MANDATORY_ESCALATION, NEGATIVE_REPLY_RE, classify, extract_order_id,
                     is_negative)
from .llm_agent import EngineResult, LLMUnavailable, run_claude
from .offline_agent import run_offline
from .tools import ToolContext, run_tool

log = logging.getLogger(__name__)

ESCALATION_REASONS = {
    "fraud_security": "Possible fraud / account security issue",
    "payment": "Payment problem reported",
    "human_request": "Customer asked for a human agent",
    "repeated_dissatisfaction": "Customer is repeatedly dissatisfied",
    "damaged_product": "Damaged or defective product reported",
    "unresolved": "AI could not resolve the question",
}


class AgentState(TypedDict, total=False):
    # inputs
    db: Session
    customer: m.Customer
    text: str
    conversation_id: int | None
    claude_client: Any
    started: float
    # working data
    conv: m.Conversation
    intent: str
    confidence: float
    conv_ctx: dict  # copy of conversation.context (short-term memory), written back at the end
    tool_ctx: ToolContext
    must_escalate: tuple[str, str] | None
    result: EngineResult
    # the reply being built
    reply_text: str
    sender: str
    engine: str
    tools: list[str]
    citations: list[dict]
    pending_out: dict | None
    # output
    reply: Any  # AgentReply


# ------------------------------------------------------------------ nodes
def load_conversation(s: AgentState) -> dict:
    db, text = s["db"], s["text"]
    conv = get_or_create_conversation(db, s["customer"].customer_id, s.get("conversation_id"))
    intent, confidence = classify(text)
    explicit_order = extract_order_id(text)
    if explicit_order:
        _set_context(conv, last_order_id=explicit_order)
    _save(db, conv, "customer", text, intent=intent, meta={"confidence": confidence})
    if conv.primary_intent is None and intent not in {"greeting", "thanks", "other"}:
        conv.primary_intent = intent
    return {"conv": conv, "intent": intent, "confidence": confidence, "conv_ctx": dict(conv.context or {}),
            "tool_ctx": ToolContext(db=db, customer_id=s["customer"].customer_id,
                                    conversation_id=conv.conversation_id)}


def check_handoff(s: AgentState) -> dict:
    """Once a human owns the conversation, the AI stays quiet."""
    if s["conv"].status in {"awaiting_human", "human_active"}:
        return {"reply_text": "Your message has been passed to our support team. A human agent will reply "
                              "here shortly.", "sender": "system"}
    return {}


def check_pending(s: AgentState) -> dict:
    """A "yes"/"no" answer to a pending confirmation is decided by code, never by the LLM."""
    db, conv, text = s["db"], s["conv"], s["text"]
    pending = db.scalar(select(m.PendingAction).where(m.PendingAction.conversation_id == conv.conversation_id,
                                                      m.PendingAction.status == "pending"))
    if not pending:
        return {}
    if AFFIRMATIVE_RE.match(text):
        return {"intent": "cancel_order", "reply_text": execute_pending_action(db, pending),
                "tools": ["cancel_order(confirmed)"]}
    if NEGATIVE_REPLY_RE.match(text):
        pending.status = "declined"
        return {"reply_text": "No problem, I've left your order as it is. Anything else I can help with?"}
    pending.status = "expired"  # the customer moved on; never execute a stale confirmation later
    return {}


def guardrails(s: AgentState) -> dict:
    if s["intent"] == "prompt_injection":
        return {"reply_text": "I can't change how I work or bypass ShopEase policies, but I'm happy to help with "
                              "your orders, returns, refunds or any other question within our policies."}
    conv_ctx = dict(s["conv_ctx"])
    if is_negative(s["text"]):
        conv_ctx["complaints"] = conv_ctx.get("complaints", 0) + 1
    must = MANDATORY_ESCALATION.get(s["intent"])
    if conv_ctx.get("complaints", 0) >= 2:
        must = ("medium", "repeated_dissatisfaction")
    if conv_ctx.get("awaiting_damage_details") and s["intent"] not in {"thanks", "greeting"}:
        must = ("medium", "damaged_product")
    if conv_ctx.get("unresolved", 0) >= 2:
        must = ("medium", "unresolved")
    return {"conv_ctx": conv_ctx, "must_escalate": must}


def escalate(s: AgentState) -> dict:
    db, conv, conv_ctx = s["db"], s["conv"], dict(s["conv_ctx"])
    priority, category = s["must_escalate"]
    db.expire(conv, ["messages"])  # reload the message list (includes the message just saved)
    summary = _summarise(conv)
    res, _ = run_tool(s["tool_ctx"], "escalate_to_human", {
        "reason": ESCALATION_REASONS[category], "priority": priority, "category": category, "summary": summary,
        "order_id": conv_ctx.get("last_order_id") if category in {"payment", "damaged_product"} else None})
    conv.escalated = True
    conv.summary = summary
    conv_ctx.pop("awaiting_damage_details", None)
    _set_context(conv, **conv_ctx)
    opener = {"critical": "I understand this is urgent and I've flagged it as a security priority.",
              "high": "I'm sorry about this payment problem; I've raised it as high priority with our payments team."
              }.get(priority, "I've passed this to our support team.")
    if category == "fraud_security":
        opener += " For your safety, please change your password and don't share any one-time passwords."
    return {"conv_ctx": conv_ctx, "tools": ["escalate_to_human"],
            "reply_text": f"{opener} Your ticket number is #{res['ticket_id']}. A human agent will join this "
                          "conversation shortly (support hours: 9 AM - 9 PM)."}


def run_engine(s: AgentState) -> dict:
    """Claude if configured; otherwise, or when the API is unreachable, the offline engine."""
    settings = get_settings()
    db, conv, ctx, customer = s["db"], s["conv"], s["tool_ctx"], s["customer"]
    conv_ctx = dict(s["conv_ctx"])  # the offline engine may update it (e.g. awaiting_damage_details)
    client = s.get("claude_client")
    if settings.llm_provider == "claude" and (settings.anthropic_api_key or client):
        db.expire(conv, ["messages"])
        history = [x for x in conv.messages if x.sender in {"customer", "ai", "agent"}][:-1]
        window = history[-settings.history_window:]
        summary = _summarise(conv) if len(history) > settings.history_window else None
        try:
            result = run_claude(ctx, customer.name, [(x.sender, x.message) for x in window], s["text"],
                                conv_ctx.get("last_order_id"), summary, client=client)
        except LLMUnavailable as e:
            log.error("Claude unavailable (%s); falling back to offline engine", e)
            result = run_offline(ctx, s["intent"], s["text"], customer.name, conv_ctx)
            result.engine = "offline-fallback"
    else:
        result = run_offline(ctx, s["intent"], s["text"], customer.name, conv_ctx)
    return {"result": result, "conv_ctx": conv_ctx}


def post_process(s: AgentState) -> dict:
    """Memory, pending actions and escalation bookkeeping after the engine ran."""
    db, conv, ctx, result = s["db"], s["conv"], s["tool_ctx"], s["result"]
    conv_ctx = dict(s["conv_ctx"])
    if ctx.last_order_id:
        conv_ctx["last_order_id"] = ctx.last_order_id
    conv_ctx["unresolved"] = conv_ctx.get("unresolved", 0) + 1 if result.gave_up else 0
    pending_out = None
    if ctx.pending_action:
        for old in db.scalars(select(m.PendingAction).where(m.PendingAction.conversation_id == conv.conversation_id,
                                                            m.PendingAction.status == "pending")):
            old.status = "expired"  # only one pending action per conversation
        pa = m.PendingAction(conversation_id=conv.conversation_id, customer_id=s["customer"].customer_id,
                             action_type=ctx.pending_action["action_type"], payload=ctx.pending_action["payload"])
        db.add(pa)
        db.flush()
        pending_out = {"action_id": pa.action_id, "action_type": pa.action_type, **pa.payload}
    if ctx.escalation:
        conv.escalated = True
        conv.summary = ctx.escalation.get("summary") or _summarise(conv)
        conv_ctx.pop("awaiting_damage_details", None)
    _set_context(conv, **conv_ctx)
    return {"conv_ctx": conv_ctx, "reply_text": result.text, "engine": result.engine, "tools": result.tools_used,
            "citations": ctx.citations, "pending_out": pending_out}


def finalize(s: AgentState) -> dict:
    """Save the reply, update the conversation status, commit, and build the API response."""
    db, conv = s["db"], s["conv"]
    engine, tools, citations = s.get("engine", "rules"), s.get("tools", []), s.get("citations", [])
    sender, pending = s.get("sender", "ai"), s.get("pending_out")
    latency = (time.perf_counter() - s["started"]) * 1000
    meta = {"engine": engine, "tools_used": tools, "citations": citations, "pending_action": pending}
    msg = _save(db, conv, sender, s["reply_text"], intent=s["intent"], meta=meta, latency_ms=latency)
    if conv.escalated and conv.status == "active":
        conv.status = "awaiting_human"
    db.commit()
    log.info("conv=%s intent=%s engine=%s tools=%s escalated=%s %.0fms", conv.conversation_id, s["intent"],
             engine, tools, conv.escalated, latency)
    ticket_id = db.scalar(select(m.SupportTicket.ticket_id).where(
        m.SupportTicket.conversation_id == conv.conversation_id).order_by(m.SupportTicket.ticket_id.desc()))
    return {"reply": AgentReply(conv.conversation_id, msg.message_id, s["reply_text"], sender, s["intent"], engine,
                                tools, citations, pending, conv.escalated, ticket_id, conv.status, latency)}


# ------------------------------------------------------------------ edges (routing decisions)
def _replied_or(next_node: str):
    """If a node already produced a reply, skip straight to finalize."""
    def route(s: AgentState) -> str:
        return "finalize" if s.get("reply_text") else next_node
    return route


def route_after_guardrails(s: AgentState) -> str:
    if s.get("reply_text"):
        return "finalize"
    return "escalate" if s.get("must_escalate") else "run_engine"


def build_graph():
    g = StateGraph(AgentState)
    for node in (load_conversation, check_handoff, check_pending, guardrails, escalate, run_engine,
                 post_process, finalize):
        g.add_node(node.__name__, node)
    g.add_edge(START, "load_conversation")
    g.add_edge("load_conversation", "check_handoff")
    g.add_conditional_edges("check_handoff", _replied_or("check_pending"), ["check_pending", "finalize"])
    g.add_conditional_edges("check_pending", _replied_or("guardrails"), ["guardrails", "finalize"])
    g.add_conditional_edges("guardrails", route_after_guardrails, ["escalate", "run_engine", "finalize"])
    g.add_edge("escalate", "finalize")
    g.add_edge("run_engine", "post_process")
    g.add_edge("post_process", "finalize")
    g.add_edge("finalize", END)
    return g.compile()


support_graph = build_graph()


if __name__ == "__main__":
    print(support_graph.get_graph().draw_mermaid())
