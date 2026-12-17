# Sentinel: Project Guide and Interview Prep

This guide explains the Sentinel multi-agent customer support system end to end, based on reading the code in this repository. Where the README and the code disagree, this guide follows the code and says so. File paths are relative to the repo root (`support-agent/`).

## Table of contents

1. [Project summary](#1-project-summary)
2. [Architecture overview](#2-architecture-overview)
3. [End-to-end walkthrough of one ticket](#3-end-to-end-walkthrough-of-one-ticket)
4. [Deep dives](#4-deep-dives)
5. [How to run it locally](#5-how-to-run-it-locally)
6. [Design decisions, trade-offs and honest limitations](#6-design-decisions-trade-offs-and-honest-limitations)
7. [What the hardening pass fixed](#7-what-the-hardening-pass-fixed)
8. [Interview Q&A](#8-interview-qa)
9. [Cheat sheet and glossary](#9-cheat-sheet-and-glossary)

---

## 1. Project summary

### 30-second pitch

Sentinel is a customer support system built from cooperating LLM agents. A customer submits a ticket. A LangGraph pipeline classifies it, retrieves knowledge-base passages with hybrid search (pgvector plus Postgres full-text), drafts a reply, has a critic check the draft, and revises it up to twice. A rule-based router then decides whether the reply can be auto-sent or must go to a human reviewer. Refund and legal tickets always go to a human. A regex guardrail blocks any draft that commits to a dollar amount. Every step is logged to Postgres for audit and evaluation.

### 2-minute pitch

The problem: support teams want automation, but an AI that promises a refund or gives a wrong policy answer is costly. So the design goal was "automate the easy tickets, make it hard for the AI to do something harmful, and keep a human in the loop for the rest."

The system has five parts. A Next.js UI lets customers submit tickets and lets human agents review a queue. A FastAPI service handles auth (JWT, bcrypt, three roles) and returns `202 Accepted` when a ticket is created, then runs the agent pipeline in a background task. The pipeline is a LangGraph state graph with six nodes: intake, retriever, responder, critic, reviser, escalation router. The retriever calls a small MCP server (`search_kb`), which runs hybrid retrieval over Postgres with pgvector: cosine similarity and full-text search fused by Reciprocal Rank Fusion. After the graph finishes, the service writes the AI message, and either creates an escalation or marks the ticket resolved, again through MCP tools.

Safety does not rely on prompts alone. The router escalates on five independent conditions: category is refund or legal, the critic never passed, confidence is under 0.6, no KB content was found, or the regex guardrail finds a dollar figure next to refund wording. Humans can approve, edit or reject, and the decision is stored in `human_reviews`.

Honest status: it is a portfolio project. It runs locally against Postgres. The eval metrics were produced with a deterministic mock LLM, so they test the plumbing and routing logic, not real model quality. It has no automated test suite, no migrations, and is not deployed.

---

## 2. Architecture overview

```mermaid
flowchart LR
    subgraph Browser
        UI["Next.js 16 UI<br/>port 3000"]
    end
    subgraph Backend
        API["FastAPI API<br/>port 8000"]
        GRAPH["LangGraph pipeline<br/>runs in API process"]
        MCP["MCP server FastMCP<br/>127.0.0.1:8100"]
    end
    subgraph Data
        PG[("Postgres 16 + pgvector<br/>port 5432")]
    end
    LLM["LLM provider<br/>Anthropic / OpenAI / Mock"]
    EVAL["Eval harness<br/>eval/*.py"]

    UI -->|"REST + JWT"| API
    API -->|"BackgroundTasks"| GRAPH
    API -->|"SQLAlchemy"| PG
    GRAPH -->|"search_kb, post_ticket_message,<br/>create_escalation, update_ticket_status"| MCP
    MCP -->|"SQLAlchemy + hybrid_search"| PG
    GRAPH -->|"checkpoints, agent_runs"| PG
    GRAPH -->|"LangChain structured output"| LLM
    EVAL -->|"calls run_ticket_through_graph"| GRAPH
    EVAL -->|"writes eval_results"| PG
```

| Component | Location | Role |
|---|---|---|
| Next.js UI | `apps/web` | Login/register, submit ticket, ticket thread with polling, reviewer queue |
| FastAPI API | `apps/api` | Auth, tickets, escalation review, starts background pipeline |
| Agent pipeline | `agent_graph/` | LangGraph graph, nodes, LLM clients, guardrail, MCP client, service wrapper |
| MCP server | `mcp_server/server.py` | Six tools over streamable HTTP, backed by direct DB access |
| Postgres + pgvector | `infra/docker-compose.yml` (db service) | App data, KB vectors, full-text index column, LangGraph checkpoints |
| RAG pipeline | `rag/` | Chunking, embeddings, ingest, hybrid search (and an unused reranker) |
| Eval harness | `eval/` | Classification/escalation metrics, override-rate proxy, RAGAS, HTML dashboard |

Important detail: the agent graph does not run in a separate worker. It runs inside the API process (a FastAPI background task). Only the MCP server is a separate process.

---

## 3. End-to-end walkthrough of one ticket

```mermaid
sequenceDiagram
    autonumber
    participant U as Customer UI
    participant A as FastAPI
    participant G as LangGraph (in API process)
    participant M as MCP server
    participant D as Postgres
    participant R as Human reviewer UI

    U->>A: POST /tickets (JWT)
    A->>D: insert ticket + user message
    A-->>U: 202 Accepted (ticket, status open)
    A->>G: background task run_ticket_background
    G->>D: status = processing
    G->>G: intake (classify)
    G->>M: search_kb (hybrid search)
    M->>D: pgvector + full-text + RRF
    M-->>G: top 4 chunks
    G->>G: responder drafts
    loop critic fails and revision_count < 2
        G->>G: critic then reviser
    end
    G->>G: critic, then escalation_router
    G->>D: agent_runs row per node
    G->>M: post_ticket_message (ai_agent, meta)
    alt requires_human_review
        G->>M: create_escalation (status pending_review)
    else auto-send
        G->>M: update_ticket_status resolved
    end
    loop every 2 seconds while open or processing
        U->>A: GET /tickets/{id}
    end
    R->>A: GET /escalations/queue
    R->>A: POST /escalations/{id}/review (approve, edit, reject)
    A->>D: human_reviews row, ticket resolved or rejected, human message
```

Step by step:

1. **Submit.** `POST /tickets` (`apps/api/routers/tickets.py`) inserts a `Ticket` (status `open`) and the customer's first `Message`, commits, then calls `background_tasks.add_task(run_ticket_background, ticket_id)` and returns `202` with the ticket.
2. **Background run.** `run_ticket_background` (`agent_graph/service.py`) opens its own DB session, because the request session is closed by then. It sets the ticket to `processing` and `graph_thread_id` to the ticket id.
3. **Graph.** The service opens one persistent MCP session and a `PostgresSaver` checkpointer, compiles the graph, and streams it with `stream_mode="updates"`. Each node update becomes an `agent_runs` row with node name, iteration, confidence and approximate latency.
4. **Nodes.**
   - `intake`: LLM classifies category, urgency, sentiment.
   - `retriever`: builds the query `subject + "\n\n" + body`, calls MCP `search_kb` with `top_k=4`.
   - `responder`: drafts `response_text`, `confidence`, `sources_cited`, `mentions_refund_or_compensation`.
   - `critic`: returns `passed`, `feedback`. If it fails and `revision_count < 2`, `reviser` rewrites and control returns to `critic`.
   - `escalation_router`: pure Python rules, no LLM.
5. **Post-run actions.** The service copies category/urgency/sentiment onto the ticket, then calls MCP `post_ticket_message` (with meta for the UI chips), and either `create_escalation` (sets `pending_review`) or `update_ticket_status` to `resolved`.
6. **Polling.** `apps/web/app/tickets/[id]/page.tsx` polls `GET /tickets/{id}` every 2 seconds while status is `open` or `processing`.
7. **Human review.** A `human_agent` or `admin` loads `GET /escalations/queue`, selects an item and posts `approve`, `edit` (needs `final_response`) or `reject`. The API writes a `HumanReview`, sets the escalation to `resolved`, sets the ticket to `resolved` or `rejected`, and adds a `human_agent` message for approve/edit.

---

## 4. Deep dives

### 4.1 LangGraph state and conditional routing

`agent_graph/state.py` defines `GraphState` as a `TypedDict(total=False)` with fields such as `category`, `retrieved_chunks`, `draft_response`, `confidence`, `critic_passed`, `critic_feedback`, `revision_count`, `requires_human_review`, `escalation_reason`. Nodes return partial dicts that LangGraph merges into the state.

`agent_graph/graph.py` wires the edges:

```mermaid
flowchart TD
    S([start]) --> I[intake]
    I --> RT[retriever]
    RT --> RS[responder]
    RS --> C[critic]
    C -->|"passed"| ER[escalation_router]
    C -->|"failed and revision_count >= 2"| ER
    C -->|"failed and revision_count < 2"| RV[reviser]
    RV --> C
    ER --> E([end])
```

The only conditional edge is after the critic: `_route_after_critic` returns `"settle"` (go to the router) if `critic_passed` is true or `revision_count >= MAX_REVISIONS` (2), otherwise `"revise"`. The reviser increments `revision_count`. So the longest path is responder, critic, reviser, critic, reviser, critic (two revisions, three critic calls).

### 4.2 Checkpointer

`agent_graph/checkpointer.py` wraps `PostgresSaver.from_conn_string`. It converts the SQLAlchemy URL (`postgresql+psycopg://`) to a plain psycopg URL. `scripts/init_db.py` calls `saver.setup()` to create the checkpoint tables. The thread id is the ticket id, so every graph step is stored in Postgres.

Honest note: checkpoints are written but nothing in the code resumes from them. If the process dies mid-run, the ticket is not re-driven. The checkpointer currently gives you state history for debugging, and a foundation for resume, not a working recovery feature.

### 4.3 Critic and reviser loop

Both are LLM calls using structured output (`CriticEvaluation`: `passed`, `factual_grounding_score` 0 to 1, `policy_compliant`, `tone_appropriate`, `feedback`). The reviser receives the previous draft and the critic feedback. The loop is capped at `MAX_REVISIONS = 2` so cost and latency are bounded. If the critic never passes, the router adds `critic_did_not_pass_after_max_revisions` and the ticket escalates. The loop therefore fails safe: failing to converge means a human sees it.

### 4.4 Escalation rules

`agent_graph/nodes/escalation_router.py` collects reasons; any reason means `requires_human_review = True`, and reasons are joined with `"; "` into `escalation_reason`.

| Rule | Code |
|---|---|
| Category is `refund` or `legal` | `HARD_ESCALATE_CATEGORIES = {"refund", "legal"}` |
| Critic did not pass | `not state.get("critic_passed", False)` |
| Low confidence | `confidence < CONFIDENCE_THRESHOLD` (0.6) |
| No KB match | `not state.get("retrieved_chunks")` |
| Guardrail hit | `contains_unauthorized_refund_commitment(draft)` |

The UI turns these reason tokens into chips (`apps/web/components/EscalationReasonChips.tsx`).

### 4.5 The deterministic refund guardrail

`agent_graph/guardrails/refund_guardrail.py`:

- `DOLLAR_FIGURE_PATTERN = re.compile(r"\$\s?\d")` matches `$49.99` and `$ 50`.
- `contains_refund_figure(text)`: any dollar figure at all. Used by the mock critic and reviser.
- `contains_unauthorized_refund_commitment(text)`: splits into sentences and returns true if one sentence has a dollar figure and one of `refund`, `credit`, `compensat`, `reimburse`. Used by the router.

Why regex instead of a prompt: an LLM critic is probabilistic and can be wrong or talked around by prompt injection. A regex is deterministic, free, instant, testable, and does not share failure modes with the model. It is a backstop layered on the critic, not a replacement. The README says it was verified to catch a case the critic missed; that run used the mock LLM.

What it misses: written-out amounts ("fifty dollars"), other currency symbols (euro, pound), "50 USD", percentages ("a 50% credit"), non-English text, and commitments without numbers ("we'll give you a full refund"). The last case is covered for refund tickets only because the category rule escalates them anyway.

### 4.6 Hybrid retrieval

`rag/hybrid_search.py`:

1. Embed the query.
2. Semantic candidates: `embedding <=> :embedding` (pgvector cosine distance), `LIMIT candidate_pool` (20), keep only distance `<= MAX_SEMANTIC_DISTANCE` (0.82).
3. Lexical candidates: `ts_rank(content_tsv, websearch_to_tsquery('english', :query))` for rows where `content_tsv @@ websearch_to_tsquery(...)`, `LIMIT 20`, keep rank `>= MIN_LEXICAL_RANK_SCORE` (0.01). The query's whitespace is normalised first.
4. Fuse with Reciprocal Rank Fusion: `score = 1/(60 + semantic_rank) + 1/(60 + lexical_rank)`, with a missing rank contributing 0. `RRF_K = 60`.
5. Sort by RRF score, return `top_k` (the MCP tool passes 4), joined with document title, source path, category.

RRF uses ranks, not raw scores, so cosine distances and `ts_rank` values (different scales) need no normalisation. A chunk found by both retrievers outranks one found by one.

The distance cutoff is what makes "no KB match" possible: if nothing is close enough and no full-text match exists, the result is empty and the router escalates.

**Reranking: it is not wired in.** `rag/rerank.py` defines `LocalOverlapReranker` (Jaccard token overlap), `VoyageReranker`, and `hybrid_search_with_rerank`. Nothing imports or calls them. The MCP `search_kb` tool calls `hybrid_search` directly. So the README's "two-stage reranking" is not true of the running system.

Caveat on lexical search: `websearch_to_tsquery` combines terms with AND. The query is the whole subject plus body, so a long ticket often matches no chunk lexically, and the lexical half contributes nothing. An older copy of the code used an OR join; the current code deliberately switched to the direct `websearch_to_tsquery` call (see section 7). If lexical recall matters, OR-ing terms or using `plainto_tsquery` over extracted keywords would help.

### 4.7 Chunking, embeddings, and the offline fallback

**Chunking** (`rag/chunking.py`): split on blank lines, greedily pack paragraphs up to `MAX_CHUNK_CHARS = 800`, carry the last `OVERLAP_CHARS = 100` characters into the next chunk, and hard-split any chunk over 1.5x the max. The 20 knowledge-base articles in `rag/kb_docs` are 500 to 770 bytes each, so each becomes essentially one chunk. Chunking logic matters little for this data set but would for real articles.

**Embeddings** (`rag/embeddings.py`): `EmbeddingProvider` ABC. `LocalHashEmbedder` is the default: for each lowercase alphanumeric token, SHA-256 the token, use the first 4 bytes mod 768 as the index and a parity bit as the sign, sum, then L2-normalise. It is a signed hashed bag-of-words. It has no semantics (synonyms are unrelated), but is deterministic, offline and free. `VoyageEmbedder` is selected if `VOYAGE_API_KEY` is set, but is not usable as-is (section 6).

`EMBEDDING_DIM = 768` is defined in `apps/api/db/models.py` and fixes the `kb_chunks.embedding` column as `Vector(768)`.

Practical consequence: with default settings, "semantic" search is really a second lexical-overlap signal. The system has never run with real embeddings in this repo.

**Ingest** (`rag/ingest.py`): parses frontmatter (`title`, `category`), deletes all existing KB rows, chunks, embeds, and writes chunks including `content_tsv = to_tsvector('english', piece)`. The `content_tsv` column is a plain column, not a generated one, so ingest must fill it.

### 4.8 LLM provider abstraction

`agent_graph/llm.py`:

- `LLMClient` (ABC) with four methods: `classify`, `draft_response`, `critique`, `revise`.
- `MockLLMClient`: keyword rules for classification, a template draft (it deliberately inserts "$49.99" into refund drafts so the critic/guardrail paths are exercised), and a regex-based critic using `contains_refund_figure`.
- `_ChatModelLLMClient`: shared base for LangChain chat models. It builds four runnables with `llm.with_structured_output(PydanticModel, ...)` so outputs are validated Pydantic objects (`TicketClassification`, `DraftResponse`, `CriticEvaluation`). Prompts live here once, so providers behave the same.
- `AnthropicLLMClient`: `ChatAnthropic(model="claude-sonnet-4-6", temperature=0)`.
- `OpenAILLMClient`: `ChatOpenAI(model=OPENAI_MODEL, temperature=0, api_key=...)` with `method="function_calling"`. OpenAI's strict `json_schema` mode rejects schemas with defaulted fields (`DraftResponse.sources_cited`) and numeric bounds (`ge`/`le`), so non-strict function calling is used; Pydantic still validates the result. The API key is passed explicitly because pydantic-settings reads `.env` but does not export it into `os.environ`.
- `get_llm_client()`: `LLM_PROVIDER` is `auto` (default), `anthropic`, `openai` or `mock`. `auto` picks Anthropic if its key is set, else OpenAI, else mock. Forcing a provider without its key raises `RuntimeError`. An invalid value raises `ValueError`.

Each node calls `get_llm_client()` itself, so a client object is built per node call. This is cheap but wasteful, and in mock mode it prints the "using MockLLMClient" line repeatedly.

### 4.9 Auth

- `apps/api/core/security.py`: passlib `CryptContext(schemes=["bcrypt"])`, JWT via python-jose, HS256 by default. Token payload is `sub` (user id), `role`, `exp` (60 minutes, `ACCESS_TOKEN_EXPIRE_MINUTES`).
- `core/deps.py`: `get_current_user` decodes the token and loads the user from the DB (so the effective role is the DB role, and promoting a user takes effect immediately even with an old token). `require_role(*roles)` returns a dependency that raises 403.
- Roles: `customer`, `human_agent`, `admin`. Customers see only their own tickets. Reviewer endpoints require `human_agent` or `admin`. Registration always creates a customer; promotion is manual SQL.
- Passwords: 8 characters minimum and 72 bytes maximum, validated in the Pydantic schema (`core/schemas.py`) and again in `hash_password`. bcrypt only uses the first 72 bytes, so the limit prevents silent truncation. `bcrypt==4.0.1` is pinned to stay compatible with passlib 1.7.4.
- `core/config.py` raises at import time if `ENVIRONMENT != "local"` and `JWT_SECRET_KEY` is still the default.
- CORS (`main.py`): origins from `CORS_ORIGINS`, explicit methods, only `Authorization` and `Content-Type` headers.
- The frontend stores the token in `localStorage` (`lib/api.ts`, `lib/auth-context.tsx`), which is readable by any XSS. There is no refresh token, no logout revocation and no rate limiting on login.

### 4.10 Data model and audit trail

Tables are defined in `apps/api/db/models.py`:

| Table | Purpose |
|---|---|
| `users` | email (unique), bcrypt hash, role |
| `tickets` | subject, body, category/urgency/sentiment, status enum (`open`, `processing`, `pending_review`, `resolved`, `rejected`), `graph_thread_id` |
| `messages` | thread: sender (`user`, `ai_agent`, `human_agent`, `system`), content, JSON `meta` |
| `agent_runs` | one row per node execution: `node_name`, `iteration`, `input_data`, `output_data`, `confidence`, `latency_ms`, `token_cost_usd` |
| `escalations` | reason, `draft_response`, `draft_confidence`, `sources`, status `pending`/`resolved` |
| `human_reviews` | one per escalation (unique FK), reviewer, action, `final_response`, notes |
| `eval_results` | `run_label`, optional ticket, `metric_name`, `metric_value` |
| `kb_documents`, `kb_chunks` | KB text, `Vector(768)` embedding, `TSVECTOR` column |

The audit trail is `agent_runs` (what each agent produced), `escalations` (why a human was involved and what the AI proposed), and `human_reviews` (who decided what). Together they let you reconstruct a ticket and compute override rates later.

Gaps: `token_cost_usd` is never written anywhere in the code. `agent_runs.input_data` only keeps `subject`, `body`, `category`. There are no indexes beyond primary keys, the unique email, and the unique `human_reviews.escalation_id`. In particular there is no ANN index (no HNSW or IVFFlat) on `kb_chunks.embedding`, and no GIN index on `content_tsv`. Both queries are sequential scans, which is fine for 20 chunks and would not be for 100k.

### 4.11 MCP usage

`mcp_server/server.py` uses `FastMCP` and exposes six tools: `search_kb`, `get_ticket`, `post_ticket_message`, `update_ticket_status`, `create_escalation`, `list_pending_escalations`. It runs with `transport="streamable-http"`, `stateless_http=True`, `host="127.0.0.1"`, `port=8100`.

Actual usage:

- `retriever_node` calls `search_kb`.
- `service.py` calls `post_ticket_message`, then `create_escalation` or `update_ticket_status`.
- `get_ticket` and `list_pending_escalations` are never called. (The API has its own endpoints for the queue.)
- The LLM never sees these tools and never chooses one. The call sequence is hard-coded Python. So MCP is used as a remote-procedure layer, not for LLM tool selection.
- The URL is a constant in `agent_graph/mcp_client.py` (`http://127.0.0.1:8100/mcp`). The server has no authentication.
- `mcp_client.py` has two paths: a one-shot connection per call (`asyncio.run(_call_tool_async(...))`) and a `mcp_session()` context manager that starts a background thread with its own event loop and keeps one MCP session open. `call_mcp_tool` looks up a session by the current thread id and reuses it. `run_ticket_through_graph` wraps the whole run in `mcp_session()`.

### 4.12 Eval harness and metrics

| Script | What it does |
|---|---|
| `eval/run_eval.py` | Runs the 15 tickets in `eval/test_tickets.jsonl` through the graph (synchronously via `run_ticket_through_graph`), compares category and escalation against labels, stores per-ticket and aggregate rows in `eval_results`. Metrics: `category_accuracy`, `escalation_precision`, `escalation_recall`, `avg_latency_ms`. |
| `eval/override_rate.py` | Takes up to 20 recent `resolved` tickets, re-runs the critic on the final draft, and counts how many it would now flag. This is a self-consistency proxy, not a human override rate. |
| `eval/ragas_eval.py` | RAGAS faithfulness, context precision, context recall using an Anthropic judge. Needs `ANTHROPIC_API_KEY` and a separate venv `eval/.venv-ragas`. It uses the AI's own answer as the `reference`, which makes context recall circular. |
| `eval/generate_dashboard.py` | Builds an HTML page of sparklines from `eval_results`. Its default output path is `/mnt/user-data/outputs/eval_dashboard.html`, so on Windows pass an output path argument. |

Latency: the per-node `latency_ms` is measured between successive yields of `graph.stream`, so it approximates each node's time and includes bookkeeping and DB writes. Total latency in `run_eval.py` is the sum of those.

What these prove: with the mock LLM, they show the pipeline runs and the routing rules fire as intended (refund/legal escalate, gibberish escalates, others do not). They do not show anything about the quality of real model answers. Test tickets were written by the same author as the mock's keywords, so accuracy numbers are close to circular.

---

## 5. How to run it locally

From `README.md` and `scripts/init_db.py`. Needs Python 3.12, Node.js, and Docker (only for Postgres). Run all commands from the repo root.

```bash
# 1. Config and database
cp .env.example .env          # Windows: copy .env.example .env  (then set JWT_SECRET_KEY)
docker compose -f infra/docker-compose.yml up -d db

# 2. Python environment
python -m venv .venv && source .venv/bin/activate    # Windows: .\.venv\Scripts\Activate.ps1
pip install -r apps/api/requirements.txt

# 3. One-time setup
python scripts/init_db.py     # pgvector extension, app tables, LangGraph checkpoint tables
python rag/ingest.py          # load the 20 KB docs; re-run when rag/kb_docs changes

# 4. Three terminals (start MCP first)
python mcp_server/server.py                           # MCP tools on :8100
cd apps/api && uvicorn main:app --reload --port 8000  # API on :8000
cd apps/web && npm install && npm run dev             # UI on :3000
```

Then open http://localhost:3000 and register. New users are customers. To see the review queue:

```sql
UPDATE users SET role = 'human_agent' WHERE email = 'you@example.com';
```

Notes:

- `.env` is read from the repo root (resolved relative to `core/config.py`, so the working directory does not matter).
- With no API keys, the system uses `MockLLMClient` and `LocalHashEmbedder`. Set `ANTHROPIC_API_KEY` or `OPENAI_API_KEY`; `LLM_PROVIDER` can force one.
- `ingest.py` must run after `init_db.py`, and with the same embedder you will use at query time. Switching embedders requires re-ingesting.
- The MCP server must be running before you submit a ticket, otherwise the retriever fails and the ticket returns to `open`.
- Do not use `docker compose up` for the full stack (section 6).
- Eval: `python eval/run_eval.py`, `python eval/override_rate.py`, `python eval/generate_dashboard.py <output.html>`. Both need the MCP server and DB running. RAGAS: `eval/.venv-ragas/bin/python3 eval/ragas_eval.py` (needs `ANTHROPIC_API_KEY`).

---

## 6. Design decisions, trade-offs and honest limitations

### Decisions and why

| Decision | Reason | Cost |
|---|---|---|
| LangGraph state machine rather than one big prompt | Explicit steps, bounded loop, per-node audit rows, checkpoints | More moving parts |
| Critic and reviser as separate LLM calls | Separation of drafting and checking | 2 to 6 extra LLM calls per ticket |
| Escalation router is plain Python | Deterministic, testable, free | Rules are coarse (by category and thresholds) |
| Regex refund guardrail | Independent of LLM failure modes | Misses spelled-out amounts and other formats |
| pgvector in Postgres, not a vector DB | One database, one backup, transactional with app data | No ANN index yet; scale ceiling |
| RRF fusion | No score normalisation needed, simple, robust | Ignores score magnitude; `k=60` is untuned |
| Provider ABCs with offline fallbacks | Runs with no keys, easy to swap | Fallbacks can hide that you are not testing real behaviour |
| MCP for retrieval and ticket writes | Standard tool protocol, separable process, shows MCP skill | See below |
| `202` plus background task plus polling | Request returns fast; LLM pipeline takes seconds | In-process, not durable |

### Limitations (verified in code)

- **MCP is a hard-coded RPC layer.** The LLM never picks tools. `get_ticket` and `list_pending_escalations` are unused. The API process already has direct DB access, so MCP is a design choice, not a necessity. The URL is hard-coded to `127.0.0.1:8100`, the server has no authentication, and it binds to localhost only.
- **The full docker-compose stack does not work.** `infra/Dockerfile.api` uses build context `apps/api`, so `agent_graph/` and `rag/` are not in the image (though `main.py` imports them). The MCP server binds `127.0.0.1` inside its container, and the client URL is hard-coded to localhost. Use Docker for the database only.
- **Background tasks are in-process.** FastAPI `BackgroundTasks` run in the API process. A restart loses in-flight work, and there is no concurrency limit or retry. The failure handler in `run_ticket_background` resets the ticket to `open` and re-raises. Since the UI treats `open` as in-flight, a failed ticket would poll forever. A real queue (Celery, RQ, arq) is the production answer.
- **No idempotency.** Nothing stops the pipeline running twice for one ticket or two reviewers racing on one escalation. The reviewer race is partly backstopped by the unique `human_reviews.escalation_id`, which would surface as a 500 rather than a clean error.
- **Eval numbers come from the mock LLM.** They are not evidence of real model quality. RAGAS needs a live Anthropic key and runs in an isolated venv because of a `langchain-core` conflict.
- **No automated tests.** There are no `test_*.py`, `conftest.py`, pytest config or frontend tests in the repo. `eval/` is the only verification harness, and it is an evaluation script, not a regression suite.
- **Escalated drafts are visible to customers.** `service.py` posts the AI draft as an `ai_agent` message before any human reviews it, and the UI shows it in the thread. The `escalation_reason` chips are also rendered in the customer's view. Whether a refused draft should be shown before approval is a product decision worth raising.
- **Voyage embeddings are unusable as-is.** `voyageai` is not in `requirements.txt`, and `voyage-3-lite` returns 512 dimensions while the column is `Vector(768)`. The same applies to the unused Voyage reranker.
- **No migrations.** `alembic` is in `requirements.txt` but there is no Alembic configuration. `scripts/init_db.py` uses `Base.metadata.create_all`, which cannot alter existing tables.
- **Retrieval quality with the offline embedder is weak.** In the end-to-end test, an "uploads keep failing to sync" ticket retrieved `14_storage_limit_exceeded.md` instead of `07_upload_sync_failures.md`. `LocalHashEmbedder` has no semantics, and lexical search rarely matches a whole ticket. The ticket still resolved, which shows the router does not check whether the retrieved article is relevant.
- **Reranker is dead code**, the README's "two-stage reranking" claim is incorrect, and `chunk_id` is read in the retriever with `.get` but `search_kb` does not return it, so it is always empty.
- **Not deployed anywhere.**
- Smaller items: JWT in `localStorage`; no login rate limiting; no PII redaction or toxicity guardrail (the README says so); `token_cost_usd` never filled; checkpoints are not used to resume; `README` text about LangGraph 1.x conflicts with `requirements.txt`, which pins `langgraph==0.2.34` and `langchain==0.3.3`.

### README claims that do not match the code

1. "Two-stage reranking" in the tech stack: implemented in `rag/rerank.py` but never called.
2. "Alembic" listed under Backend: installed but not configured.
3. The RAGAS note and README imply LangGraph 1.x; `requirements.txt` pins `langgraph==0.2.34`.
4. "Every component ... verified against real infrastructure": cannot be confirmed from the repo; there are no tests or logs to show it, and the eval metrics are mock-based, as the README itself admits.

---

## 7. What the hardening pass fixed

Useful interview material: it shows how you found and fixed real defects.

| Fix | Why |
|---|---|
| MCP SDK imports and pin: `FastMCP`, `streamablehttp_client`, `mcp==1.9.3` | Imports did not match the SDK; unpinned version drifted |
| `.env` path resolved relative to `core/config.py` | Settings silently fell back to defaults when started from another directory |
| Escalation sources persisted (`sources` passed to `create_escalation`) | Reviewers could not see which KB docs the draft used |
| Pipeline moved to a background task, `202 Accepted`, UI polling | Request used to block for the whole LLM run |
| MCP session reuse (`mcp_session`) | A fresh event loop and connection per call was slow and fragile |
| Lexical query fix in `hybrid_search` | Query handling was producing poor full-text matching; now uses `websearch_to_tsquery` on the normalised text |
| Fail fast on default JWT secret outside `ENVIRONMENT=local` | Prevents deploying with a known signing key |
| Password length 8 to 72 bytes | bcrypt silently truncates beyond 72 bytes |
| Refund-figure regex unified in `refund_guardrail.py` | Critic/reviser and guardrail could disagree on cases like `$ 50` |
| CORS tightened to explicit origins, methods, headers | Limits which browser origins and headers can call the API |
| AI message `meta` saved (confidence, revision_count, sources_cited, escalation_reason) | UI chips had no data to show |
| Ingest fills `content_tsv` | Column is not generated, so full-text search matched nothing |
| `scripts/init_db.py` | One-shot setup of extension, tables and checkpoint tables |
| OpenAI provider added, `LLM_PROVIDER` switch | Provider choice without code changes |
| Frontend merged from the second copy | Combined the richer UI (chips, polling, queue) with the working backend |

Found only by running the system end to end:

| Fix | Why |
|---|---|
| Removed `from __future__ import annotations` in `mcp_server/server.py` | FastMCP 1.9 calls `issubclass()` on tool annotations; string annotations crashed the server at startup |
| `host`/`port`/`stateless_http` moved into `FastMCP(...)` | In mcp 1.9.x these are settings; `run()` rejects them |
| MCP client reads `isError` and parses every content item | 1.9.3 uses camelCase and returns a list as one text item per element; the retriever got a single dict and crashed |
| Session reuse rewritten as one long-lived task fed by a queue | anyio cancel scopes must be entered and exited in the same task |
| Loop shutdown drains pending tasks | Removed "Task was destroyed but it is pending" warnings |
| `agent_runs.created_at` set per row in Python | The `now()` default is the transaction start time, so all steps shared one timestamp and the audit order was random |
| `psycopg[binary]` 3.2.1 to 3.2.3 | 3.2.1 has no Python 3.13 wheel |

---

## 8. Interview Q&A

Each answer is a model answer grounded in this repo. "Follow-up" is a likely next question.

### 8.1 Project overview and motivation

**Q1. Describe the project in one minute.**
A support system where a LangGraph pipeline classifies a ticket, retrieves KB content with hybrid search, drafts a reply, checks it with a critic (max 2 revisions), and a rule-based router decides between auto-resolve and human review. Refund and legal always go to a human. All steps are logged in Postgres. Stack: Next.js, FastAPI, LangGraph, MCP, Postgres with pgvector.
*Follow-up:* What problem does it solve that a single prompt does not?

**Q2. Why multiple agents instead of one prompt?**
Separation of duties and auditability. Drafting and checking are different jobs; a critic with a different prompt catches errors the drafter makes. Each node writes an `agent_runs` row, so you can see which step produced what. The cost is extra LLM calls and latency. Honestly, "agents" here are mostly fixed pipeline steps; only the critic loop makes a dynamic decision.
*Follow-up:* Would a single call with structured output do 80% of this?

**Q3. What was the hardest part?**
Making the safety path trustworthy. The critic is an LLM, so the final escalation decision is plain Python with five independent rules, and the refund check is a regex. The second hardest was making the plumbing real: the MCP SDK imports, a reliable MCP session, and long-running pipeline handling.
*Follow-up:* How do you know the rules are right?

**Q4. What does the user see?**
Customers: submit a ticket, then a thread that updates every 2 seconds while status is `open` or `processing`, showing the AI reply with confidence, revision count, source count and escalation-reason chips. Reviewers: a queue with the draft, editable text and approve, edit, reject buttons.
*Follow-up:* Should the customer see a draft that is awaiting review?

### 8.2 Multi-agent and LangGraph design

**Q5. How is state managed?**
`GraphState` is a `TypedDict(total=False)` in `agent_graph/state.py`. Each node returns a partial dict and LangGraph merges it. There are no custom reducers because every key is overwritten, not accumulated. `revision_count` is incremented by the reviser.
*Follow-up:* What changes if two nodes ran in parallel and wrote the same key?

**Q6. Explain the conditional routing.**
One conditional edge after the critic: `_route_after_critic` returns `settle` when the critic passed or `revision_count >= 2`, else `revise`. `settle` maps to the escalation router; `revise` maps to the reviser, which loops back to the critic.
*Follow-up:* What if the critic always passes bad drafts?

**Q7. Why cap revisions at 2?**
It bounds cost and latency (worst case three critic calls and two reviser calls) and avoids oscillation. If it still fails, the draft escalates with `critic_did_not_pass_after_max_revisions`. The value 2 is a judgement call, not tuned from data.
*Follow-up:* How would you choose the number empirically?

**Q8. What does the checkpointer do here?**
`PostgresSaver` stores graph state per step under `thread_id = ticket id`, with tables created by `init_db.py`. Today it provides a state history; nothing resumes a crashed run from it. It would be the basis for resumable runs or human-in-the-loop interrupts.
*Follow-up:* How would you resume a run after a crash?

**Q9. Why not put human review inside the graph with an interrupt?**
LangGraph supports interrupts, but human review can take hours or days, and the reviewer acts through the API. Here the graph ends at the router, and escalation state lives in application tables, so review is decoupled from graph execution. The trade-off is that review decisions are not recorded in the graph's own state.
*Follow-up:* What would a graph-native interrupt look like?

**Q10. Why is the escalation router not an LLM?**
Escalation is a policy decision with legal and financial consequences. Rules are deterministic, explainable (each reason is a string stored on the escalation), free, and unit-testable. The LLM supplies inputs (category, confidence), but the decision logic is code.
*Follow-up:* Where is the LLM's confidence a weak input?

**Q11. Is the confidence score reliable?**
No, not on its own. `confidence` is self-reported by the drafting LLM, which is poorly calibrated. The 0.6 threshold is a heuristic. It works as one signal among five rules. With real data you would calibrate it against reviewer outcomes.
*Follow-up:* How would you calibrate it?

### 8.3 RAG and hybrid search

**Q12. Why hybrid search?**
Semantic search handles paraphrases; full-text handles exact terms (error codes, plan names). Each misses what the other finds. Here `search_kb` runs pgvector cosine and Postgres `websearch_to_tsquery`, 20 candidates each, then fuses.
*Follow-up:* When does lexical search hurt?

**Q13. Why Reciprocal Rank Fusion?**
Cosine distance and `ts_rank` are on different scales; RRF uses only ranks: `1/(60+rank)` per list, summed. No normalisation, no weights to tune, and documents found by both lists rise. `RRF_K = 60` is the commonly used default and was not tuned here.
*Follow-up:* What does k control, and what if you set it to 1?

**Q14. Why pgvector over a dedicated vector DB?**
At 20 documents the corpus is tiny. Postgres already holds the app data, so one database, one backup, and joins to document metadata. A dedicated store is justified at millions of vectors or with heavy filtering and ANN needs.
*Follow-up:* At what size would you move?

**Q15. How are documents chunked and why those numbers?**
Paragraph-greedy packing to 800 characters with 100 characters of overlap, hard split above 1.5x (`rag/chunking.py`). The sizes are common defaults, not tuned. In practice every KB article here is under 800 characters, so each is one chunk, and chunking is barely exercised.
*Follow-up:* How would chunking change for 20-page PDFs?

**Q16. What are the retrieval thresholds?**
`MAX_SEMANTIC_DISTANCE = 0.82` drops far-away vectors, and `MIN_LEXICAL_RANK_SCORE = 0.01` drops weak text matches. They let retrieval return nothing, which triggers the "no KB match" escalation. Both were set by hand for the hash embedder; real embeddings would need re-tuning.
*Follow-up:* Why are cosine distance thresholds embedder-specific?

**Q17. Is there a reranker?**
There is code for one (`rag/rerank.py`: Jaccard overlap and a Voyage cross-encoder wrapper), but it is not called. `search_kb` returns the RRF top 4. The README's "two-stage reranking" overstates it. To enable it, call `hybrid_search_with_rerank` from the MCP tool and add `voyageai`.
*Follow-up:* What would a reranker buy you with 20 documents?

**Q18. How would you evaluate retrieval?**
Build a labelled set of (query, relevant chunk ids) from real tickets. Measure recall@k, MRR and nDCG for semantic only, lexical only and hybrid, and compare against k values. Also measure the no-match case: queries that should return nothing. Today there is no retrieval-only evaluation; RAGAS context precision/recall is the nearest thing, and it needs a live key.
*Follow-up:* How do you get ground-truth labels cheaply?

**Q19. What does the default embedder really do?**
`LocalHashEmbedder` hashes tokens into a 768-dimension signed vector and normalises it. It captures word overlap, not meaning. It is for offline development. Results with it say nothing about semantic retrieval quality.
*Follow-up:* What would you change before claiming the system does semantic search?

**Q20. There is no ANN index. Is that a problem?**
Not at 20 chunks: the query is an exact scan. At scale you would add `CREATE INDEX ... USING hnsw (embedding vector_cosine_ops)` (or IVFFlat) and a GIN index on `content_tsv`. Neither exists in `models.py` or `init_db.py`. HNSW trades some recall and build time for query speed.
*Follow-up:* HNSW versus IVFFlat?

### 8.4 Guardrails and safety

**Q21. Why is the refund guardrail a regex and not prompted?**
Prompts are probabilistic and can be bypassed by injection or just ignored. A regex is deterministic and independent of the model. It runs in the router, after the critic, so a critic mistake cannot let a dollar commitment through unflagged. It is a backstop.
*Follow-up:* What does the regex miss?

**Q22. What does it miss?**
Spelled-out amounts ("fifty dollars"), other currency symbols, "50 USD", percentage credits, non-English drafts, and commitments without numbers ("you'll get a full refund"). The last is mitigated because refund category tickets always escalate. Improvements: normalise numbers and currency words, or add an LLM-based second check, with the regex kept as the floor.
*Follow-up:* Would you ever block rather than escalate?

**Q23. How would prompt injection affect this?**
A malicious ticket could try to make the responder or critic ignore instructions. Defences present: the final decision is code, not the LLM; the regex runs on output; the refund and legal categories always escalate; outputs are schema-validated. Missing: input sanitisation, isolating user text from instructions (the prompts concatenate customer text directly), and any indirect-injection handling for KB content. The classifier itself could be tricked into labelling a refund ticket as "other".
*Follow-up:* What happens if the classifier is fooled?

**Q24. What about PII and toxicity?**
Not implemented (the README says so). Ticket text goes to the LLM provider unredacted. For production you would redact PII before the LLM call, add an output toxicity check, and review provider data-retention terms.
*Follow-up:* Where in the graph would redaction go?

**Q25. Is the "no hallucination" rule enforced?**
Only partly. The responder prompt says to use only the retrieved context, and the critic scores factual grounding. If retrieval returns nothing, the router escalates. There is no claim-level verification, and the critic is the same class of model as the drafter.
*Follow-up:* How would you measure hallucination rate?

### 8.5 Human-in-the-loop design

**Q26. How does review work?**
`POST /escalations/{id}/review` with `approve`, `edit` or `reject` (`routers/escalations.py`). It checks the escalation is still pending, writes `human_reviews`, closes the escalation, sets the ticket to `resolved` or `rejected`, and adds a `human_agent` message for approve and edit. Edit requires `final_response`.
*Follow-up:* What if two reviewers click at once?

**Q27. How do you know the AI is helping?**
Intended signals: how often reviewers approve unchanged, edit, or reject (from `human_reviews`), and the auto-resolve share. The code stores the data but there is no report on it. `override_rate.py` is only a critic self-consistency proxy.
*Follow-up:* What is the cost of a false negative versus a false positive escalation?

**Q28. What about customers seeing drafts before approval?**
Currently the AI message is posted before the escalation is reviewed, and the UI shows it. For a refund ticket that could leak a draft policy answer the human later rejects. I would flag it as a product decision: either hide `ai_agent` messages while status is `pending_review`, or show a neutral "under review" message.
*Follow-up:* What would you change in the API for that?

### 8.6 MCP

**Q29. Why use MCP here?**
It gives a standard, separable tool boundary: the retrieval and ticket-write logic are exposed as tools over streamable HTTP, and any MCP client could reuse them. It also demonstrates the protocol. Honest view: it is not necessary, since the API already reaches the DB directly and the call order is fixed.
*Follow-up:* What would you lose by replacing it with function calls?

**Q30. Does the LLM choose MCP tools?**
No. `retriever_node` calls `search_kb` and `service.py` calls the ticket tools in a fixed sequence. This is deterministic orchestration over MCP, not agentic tool use. Two tools (`get_ticket`, `list_pending_escalations`) are unused.
*Follow-up:* How would you let the LLM pick tools safely?

**Q31. When is MCP overkill, and when is it right?**
Overkill: a single application with a fixed workflow and direct DB access, as here, because it adds a process, a network hop and a failure mode. Right: several agents or clients share tools, tools are owned by another team, or an LLM needs dynamic tool discovery.
*Follow-up:* What failure modes did it add here?

**Q32. How would you secure the MCP server?**
Today it has no authentication and binds to `127.0.0.1`, so only local processes reach it. Several tools mutate data, so exposing it unauthenticated would be dangerous. Add bearer-token or OAuth auth, network isolation, per-tool authorization, and input validation; remove unused tools to shrink the attack surface.
*Follow-up:* Does `post_ticket_message` let a caller impersonate a human agent?

### 8.7 FastAPI, background processing, scaling

**Q33. Why 202 and a background task?**
The pipeline makes several LLM calls and takes seconds; blocking the request risks timeouts. `POST /tickets` commits the ticket and returns 202, the UI polls `GET /tickets/{id}`.
*Follow-up:* Why polling rather than WebSockets or SSE?

**Q34. What are the limits of `BackgroundTasks`?**
It runs in the API process. A restart loses in-flight work, there is no retry, no concurrency cap (a burst starts many pipelines, each with its own MCP session and thread), and no visibility. The sync work runs in FastAPI's threadpool. In production use a queue (Celery, RQ or arq) with workers.
*Follow-up:* How would you design the queue version?

**Q35. How would you handle idempotency and retries?**
Use the ticket id as an idempotency key. Make the worker check status and skip if the ticket is already `processing`/done; make the writes (message, escalation) conditional or unique per ticket; retry with backoff for LLM and MCP errors. Today a failed run resets status to `open` and nothing retries it.
*Follow-up:* What does the UI do for a ticket stuck in `open`?

**Q36. How would you scale it?**
Move the pipeline to workers, add a concurrency limit per LLM provider rate limit, run multiple API instances behind a load balancer (the API is stateless apart from the DB), add DB connection pooling limits, and move MCP to a service with auth. Add ANN indexes when the KB grows.
*Follow-up:* Which component saturates first?

**Q37. What broke the first time you ran the whole system, and why didn't reading the code catch it?**
Four bugs only appeared at runtime. FastMCP crashed at startup because `from __future__ import annotations` turns type hints into strings and the SDK calls `issubclass()` on them. `run()` rejected `host`/`port`, which belong in the `FastMCP(...)` constructor in 1.9.x. The client read `is_error`/`structured_content`, but 1.9.3 names them `isError` and has no structured content, returning a list as one text item per element. And the session-reuse code entered anyio cancel scopes in one task and exited them in another. Each one came from assuming an SDK's API instead of running it. I also suspected a route-order bug on `GET /tickets/queue/pending`, and running it disproved that: `/{ticket_id}` matches one path segment, so it never captures `queue/pending`.
*Follow-up:* How would you stop SDK drift like this recurring?

### 8.8 Postgres schema and pgvector

**Q38. Walk through the schema.**
`users` to `tickets` to `messages`, `agent_runs`, `escalations`; `escalations` to one `human_reviews`; `eval_results` for metrics; `kb_documents` to `kb_chunks` holding `Vector(768)` and `TSVECTOR`. Status columns are Postgres enums. JSON columns hold flexible data (`meta`, `sources`, node inputs and outputs).
*Follow-up:* Why JSON for `sources` rather than a join table?

**Q39. Which indexes exist?**
Primary keys, the unique and indexed `users.email`, and the unique `human_reviews.escalation_id`. Foreign keys like `messages.ticket_id` are not indexed, there is no ANN index on the embedding, and no GIN index on `content_tsv`. That is acceptable at demo scale and a gap for production.
*Follow-up:* Which index would you add first?

**Q40. Why is `content_tsv` filled in ingest and not generated?**
The model declares it as a plain nullable column. Ingest sets it with `to_tsvector('english', piece)`. Before the fix it was left null, so full-text search matched nothing and hybrid search silently degraded to semantic-only. A generated column would remove that failure mode.
*Follow-up:* How could you detect that failure automatically?

**Q41. How do you handle schema changes?**
Currently you do not: `create_all` only creates missing tables. Alembic is a dependency but not set up. I would add Alembic migrations with an initial revision from the current models, before any real data exists.
*Follow-up:* How do you migrate the vector dimension when changing embedding models?

### 8.9 Auth and security

**Q42. How does auth work?**
`/auth/register` and `/auth/login` return a JWT (HS256, 60 min) containing user id and role. `get_current_user` validates it and reloads the user from the DB. `require_role` gates reviewer endpoints. Customers can only read their own tickets.
*Follow-up:* Why reload the user if the token already has the role?

**Q43. Why bcrypt and the 72-byte limit?**
bcrypt is a slow, salted hash designed for passwords. It ignores bytes beyond 72, so two long passwords with the same first 72 bytes would match. The API rejects passwords over 72 bytes (and under 8 characters) instead of truncating silently.
*Follow-up:* Would you use Argon2 instead?

**Q44. What are the security weaknesses?**
Token in `localStorage` (XSS exposure), no refresh or revocation, no login rate limit or lockout, no email verification, HS256 shared secret, MCP unauthenticated, and role promotion by manual SQL. Secrets come from `.env`, and the app refuses to start with the default JWT secret outside `ENVIRONMENT=local`. Note `.env` exists in the working folder, so make sure it is git-ignored and keys are rotated if it was ever shared.
*Follow-up:* How would you move to HttpOnly cookies?

**Q45. What does the CORS setup do?**
Allows only origins listed in `CORS_ORIGINS` (default `http://localhost:3000`), explicit methods and the `Authorization` and `Content-Type` headers, with credentials allowed. It was tightened during the hardening pass.
*Follow-up:* Does CORS protect the API from non-browser clients?

### 8.10 LLM abstraction and structured output

**Q46. How is the LLM provider abstracted?**
`LLMClient` ABC with four methods. `_ChatModelLLMClient` holds the prompts and structured-output wiring for any LangChain chat model; Anthropic and OpenAI subclasses only build the model. `get_llm_client()` chooses by `LLM_PROVIDER`; `auto` prefers Anthropic, then OpenAI, then mock.
*Follow-up:* How would you add Gemini?

**Q47. Why `method="function_calling"` for OpenAI?**
OpenAI's strict JSON-schema mode rejects schemas with defaulted fields (`sources_cited` has a default) and numeric bounds (`ge`/`le` on confidence). Function calling is non-strict, and Pydantic validates afterwards. The cost: a malformed output surfaces as a validation error at runtime rather than being guaranteed by the API.
*Follow-up:* How do you handle a validation failure?

**Q48. What if structured output fails?**
There is no retry or fallback: the exception propagates, `run_ticket_background` sets the ticket back to `open` and re-raises. A production version needs bounded retries, a repair prompt or fallback to escalation ("fail to human").
*Follow-up:* Why is "fail to human" a good default here?

### 8.11 Evaluation

**Q49. What do your metrics measure?**
Category accuracy against labels; escalation precision and recall, with `pending_review` as the positive class; average latency; and an override-rate proxy (the critic re-checking auto-sent drafts). With 15 tickets (`eval/test_tickets.jsonl`).
*Follow-up:* What confidence interval does 15 samples give?

**Q50. Why can't you trust the numbers?**
They ran against `MockLLMClient`, a keyword classifier written by the same person as the test tickets. A high score shows the routing code and plumbing work, not that Claude or GPT classifies well. 15 samples is also too few for statistics.
*Follow-up:* What would you do first to get real evidence?

**Q51. How would you build a real eval set?**
Sample 200 to 500 real or realistic tickets, stratified by category; have two people label category, whether escalation is needed, and a gold answer; hold out a test split; version the set. Then run each provider, compare, and track regressions per commit. Add adversarial cases (injection, amounts in words, non-English).
*Follow-up:* How do you measure labeller agreement?

**Q52. What is RAGAS doing, and what are the caveats?**
It uses an LLM judge to score faithfulness (is the answer supported by the contexts), context precision and context recall. Here it needs `ANTHROPIC_API_KEY` and a separate venv because of a `langchain-core` version conflict. And `reference` is set to the AI's own answer, which makes context recall circular; it needs independent gold answers.
*Follow-up:* What are the known weaknesses of LLM-as-judge?

### 8.12 Testing

**Q53. What tests exist?**
No unit tests, `conftest.py` or frontend tests are committed. The system was verified with an end-to-end script run against a live Postgres, MCP server and API: 40 checks covering auth and password rules, roles, the `202` flow, routing for technical/refund/legal tickets, message `meta`, persisted escalation sources, the reviewer approve flow, double-review rejection, and the audit trail. It passed three consecutive runs. That script is not yet a committed, repeatable suite, which is the real gap.
*Follow-up:* What would you test first?

**Q54. What tests would you write first?**
Unit tests for `escalation_router_node` (each rule, combinations), `refund_guardrail` (including edge cases like `$ 50`), `chunk_text`, RRF fusion math, and the password validator. Then API tests with `TestClient` for roles and the 202 flow, and a test that the MCP client parses a multi-item list result. Then an integration test with the mock LLM and a test Postgres.
*Follow-up:* How do you test LLM-dependent nodes deterministically?

### 8.13 Observability and cost

**Q55. What observability exists?**
`agent_runs` stores each node's output, confidence and approximate latency, and checkpoints hold full state. There are no metrics, tracing, structured logs or alerts. Latency is measured between stream yields, so it is approximate.
*Follow-up:* How would you add tracing?

**Q56. Is cost tracked?**
The `agent_runs.token_cost_usd` column exists but nothing writes to it, so there is no cost data. To populate it, read token usage from the LangChain response metadata, multiply by model prices, and store it per node. Then you can compute cost per ticket and the cost of the revision loop.
*Follow-up:* What would cost per ticket be, roughly?

### 8.14 Frontend

**Q57. How is the frontend built?**
Next.js 16 with React 19, TypeScript, Tailwind 4, App Router. Pages: login/register, home (ticket list), submit, `tickets/[id]`, `queue`. `lib/api.ts` is a typed fetch wrapper that attaches the JWT and formats FastAPI validation errors. `lib/auth-context.tsx` holds the user in React context and the token in `localStorage`.
*Follow-up:* Why client components for everything?

**Q58. How does the UI show pipeline progress?**
`tickets/[id]/page.tsx` polls every 2 seconds while status is `open` or `processing`, then stops. `EscalationReasonChips` decodes reason tokens into labelled chips. The queue page lets reviewers edit the draft before approve/edit/reject.
*Follow-up:* How would you do this with server-sent events?

### 8.15 Deployment and productionisation

**Q59. How would you deploy it?**
Containerise API and MCP with correct build contexts (the API image needs `agent_graph/` and `rag/`), run workers for the pipeline, use managed Postgres with pgvector, secrets from a vault, TLS, and a CI pipeline running tests, linting and the eval set. Put MCP on a private network with auth.
*Follow-up:* What would break first in the current compose file?

**Q60. What are your top productionisation steps?**
In order: a durable queue with retries and idempotency; tests plus CI; migrations; a real eval set run against the real model; auth hardening (HttpOnly cookies, rate limits); indexes; cost and latency tracking; PII redaction.
*Follow-up:* Which one blocks a pilot with real customers?

### 8.16 "What would you do differently" and "biggest weakness"

**Q61. What would you do differently?**
Write tests alongside the code. Use a durable queue from the start. Skip MCP, or use it for something the LLM actually chooses. Set up Alembic from day one. Build the eval set before tuning thresholds. Do not ship a mock-passing score as if it were a quality result.
*Follow-up:* Which of those would have saved the most time?

**Q62. What is the biggest weakness?**
No evidence that real models produce good answers or that thresholds (0.6, 0.82, `k=60`, 2 revisions) are well chosen, combined with no automated tests. The architecture is reasonable, but quality is unmeasured.
*Follow-up:* How would you close that gap in a week?

### 8.17 Gotcha questions (honesty probes)

**G1. "Your README says two-stage reranking. Show me where it runs."**
It does not run. `rag/rerank.py` exists but is not imported by anything; `search_kb` calls `hybrid_search` directly. The README is wrong on this and I would correct it or wire it in.

**G2. "Your accuracy is high. Is that a good result?"**
It was measured with a mock keyword LLM on 15 tickets I wrote. It shows the pipeline and routing work. It says nothing about real model quality.

**G3. "Is your MCP server really needed? Does the LLM use tools?"**
No to both. The call sequence is hard-coded and the API could call the DB directly. MCP is a deliberate architectural choice that adds a process and a failure mode, and I would say so up front.

**G4. "Does `docker compose up` run your whole system?"**
No. The API image lacks `agent_graph/` and `rag/`, and the MCP client URL and server bind are both `127.0.0.1`. Only the database service is usable.

**G5. "What happens if the server restarts mid-ticket?"**
The background task dies and the ticket stays `processing`. Checkpoints exist but nothing resumes from them, and there is no sweeper job. A queue with retries would fix it.

**G6. "Does it use semantic search?"**
Only if real embeddings are configured. Default is a hashed bag-of-words, and the Voyage path cannot work without code changes (dependency missing, 512 versus 768 dimensions).

**G7. "How many tests do you have?"**
None in the repository.

**G8. "Does your cost column show cost per ticket?"**
No. `token_cost_usd` exists but is never populated.

**G9. "Is a guardrail that catches `$` enough for refund safety?"**
No. It misses spelled-out numbers and other formats. Safety comes from layers: the category rule, the critic, the regex and the human review.

**G10. "Does a customer see a draft the system decided to escalate?"**
Yes, in the current code. I would treat it as a product decision to fix.

---

## 9. Cheat sheet and glossary

### Key numbers

| Item | Value | Where |
|---|---|---|
| RRF constant `k` | 60 | `rag/hybrid_search.py` `RRF_K` |
| Max revisions | 2 | `agent_graph/graph.py` `MAX_REVISIONS` |
| Confidence threshold | 0.6 | `escalation_router.py` `CONFIDENCE_THRESHOLD` |
| Hard-escalate categories | `refund`, `legal` | `escalation_router.py` |
| Max semantic distance (cosine) | 0.82 | `MAX_SEMANTIC_DISTANCE` |
| Min lexical rank | 0.01 | `MIN_LEXICAL_RANK_SCORE` |
| Candidate pool per retriever | 20 | `hybrid_search(candidate_pool=20)` |
| Chunks returned to the pipeline | 4 | `retriever_node` `top_k` 4 |
| Chunk size / overlap | 800 / 100 chars | `rag/chunking.py` |
| Embedding dimension | 768 | `EMBEDDING_DIM` in `db/models.py` |
| Access token lifetime | 60 min | `ACCESS_TOKEN_EXPIRE_MINUTES` |
| Password rules | 8 chars min, 72 bytes max | `core/schemas.py` |
| UI poll interval | 2 s | `tickets/[id]/page.tsx` |
| Ports | API 8000, MCP 8100, UI 3000, Postgres 5432 | |
| KB size / eval set | 20 docs / 15 tickets | `rag/kb_docs`, `eval/test_tickets.jsonl` |
| MCP tools | 6 (4 used) | `mcp_server/server.py` |
| Default models | `claude-sonnet-4-6`, `gpt-4o` | `llm.py`, `config.py` |
| Roles | customer, human_agent, admin | `db/models.py` |
| Ticket statuses | open, processing, pending_review, resolved, rejected | `db/models.py` |

### Escalation reason tokens

`category=refund|legal`, `critic_did_not_pass_after_max_revisions`, `low_confidence=0.xx`, `no_relevant_kb_content_found`, `hard_guardrail:unauthorized_refund_commitment`.

### Things to say proactively in an interview

- Eval numbers are from a mock LLM.
- MCP is a hard-coded RPC layer here.
- Reranking exists as code but is not wired in.
- Background tasks are not durable; a queue is the real answer.
- No tests, no migrations, no ANN index, not deployed.

### Glossary

| Term | Meaning |
|---|---|
| ANN | Approximate nearest neighbour search; indexes like HNSW and IVFFlat trade exactness for speed |
| bcrypt | Slow salted password hash; only uses the first 72 bytes |
| Checkpointer | LangGraph component that persists graph state per step (`PostgresSaver`) |
| Cosine distance | `1 - cosine similarity`; pgvector operator `<=>` |
| Critic / Reviser | LLM nodes that check a draft and rewrite it |
| FastMCP | High-level Python server API in the MCP SDK |
| Function calling | LLM API feature to return arguments for a declared function; used for structured output |
| Guardrail | Rule that constrains system output independently of the LLM |
| HITL | Human in the loop |
| JWT | Signed token carrying user id, role and expiry |
| LangGraph | Library for building stateful agent workflows as graphs |
| MCP | Model Context Protocol: standard for exposing tools to AI clients |
| pgvector | Postgres extension for vector columns and similarity search |
| RAG | Retrieval-augmented generation |
| RAGAS | Framework scoring RAG output with LLM judges |
| RRF | Reciprocal Rank Fusion: merges ranked lists by summing `1/(k+rank)` |
| Streamable HTTP | MCP transport used here; `stateless_http=True` means no server session state |
| `tsvector` / `websearch_to_tsquery` | Postgres full-text search types and query parser |
| 202 Accepted | HTTP status meaning "request accepted, processing not finished" |
