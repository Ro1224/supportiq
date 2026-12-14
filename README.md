# SupportIQ – AI Customer Support Agent

**An AI support agent for a fictional online store (ShopEase) that answers questions from company
policy documents, looks up and acts on real orders, asks before doing anything irreversible, and
hands difficult cases to a human — with dashboards for support staff and managers.**

Built with **FastAPI · React · PostgreSQL · ChromaDB (RAG) · LangGraph · Docker**.

![Customer chat: the agent answers, cites its source, and escalates a damaged-product report](docs/screenshots/3-chat-escalated.png)

<!-- Demo video: replace this line with  [▶ Watch the 4-minute demo](https://youtu.be/YOUR-VIDEO-ID) -->

## What it does

| | |
|---|---|
| 💬 **Answers from documents (RAG)** | Policy questions ("Can I return a product after 20 days?") are answered from 7 policy documents, with the source shown under the reply. If nothing relevant is found, it says so instead of guessing. |
| 📦 **Looks up and acts on orders** | 12 backend tools: order status, delivery dates, refund status, returns, cancellations. Each tool checks that the order belongs to the logged-in customer. |
| ✅ **Asks before acting** | Cancelling an order shows a **Confirm / Keep order** button; nothing changes until the customer clicks it. |
| 🧠 **Remembers the conversation** | "When will **it** arrive?" refers back to the order discussed earlier. |
| 🙋 **Hands over to humans** | Fraud, payment problems, damaged items, repeated frustration or "talk to a person" create a prioritised ticket with an automatic summary. The AI stops replying once an agent takes over. |
| 🛡️ **Guardrails** | Prompt-injection attempts are refused before they reach the AI; rate limiting; role-based access (customer / agent / admin). |
| 📊 **Dashboards** | Agent inbox with full chat history and replies; admin analytics (resolution rate, escalations, intents, satisfaction) and document upload. |
| 🧪 **Measured** | 30 automated tests plus a 68-conversation evaluation that scores intent detection, tool choice, escalation, retrieval and answer accuracy. |

<table>
<tr>
<td><img src="docs/screenshots/2-chat-cancel-confirm.png" alt="Cancellation needs confirmation"><br><sub>Cancellation waits for confirmation</sub></td>
<td><img src="docs/screenshots/4-agent-inbox.png" alt="Human agent inbox"><br><sub>Human agent inbox</sub></td>
<td><img src="docs/screenshots/5-admin-dashboard.png" alt="Admin analytics"><br><sub>Admin analytics</sub></td>
</tr>
</table>

## How it works

```mermaid
flowchart LR
    UI[React app<br/>chat · agent inbox · admin] -->|REST + JWT| API[FastAPI]
    API --> G[LangGraph workflow]
    G --> E{AI engine}
    E -->|tool calls| T[12 backend tools]
    E -->|search| R[Hybrid search<br/>ChromaDB vectors + BM25]
    T --> DB[(PostgreSQL)]
    R --> K[Policy documents]
    G -->|escalation| TK[Support tickets] --> DB
```

Every message goes through a **LangGraph** workflow. The safety decisions are plain code; only the
`run_engine` step uses AI:

```mermaid
flowchart TD
    S([message]) --> L[load_conversation] --> H{check_handoff}
    H -->|human agent owns the chat| F[finalize]
    H --> P{check_pending}
    P -->|yes / no to a pending action| F
    P --> GR{guardrails}
    GR -->|prompt injection| F
    GR -->|fraud, payment, ask for a human| ES[escalate] --> F
    GR --> RE[run_engine<br/>Claude or offline rules] --> PP[post_process] --> F
    F --> X([reply])
```

**Two interchangeable AI engines** share the same tools and safety rules:
- **Offline engine** (default): intent rules plus the tools. No API key or cost, and it gives
  repeatable results for testing.
- **Claude engine**: Claude decides which tools to call, in a tool-use loop. Switch to it with one
  setting (`LLM_PROVIDER=claude`). If the API can't be reached, the app falls back to the offline engine.

**Retrieval details:** documents are split by section heading (max 700 characters, 120 overlap),
embedded with all-MiniLM-L6-v2 (runs locally), and searched with vector + BM25 keyword search
merged by Reciprocal Rank Fusion. A distance threshold decides when the agent should say "I don't
know". If the embedding model can't be downloaded, search falls back to keyword-only instead of
crashing.

## Results

Offline engine on the 68-case evaluation set:

| Metric | Score |
|---|---|
| Cases passed | 68 / 68 |
| Intent accuracy | 100% |
| Tool selection accuracy | 100% |
| Escalation precision / recall | 1.00 / 1.00 |
| Retrieval Recall@3 | 1.00 |
| Answer correctness (required facts present) | 100% |
| Keyword-only fallback mode | 65 / 68 |

These scores are optimistic: the test conversations were written alongside the rules, so they
mainly show that nothing is broken. Messier, real-world questions (typos, two requests in one
message) would score lower, and that is where the Claude engine is meant to help.

**Demo accounts** (password `password123`): `rahul@example.com` (customer), `agent@shopease.com` (agent), `admin@shopease.com` (admin).

## Run it yourself

### Quick start with Docker (easiest)

```bash
docker compose up --build
```

Open http://localhost:8080. The backend seeds demo data and indexes the knowledge base on first start.

The build downloads a free embedding model (~80 MB) with up to 5 attempts and keeps it inside the image.
If that download fails (slow or blocked network), the app still starts and uses keyword-only search,
and you'll see `knowledge base is using keyword-only (BM25) search` in the log. To retry, rebuild without
the cache: `docker compose build --no-cache backend`, then `docker compose up`.

To use Claude instead of the offline engine, set `LLM_PROVIDER=claude` and `ANTHROPIC_API_KEY=...` in your shell (or in a `.env` file next to `docker-compose.yml`) first.

### Local development (Windows)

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

### Using Claude as the AI engine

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
python -m pytest -q            # 30 unit, integration, graph-route and fallback tests (uses SQLite, no Postgres needed)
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
│   │   │   ├── embedding_model.py  downloads the embedding model with retries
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
