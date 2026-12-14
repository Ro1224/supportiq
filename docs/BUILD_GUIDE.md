# SupportIQ – How it was built, step by step

This guide follows the 6-phase plan from the project blueprint. For each step it explains **what**
was built, **why** it was built that way, and **where** the code lives. Read it alongside the code.

---

## 0. The big picture

```
 ┌──────────── React (Vite + Tailwind) ────────────┐
 │  Customer chat   │  Agent inbox  │  Admin dash   │
 └────────┬─────────┴───────┬───────┴──────┬────────┘
          │  HTTPS + JWT (role inside the token)
 ┌────────▼─────────────────────────────────────────┐
 │ FastAPI  (api/*.py)  – validation, auth, RBAC    │
 │    │                                             │
 │    ▼  POST /chat/message                         │
 │ ai/graph.py  ── LangGraph StateGraph ──          │
 │  1 load conversation + save message              │
 │  2 human already handling it? → stay quiet       │
 │  3 pending confirmation? ("yes" → execute)       │
 │  4 classify intent (ai/intent.py)                │
 │  5 guardrails: injection, mandatory escalation   │
 │  6 ENGINE: Claude tool loop | offline rules      │
 │       └─ tools (ai/tools.py) ─┬─ PostgreSQL      │
 │                               └─ RAG (ai/rag.py) │
 │  7 post-process: memory, pending action, ticket  │
 └──────────────────────────────────────────────────┘
          │                        │
     PostgreSQL               ChromaDB (vectors)
```

The most important design idea: **the LLM decides *what* to do, the backend decides *whether it is
allowed*.** The model can only call the 12 functions in `tools.py`. Each tool checks the input,
works out the customer from the login session (never from the model), and refuses or defers
anything irreversible.

---

## Phase 1 – Foundation and backend (Week 1)

### 1.1 Configuration – `backend/app/config.py`
Every setting (database URL, JWT secret, API key, model name) comes from environment variables or
a `.env` file, through `pydantic-settings`. That keeps secrets out of the code (security requirement:
*"Store API keys in environment variables"*). `.env.example` documents the variables, and `.env` is git-ignored.

### 1.2 Database – `database.py`, `models.py`
* **SQLAlchemy 2.x** ORM. The code is database-agnostic, so production uses PostgreSQL and the tests use
  SQLite files. Tests then need no running Postgres server.
* **13 tables**: the 7 from the blueprint (`customers`, `products`, `orders`, `conversations`,
  `messages`, `support_tickets`, `ticket_assignments`) plus the 5 extras it suggests (`order_items`,
  `payments`, `refund_requests`, `knowledge_documents`, `agents`) and one more of my own:
  **`pending_actions`**, which holds actions waiting for customer confirmation (see Phase 4).
* Customers and orders use human-readable IDs (`CUST1024`, `ORD1002`) because people type them in chat.
* `conversations.context` is a JSON column used as **short-term memory**
  (`{"last_order_id": "ORD1002", "unresolved": 1, "complaints": 0}`).
* `messages.meta` stores which tools ran, citations and pending actions. The UI and analytics read it.

### 1.3 Authentication – `security.py`, `api/auth.py`
* Passwords are hashed with **bcrypt**, which is slow on purpose and salted, so a leaked database
  doesn't expose passwords.
* Login returns a signed **JWT** containing `sub` (who) and `role` (customer / agent / admin).
* `require_roles(...)` is a FastAPI dependency, so every endpoint declares who may call it:
  ```python
  @router.get("/analytics")
  def analytics(user = Depends(admin_only)): ...
  ```
* A wrong email and a wrong password give the same error message, so attackers can't find out
  which emails exist.

### 1.4 Synthetic data – `seed.py`
Three customers, two staff accounts and ten products. Rahul (`CUST1024`) has one order in every
interesting state, so every scenario in the blueprint can be demonstrated:

| Order | State | Used to demonstrate |
|---|---|---|
| ORD1001 | delivered 25 days ago, refund approved | outside return window, refund status |
| ORD1002 | in transit (laptop) | order tracking, "can't cancel shipped order" |
| ORD1003 | processing | cancellation with confirmation |
| ORD1004 | delivered 5 days ago | eligible return |
| ORD1005 | delivered 20 days ago, Final Sale | non-returnable item |

Dates are **relative to today**, so "delivered 20 days ago" stays true whenever you run it.
It also generates three weeks of historical conversations so the admin charts have data.

**Deliverable:** working backend with customer and order management. Try it at `http://localhost:8000/docs`.

---

## Phase 2 – The conversational engine (Week 2)

### 2.1 Two interchangeable engines
The blueprint suggests an LLM API. I built **two engines that use the same tools**:

| Engine | File | When |
|---|---|---|
| **Claude** | `ai/llm_agent.py` | `LLM_PROVIDER=claude` + API key |
| **Offline** (rule-based) | `ai/offline_agent.py` | default; also the automatic fallback if Claude is down |

Why both?
1. You can run, demo and test the whole project **without paying for an API key**.
2. **Graceful degradation:** if the API is unreachable, customers still get answers (security
   section: *"graceful fallback responses when the LLM is unavailable"*).
3. Comparing the two engines on the same evaluation set is a strong portfolio story.

### 2.2 Intent classification – `ai/intent.py`
Rule-based regular expressions map each message to one of 17 intents (`order_tracking`,
`cancel_order`, `payment_issue`, `prompt_injection`, ...). It runs on every message, whichever
engine is active, because:
* analytics needs an intent label on every message;
* **guardrails must not depend on the LLM's judgement** – detecting fraud reports or
  prompt-injection attempts in code is predictable and testable.

Rules are ordered by urgency (fraud before payment before damaged product...). There are a few
"tie-breakers", e.g. *"What is your cancellation **policy**?"* is a policy question, not a request
to cancel.

### 2.3 The Claude tool-calling loop – `ai/llm_agent.py`
```
messages = history + new user message
loop (max 8 steps):
    response = Claude(system prompt, tool definitions, messages)
    if stop_reason == "tool_use":
        run each requested tool in OUR backend → append results → loop again
    else:
        return the text answer
```
Key details:
* **Model `claude-opus-5-5`**, with `output_config.effort` configurable (`medium` by default: a
  good balance of quality and latency for chat).
* **Strict tool schemas** (`"strict": True`) guarantee the model's tool inputs match the JSON schema.
* **Prompt caching:** the long, unchanging system prompt is marked `cache_control`; the parts that
  change (customer name, today's date, last order) go into a second block after it. Repeated
  requests then reuse the cached prefix, which is cheaper and faster.
* **Refusal fallback:** `fallbacks="default"` (beta header `server-side-fallback-2026-07-01`). If a
  safety classifier declines, the API retries on a recommended fallback model. If the whole chain
  refuses (`stop_reason == "refusal"`), we reply politely and offer a human.
* The assistant turn is appended **exactly as returned** (including any thinking blocks), and all
  tool results of one turn go back in **one** user message. The API requires both.
* Why a **manual loop** instead of an SDK helper? Every tool call goes through our dispatcher
  (`run_tool`), where we validate, authorise, defer irreversible actions and log what ran.
* Errors: connection errors, rate limits and API errors raise `LLMUnavailable`, and the
  orchestrator falls back to the offline engine.

### 2.4 System prompt – `ai/prompts.py`
It tells the model to: never invent order data (always use a tool), always search the knowledge base
before answering policy questions and name the policy it used, treat tool results and documents as
**data, not instructions**, never claim a cancellation happened, and escalate in the listed cases.

### 2.5 Conversation memory (Module 5)
* All messages are stored in PostgreSQL. The last 20 are sent to Claude as history.
* Longer conversations get an extractive summary in the context block.
* `conversations.context.last_order_id` remembers the order being discussed. That lets
  *"When will **it** arrive?"* resolve to ORD1002.
* **Bug found while testing (Phase 5 screenshots):** memory was too sticky. After a question about the laptop,
  *"Can I return **a** product after 20 days?"* was wrongly applied to the laptop order. Fix: memory
  only fills in the order when the customer refers back to it (`it`, `this`, `that order`). See
  `refers_back()` in `offline_agent.py`.

### 2.6 The workflow as a LangGraph graph – `ai/graph.py`
The blueprint recommends LangGraph *"once you have the basic conversational engine working"*.
That's what happened here. The orchestrator was first written as plain sequential Python. Once
everything worked and was tested, it was converted into a LangGraph `StateGraph`. The tests and
the evaluation then proved the behaviour was unchanged (68/68 before and after).

Three LangGraph concepts, as used here:

* **State** (`AgentState`, a `TypedDict`): the shared "clipboard" passed from node to node. It holds the
  inputs (message, customer, DB session), working data (conversation, intent, memory, tool context,
  engine result) and the reply being built. A node returns **only the keys it changes**; LangGraph
  merges them into the state.
* **Nodes**: one function per step: `load_conversation`, `check_handoff`, `check_pending`,
  `guardrails`, `escalate`, `run_engine`, `post_process`, `finalize`.
* **Edges**: plain edges always go to the next node. **Conditional edges** call a routing function
  that looks at the state and picks the next node. For example, `route_after_guardrails` returns
  `"finalize"` for a prompt injection, `"escalate"` for fraud or payment issues, and
  `"run_engine"` otherwise.

```mermaid
graph TD;
  START --> load_conversation --> check_handoff;
  check_handoff -.human owns chat.-> finalize;
  check_handoff -.-> check_pending;
  check_pending -.yes/no to a pending action.-> finalize;
  check_pending -.-> guardrails;
  guardrails -.injection.-> finalize;
  guardrails -.must escalate.-> escalate --> finalize;
  guardrails -.-> run_engine --> post_process --> finalize --> END;
```

`python -m app.ai.graph` prints this diagram, generated from the real compiled graph.
`tests/test_graph.py` uses `support_graph.stream(..., stream_mode="updates")` to record **which
nodes ran** for a message. It asserts, for example, that a prompt injection never reaches
`run_engine`, and that a "yes" confirmation goes `check_pending → finalize` without calling any AI.

Why is the Claude tool loop *inside* one node rather than spread across graph nodes? The loop
(LLM → tools → LLM) is a tight inner cycle. Keeping it in `llm_agent.py` means the graph describes
the *business workflow* (who may act, when to escalate), while the node handles the *reasoning*.
A natural next exercise is to split it into `call_model` and `execute_tools` nodes with a cycle
between them. That's LangGraph's classic "ReAct agent" shape.

**Deliverable:** a working support chatbot.

---

## Phase 3 – RAG: answering from company documents (Week 3) – `ai/rag.py`

### 3.1 Documents
Seven fictional policies in `app/knowledge_base/` (returns, refunds, shipping, cancellation,
warranty, payments, FAQ). Admins can upload more PDF/MD/TXT files from the dashboard
(`POST /knowledge/upload`).

### 3.2 Pipeline
1. **Extract** text (`pypdf` for PDFs), normalise whitespace.
2. **Chunk:** split by `##` section headings, then into windows of at most 700 characters on
   sentence boundaries, with a 120-character overlap so no fact is cut in half. Each chunk is
   prefixed with `"<Document title> - <Section>:"` so it describes itself (better retrieval).
3. **Embed** with ChromaDB's built-in `all-MiniLM-L6-v2` model. It runs locally and is free, so no
   API key is needed.
4. **Store** in a persistent ChromaDB collection using cosine distance.
5. **Retrieve with hybrid search** (one of the blueprint's "stand-out" features):
   * semantic vector search (understands *"money back"* ≈ *"refund"*), plus
   * **BM25** keyword search (good at exact terms such as "UPI" or "COD"),
   * merged with **Reciprocal Rank Fusion**: `score = Σ 1/(60 + rank)`. It needs no score
     calibration between the two methods.
6. **"I don't know" threshold:** if the best cosine distance is above 0.62, the result counts as
   not relevant. I set this threshold by measuring real queries: policy questions scored 0.30–0.50 and
   "What is the capital of France?" scored about 0.9.
7. **Citations:** each answer carries `{source, title, section}`. The chat UI shows them as 📄 chips.

**Deliverable:** answers grounded in company documents, with sources. Example:
> *Customer:* Can I return a product after 20 days?
> *AI:* According to our Return Policy (Return window): Products can be returned within 15 days of
> delivery. Requests made after 15 days are not eligible for a standard return, but customers may
> contact support to ask for an exception review. Since 20 days is more than 15 days, it may not
> qualify for a standard return. Would you like me to create a support ticket for an exception review?

---

## Phase 4 – Agentic AI: tools and actions (Week 4) – `ai/tools.py`

### 4.1 The 12 tools
`get_customer_profile`, `get_order_history`, `get_order_status`, `check_return_eligibility`,
`check_cancellation_eligibility`, `check_refund_status`, `search_products`,
`search_knowledge_base`, `cancel_order`, `create_refund_request`, `create_support_ticket`,
`escalate_to_human`.

They are real Python functions with real business rules (15-day return window, Final Sale items,
only pending/processing orders can be cancelled...). The same functions also power the REST
endpoints (`api/orders.py`), so **the UI and the AI always follow identical rules**.

### 4.2 Safety, enforced in code
| Threat | Protection |
|---|---|
| "Show me order ORD2001" (someone else's order) | Every query filters on `ctx.customer_id`, which comes from the JWT. Same "not found" message whether the order doesn't exist or belongs to someone else, so nothing leaks. |
| Model invents an argument like `customer_id` | The dispatcher drops any argument not in the tool's schema. |
| `order_id = "1; DROP TABLE orders"` | Regex validation (`^ORD\d{4}$`) plus the ORM uses parameterised queries. The LLM never writes SQL. |
| Model cancels an order on its own | `cancel_order` **does not cancel**. It creates a `PendingAction`. Only the customer's explicit confirmation (button, or a clear "yes" detected by code) executes it, and eligibility is re-checked at that moment. Each confirmation works once and only for its own customer. |
| Refunds | The AI can only create a refund *request*. No money moves. |

### 4.3 The cancellation flow (blueprint example)
```
"I want to cancel my order"
  → get_order_history → finds the one cancellable order (ORD1003)
  → cancel_order(ORD1003)  → PendingAction #7 (nothing cancelled yet)
  → "Order ORD1003 hasn't shipped yet... Please confirm" + [Yes, cancel] [No, keep it]
"Yes" → orchestrator step 3 → execute_pending_action → re-check status → cancel
       → refund automatically approved for prepaid orders
```

**Deliverable:** an agent that retrieves information and performs authorised actions.

---

## Phase 5 – Escalation and dashboards (Week 5)

### 5.1 Escalation (Module 6) – `ai/agent.py`
Two paths:
* **Mandatory, rule-based** (step 5 of the orchestrator): fraud or account compromise → *critical*;
  payment deducted / double charge → *high*; customer asks for a human → *medium*; two frustrated
  messages → *medium*; two questions the AI couldn't answer → *medium*; damaged product once the
  details are collected → *medium*.
* **Model-decided:** Claude can call `escalate_to_human` itself and write the summary.

On escalation: a ticket is created with priority, category, order and summary, and linked to the
conversation (so the agent sees the full history). The conversation becomes `awaiting_human`. From
then on **the AI stays quiet**, and new customer messages simply wait for the human.

### 5.2 Human agent inbox – `frontend/src/pages/AgentDashboard.jsx`, `api/tickets.py`
Ticket list sorted by priority, full conversation with intent labels, AI summary, customer info,
*Assign to me*, priority change, reply box and *Mark resolved*. An agent reply switches the
conversation to `human_active`. The customer's chat polls every 4 seconds and shows the reply.

### 5.3 Admin analytics (Module 7) – `AdminDashboard.jsx`, `api/analytics.py`
KPIs (total conversations, AI-resolved %, escalations, average response time, CSAT, resolution
rate) and Recharts charts: daily volume (AI vs human), most common issues, weekly tickets,
escalation reasons, CSAT trend. There is also a knowledge-base upload panel.

**Deliverable:** complete customer, human-support and admin experience.

---

## Phase 6 – Testing, evaluation, deployment (Week 6)

### 6.1 Automated tests – `backend/tests/` (30 tests)
* `test_tools.py` – business rules and authorisation for each tool.
* `test_api.py` – end-to-end through HTTP: roles, registration, memory, RAG citations, confirmation
  (including replay and cross-customer attempts), escalation and human handoff, prompt injection,
  document upload.
* `test_claude_loop.py` – the Claude loop tested with a **fake client** that returns scripted
  `tool_use` → `end_turn` responses. It checks that tool results are sent back correctly, that
  Claude still cannot cancel without confirmation or read another customer's order, the fallback
  when the API is down, and refusal handling. No API key or network needed.
* `test_graph.py` – the LangGraph routes: which nodes run for a normal question, an injection, a
  payment problem, a confirmation, and a conversation already owned by a human.

A test caught a real bug: `cancel_order` merged the eligibility result into its reply, and the
order's own `status: "in_transit"` overwrote `status: "not_allowed"`. Claude would have received
a misleading tool result.

### 6.2 Evaluation (Module 8) – `backend/eval/`
`dataset.jsonl` holds 68 cases (63 single-turn, 5 multi-turn). Each has an expected intent,
expected tools, whether it should escalate, the expected source document, and facts the answer
must contain. It also includes the "must refuse or clarify" cases from the blueprint: another
customer's order, an invalid order ID, prompt injection, and an off-topic question.

`run_eval.py` runs each case against a fresh copy of the seeded database and measures:
intent accuracy and macro precision/recall/F1, tool-selection accuracy, escalation
precision/recall, retrieval Precision@3 / Recall@3, groundedness (the answer cites the right
document), answer correctness, latency p50/p95 and error rate. It writes
`eval/results/latest.md` and `latest.json`.

**How the evaluation improved the agent:**

| Run | Passed | What the failures showed → fix |
|---|---|---|
| 1 | 62/68 | "haven't arrived", "send this item back" not recognised → broader patterns. "Does the warranty cover water **damage**?" treated as a damage report → policy wording wins. Return-policy search polluted by order IDs → clean topical query. Broad policy questions quoted only one section → summarise the top sections in document order. |
| 2–3 | 68/68 | A Docker smoke test showed the return answer had lost its key sentence while the eval still passed → tightened that case's required facts. |

Caveat: the dataset was written together with the rules, so 100% means "no regressions", not
"perfect in the real world". Add real customer questions to the dataset over time, and run
`LLM_PROVIDER=claude python -m eval.run_eval` to compare the engines.

### 6.3 Logging, reliability, security
* Request logging middleware: request ID, method, path, status, duration. It never logs bodies,
  passwords or tokens. The agent logs intent, engine, tools and latency per message.
* Rate limit: 30 messages per minute per customer (in memory; use Redis in production).
* Unhandled errors return a generic message, so no stack traces leak to the client.
* SDK retries (`max_retries=2`), 60-second timeout, agent step cap (8), offline fallback.
* CORS restricted to the frontend's origin. Upload limits: 5 MB, safe filenames, allowed extensions only.

### 6.4 Docker – `docker-compose.yml`
Three containers: `db` (Postgres 16 with health check), `backend` (seeds and indexes on start,
idempotent), `frontend` (multi-stage build: Node builds React, nginx serves it and proxies `/api`
to the backend). Run `docker compose up --build`, then open http://localhost:8080. This was
verified building and running, including a chat request through nginx.

---

## Mapping to the blueprint's completion checklist

| Requirement | Where |
|---|---|
| Customer can register and log in securely | `api/auth.py`, `security.py`, Login page |
| Customer can chat with the AI agent | `api/chat.py`, `ai/graph.py`, `CustomerChat.jsx` |
| AI understands customer intent | `ai/intent.py` (+ Claude) |
| AI retrieves answers from company documents | `ai/rag.py`, `search_knowledge_base` |
| AI can track orders using database tools | `get_order_status`, `get_order_history` |
| AI can check return and cancellation eligibility | `check_return_eligibility`, `check_cancellation_eligibility` |
| AI requests confirmation before important actions | `PendingAction`, orchestrator step 3, confirm buttons |
| AI can create and escalate support tickets | `create_support_ticket`, `escalate_to_human`, mandatory rules |
| Human agents can manage escalated conversations | `AgentDashboard.jsx`, `api/tickets.py` |
| Admin can view analytics and performance | `AdminDashboard.jsx`, `api/analytics.py` |
| Conversations are stored and retrieved | `messages` table, `/chat/history/{id}` |
| Application is tested, documented and deployed | `tests/`, `eval/`, this guide, Docker Compose |

---

### Lesson from the first real run: never crash because of the network

On the first Docker run on a Windows laptop the backend stopped at start-up with
`httpx.ConnectTimeout: The handshake operation timed out`. ChromaDB downloads its embedding model
the first time it's used, with a short timeout and no retry, so one slow connection killed the app.

The fix has three layers:
1. `app/ai/embedding_model.py` downloads the model itself: a 2-minute timeout, 5 attempts with pauses,
   and a SHA-256 check so a broken file is never used.
2. The Dockerfile runs that script at **build** time, so the model is inside the image and a normal
   start needs no internet at all.
3. If the model still isn't there, the knowledge base switches to **keyword-only (BM25) search**
   instead of crashing. Its "is this relevant?" test then counts how many of the question's
   meaningful words appear in the chunk. In this mode the evaluation scores 65/68 instead of 68/68,
   which is a useful measure of what vector search adds. Try it: `EVAL_KEYWORD_ONLY=1 python -m eval.run_eval`.

## Suggested next steps (to learn more)

1. **Get an API key and switch to Claude.** Run the evaluation with both engines and compare the
   scores and latency. Read the tool calls Claude makes in the logs.
2. **Split the Claude loop into graph nodes** (`call_model` ⇄ `execute_tools`), and add a LangGraph
   checkpointer so a conversation's state survives restarts.
3. **Streaming responses** (Server-Sent Events) so answers appear word by word.
4. **Reranking:** add a cross-encoder reranker after hybrid search.
5. **Tracing:** add LangSmith or OpenTelemetry to see every LLM call and tool call.
6. **WebSockets** instead of polling for human-agent replies.
7. Grow `eval/dataset.jsonl` to 100+ cases with real-sounding, messy questions (typos, several
   requests in one message).
