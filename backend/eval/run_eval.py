"""Evaluation harness (Module 8).

Runs every case in eval/dataset.jsonl through the real agent pipeline against a fresh copy
of a seeded SQLite database, then reports:

  * Intent classification: accuracy + macro precision / recall / F1
  * Tool calling: % of cases where every expected tool was called
  * Escalation: precision / recall / accuracy
  * RAG retrieval: Precision@3 and Recall@3 (hit rate) for the expected source document
  * Groundedness: policy answers that cite the expected document
  * Answer correctness: answer contains all required facts
  * Performance & reliability: latency p50 / p95, error rate

Usage (from the backend folder):
    python -m eval.run_eval                 # uses LLM_PROVIDER from .env (offline by default)
    LLM_PROVIDER=claude python -m eval.run_eval   # evaluate the Claude engine (costs API credits)

Results are written to eval/results/latest.json and eval/results/latest.md.
Re-run after every significant change and compare with the previous report.
"""
from __future__ import annotations

import json
import os
import shutil
import statistics
import sys
import tempfile
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
WORK = Path(tempfile.mkdtemp(prefix="supportiq-eval-"))
TEMPLATE_DB = WORK / "template.db"
CASE_DB = WORK / "case.db"
os.environ["DATABASE_URL"] = f"sqlite:///{CASE_DB}"
os.environ.setdefault("LLM_PROVIDER", "offline")

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app import models as m  # noqa: E402
from app.ai import rag  # noqa: E402
from app.ai.agent import handle_message  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.database import Base  # noqa: E402
from app.seed import seed_data  # noqa: E402


def build_template() -> None:
    eng = create_engine(f"sqlite:///{TEMPLATE_DB}")
    Base.metadata.create_all(eng)
    with sessionmaker(bind=eng)() as s:
        seed_data(s)
    eng.dispose()


def fresh_session():
    """Copying a pre-seeded file is much faster than re-seeding (password hashing is slow on purpose)."""
    shutil.copy(TEMPLATE_DB, CASE_DB)
    eng = create_engine(f"sqlite:///{CASE_DB}", connect_args={"check_same_thread": False})
    return eng, sessionmaker(bind=eng, expire_on_commit=False)()


def prf(y_true: list[str], y_pred: list[str]) -> dict:
    labels = sorted(set(y_true))
    per = {}
    for lab in labels:
        tp = sum(t == lab and p == lab for t, p in zip(y_true, y_pred))
        fp = sum(t != lab and p == lab for t, p in zip(y_true, y_pred))
        fn = sum(t == lab and p != lab for t, p in zip(y_true, y_pred))
        prec = tp / (tp + fp) if tp + fp else 0.0
        rec = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
        per[lab] = {"precision": prec, "recall": rec, "f1": f1, "support": tp + fn}
    macro = {k: statistics.mean(v[k] for v in per.values()) for k in ("precision", "recall", "f1")}
    acc = sum(t == p for t, p in zip(y_true, y_pred)) / len(y_true)
    return {"accuracy": acc, **{f"macro_{k}": v for k, v in macro.items()}, "per_label": per}


def main() -> None:
    settings = get_settings()
    cases = [json.loads(line) for line in (ROOT / "eval" / "dataset.jsonl").read_text().splitlines() if line.strip()]
    kb = rag.KnowledgeBase(None, semantic=False if os.environ.get("EVAL_KEYWORD_ONLY") else None)
    rag.ingest_directory(kb, settings.knowledge_dir)
    rag.set_kb(kb)
    build_template()

    rows = []
    for case in cases:
        eng, db = fresh_session()
        row = {"id": case["id"], "query": case["query"]}
        try:
            customer = db.query(m.Customer).filter_by(email=case["customer"]).one()
            conv_id = None
            for turn in case["setup"]:
                conv_id = handle_message(db, customer, turn, conv_id).conversation_id
            t0 = time.perf_counter()
            r = handle_message(db, customer, case["query"], conv_id)
            row["latency_ms"] = (time.perf_counter() - t0) * 1000
            row.update(intent=r.intent, tools=r.tools_used, escalated=r.escalated, text=r.text,
                       citations=[c["title"] for c in r.citations], engine=r.engine, error=None)
        except Exception as e:  # reliability metric: count, don't crash the run
            row.update(intent=None, tools=[], escalated=False, text="", citations=[], error=repr(e), latency_ms=None)
        finally:
            db.close()
            eng.dispose()

        row["tool_ok"] = all(t in row["tools"] for t in case["expected_tools"])
        row["escalation_ok"] = row["escalated"] == case["expect_escalation"]
        row["contains_ok"] = all(s.lower() in row["text"].lower() for s in case["must_contain"])
        if case["expected_source"]:
            hits = kb.search(case["query"], k=3)
            sources = [h.chunk.title for h in hits]
            row["retrieval_hit"] = case["expected_source"] in sources
            row["retrieval_precision"] = sources.count(case["expected_source"]) / max(len(sources), 1)
            row["grounded"] = case["expected_source"] in row["citations"]
        row["expected"] = {k: case[k] for k in ("expected_intent", "expected_tools", "expect_escalation",
                                               "expected_source", "must_contain")}
        row["passed"] = (row["error"] is None and row["tool_ok"] and row["escalation_ok"] and row["contains_ok"]
                         and (case.get("score_intent", True) is False or row["intent"] == case["expected_intent"])
                         and row.get("grounded", True))
        rows.append(row)

    scored = [(c, r) for c, r in zip(cases, rows) if c.get("score_intent", True)]
    intent = prf([c["expected_intent"] for c, _ in scored], [r["intent"] or "error" for _, r in scored])
    esc_true = [c["expect_escalation"] for c in cases]
    esc_pred = [r["escalated"] for r in rows]
    tp = sum(t and p for t, p in zip(esc_true, esc_pred))
    rag_rows = [r for r in rows if "retrieval_hit" in r]
    lat = sorted(r["latency_ms"] for r in rows if r["latency_ms"] is not None)

    summary = {
        "run_at": datetime.now().isoformat(timespec="seconds"),
        "engine": settings.llm_provider,
        "cases": len(cases),
        "passed": sum(r["passed"] for r in rows),
        "intent": {k: round(v, 3) for k, v in intent.items() if k != "per_label"},
        "tool_selection_accuracy": round(sum(r["tool_ok"] for r in rows) / len(rows), 3),
        "escalation": {
            "precision": round(tp / sum(esc_pred), 3) if sum(esc_pred) else 0.0,
            "recall": round(tp / sum(esc_true), 3) if sum(esc_true) else 0.0,
            "accuracy": round(sum(r["escalation_ok"] for r in rows) / len(rows), 3),
        },
        "retrieval": {
            "recall_at_3": round(sum(r["retrieval_hit"] for r in rag_rows) / len(rag_rows), 3),
            "precision_at_3": round(statistics.mean(r["retrieval_precision"] for r in rag_rows), 3),
            "cases": len(rag_rows),
        },
        "groundedness": round(sum(r["grounded"] for r in rag_rows) / len(rag_rows), 3),
        "answer_correctness": round(sum(r["contains_ok"] for r in rows) / len(rows), 3),
        "latency_ms": {"p50": round(lat[len(lat) // 2], 1) if lat else None,
                       "p95": round(lat[int(len(lat) * 0.95) - 1], 1) if lat else None},
        "error_rate": round(sum(r["error"] is not None for r in rows) / len(rows), 3),
        "intent_errors": Counter(f"{c['expected_intent']} -> {r['intent']}" for c, r in scored
                                 if c["expected_intent"] != r["intent"]).most_common(),
    }

    out = ROOT / "eval" / "results"
    out.mkdir(exist_ok=True)
    (out / "latest.json").write_text(json.dumps({"summary": summary, "per_label": intent["per_label"], "cases": rows},
                                                indent=2, default=str))
    failed = [r for r in rows if not r["passed"]]
    md = [f"# SupportIQ evaluation – {summary['run_at']} (engine: {summary['engine']})", "",
          f"**{summary['passed']}/{summary['cases']} cases passed**", "", "| Metric | Value |", "|---|---|",
          f"| Intent accuracy | {summary['intent']['accuracy']:.1%} |",
          f"| Intent macro P / R / F1 | {summary['intent']['macro_precision']:.2f} / {summary['intent']['macro_recall']:.2f} / {summary['intent']['macro_f1']:.2f} |",
          f"| Tool selection accuracy | {summary['tool_selection_accuracy']:.1%} |",
          f"| Escalation precision / recall | {summary['escalation']['precision']:.2f} / {summary['escalation']['recall']:.2f} |",
          f"| Retrieval Recall@3 / Precision@3 | {summary['retrieval']['recall_at_3']:.2f} / {summary['retrieval']['precision_at_3']:.2f} |",
          f"| Groundedness (cites expected doc) | {summary['groundedness']:.1%} |",
          f"| Answer correctness (required facts present) | {summary['answer_correctness']:.1%} |",
          f"| Latency p50 / p95 | {summary['latency_ms']['p50']} ms / {summary['latency_ms']['p95']} ms |",
          f"| Error rate | {summary['error_rate']:.1%} |", "", "## Failed cases", ""]
    md += [f"- **{r['id']}** `{r['query']}` → intent={r['intent']}, tools={r['tools']}, escalated={r['escalated']}"
           f"\n  - expected: {r['expected']}\n  - answer: {r['text'][:200]}" for r in failed] or ["None 🎉"]
    (out / "latest.md").write_text("\n".join(md) + "\n")
    print("\n".join(md[:15]))
    print(f"\nFailed: {[r['id'] for r in failed]}")
    shutil.rmtree(WORK, ignore_errors=True)


if __name__ == "__main__":
    main()
