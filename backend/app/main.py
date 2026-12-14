"""FastAPI application entry point.

Run (from the backend folder):  uvicorn app.main:app --reload
Interactive API docs:            http://localhost:8000/docs
"""
import logging
import time
import uuid

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .api import analytics, auth, chat, knowledge, orders, tickets
from .config import get_settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("supportiq")
settings = get_settings()

app = FastAPI(title="SupportIQ API", version="1.0.0",
              description="AI customer support agent for the fictional ShopEase store.")
app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in settings.cors_origins.split(",")],
                   allow_credentials=True, allow_methods=["*"], allow_headers=["*"])


@app.middleware("http")
async def request_logging(request: Request, call_next):
    """Logs method, path, status and duration – never bodies, passwords or tokens."""
    rid = uuid.uuid4().hex[:8]
    start = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        log.exception("rid=%s unhandled error on %s %s", rid, request.method, request.url.path)
        return JSONResponse({"detail": "Something went wrong on our side. Please try again."}, status_code=500)
    log.info("rid=%s %s %s -> %s (%.0f ms)", rid, request.method, request.url.path, response.status_code,
             (time.perf_counter() - start) * 1000)
    response.headers["X-Request-ID"] = rid
    return response


for r in (auth.router, chat.router, orders.router, tickets.router, analytics.router, knowledge.router):
    app.include_router(r)


@app.get("/health")
def health():
    return {"status": "ok", "llm_provider": settings.llm_provider}
