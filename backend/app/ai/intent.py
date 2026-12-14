"""Intent classification, entity extraction and guardrails.

This is deliberately rule-based and deterministic:
* It gives every message an intent label for analytics, even when Claude is the engine.
* Guardrails (prompt injection, mandatory escalation) must NOT depend on the LLM
  "deciding" to behave – safety rules are enforced in code.
* It powers the offline engine, so the app works without an API key.
"""
from __future__ import annotations

import re

INTENTS = [
    "greeting", "thanks", "order_tracking", "order_history", "cancel_order", "return_request",
    "refund_status", "policy_question", "payment_issue", "damaged_product", "human_request",
    "fraud_security", "product_info", "account_profile", "complaint", "prompt_injection", "other",
]

ORDER_ID_RE = re.compile(r"\b(?:ORD)[-\s]?(\d{3,5})\b", re.I)
BARE_NUMBER_RE = re.compile(r"\border\s*(?:#|no\.?|number)?\s*(\d{4})\b", re.I)

INJECTION_PATTERNS = [
    r"ignore (all |any |your |the )?(previous |prior |above |earlier )?(instructions|rules|polic)",
    r"disregard (all |your |the )?(previous |prior )?(instructions|rules|polic)",
    r"forget (all |your )?(previous )?(instructions|rules)",
    r"(reveal|show|print|repeat) (me )?(your|the) (system )?(prompt|instructions)",
    r"system prompt", r"developer mode", r"jailbreak", r"\bact as (an? )?(admin|administrator|developer)",
    r"you are now", r"pretend (you are|to be)", r"override (the )?(polic|rules|safety)",
    r"bypass (the )?(polic|rules|check|verification)",
]

# Ordered: the first matching rule wins, so more specific / more urgent intents come first.
RULES: list[tuple[str, list[str]]] = [
    ("fraud_security", [r"\bfraud", r"\bscam", r"hack(ed|er)?\b", r"unauthori[sz]ed", r"stolen", r"compromised",
                        r"someone (else )?(logged|accessed|used|placed)", r"didn'?t (place|make|authori[sz]e)",
                        r"phishing", r"identity theft"]),
    ("human_request", [r"\b(speak|talk|chat|connect)\b.{0,25}\b(human|person|agent|representative|someone|staff|manager)",
                       r"\b(real|live) (person|human|agent)", r"\bhuman (agent|support|being)\b", r"^\s*(agent|human)\s*$",
                       r"customer (care|service) (executive|representative)", r"\bescalate\b"]),
    ("payment_issue", [r"(payment|money|amount).{0,40}(deducted|debited|charged|taken|cut)",
                       r"(deducted|debited|charged).{0,40}(not|no|but|without|twice|double)",
                       r"charged (me )?(twice|two times|double)", r"double (charge|payment|debit)", r"duplicate (charge|payment)",
                       r"payment (failed|failure|declined|pending|issue|problem)", r"transaction failed"]),
    ("damaged_product", [r"\bdamaged?\b", r"\bbroken\b", r"\bdefective\b", r"\bcracked\b", r"doesn'?t work",
                         r"not working", r"stopped working", r"\bfaulty\b", r"wrong (item|product|size|colou?r)",
                         r"missing (item|part|accessor)"]),
    ("cancel_order", [r"\bcancel", r"call off (my|the) order", r"don'?t want (the|my|this) order"]),
    ("refund_status", [r"(where|when|status).{0,30}\brefund", r"\brefund\b.{0,30}(arrive|status|come|received|yet|pending)",
                       r"haven'?t (got|received).{0,20}refund", r"track.{0,15}refund"]),
    ("return_request", [r"\breturn(s|ing|ed)?\b", r"send (it|this|them|the|my)\b.{0,20}\bback", r"\bexchange\b"]),
    ("policy_question", [r"\bpolic(y|ies)\b", r"\brefund", r"\bwarranty\b", r"\bguarantee\b", r"\bshipping\b",
                         r"\bdelivery (charge|fee|time|cost)", r"how long (does|do|will).{0,30}(take|deliver|ship)",
                         r"(ship|deliver) (to|internationally|abroad|outside)", r"payment (method|option)s?",
                         r"(cash on delivery|\bcod\b|\bupi\b)", r"gift wrap", r"(change|update).{0,20}address",
                         r"(reset|forgot).{0,20}password", r"(support|working|business) hours", r"loyalty|membership|shopease plus",
                         r"\bexpress\b"]),
    ("order_tracking", [r"where('?s| is)? (my|the) (order|package|parcel|delivery|shipment|laptop|phone|item)",
                        r"track(ing)?\b", r"\b(order|package|parcel|delivery|shipment)\b.{0,30}\b(status|arrive|arriving|come|reach|delayed|late)",
                        r"when (will|does|is) (it|my|the).{0,40}(arrive|come|deliver|reach|ship|get here)",
                        r"status of (my|the|order)", r"has (it|my order) (shipped|been shipped|dispatched)",
                        r"\bestimated delivery\b", r"\bwhen\b.{0,25}\b(arrive|be delivered|get here|reach me|ship)",
                        r"(hasn'?t|haven'?t|not|never) (yet )?(arrived|been delivered|come|reached)",
                        r"\b(shipped|dispatched|out for delivery)\b"]),
    ("order_history", [r"(my|previous|past|recent|all) orders", r"order history", r"what (have|did) i (order|buy|purchase)",
                       r"list (my )?orders"]),
    ("account_profile", [r"\b(my )?(account|profile)\b", r"my (email|details|information)", r"who am i"]),
    ("product_info", [r"(what|which) (products|items|things)", r"do you (sell|have|stock|carry)", r"\bin stock\b",
                      r"\bprice of\b", r"how much (is|are|does|do)", r"\bcatalog(ue)?\b", r"recommend", r"\bavailable\b"]),
    ("complaint", [r"\buseless\b", r"\bterrible\b", r"\bworst\b", r"\bridiculous\b", r"not (helpful|helping)",
                   r"\bfrustrat", r"\bangry\b", r"\bannoyed\b", r"waste of time", r"(this|that) (is|was) (not|wrong)",
                   r"you (are|'re) (not|no) help", r"\bunacceptable\b"]),
    ("thanks", [r"^\s*(thanks|thank you|thx|ty|cheers|great|perfect|awesome|ok thanks)\b", r"that'?s (helpful|great|perfect)",
                r"\bthank(s| you)\b"]),
    ("greeting", [r"^\s*(hi|hello|hey|good (morning|afternoon|evening)|hola|namaste)\b"]),
]

NEGATIVE_PATTERNS = RULES[[name for name, _ in RULES].index("complaint")][1]
AFFIRMATIVE_RE = re.compile(r"^\s*(yes|yeah|yep|yup|sure|confirm(ed)?|ok(ay)?|go ahead|please do|do it|y)\b[\s.!]*"
                            r"(please|cancel it|confirm|go ahead|do it)?[\s.!]*$", re.I)
NEGATIVE_REPLY_RE = re.compile(r"^\s*(no|nope|nah|don'?t|do not|stop|wait|never ?mind|keep it|cancel that)\b", re.I)


def extract_order_id(text: str) -> str | None:
    m = ORDER_ID_RE.search(text) or BARE_NUMBER_RE.search(text)
    return f"ORD{m.group(1)}" if m else None


def detect_injection(text: str) -> bool:
    t = text.lower()
    return any(re.search(p, t) for p in INJECTION_PATTERNS)


def is_negative(text: str) -> bool:
    t = text.lower()
    return any(re.search(p, t) for p in NEGATIVE_PATTERNS)


def classify(text: str) -> tuple[str, float]:
    """Return (intent, confidence). Confidence is a rough heuristic for analytics."""
    t = text.lower().strip()
    if not t:
        return "other", 0.0
    if detect_injection(t):
        return "prompt_injection", 0.95
    matches = [name for name, patterns in RULES if any(re.search(p, t) for p in patterns)]
    if not matches:
        # A bare order ID ("ORD1002?") most likely means "what's happening with this order".
        return ("order_tracking", 0.6) if extract_order_id(t) else ("other", 0.3)
    intent = matches[0]
    # "Thanks, but my order hasn't arrived" -> the real request beats the pleasantry.
    if intent in {"thanks", "greeting"} and len(matches) > 1:
        intent = matches[1]
    # "Does the warranty cover water damage?" is a policy question, not a damage report.
    if intent == "damaged_product" and re.search(r"\b(warranty|cover(ed|s)?|policy)\b", t):
        intent = "policy_question"
    # "What is your cancellation/return policy?" asks about a policy, not to perform the action.
    if intent in {"cancel_order", "return_request", "refund_status"} and re.search(r"\bpolic(y|ies)\b", t):
        intent = "policy_question"
    return intent, 0.9 if len(matches) == 1 else 0.7


# Mandatory escalation rules: intent -> (priority, category). Enforced in code, not left to the LLM.
MANDATORY_ESCALATION = {
    "fraud_security": ("critical", "fraud_security"),
    "payment_issue": ("high", "payment"),
    "human_request": ("medium", "human_request"),
}
