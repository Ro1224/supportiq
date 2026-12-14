"""The knowledge base must keep working (keyword search) when the embedding model is unavailable."""
from app.ai import rag
from app.config import get_settings


def test_keyword_only_mode_answers_and_refuses():
    kb = rag.KnowledgeBase(None, semantic=False)
    rag.ingest_directory(kb, get_settings().knowledge_dir)
    hits = kb.search("Do you ship internationally?")
    assert kb.is_relevant(hits) and "shipping" in hits[0].chunk.source
    assert not kb.is_relevant(kb.search("What is the capital of France?"))
