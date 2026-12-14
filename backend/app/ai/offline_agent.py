"""Offline engine: a deterministic, rule-based agent that uses the SAME tools as Claude.

Purpose:
* The whole application runs (and can be demoed and evaluated) without an API key.
* It is the graceful fallback when the Claude API is unreachable.
* It is a readable reference for what the "ideal" tool sequence is for each intent.

It is intentionally simple: intent -> handler -> tools -> templated answer.
"""
from __future__ import annotations

import re


from .intent import extract_order_id
from .llm_agent import EngineResult
from .tools import ToolContext, run_tool

STOPWORDS = set("a an the is are was were do does did can could i my me you your we our it this that of to for "
                "in on at and or with what when where how why which will would be have has please".split())


class _Runner:
    """Small helper that records every tool call (for analytics/eval)."""

    def __init__(self, ctx: ToolContext):
        self.ctx = ctx
        self.used: list[str] = []

    def __call__(self, name: str, **args) -> tuple[dict, bool]:
        self.used.append(name)
        return run_tool(self.ctx, name, args)


def _keywords(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOPWORDS and len(w) > 2}


def _best_sentences(query: str, chunk_text: str, n: int = 2) -> str:
    """Pick the most relevant sentences of a chunk (extractive answer)."""
    body = chunk_text.split(": ", 1)[-1]
    sentences = re.split(r"(?<=[.!?])\s+", body)
    q = _keywords(query)
    ranked = sorted(range(len(sentences)), key=lambda i: -len(q & _keywords(sentences[i])))
    keep = sorted(ranked[:n])
    return " ".join(sentences[i] for i in keep)


def answer_from_kb(run: _Runner, query: str) -> tuple[str | None, list]:
    result, err = run("search_knowledge_base", query=query)
    if err or not result.get("found"):
        return None, []
    top = result["results"][0]
    name = top["source"].replace("ShopEase ", "")
    same_doc = [r for r in result["results"] if r["source"] == top["source"]]
    if re.search(r"\bpolic(y|ies)\b", query, re.I) and len(same_doc) > 1:
        # Broad "what is your X policy?" question: summarise the top sections in document order,
        # one key sentence each, instead of quoting a single section.
        ordered = sorted(same_doc, key=lambda r: r["chunk_id"])  # ids encode section position
        parts = [f"{r['section']}: {_best_sentences(query, r['text'], n=1)}" for r in ordered[:3]]
        text = f"Here is a summary of our {name}. " + " ".join(parts)
    else:
        text = f"According to our {name} ({top['section']}): {_best_sentences(query, top['text'])}"
    return text, result["results"]


REFERS_BACK_RE = re.compile(r"\b(it|its|this|that|same)\b|\b(this|that|the same) (order|one|item)\b", re.I)


def refers_back(text: str) -> bool:
    """Does the customer point back to something already discussed ("when will IT arrive")?"""
    return bool(REFERS_BACK_RE.search(text))


def resolve_order(run: _Runner, text: str, last_order_id: str | None, prefer: set[str] | None = None):
    """Work out which order the customer means. Returns (order_id | None, recent_orders).

    Order of evidence: explicit ID > product named > pronoun pointing to the order discussed
    earlier > the only order in a suitable state > ask the customer.
    """
    explicit = extract_order_id(text)
    if explicit:
        return explicit, []
    history, _ = run("get_order_history", limit=10)
    orders = history.get("orders", [])
    words = _keywords(text)
    by_product = [o for o in orders if any(w in " ".join(o["items"]).lower() for w in words)]
    if len(by_product) == 1:
        return by_product[0]["order_id"], orders
    if last_order_id and refers_back(text):
        return last_order_id, orders
    if prefer:
        candidates = [o for o in orders if o["status"] in prefer]
        if len(candidates) == 1:
            return candidates[0]["order_id"], orders
    if len(orders) == 1:
        return orders[0]["order_id"], orders
    return None, orders


def _order_list(orders: list[dict]) -> str:
    return "; ".join(f"{o['order_id']} ({', '.join(o['items'])}, {o['status']})" for o in orders[:5])


def _describe_status(o: dict) -> str:
    items = ", ".join(o["items"])
    st = o["status"]
    if st == "delivered":
        return f"Your order {o['order_id']} ({items}) was delivered on {o['delivered_on']}."
    if st == "cancelled":
        return f"Your order {o['order_id']} ({items}) was cancelled."
    if st in {"shipped", "in_transit"}:
        return (f"Your order {o['order_id']} ({items}) is {st.replace('_', ' ')} with {o['carrier']} "
                f"(tracking {o['tracking_number']}). Estimated delivery: {o['estimated_delivery']}.")
    return (f"Your order {o['order_id']} ({items}) is {st} and hasn't shipped yet. "
            f"Estimated delivery: {o['estimated_delivery']}.")


def run_offline(ctx: ToolContext, intent: str, text: str, customer_name: str, conv_context: dict) -> EngineResult:
    run = _Runner(ctx)
    first = customer_name.split()[0]
    last = conv_context.get("last_order_id")

    def done(reply: str, gave_up: bool = False) -> EngineResult:
        return EngineResult(reply, run.used, engine="offline", gave_up=gave_up)

    if intent == "greeting":
        return done(f"Hi {first}! I'm the ShopEase assistant. I can track orders, explain our policies, help with "
                    "returns, refunds and cancellations, or connect you with a human. What can I do for you?")

    if intent == "thanks":
        extra = f" Your order {last} is on file if you need anything else about it." if last else ""
        return done(f"You're welcome, {first}!{extra} Is there anything else I can help with?")

    if intent == "account_profile":
        p, _ = run("get_customer_profile")
        return done(f"Here are your account details: {p['name']} ({p['email']}), customer ID {p['customer_id']}, "
                    f"{p['total_orders']} orders, {p['previous_support_tickets']} support tickets, "
                    f"account status: {p['account_status']}.")

    if intent == "order_history":
        h, _ = run("get_order_history", limit=10)
        if not h["orders"]:
            return done("You don't have any orders yet.")
        return done(f"Here are your recent orders: {_order_list(h['orders'])}.")

    if intent == "order_tracking":
        oid, orders = resolve_order(run, text, last, prefer={"pending", "processing", "shipped", "in_transit"})
        if not oid:
            if not orders:
                return done("I couldn't find any orders on your account.")
            return done(f"Which order do you mean? Your recent orders are: {_order_list(orders)}.")
        o, err = run("get_order_status", order_id=oid)
        if err:
            return done(f"I couldn't find that order on your account. {o['error']} Please check the order ID.")
        return done(_describe_status(o))

    if intent == "cancel_order":
        oid, orders = resolve_order(run, text, last, prefer={"pending", "processing"})
        if not oid:
            return done(f"Which order would you like to cancel? Your recent orders are: {_order_list(orders)}.")
        res, err = run("cancel_order", order_id=oid, reason="Customer requested cancellation in chat")
        if err:
            return done(f"I couldn't find that order on your account. {res['error']}")
        if res["status"] == "confirmation_required":
            return done(f"Order {oid} hasn't shipped yet, so it can be cancelled. Please confirm: do you want me to "
                        f"cancel order {oid}? This can't be undone.")
        return done(f"I'm sorry, order {oid} can't be cancelled. {res['reason']}")

    if intent == "return_request":
        oid = extract_order_id(text) or (last if refers_back(text) else None)
        # A clean topical query retrieves better than the raw message (which may contain order IDs).
        policy, _ = answer_from_kb(run, "return window days eligibility conditions")
        parts = [policy] if policy else []
        if oid:
            res, err = run("check_return_eligibility", order_id=oid)
            if err:
                parts.append(res["error"])
            elif res["eligible"]:
                parts.append(f"Good news: order {oid} is eligible for a return ({res['reason']}) "
                             "Would you like me to raise a return request?")
            else:
                parts.append(f"Order {oid} is not eligible for a standard return: {res['reason']} "
                             "Would you like me to create a support ticket for an exception review?")
        else:
            m_days = re.search(r"(\d+)\s*days?", text)
            if m_days and int(m_days.group(1)) > 15:
                parts.append(f"Since {m_days.group(1)} days is more than 15 days, it may not qualify for a standard "
                             "return. Would you like me to create a support ticket for an exception review?")
            else:
                parts.append("If you tell me the order ID, I can check whether it is eligible.")
        return done(" ".join(parts))

    if intent == "refund_status":
        oid = extract_order_id(text)
        res, err = run("check_refund_status", order_id=oid)
        if err:
            return done(res["error"])
        if not res["refunds"]:
            return done("I couldn't find any refund requests on your account. If you returned or cancelled an "
                        "order recently, tell me the order ID and I'll check.")
        lines = [f"Refund #{r['refund_id']} for order {r['order_id']} (${r['amount']:.2f}) is {r['status']}"
                 + (f", expected by {r['expected_completion']}" if r["expected_completion"] else "")
                 for r in res["refunds"][:3]]
        return done(". ".join(lines) + ". Card refunds take 5-7 business days to appear after processing.")

    if intent == "product_info":
        q = " ".join(_keywords(text) - {"products", "sell", "items", "stock", "available", "price", "much"})
        res, _ = run("search_products", query=q)
        items = "; ".join(f"{p['name']} (${p['price']:.2f}{'' if p['in_stock'] else ', out of stock'})"
                          for p in res["products"][:6])
        return done(f"Here are some products we sell: {items}. Would you like details on any of them?")

    if intent == "damaged_product":
        oid = extract_order_id(text) or (last if refers_back(text) else None)
        detailed = len(text.split()) >= 8 or oid
        if not detailed and not conv_context.get("awaiting_damage_details"):
            conv_context["awaiting_damage_details"] = True
            return done("I'm sorry your item arrived damaged. Could you tell me the order ID and briefly describe "
                        "the damage? Photos help our team too. I'll then pass this to a specialist.")
        res, _ = run("escalate_to_human", reason="Customer reported a damaged or defective product",
                     priority="medium", category="damaged_product", summary=text, order_id=oid)
        return done(f"Thank you for the details. I've created ticket #{res['ticket_id']} and passed this to our "
                    "support team. A human agent will review it and contact you about a replacement or refund.")

    if intent == "complaint":
        return done(f"I'm really sorry for the frustration, {first}. Could you tell me what went wrong? "
                    "If you prefer, I can connect you to a human agent right away.")

    # policy_question / other -> try the knowledge base
    answer, _ = answer_from_kb(run, text)
    if answer:
        return done(answer)
    return done("I'm not sure about that, and I don't want to give you wrong information. I can create a support "
                "ticket or connect you with a human agent. Would you like that?", gave_up=True)
