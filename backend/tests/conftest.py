"""Test setup: a fresh SQLite database + in-memory knowledge base per test session.

The app code is database-agnostic (SQLAlchemy), so tests don't need PostgreSQL running.
"""
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["DATABASE_URL"] = "sqlite:///" + str(ROOT / "data" / "test.db")
os.environ["LLM_PROVIDER"] = "offline"
os.environ["RATE_LIMIT_PER_MINUTE"] = "1000"

from app.ai import rag  # noqa: E402
from app.database import Base, SessionLocal, engine  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def kb():
    k = rag.KnowledgeBase(None)  # in-memory Chroma
    rag.ingest_directory(k, str(ROOT / "app" / "knowledge_base"))
    rag.set_kb(k)
    return k


@pytest.fixture()
def db():
    """Brand-new tables + seed data for every test, so tests never affect each other."""
    from app.seed import seed_data
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    session = SessionLocal()
    seed_data(session)
    yield session
    session.close()


@pytest.fixture()
def client(db):
    from fastapi.testclient import TestClient
    from app.main import app
    return TestClient(app)


def login(client, email, staff=False):
    r = client.post(f"/auth/{'staff/' if staff else ''}login", json={"email": email, "password": "password123"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}
