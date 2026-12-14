"""Order endpoints for the customer UI. They reuse the same functions as the AI tools,
so the UI and the agent always follow identical business rules."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import models as m
from ..ai.agent import perform_cancellation
from ..ai.tools import ToolContext, run_tool
from ..database import get_db
from ..security import CurrentUser, customer_only

router = APIRouter(prefix="/orders", tags=["orders"])


def _ctx(db: Session, user: CurrentUser) -> ToolContext:
    return ToolContext(db=db, customer_id=user.id, conversation_id=None)


@router.get("")
def list_orders(user: CurrentUser = Depends(customer_only), db: Session = Depends(get_db)):
    result, _ = run_tool(_ctx(db, user), "get_order_history", {"limit": 20})
    return result["orders"]


@router.get("/{order_id}")
def get_order(order_id: str, user: CurrentUser = Depends(customer_only), db: Session = Depends(get_db)):
    result, err = run_tool(_ctx(db, user), "get_order_status", {"order_id": order_id})
    if err:
        raise HTTPException(404, result["error"])
    return result


@router.post("/{order_id}/cancel")
def request_cancel(order_id: str, user: CurrentUser = Depends(customer_only), db: Session = Depends(get_db)):
    """Explicit UI cancellation (the button itself is the customer's confirmation)."""
    ctx = _ctx(db, user)
    elig, err = run_tool(ctx, "check_cancellation_eligibility", {"order_id": order_id})
    if err:
        raise HTTPException(404, elig["error"])
    if not elig["eligible"]:
        raise HTTPException(409, elig["reason"])
    message = perform_cancellation(db, db.get(m.Order, elig["order_id"]))
    db.commit()
    return {"order_id": elig["order_id"], "status": "cancelled", "message": message}
