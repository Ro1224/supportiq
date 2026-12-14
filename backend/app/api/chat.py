"""Module 2 + 5: chat endpoint, conversation history, confirmations and ratings."""
import time
from collections import defaultdict, deque
from dataclasses import asdict

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models as m
from ..ai.agent import handle_message, respond_to_action
from ..config import get_settings
from ..database import get_db
from ..schemas import ActionIn, ChatIn, MessageOut, RatingIn
from ..security import CurrentUser, customer_only

router = APIRouter(prefix="/chat", tags=["chat"])

# Simple in-memory sliding-window rate limiter (per user). In production use Redis.
_hits: dict[str, deque] = defaultdict(deque)


def rate_limit(user: CurrentUser = Depends(customer_only)) -> CurrentUser:
    window, limit = 60.0, get_settings().rate_limit_per_minute
    now = time.monotonic()
    q = _hits[user.id]
    while q and now - q[0] > window:
        q.popleft()
    if len(q) >= limit:
        raise HTTPException(429, "Too many messages. Please wait a moment.")
    q.append(now)
    return user


def _own_conversation(db: Session, user: CurrentUser, conversation_id: int) -> m.Conversation:
    conv = db.get(m.Conversation, conversation_id)
    if conv is None or conv.customer_id != user.id:
        raise HTTPException(404, "Conversation not found")
    return conv


@router.post("/message")
def send_message(body: ChatIn, user: CurrentUser = Depends(rate_limit), db: Session = Depends(get_db)):
    customer = db.get(m.Customer, user.id)
    return asdict(handle_message(db, customer, body.message, body.conversation_id))


@router.post("/actions/{action_id}")
def answer_action(action_id: int, body: ActionIn, user: CurrentUser = Depends(customer_only),
                  db: Session = Depends(get_db)):
    customer = db.get(m.Customer, user.id)
    return asdict(respond_to_action(db, customer, action_id, body.confirm))


@router.get("/conversations")
def list_conversations(user: CurrentUser = Depends(customer_only), db: Session = Depends(get_db)):
    convs = db.scalars(select(m.Conversation).where(m.Conversation.customer_id == user.id)
                       .order_by(m.Conversation.updated_at.desc()).limit(20)).all()
    return [{"conversation_id": c.conversation_id, "status": c.status, "primary_intent": c.primary_intent,
             "created_at": c.created_at, "preview": next((x.message for x in c.messages if x.sender == "customer"), "")}
            for c in convs]


@router.get("/history/{conversation_id}")
def history(conversation_id: int, user: CurrentUser = Depends(customer_only), db: Session = Depends(get_db)):
    conv = _own_conversation(db, user, conversation_id)
    return {"conversation_id": conv.conversation_id, "status": conv.status, "rating": conv.rating,
            "messages": [MessageOut.model_validate(x).model_dump() for x in conv.messages]}


@router.post("/{conversation_id}/rating")
def rate(conversation_id: int, body: RatingIn, user: CurrentUser = Depends(customer_only),
         db: Session = Depends(get_db)):
    conv = _own_conversation(db, user, conversation_id)
    conv.rating = body.rating
    db.commit()
    return {"ok": True}


@router.post("/{conversation_id}/close")
def close(conversation_id: int, user: CurrentUser = Depends(customer_only), db: Session = Depends(get_db)):
    conv = _own_conversation(db, user, conversation_id)
    if conv.status == "active":
        conv.status = "resolved"
    db.commit()
    return {"ok": True, "status": conv.status}
