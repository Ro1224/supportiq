"""Module 1: registration, login, profile."""
import re

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import models as m
from ..database import get_db
from ..schemas import LoginIn, RegisterIn, TokenOut
from ..security import CurrentUser, create_token, customer_only, hash_password, verify_password

router = APIRouter(tags=["auth"])


@router.post("/auth/register", response_model=TokenOut, status_code=201)
def register(body: RegisterIn, db: Session = Depends(get_db)):
    email = body.email.lower()
    if db.scalar(select(m.Customer).where(m.Customer.email == email)):
        raise HTTPException(409, "An account with this email already exists")
    # Next ID: CUST + (highest number + 1)
    ids = db.scalars(select(m.Customer.customer_id)).all()
    nums = [int(re.sub(r"\D", "", i)) for i in ids if re.sub(r"\D", "", i)]
    cid = f"CUST{(max(nums) + 1) if nums else 1001}"
    c = m.Customer(customer_id=cid, name=body.name.strip(), email=email, password_hash=hash_password(body.password))
    db.add(c)
    db.commit()
    return TokenOut(access_token=create_token(cid, "customer", c.name), role="customer", name=c.name, user_id=cid)


@router.post("/auth/login", response_model=TokenOut)
def login(body: LoginIn, db: Session = Depends(get_db)):
    """Customer login."""
    c = db.scalar(select(m.Customer).where(m.Customer.email == body.email.lower()))
    if c is None or not verify_password(body.password, c.password_hash):
        raise HTTPException(401, "Incorrect email or password")  # same message: don't reveal which was wrong
    if c.account_status != "active":
        raise HTTPException(403, "This account is not active")
    return TokenOut(access_token=create_token(c.customer_id, "customer", c.name), role="customer", name=c.name,
                    user_id=c.customer_id)


@router.post("/auth/staff/login", response_model=TokenOut)
def staff_login(body: LoginIn, db: Session = Depends(get_db)):
    """Login for human support agents and admins."""
    a = db.scalar(select(m.Agent).where(m.Agent.email == body.email.lower()))
    if a is None or not a.is_active or not verify_password(body.password, a.password_hash):
        raise HTTPException(401, "Incorrect email or password")
    return TokenOut(access_token=create_token(str(a.agent_id), a.role, a.name), role=a.role, name=a.name,
                    user_id=str(a.agent_id))


@router.get("/customers/me")
def me(user: CurrentUser = Depends(customer_only), db: Session = Depends(get_db)):
    c = db.get(m.Customer, user.id)
    tickets = db.scalar(select(func.count()).select_from(m.SupportTicket).where(m.SupportTicket.customer_id == c.customer_id))
    return {"customer_id": c.customer_id, "name": c.name, "email": c.email, "account_status": c.account_status,
            "total_orders": len(c.orders), "previous_support_tickets": tickets, "member_since": c.created_at}
