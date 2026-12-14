# SupportIQ – Intelligent AI Customer Support Agent

An AI customer-support agent for **ShopEase**, a fictional e-commerce store. It understands customer
questions and answers policy questions from company documents (RAG). It looks up orders and takes
actions through backend tools, asks for confirmation before anything irreversible, and hands
difficult cases to human agents. It also tracks analytics and has an evaluation suite.

![Customer chat](docs/screenshots/3-chat-escalated.png)

| Interface | URL | Who |
|---|---|---|
| Customer chat | `/chat` | customers |
| Human agent inbox | `/agent` | support agents, admins |
| Admin analytics + knowledge base | `/admin` | admins |

**Demo accounts** (password `password123`): `rahul@example.com` (customer), `agent@shopease.com` (agent), `admin@shopease.com` (admin).

## Tech stack

React + Tailwind + Recharts · Python + FastAPI · PostgreSQL (SQLAlchemy) · ChromaDB + BM25 hybrid search ·
LangGraph workflow · Claude API (tool calling) with an offline rule-based fallback engine · pytest · Docker Compose.

## Quick start with Docker (easiest)

```bash
docker compose up --build
```

Open http://localhost:8080. The backend seeds demo data and indexes the knowledge base on first start.

The build downloads a free embedding model (~80 MB) with up to 5 attempts and keeps it inside the image.
If that download fails (slow or blocked network), the app still starts and uses keyword-only search,
and you'll see `knowledge base is using keyword-only (BM25) search` in the log. To retry, rebuild without
the cache: `docker compose build --no-cache backend`, then `docker compose up`.
To use Claude instead of the offline engine, set `LLM_PROVIDER=claude` and `ANTHROPIC_API_KEY=...` in your shell (or in a `.env` file next to `docker-compose.yml`) first.

## Local development (Windows)

You need Python 3.11+, Node.js 20+ and PostgreSQL 16 (from postgresql.org; remember the password you set for the `postgres` user).

**1. Create the database** (in *SQL Shell (psql)*, logged in as `postgres`):

```sql
CREATE USER supportiq WITH PASSWORD 'supportiq' CREATEDB;
CREATE DATABASE supportiq OWNER supportiq;
```

**2. Backend** (PowerShell, inside `backend`):

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
python -m app.seed
uvicorn app.main:app --reload
```

If PowerShell refuses to run `Activate.ps1`, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once.
API docs: http://localhost:8000/docs

**3. Frontend** (a second terminal, inside `frontend`):

```powershell
npm install
npm run dev
```

Open http://localhost:5173.

On macOS/Linux, use `source .venv/bin/activate` and `cp` instead of `copy`.

## Using Claude as the AI engine

The app runs out of the box with the **offline engine** (deterministic rules + the same tools), so no API key is needed to try it.
To switch to Claude, edit `backend/.env`:

```
LLM_PROVIDER=claude
ANTHROPIC_API_KEY=your-key-from-console.anthropic.com
```

Then restart the backend. If the Claude API can't be reached, the app automatically falls back to the offline engine.

## Tests and evaluation

```bash
cd backend
python -m pytest -q            # 29 unit, integration and graph-route tests (uses SQLite, no Postgres needed)
python -m eval.run_eval        # 68-case evaluation -> eval/results/latest.md
python -m app.ai.graph         # print the LangGraph workflow as a Mermaid diagram
```

Latest offline-engine results: 68/68 cases. Intent accuracy, tool selection, escalation precision and recall, groundedness and answer correctness are all 100%; retrieval Recall@3 is 1.00. The dataset was written together with the rules, so treat these as regression numbers, not as real-world accuracy.

## Project structure

```
supportiq/
├── backend/
│   ├── app/
│   │   ├── main.py            FastAPI app, CORS, request logging
│   │   ├── config.py          settings from environment / .env
│   │   ├── database.py        SQLAlchemy engine + sessions
│   │   ├── models.py          13 tables (customers, orders, tickets, messages, ...)
│   │   ├── schemas.py         request validation (Pydantic)
│   │   ├── security.py        bcrypt, JWT, role-based access control
│   │   ├── seed.py            synthetic demo data + knowledge-base indexing
│   │   ├── api/               auth, chat, orders, tickets, analytics, knowledge
│   │   ├── ai/
│   │   │   ├── graph.py       LangGraph workflow: nodes + conditional edges
│   │   │   ├── agent.py       entry points + shared helpers (cancellation, summaries)
│   │   │   ├── llm_agent.py   Claude tool-calling loop
│   │   │   ├── offline_agent.py  rule-based engine using the same tools
│   │   │   ├── tools.py       12 backend tools with validation + authorisation
│   │   │   ├── rag.py         chunking, embeddings, ChromaDB + BM25 hybrid search
│   │   │   ├── intent.py      intent classifier, injection detection, escalation rules
│   │   │   └── prompts.py     system prompt
│   │   └── knowledge_base/    7 ShopEase policy documents
│   ├── eval/                  dataset.jsonl + run_eval.py
│   └── tests/
├── frontend/src/
│   ├── pages/                 Login, CustomerChat, AgentDashboard, AdminDashboard
│   ├── components/  hooks/  services/
├── docs/BUILD_GUIDE.md        step-by-step explanation of how and why everything was built
└── docker-compose.yml
```

See **[docs/BUILD_GUIDE.md](docs/BUILD_GUIDE.md)** for the full walkthrough.
