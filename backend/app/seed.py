"""Create tables and fill them with SYNTHETIC demo data (no real customer information).

Dates are relative to "now" so scenarios stay realistic whenever you run it, e.g. there is
always an order delivered 20 days ago (outside the 15-day return window).

Run:  python -m app.seed           (add --reset to drop and recreate everything)
"""
import random
import sys
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from . import models as m
from .ai.embedding_model import ensure_model
from .ai.rag import get_kb, ingest_directory
from .config import get_settings
from .database import Base, SessionLocal, engine
from .security import hash_password

DEMO_PASSWORD = "password123"

PRODUCTS = [  # name, category, price, stock, final_sale, warranty_months
    ("Zenbook 14 Laptop", "Laptops", 899.00, 12, False, 12),
    ("Nova X5 Smartphone", "Phones", 499.00, 30, False, 12),
    ("SoundPeak Wireless Headphones", "Audio", 129.00, 45, False, 12),
    ("TrailRunner Running Shoes", "Footwear", 89.00, 60, False, 0),
    ("Classic Denim Jacket", "Clothing", 59.00, 25, True, 0),
    ("SmartFit Watch", "Wearables", 199.00, 0, False, 6),
    ("USB-C Fast Charger 65W", "Accessories", 35.00, 100, False, 6),
    ("ErgoDesk Office Chair", "Furniture", 249.00, 8, False, 12),
    ("Cotton Crew T-Shirt (3-pack)", "Clothing", 25.00, 200, False, 0),
    ("ShopEase Gift Card $50", "Gift Cards", 50.00, 999, True, 0),
]

CUSTOMERS = [  # id, name, email
    ("CUST1024", "Rahul Sharma", "rahul@example.com"),
    ("CUST1025", "Priya Patel", "priya@example.com"),
    ("CUST1026", "Alex Morgan", "alex@example.com"),
]

STAFF = [("Sam Agent", "agent@shopease.com", "agent"), ("Maya Admin", "admin@shopease.com", "admin")]


def _order(db, oid, cust, status, products, *, days_ago, delivered_days_ago=None, eta_days=None, pay="captured"):
    now = datetime.now(timezone.utc)
    total = sum(float(p.price) * q for p, q in products)
    o = m.Order(order_id=oid, customer_id=cust, order_status=status, total_amount=round(total, 2),
                created_at=now - timedelta(days=days_ago),
                delivered_at=now - timedelta(days=delivered_days_ago) if delivered_days_ago is not None else None,
                estimated_delivery=now + timedelta(days=eta_days) if eta_days is not None else
                (now - timedelta(days=delivered_days_ago) if delivered_days_ago is not None else None),
                carrier="BlueDart" if status in {"shipped", "in_transit", "delivered"} else None,
                tracking_number=f"BD{random.randint(10**8, 10**9 - 1)}" if status in {"shipped", "in_transit", "delivered"} else None)
    db.add(o)
    for p, q in products:
        db.add(m.OrderItem(order_id=oid, product_id=p.product_id, quantity=q, unit_price=p.price))
    db.add(m.Payment(order_id=oid, customer_id=cust, amount=o.total_amount, method="card", status=pay,
                     created_at=o.created_at))
    return o


def seed_data(db: Session) -> None:
    random.seed(7)
    products = []
    for name, cat, price, stock, final, warranty in PRODUCTS:
        p = m.Product(name=name, category=cat, price=price, stock=stock, final_sale=final, warranty_months=warranty)
        db.add(p)
        products.append(p)
    for cid, name, email in CUSTOMERS:
        db.add(m.Customer(customer_id=cid, name=name, email=email, password_hash=hash_password(DEMO_PASSWORD),
                          created_at=datetime.now(timezone.utc) - timedelta(days=400)))
    for name, email, role in STAFF:
        db.add(m.Agent(name=name, email=email, password_hash=hash_password(DEMO_PASSWORD), role=role))
    db.flush()
    P = {p.name.split()[0]: p for p in products}  # short lookup: "Zenbook", "Nova", ...

    # Rahul (CUST1024): the main demo customer – one order in every interesting state.
    _order(db, "ORD1001", "CUST1024", "delivered", [(P["SoundPeak"], 1)], days_ago=30, delivered_days_ago=25)
    _order(db, "ORD1002", "CUST1024", "in_transit", [(P["Zenbook"], 1)], days_ago=3, eta_days=2)
    _order(db, "ORD1003", "CUST1024", "processing", [(P["TrailRunner"], 1), (P["Cotton"], 1)], days_ago=1, eta_days=5)
    _order(db, "ORD1004", "CUST1024", "delivered", [(P["USB-C"], 2)], days_ago=10, delivered_days_ago=5)
    _order(db, "ORD1005", "CUST1024", "delivered", [(P["Classic"], 1)], days_ago=24, delivered_days_ago=20)
    db.add(m.RefundRequest(order_id="ORD1001", customer_id="CUST1024", amount=129.00, reason="Returned: poor fit",
                           status="approved", created_at=datetime.now(timezone.utc) - timedelta(days=3),
                           expected_completion=datetime.now(timezone.utc) + timedelta(days=4)))
    # Priya (CUST1025)
    _order(db, "ORD2001", "CUST1025", "pending", [(P["Nova"], 1)], days_ago=0, eta_days=6)
    _order(db, "ORD2002", "CUST1025", "delivered", [(P["ErgoDesk"], 1)], days_ago=40, delivered_days_ago=35)
    # Alex (CUST1026)
    _order(db, "ORD3001", "CUST1026", "shipped", [(P["SmartFit"], 1)], days_ago=2, eta_days=3)
    db.commit()


def seed_analytics_history(db: Session, days: int = 21) -> None:
    """Synthetic past conversations so the admin dashboard has trends to show."""
    rng = random.Random(42)
    intents = ["order_tracking"] * 30 + ["policy_question"] * 18 + ["return_request"] * 12 + ["refund_status"] * 10 \
        + ["cancel_order"] * 8 + ["payment_issue"] * 6 + ["damaged_product"] * 5 + ["product_info"] * 7 \
        + ["human_request"] * 4
    escalating = {"payment_issue": "payment", "damaged_product": "damaged_product", "human_request": "human_request"}
    now = datetime.now(timezone.utc)
    customers = [c[0] for c in CUSTOMERS]
    for d in range(days, 0, -1):
        day = now - timedelta(days=d)
        for _ in range(rng.randint(6, 14) + (days - d) // 3):  # slowly growing volume
            intent = rng.choice(intents)
            esc = intent in escalating or rng.random() < 0.05
            ts = day.replace(hour=rng.randint(8, 21), minute=rng.randint(0, 59))
            conv = m.Conversation(customer_id=rng.choice(customers), primary_intent=intent, escalated=esc,
                                  status="resolved", created_at=ts, updated_at=ts, context={},
                                  rating=rng.choices([5, 4, 3, 2, 1], [50, 30, 10, 6, 4])[0] if rng.random() < .6 else None)
            db.add(conv)
            db.flush()
            db.add(m.Message(conversation_id=conv.conversation_id, sender="customer", message="(historical)",
                             intent=intent, timestamp=ts, meta={}))
            db.add(m.Message(conversation_id=conv.conversation_id, sender="ai", message="(historical)",
                             intent=intent, timestamp=ts + timedelta(seconds=2), meta={"engine": "historical"},
                             latency_ms=rng.uniform(600, 3200)))
            if esc:
                db.add(m.SupportTicket(customer_id=conv.customer_id, conversation_id=conv.conversation_id,
                                       priority={"payment": "high"}.get(escalating.get(intent, ""), "medium"),
                                       status="resolved", category=escalating.get(intent, "unresolved"),
                                       subject=f"Historical {intent.replace('_', ' ')} case", description="(historical)",
                                       created_at=ts, updated_at=ts))
    db.commit()


def index_knowledge_base(db: Session) -> None:
    ensure_model(attempts=2, timeout=60)  # usually already baked into the Docker image
    kb = get_kb()
    for filename, title, n in ingest_directory(kb, get_settings().knowledge_dir):
        doc = db.query(m.KnowledgeDocument).filter_by(filename=filename).one_or_none()
        if doc is None:
            db.add(m.KnowledgeDocument(title=title, filename=filename, chunk_count=n))
        else:
            doc.title, doc.chunk_count = title, n
    db.commit()


def main(reset: bool = False) -> None:
    if reset:
        Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        if db.query(m.Customer).count() == 0:
            seed_data(db)
            seed_analytics_history(db)
            print("Seeded demo customers, orders and 3 weeks of analytics history.")
        index_knowledge_base(db)
        print(f"Knowledge base: {get_kb().count()} chunks indexed.")
    print(f"Demo logins (password '{DEMO_PASSWORD}'): rahul@example.com (customer), "
          "agent@shopease.com (agent), admin@shopease.com (admin)")


if __name__ == "__main__":
    main(reset="--reset" in sys.argv)
