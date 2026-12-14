"""Knowledge base & Retrieval-Augmented Generation (Module 3).

Pipeline:
    document (PDF / Markdown / TXT)
      -> text extraction + cleaning
      -> chunking (split by section headings, then by size with overlap)
      -> embeddings (ChromaDB's built-in all-MiniLM-L6-v2 model, runs locally, free)
      -> stored in a ChromaDB collection
    question
      -> hybrid retrieval: semantic vector search + BM25 keyword search
      -> fused with Reciprocal Rank Fusion
      -> top-k chunks returned with their source (for citations)
"""
from __future__ import annotations

import io
import logging
import re
import threading
from dataclasses import dataclass
from pathlib import Path

import chromadb
import numpy as np
from chromadb.api.types import Documents, EmbeddingFunction, Embeddings
from pypdf import PdfReader
from rank_bm25 import BM25Okapi

from ..config import get_settings
from .embedding_model import model_present

log = logging.getLogger(__name__)

COLLECTION = "shopease_knowledge"
MAX_CHUNK_CHARS = 700
OVERLAP_CHARS = 120
# Cosine distance above which we consider the best match "not relevant enough".
RELEVANCE_DISTANCE = 0.62
# Keyword-only mode: share of the question's meaningful words that may be missing from the best chunk.
KEYWORD_RELEVANCE = 0.7


@dataclass
class Chunk:
    id: str
    text: str
    source: str  # filename
    title: str  # document title
    section: str  # section heading


@dataclass
class RetrievedChunk:
    chunk: Chunk
    score: float  # fused score (higher = better)
    distance: float | None  # cosine distance from vector search (lower = better)

    def citation(self) -> dict:
        return {"source": self.chunk.source, "title": self.chunk.title, "section": self.chunk.section}


# ---------------------------------------------------------------- extraction & chunking
def extract_text(filename: str, data: bytes) -> str:
    if filename.lower().endswith(".pdf"):
        reader = PdfReader(io.BytesIO(data))
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
    else:
        text = data.decode("utf-8", errors="ignore")
    text = text.replace("\r\n", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _split_long(text: str) -> list[str]:
    """Split text into windows of at most MAX_CHUNK_CHARS, on sentence boundaries, with overlap."""
    if len(text) <= MAX_CHUNK_CHARS:
        return [text]
    sentences = re.split(r"(?<=[.!?])\s+", text)
    pieces, current = [], ""
    for s in sentences:
        if current and len(current) + len(s) + 1 > MAX_CHUNK_CHARS:
            pieces.append(current.strip())
            current = current[-OVERLAP_CHARS:] + " " + s  # overlap keeps context across the cut
        else:
            current = f"{current} {s}" if current else s
    if current.strip():
        pieces.append(current.strip())
    return pieces


def chunk_document(filename: str, text: str) -> tuple[str, list[Chunk]]:
    """Split a document into chunks. Markdown headings become section names."""
    lines = text.split("\n")
    title = Path(filename).stem.replace("_", " ").title()
    if lines and lines[0].startswith("# "):
        title = lines[0][2:].strip()
        lines = lines[1:]

    sections: list[tuple[str, str]] = []
    heading, buf = "General", []
    for line in lines:
        if line.startswith("## "):
            if "".join(buf).strip():
                sections.append((heading, "\n".join(buf).strip()))
            heading, buf = line[3:].strip(), []
        else:
            buf.append(line)
    if "".join(buf).strip():
        sections.append((heading, "\n".join(buf).strip()))

    chunks: list[Chunk] = []
    stem = Path(filename).stem
    for s_idx, (sec, body) in enumerate(sections):
        for p_idx, piece in enumerate(_split_long(body)):
            # The title + section are prepended so each chunk is self-describing for retrieval.
            chunks.append(Chunk(id=f"{stem}-{s_idx}-{p_idx}", text=f"{title} - {sec}: {piece}",
                                source=filename, title=title, section=sec))
    return title, chunks


def _tokenize(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


_STOPWORDS = set("""a an the is are was were be been do does did can could will would should i me my you your we
our it its this that these those of to in on for with at by from and or not no what when where how why which who
if about any have has had get there their them they he she his her so as than then just please hi hello""".split())


def _stem(word: str) -> str:
    """Very small stemmer so 'refunds'/'refunded'/'refund' count as the same word."""
    for suffix in ("ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return word[: -len(suffix)]
    return word


class _NoVectors(EmbeddingFunction[Documents]):
    """Placeholder used when the embedding model is unavailable: Chroma still stores the
    chunks (so every process sees them), but only keyword search is used."""

    def __init__(self) -> None:
        pass

    def __call__(self, input: Documents) -> Embeddings:
        return [np.ones(1, dtype=np.float32) for _ in input]

    @staticmethod
    def name() -> str:
        return "supportiq_no_vectors"

    def get_config(self) -> dict:
        return {}

    @staticmethod
    def build_from_config(config: dict) -> "_NoVectors":
        return _NoVectors()


# ---------------------------------------------------------------- the store
class KnowledgeBase:
    def __init__(self, persist_dir: str | None = None, semantic: bool | None = None):
        """semantic=None: use vector search if the embedding model is on disk.
        (Downloading is done up front by the Dockerfile / app.seed, never during a request.)"""
        if persist_dir:
            self.client = chromadb.PersistentClient(path=persist_dir)
        else:
            self.client = chromadb.EphemeralClient()
        self.semantic = model_present() if semantic is None else semantic
        if self.semantic:
            self.collection = self.client.get_or_create_collection(COLLECTION, metadata={"hnsw:space": "cosine"})
        else:
            log.warning("Embedding model unavailable: knowledge base is using keyword-only (BM25) search.")
            self.collection = self.client.get_or_create_collection(
                COLLECTION + "_keyword_only", embedding_function=_NoVectors())
        self._lock = threading.Lock()
        self._bm25: BM25Okapi | None = None
        self._bm25_chunks: list[Chunk] = []
        self._rebuild_bm25()

    # -- ingestion
    def add_document(self, filename: str, data: bytes) -> tuple[str, int]:
        text = extract_text(filename, data)
        if not text:
            raise ValueError("No text could be extracted from the document")
        title, chunks = chunk_document(filename, text)
        with self._lock:
            self.collection.delete(where={"source": filename})  # re-upload replaces old version
            self.collection.add(
                ids=[c.id for c in chunks],
                documents=[c.text for c in chunks],
                metadatas=[{"source": c.source, "title": c.title, "section": c.section} for c in chunks],
            )
            self._rebuild_bm25()
        log.info("Indexed %s: %d chunks", filename, len(chunks))
        return title, len(chunks)

    def remove_document(self, filename: str) -> None:
        with self._lock:
            self.collection.delete(where={"source": filename})
            self._rebuild_bm25()

    def count(self) -> int:
        return self.collection.count()

    def _rebuild_bm25(self) -> None:
        data = self.collection.get(include=["documents", "metadatas"])
        self._bm25_chunks = [
            Chunk(id=i, text=d, source=m["source"], title=m["title"], section=m["section"])
            for i, d, m in zip(data["ids"], data["documents"], data["metadatas"])
        ]
        corpus = [_tokenize(c.text) for c in self._bm25_chunks]
        self._bm25 = BM25Okapi(corpus) if corpus else None

    # -- retrieval
    def search(self, query: str, k: int = 3) -> list[RetrievedChunk]:
        """Hybrid search: vector + BM25, combined with Reciprocal Rank Fusion (RRF)."""
        n = self.count()
        if n == 0 or not query.strip():
            return []
        pool = min(10, n)

        vector_ranked: list[tuple[Chunk, float]] = []
        if self.semantic:
            vec = self.collection.query(query_texts=[query], n_results=pool)
            vector_ranked = [
                (Chunk(id=i, text=d, source=m["source"], title=m["title"], section=m["section"]), dist)
                for i, d, m, dist in zip(vec["ids"][0], vec["documents"][0], vec["metadatas"][0],
                                         vec["distances"][0])
            ]
        distances = {c.id: dist for c, dist in vector_ranked}

        bm25_ranked: list[Chunk] = []
        if self._bm25 is not None:
            scores = self._bm25.get_scores(_tokenize(query))
            order = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)[:pool]
            bm25_ranked = [self._bm25_chunks[i] for i in order if scores[i] > 0]

        # RRF: score = sum over rankers of 1 / (60 + rank). Robust and needs no score calibration.
        fused: dict[str, float] = {}
        by_id: dict[str, Chunk] = {}
        for rank, (c, _) in enumerate(vector_ranked):
            fused[c.id] = fused.get(c.id, 0) + 1 / (60 + rank)
            by_id[c.id] = c
        for rank, c in enumerate(bm25_ranked):
            fused[c.id] = fused.get(c.id, 0) + 1 / (60 + rank)
            by_id.setdefault(c.id, c)

        best = sorted(fused, key=fused.get, reverse=True)[:k]
        if not self.semantic:
            # No vector distance available: use a stand-in "distance" = share of the question's
            # meaningful words that are missing from the chunk (0 = all present, 1 = none).
            words = {_stem(w) for w in _tokenize(query) if w not in _STOPWORDS}
            for i in best:
                found = {_stem(w) for w in _tokenize(by_id[i].text)}
                distances[i] = 1 - len(words & found) / len(words) if words else 1.0
        return [RetrievedChunk(by_id[i], fused[i], distances.get(i)) for i in best]

    def is_relevant(self, results: list[RetrievedChunk]) -> bool:
        """Is the best semantic match close enough to trust? Used to say "I don't know"."""
        dists = [r.distance for r in results if r.distance is not None]
        limit = RELEVANCE_DISTANCE if self.semantic else KEYWORD_RELEVANCE
        return bool(dists) and min(dists) <= limit


# ---------------------------------------------------------------- singleton
_kb: KnowledgeBase | None = None
_kb_lock = threading.Lock()


def get_kb() -> KnowledgeBase:
    global _kb
    with _kb_lock:
        if _kb is None:
            _kb = KnowledgeBase(get_settings().chroma_dir)
        return _kb


def set_kb(kb: KnowledgeBase) -> None:
    """Used by tests to inject an in-memory knowledge base."""
    global _kb
    _kb = kb


def ingest_directory(kb: KnowledgeBase, directory: str) -> list[tuple[str, str, int]]:
    out = []
    for path in sorted(Path(directory).glob("*")):
        if path.suffix.lower() in {".md", ".txt", ".pdf"}:
            title, n = kb.add_document(path.name, path.read_bytes())
            out.append((path.name, title, n))
    return out
