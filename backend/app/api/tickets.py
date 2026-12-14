"""Module 6: support tickets and the human-agent workflow."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models as m
from ..database import get_db
from ..schemas import AgentReplyIn, MessageOut, TicketCreateIn, TicketUpdateIn
from ..security import CurrentUser, get_current_user, staff_only

router = APIRouter(tags=["tickets"])
PRIORITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}


def _ticket_out(t: m.SupportTicket) -> dict:
    assignee = t.assignments[-1].agent.name if t.assignments else None
    return {"ticket_id": t.ticket_id, "customer_id": t.customer_id, "customer_name": t.customer.name,
            "conversation_id": t.conversation_id, "order_id": t.order_id, "priority": t.priority,
            "status": t.status, "category": t.category, "subject": t.subject, "description": t.description,
            "created_by": t.created_by, "assigned_to": assignee, "created_at": t.created_at, "updated_at": t.updated_at}


@router.post("/tickets", status_code=201)
def create_ticket(body: TicketCreateIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    if user.role != "customer":
        raise HTTPException(403, "Only customers can open tickets here")
    if body.order_id and not db.scalar(select(m.Order).where(m.Order.order_id == body.order_id,
                                                             m.Order.customer_id == user.id)):
        raise HTTPException(404, "Order not found on your account")
    t = m.SupportTicket(customer_id=user.id, created_by="customer", **body.model_dump())
    db.add(t)
    db.commit()
    return _ticket_out(t)


@router.get("/tickets")
def list_tickets(status: str | None = None, user: CurrentUser = Depends(get_current_user),
                 db: Session = Depends(get_db)):
    q = select(m.SupportTicket)
    if user.role == "customer":
        q = q.where(m.SupportTicket.customer_id == user.id)  # customers only see their own tickets
    if status:
        q = q.where(m.SupportTicket.status == status)
    tickets = db.scalars(q.order_by(m.SupportTicket.created_at.desc()).limit(200)).all()
    tickets = sorted(tickets, key=lambda t: (t.status in {"resolved", "closed"}, PRIORITY_ORDER.get(t.priority, 9)))
    return [_ticket_out(t) for t in tickets]


@router.patch("/tickets/{ticket_id}")
def update_ticket(ticket_id: int, body: TicketUpdateIn, user: CurrentUser = Depends(staff_only),
                  db: Session = Depends(get_db)):
    t = db.get(m.SupportTicket, ticket_id)
    if t is None:
        raise HTTPException(404, "Ticket not found")
    if body.priority:
        t.priority = body.priority
    if body.assign_to_me:
        db.add(m.TicketAssignment(ticket_id=t.ticket_id, agent_id=int(user.id)))
        if t.status == "open":
            t.status = "in_progress"
    if body.status:
        t.status = body.status
        conv = db.get(m.Conversation, t.conversation_id) if t.conversation_id else None
        if conv and body.status in {"resolved", "closed"}:
            conv.status = "resolved"
            db.add(m.Message(conversation_id=conv.conversation_id, sender="system",
                             message="This conversation was marked as resolved by our support team.", meta={}))
    db.commit()
    db.refresh(t)
    return _ticket_out(t)


@router.get("/agent/conversations/{conversation_id}")
def agent_view_conversation(conversation_id: int, user: CurrentUser = Depends(staff_only),
                            db: Session = Depends(get_db)):
    conv = db.get(m.Conversation, conversation_id)
    if conv is None:
        raise HTTPException(404, "Conversation not found")
    c = db.get(m.Customer, conv.customer_id)
    return {"conversation_id": conv.conversation_id, "status": conv.status, "summary": conv.summary,
            "customer": {"customer_id": c.customer_id, "name": c.name, "email": c.email,
                         "total_orders": len(c.orders)},
            "messages": [MessageOut.model_validate(x).model_dump() for x in conv.messages]}


@router.post("/agent/conversations/{conversation_id}/reply")
def agent_reply(conversation_id: int, body: AgentReplyIn, user: CurrentUser = Depends(staff_only),
                db: Session = Depends(get_db)):
    conv = db.get(m.Conversation, conversation_id)
    if conv is None:
        raise HTTPException(404, "Conversation not found")
    conv.status = "human_active"  # the AI stays out of this conversation from now on
    msg = m.Message(conversation_id=conv.conversation_id, sender="agent", message=body.message,
                    meta={"agent_name": user.name})
    db.add(msg)
    db.commit()
    return MessageOut.model_validate(msg).model_dump()
