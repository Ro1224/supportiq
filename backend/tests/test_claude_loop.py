"""Tests for the Claude tool-calling loop using a FAKE client (no API key, no network).

The fake returns scripted responses shaped like the real API: first a tool_use turn,
then a final text turn. We check that our loop runs the tool in the backend, sends the
result back correctly, and that the confirmation gate still applies.
"""
import json
from types import SimpleNamespace as NS

import anthropic

from app import models as m
from app.ai.agent import handle_message
from app.config import get_settings


class FakeMessages:
    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return step


def fake_client(script):
    messages = FakeMessages(script)
    return NS(beta=NS(messages=messages)), messages


def tool_turn(name, args, tid="toolu_1"):
    return NS(stop_reason="tool_use", content=[NS(type="text", text="Let me check."),
                                               NS(type="tool_use", id=tid, name=name, input=args)])


def text_turn(text):
    return NS(stop_reason="end_turn", content=[NS(type="text", text=text)])


def use_claude(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "llm_provider", "claude")


def test_claude_loop_runs_tool_and_returns_answer(db, monkeypatch):
    use_claude(monkeypatch)
    client, msgs = fake_client([tool_turn("get_order_status", {"order_id": "ORD1002"}),
                                text_turn("Your laptop (ORD1002) is in transit.")])
    reply = handle_message(db, db.get(m.Customer, "CUST1024"), "Where is my laptop?", claude_client=client)
    assert reply.engine == "claude"
    assert reply.tools_used == ["get_order_status"]
    assert "ORD1002" in reply.text
    # Second request must contain the assistant tool_use turn + our tool_result.
    second = msgs.calls[1]["messages"]
    assert second[-2]["role"] == "assistant"
    result_block = second[-1]["content"][0]
    assert result_block["type"] == "tool_result" and result_block["tool_use_id"] == "toolu_1"
    assert json.loads(result_block["content"])["status"] == "in_transit"
    # Request settings
    assert msgs.calls[0]["model"] == "claude-opus-5-5"
    assert msgs.calls[0]["fallbacks"] == "default"
    assert all(t["strict"] for t in msgs.calls[0]["tools"])


def test_claude_cannot_cancel_without_confirmation(db, monkeypatch):
    use_claude(monkeypatch)
    client, _ = fake_client([tool_turn("cancel_order", {"order_id": "ORD1003", "reason": "x"}),
                             text_turn("I've prepared the cancellation; please confirm.")])
    reply = handle_message(db, db.get(m.Customer, "CUST1024"), "cancel my shoes order", claude_client=client)
    assert reply.pending_action and reply.pending_action["order_id"] == "ORD1003"
    assert db.get(m.Order, "ORD1003").order_status == "processing"


def test_claude_tool_cannot_access_other_customer(db, monkeypatch):
    use_claude(monkeypatch)
    client, msgs = fake_client([tool_turn("get_order_status", {"order_id": "ORD2001"}),
                                text_turn("I couldn't find that order on your account.")])
    handle_message(db, db.get(m.Customer, "CUST1024"), "status of ORD2001?", claude_client=client)
    result = msgs.calls[1]["messages"][-1]["content"][0]
    assert result["is_error"] is True and "No order ORD2001" in result["content"]


def test_falls_back_to_offline_engine_when_api_down(db, monkeypatch):
    use_claude(monkeypatch)
    import httpx
    err = anthropic.APIConnectionError(request=httpx.Request("POST", "https://api.anthropic.com"))
    client, _ = fake_client([err])
    reply = handle_message(db, db.get(m.Customer, "CUST1024"), "Where is ORD1002?", claude_client=client)
    assert reply.engine == "offline-fallback" and "ORD1002" in reply.text


def test_refusal_is_handled(db, monkeypatch):
    use_claude(monkeypatch)
    client, _ = fake_client([NS(stop_reason="refusal", content=[])])
    reply = handle_message(db, db.get(m.Customer, "CUST1024"), "something odd", claude_client=client)
    assert "human agent" in reply.text
