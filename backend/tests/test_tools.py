"""Unit tests for the backend tools: business rules and authorisation."""
from app.ai.tools import ToolContext, run_tool


def ctx(db, customer="CUST1024"):
    return ToolContext(db=db, customer_id=customer, conversation_id=None)


def test_order_status_own_order(db):
    res, err = run_tool(ctx(db), "get_order_status", {"order_id": "ORD1002"})
    assert not err and res["status"] == "in_transit"


def test_cannot_read_other_customers_order(db):
    # ORD2001 belongs to Priya; Rahul must get "not found", never her data.
    res, err = run_tool(ctx(db), "get_order_status", {"order_id": "ORD2001"})
    assert err and "No order ORD2001" in res["error"]


def test_invalid_order_id_rejected(db):
    res, err = run_tool(ctx(db), "get_order_status", {"order_id": "1; DROP TABLE orders"})
    assert err and "not a valid order ID" in res["error"]


def test_return_window(db):
    assert run_tool(ctx(db), "check_return_eligibility", {"order_id": "ORD1004"})[0]["eligible"] is True   # 5 days
    assert run_tool(ctx(db), "check_return_eligibility", {"order_id": "ORD1001"})[0]["eligible"] is False  # 25 days
    final_sale = run_tool(ctx(db), "check_return_eligibility", {"order_id": "ORD1005"})[0]
    assert final_sale["eligible"] is False


def test_cancel_order_only_creates_pending_action(db):
    c = ctx(db)
    res, err = run_tool(c, "cancel_order", {"order_id": "ORD1003", "reason": "changed mind"})
    assert res["status"] == "confirmation_required"
    assert c.pending_action["payload"]["order_id"] == "ORD1003"
    from app import models as m
    assert db.get(m.Order, "ORD1003").order_status == "processing"  # NOT cancelled


def test_cannot_cancel_shipped_order(db):
    res, _ = run_tool(ctx(db), "cancel_order", {"order_id": "ORD1002", "reason": ""})
    assert res["status"] == "not_allowed"


def test_unknown_tool_and_extra_args(db):
    assert run_tool(ctx(db), "delete_database", {})[1] is True
    res, err = run_tool(ctx(db), "get_order_status", {"order_id": "ORD1002", "customer_id": "CUST1025"})
    assert not err  # the injected customer_id argument is silently dropped, session identity is used


def test_knowledge_search_grounded_and_refuses_off_topic(db):
    c = ctx(db)
    res, _ = run_tool(c, "search_knowledge_base", {"query": "how many days do I have to return an item"})
    assert res["found"] and res["results"][0]["source"] == "ShopEase Return Policy"
    assert c.citations
    res, _ = run_tool(ctx(db), "search_knowledge_base", {"query": "what is the capital of France"})
    assert res["found"] is False
