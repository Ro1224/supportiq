"""Module 3 (admin side): upload and manage company documents for RAG."""
import re

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models as m
from ..ai.rag import get_kb
from ..database import get_db
from ..security import CurrentUser, admin_only, staff_only

router = APIRouter(prefix="/knowledge", tags=["knowledge"])
MAX_BYTES = 5 * 1024 * 1024
ALLOWED = (".pdf", ".md", ".txt")


@router.get("")
def list_documents(user: CurrentUser = Depends(staff_only), db: Session = Depends(get_db)):
    docs = db.scalars(select(m.KnowledgeDocument).order_by(m.KnowledgeDocument.title)).all()
    return [{"document_id": d.document_id, "title": d.title, "filename": d.filename, "chunks": d.chunk_count,
             "uploaded_at": d.uploaded_at} for d in docs]


@router.post("/upload", status_code=201)
async def upload(file: UploadFile = File(...), user: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    name = re.sub(r"[^A-Za-z0-9._-]", "_", file.filename or "")  # sanitise the filename
    if not name.lower().endswith(ALLOWED):
        raise HTTPException(400, f"Only {', '.join(ALLOWED)} files are supported")
    data = await file.read()
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "File too large (max 5 MB)")
    try:
        title, chunks = get_kb().add_document(name, data)
    except ValueError as e:
        raise HTTPException(400, str(e))
    doc = db.scalar(select(m.KnowledgeDocument).where(m.KnowledgeDocument.filename == name))
    if doc is None:
        doc = m.KnowledgeDocument(title=title, filename=name, chunk_count=chunks)
        db.add(doc)
    else:
        doc.title, doc.chunk_count = title, chunks
    db.commit()
    return {"document_id": doc.document_id, "title": title, "filename": name, "chunks": chunks}


@router.delete("/{document_id}")
def delete(document_id: int, user: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    doc = db.get(m.KnowledgeDocument, document_id)
    if doc is None:
        raise HTTPException(404, "Document not found")
    get_kb().remove_document(doc.filename)
    db.delete(doc)
    db.commit()
    return {"ok": True}


@router.get("/search")
def search(q: str, user: CurrentUser = Depends(staff_only)):
    """Debug endpoint to inspect what the retriever returns for a query."""
    kb = get_kb()
    results = kb.search(q, k=5)
    return {"relevant": kb.is_relevant(results),
            "results": [{**r.citation(), "score": round(r.score, 4),
                         "distance": None if r.distance is None else round(r.distance, 3), "text": r.chunk.text}
                        for r in results]}
