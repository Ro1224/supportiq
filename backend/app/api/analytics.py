"""Module 7: admin analytics."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models as m
from ..database import get_db
from ..security import CurrentUser, admin_only

router = APIRouter(prefix="/admin", tags=["admin"])


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


@router.get("/analytics")
def analytics(days: int = 14, user: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    days = max(1, min(days, 90))
    since = datetime.now(timezone.utc) - timedelta(days=days)
    convs = [c for c in db.scalars(select(m.Conversation)).all() if _aware(c.created_at) >= since]
    conv_ids = {c.conversation_id for c in convs}
    tickets = [t for t in db.scalars(select(m.SupportTicket)).all() if _aware(t.created_at) >= since]
    ai_msgs = [x for x in db.scalars(select(m.Message).where(m.Message.sender == "ai")).all()
               if x.conversation_id in conv_ids and x.latency_ms is not None]

    total = len(convs)
    escalated = sum(c.escalated for c in convs)
    ai_resolved = total - escalated
    ratings = [c.rating for c in convs if c.rating]
    resolved = sum(c.status == "resolved" for c in convs)

    daily = defaultdict(lambda: {"total": 0, "ai": 0, "human": 0})
    for c in convs:
        d = _aware(c.created_at).strftime("%Y-%m-%d")
        daily[d]["total"] += 1
        daily[d]["human" if c.escalated else "ai"] += 1
    weekly_tickets = Counter(_aware(t.created_at).strftime("%G-W%V") for t in tickets)
    csat_by_week = defaultdict(list)
    for c in convs:
        if c.rating:
            csat_by_week[_aware(c.created_at).strftime("%G-W%V")].append(c.rating)

    return {
        "kpis": {
            "total_conversations": total,
            "ai_resolved": ai_resolved,
            "ai_resolution_rate": round(ai_resolved / total * 100, 1) if total else 0,
            "escalated_tickets": escalated,
            "open_tickets": sum(t.status in {"open", "in_progress"} for t in tickets),
            "avg_response_ms": round(sum(x.latency_ms for x in ai_msgs) / len(ai_msgs)) if ai_msgs else 0,
            "csat": round(sum(ratings) / len(ratings), 2) if ratings else None,
            "csat_responses": len(ratings),
            "resolution_rate": round(resolved / total * 100, 1) if total else 0,
        },
        "daily_volume": [{"date": d, **v} for d, v in sorted(daily.items())],
        "weekly_tickets": [{"week": w, "tickets": n} for w, n in sorted(weekly_tickets.items())],
        "top_intents": [{"intent": i, "count": n} for i, n in
                        Counter(c.primary_intent or "other" for c in convs).most_common(8)],
        "escalation_reasons": [{"reason": r, "count": n} for r, n in Counter(t.category for t in tickets).most_common()],
        "csat_trend": [{"week": w, "csat": round(sum(v) / len(v), 2)} for w, v in sorted(csat_by_week.items())],
    }
