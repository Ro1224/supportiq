"""Claude engine: a manual agentic tool-calling loop on the Claude Messages API.

    customer message
        -> Claude (with tool definitions)
        -> stop_reason == "tool_use"?  run the tools in OUR backend, send results back, loop
        -> stop_reason == "end_turn"?  final answer

Why a manual loop instead of an SDK helper? Because every tool call passes through our own
dispatcher (run_tool) where we enforce authorisation, validation and the confirmation gate,
and we log exactly which tools ran for analytics and evaluation.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone

import anthropic

from ..config import get_settings
from .prompts import SYSTEM_PROMPT, context_block
from .tools import ToolContext, claude_tool_definitions, run_tool

log = logging.getLogger(__name__)


@dataclass
class EngineResult:
    text: str
    tools_used: list[str] = field(default_factory=list)
    engine: str = "claude"
    gave_up: bool = False  # True when the engine could not answer (counts towards escalation)


class LLMUnavailable(Exception):
    """Raised when the Claude API can't be reached; the orchestrator falls back to the offline engine."""


_client: anthropic.Anthropic | None = None


def get_client() -> anthropic.Anthropic:
    global _client
    if _client is None:
        s = get_settings()
        # Short timeout + SDK's built-in retries (max_retries) for transient failures.
        _client = anthropic.Anthropic(api_key=s.anthropic_api_key or None, timeout=60.0, max_retries=2)
    return _client


def build_history(history: list[tuple[str, str]]) -> list[dict]:
    """Convert stored (sender, text) pairs to alternating user/assistant messages."""
    msgs: list[dict] = []
    for sender, text in history:
        role = "user" if sender == "customer" else "assistant"
        if sender == "agent":
            text = f"[Human support agent wrote]: {text}"
        if msgs and msgs[-1]["role"] == role:
            msgs[-1]["content"] += "\n\n" + text  # the API needs strictly alternating roles
        else:
            msgs.append({"role": role, "content": text})
    while msgs and msgs[0]["role"] != "user":
        msgs.pop(0)
    return msgs


def run_claude(ctx: ToolContext, customer_name: str, history: list[tuple[str, str]], user_message: str,
               last_order_id: str | None, summary: str | None, client=None) -> EngineResult:
    s = get_settings()
    client = client or get_client()
    system = [
        # Stable block first, marked for prompt caching (tools + this block form the cached prefix).
        {"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": context_block(customer_name, ctx.customer_id,
                                               datetime.now(timezone.utc).strftime("%d %b %Y"),
                                               last_order_id, summary)},
    ]
    messages = build_history(history) + [{"role": "user", "content": user_message}]
    if len(messages) >= 2 and messages[-2]["role"] == "user":  # defensive merge
        last = messages.pop()
        messages[-1]["content"] += "\n\n" + last["content"]
    tools = claude_tool_definitions()
    tools_used: list[str] = []

    for step in range(s.max_agent_steps):
        try:
            response = client.beta.messages.create(
                model=s.claude_model,
                max_tokens=16000,
                system=system,
                tools=tools,
                messages=messages,
                output_config={"effort": s.claude_effort},
                # If a safety classifier declines, the API retries on a recommended fallback model.
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except anthropic.APIConnectionError as e:
            raise LLMUnavailable(f"connection error: {e}") from e
        except anthropic.RateLimitError as e:
            raise LLMUnavailable("rate limited") from e
        except anthropic.APIStatusError as e:
            raise LLMUnavailable(f"API error {e.status_code}") from e

        if response.stop_reason == "refusal":
            log.warning("Claude declined the request (step %d)", step)
            return EngineResult("I'm sorry, I can't help with that request here. I can connect you with a "
                                "human agent if you'd like.", tools_used, gave_up=True)

        if response.stop_reason == "pause_turn":
            messages.append({"role": "assistant", "content": response.content})
            continue

        if response.stop_reason == "tool_use":
            # Keep the assistant turn exactly as returned (thinking blocks included).
            messages.append({"role": "assistant", "content": response.content})
            results = []
            for block in response.content:
                if block.type != "tool_use":
                    continue
                tools_used.append(block.name)
                result, is_error = run_tool(ctx, block.name, block.input)
                log.info("tool %s error=%s", block.name, is_error)
                results.append({"type": "tool_result", "tool_use_id": block.id,
                                "content": json.dumps(result, default=str), "is_error": is_error})
            # All results of one turn go back in a single user message.
            messages.append({"role": "user", "content": results})
            continue

        text = "\n".join(b.text for b in response.content if b.type == "text").strip()
        if response.stop_reason == "max_tokens" and not text:
            text = "Sorry, my answer was cut off. Could you ask that again, perhaps more briefly?"
        return EngineResult(text or "Is there anything else I can help you with?", tools_used)

    log.warning("Agent hit max_agent_steps=%d", s.max_agent_steps)
    return EngineResult("I wasn't able to finish that request. Let me get a human agent to help.",
                        tools_used, gave_up=True)
