<div align="center">

# ThreadLine

**A persistent AI chat that lives in your terminal — and remembers
everything, correctly.**

[![Python](https://img.shields.io/badge/python-3.11+-FFD43B?logo=python&logoColor=black)](https://www.python.org)
[![Textual](https://img.shields.io/badge/textual-0.85.0-8B5CF6)](https://textual.textualize.io)
[![Rich](https://img.shields.io/badge/rich-13.9.4-FF6B6B)](https://rich.readthedocs.io)
[![Postgres](https://img.shields.io/badge/postgres-16-4EA8FF?logo=postgresql&logoColor=white)](https://www.postgresql.org)
[![Psycopg](https://img.shields.io/badge/psycopg-3.3.9-00C2A8)](https://www.psycopg.org)
[![FastAPI](https://img.shields.io/badge/fastapi-0.165.0-00C853?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com)
[![Gemini](https://img.shields.io/badge/gemini-langchain-B388FF?logo=googlegemini&logoColor=white)](https://ai.google.dev)
[![Docker](https://img.shields.io/badge/docker-compose-2496ED?logo=docker&logoColor=white)](https://www.docker.com)

</div>

---

> Most chat apps keep the whole history in a list and resend it with
> every message. As the conversation grows, that gets slow, expensive,
> and easy to break — a crash loses messages, and sending from two
> places at once can mix up the thread.
>
> **ThreadLine is an AI chat app that runs in your terminal and stores
> every conversation safely in PostgreSQL.** Each message and reply is
> saved step by step, so nothing is lost or corrupted if something fails
> midway. Very long conversations are automatically summarized, so the
> model keeps the important context without resending everything. You
> can also switch Gemini models mid-chat, with each model's free-tier
> limits shown before you pick it.
>
> The interface is a clean, keyboard-first terminal UI inspired by
> Claude Code: type a title to start a conversation, reopen recent
> threads, read markdown replies, and use slash commands like `/new`,
> `/list` and `/model` — all without leaving the terminal.
---

### Flow diagram — one message, end to end

What happens between pressing Enter and the input unlocking: the turn is
accepted in T1, context is loaded, Gemini streams with no database
connection held, the result lands in T2 (or T3 on failure), and only then
does summarization get its chance.

```mermaid
sequenceDiagram
    participant U as You (TUI)
    participant C as Chat service
    participant DB as PostgreSQL
    participant G as Gemini
    participant S as Summary service
    U->>C: send message (input locks, spinner)
    C->>DB: T1: lock conversation, check stale head + busy
    C->>DB: T1: save your message + empty assistant row, advance head
    DB-->>C: commit — lock and connection released
    C->>DB: load rolling summary + completed history after checkpoint
    C->>G: system prompt + summary + history + your message
    G-->>C: streamed text chunks
    C-->>U: chunks rendered live as markdown
    alt generation succeeds
        C->>DB: T2: save final reply, log llm_call, add tokens to unsummarized_token_count
        C->>S: trigger summarization check
        S->>DB: if counter > 4000: load older exchanges
        S->>G: merge old summary + older exchanges
        S->>DB: T4: save new summary (checkpoint CAS), subtract summarized tokens
        S-->>U: ⎿ Conversation summarized (only if it ran)
    else generation fails
        C->>DB: T3: mark reply failed, keep partial text, log failed llm_call
        C-->>U: error shown, your message stays saved
    end
    C-->>U: input unlocks
```

### Architecture diagram — how the entities connect

Every box is a real module in `backend/`. The TUI talks to services and
the model catalog; services talk to repositories and the Gemini client;
only repositories touch PostgreSQL and only the LLM layer talks to
Gemini. Settings and the connection pool are injected from below.

```mermaid
graph TD
    TUI["Terminal UI<br/>backend/cli/"] --> CONV["Conversation service"]
    TUI --> CHAT["Chat service"]
    TUI --> CAT["Model catalog<br/>backend/llm/model_catalog.py"]
    CHAT --> CTX["Context builder"]
    CHAT --> SUM["Summary service"]
    CONV --> REPO["Repositories<br/>SQL only"]
    CHAT --> REPO
    SUM --> REPO
    CTX --> REPO
    REPO --> DB[("PostgreSQL<br/>conversations · messages<br/>summaries · llm_calls")]
    CHAT --> LLM["Gemini client<br/>backend/llm/"]
    SUM --> LLM
    LLM --> GEM["Google Gemini"]
    CFG["Settings + pool<br/>core/config · db/database"] -.-> TUI
    CFG -.-> REPO
    CFG -.-> LLM
```

**No database connection is ever held while Gemini generates.** Locks are
taken for fast SQL, released, and only then does the slow network call
happen.

---


---

## The design decisions everything rests on

**A turn is a transaction story in three acts.**

```text
T1  accept    lock conversation row → stale-head check → busy check
              insert user message + assistant placeholder (same turn_id)
              advance latest_turn_id → COMMIT, release everything

    generate  build context (summary + recent completed history)
              stream Gemini chunks to the UI, no DB connection held

T2  succeed   finalize assistant completed + log llm_call
              + increment unsummarized counter → COMMIT
T3  fail      mark failed, keep partial content, log failed call
              counter untouched, turn excluded from future context
```

| Failure | Caught by |
|---|---|
| Two tabs send at once | conversation row lock in T1 serializes them |
| Stale tab submits old state | `expected_previous_turn_id` vs `latest_turn_id` |
| Second send during generation | busy check — rejected, never queued |
| Crash mid-generation | placeholder row already persisted in T1 |
| Gemini quota/error mid-stream | T3 keeps partial, user message stays |
| Summarization fails | reply already saved; summary is a best-effort cache |
| Concurrent summarization | checkpoint compare-and-swap in T4 |

**Summarization is a cache refresh, not part of the reply path.** When
unsummarized tokens pass 4,000, older complete exchanges merge into one
replacement summary; the newest ~2,000 tokens stay verbatim. Original
messages are never deleted — the summary can always be rebuilt.

**Token counts are never faked.** Provider usage when reported,
`ceil(chars/4)` estimate as fallback, `NULL` means unknown. Every call —
chat or summarization, success or failure — lands in `llm_calls`.

---

## Use cases

- **Long-running technical threads** — debugging sessions, design
  discussions and learning topics that span days, where summarization
  keeps context affordable without losing the thread.
- **A personal, self-hosted assistant** — your conversations in your
  Postgres, your API key, no account and no vendor lock-in on history.
- **Free-tier Gemini, used well** — model picker with RPM/TPM/RPD limits
  visible, summarization to stretch quota, per-call usage logging to see
  where tokens actually go.
- **Terminal-first workflow** — chat beside your editor and shell,
  keyboard-only navigation, slash commands, markdown replies.
- **A reference backend for conversational AI** — transport-independent
  services, explicit transactions, documented decisions; the FastAPI
  layer can reuse the same services for a hosted version.

---

## Quick start

**Requires** Docker, Python 3.11+, the `psql` client, and a
[Gemini API key](https://aistudio.google.com/apikey) (free tier is enough).

```bash
git clone https://github.com/amritrwt22/ThreadLine.git
cd ThreadLine

docker compose up -d          # PostgreSQL 16 on port 5434
cp .env.example .env          # set DATABASE_URL and GEMINI_API_KEY
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f backend/db/schema.sql

python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
pip install langchain-core langchain-google-genai

python -m backend.cli
```

If the database is unreachable the app still opens in stub mode with
warnings instead of crashing — fix `.env`/Docker and restart.

> Live replies inside the TUI are the next slice: chat and summarization
> services are complete at the service layer, and the CLI currently
> shows a stub reply while wiring lands.

### Commands

| Command | Action |
|---|---|
| `/new` | New conversation |
| `/list` | All conversations |
| `/model` | Switch model (picker with free-tier limits) |
| `/home` | Back to landing |
| `/rename <title>` | Rename current conversation |
| `/delete` | Delete current conversation (confirm y/n) |
| `/quit` | Exit (or Ctrl+C twice) |

---

## Architecture

```text
┌─────────────────────────────┐
│  Terminal UI (Textual)      │  backend/cli/
│  landing · list · chat      │
│  /new /list /model /quit    │
└──────────────┬──────────────┘
               │ in-process calls (no HTTP hop)
┌──────────────▼──────────────┐
│  Services                   │  backend/services/
│  chat · summarization       │  transport-independent:
│  context · conversations    │  FastAPI can reuse them later
└──────┬───────────────┬──────┘
       │               │
┌──────▼──────┐ ┌──────▼──────────────┐
│ PostgreSQL  │ │ Gemini via LangChain │  backend/llm/
│ schema +    │ │ streaming, token     │
│ repositories│ │ counting, model      │
│ backend/db/ │ │ catalog              │
└─────────────┘ └─────────────────────┘
```

Services own workflow and transaction boundaries; repositories execute
SQL only and never manage transactions.

## How it works

| Layer | Where | What it does |
|---|---|---|
| Terminal UI | `backend/cli/` | Textual screens, slash commands, model picker, markdown |
| Chat service | `backend/services/chat_service.py` | T1/T2/T3 turn lifecycle, streaming, failure semantics |
| Turn persistence | `backend/services/chat/turn_persistence.py` | SQL steps inside caller-owned transactions |
| Summarization | `backend/services/summary_service.py` + `summarization/` | trigger, selection, generation, CAS persistence (T4) |
| Context builder | `backend/services/chat_context_builder.py` | summary + completed history, exclusive boundary |
| Repositories | `backend/db/repositories/` | SQL only; never manage transactions |
| LLM | `backend/llm/` | Gemini client, model catalog, prompt loader |

### Four tables

```mermaid
erDiagram
    conversations ||--o{ messages : ""
    conversations ||--o| conversation_summaries : ""
    conversations ||--o{ llm_calls : ""
    messages ||--o{ llm_calls : "optional"
```

| Table | Holds |
|---|---|
| `conversations` | title, `latest_turn_id` head, cached unsummarized counter, soft-delete |
| `messages` | user/assistant rows sharing `turn_id`, status, token count |
| `conversation_summaries` | one rolling summary + `through_message_id` checkpoint |
| `llm_calls` | every provider call: model, tokens, status, error |

**Messages are the source of truth; the summary and counter are caches.**
That single rule is what makes summarization safe to fail, retry and
rebuild.

### Diagrams

Flow, decision and implementation cards for every component — schema,
repositories, summarization, context, chat service, CLI, whole system —
in [`backend/diagrams/`](backend/diagrams/README.md).

![Schema](backend/diagrams/01a-schema-structure.png)

---

## Project structure

```text
threadline/
├── backend/
│   ├── cli/            # Textual TUI
│   ├── services/       # chat, summarization, context, conversations
│   ├── db/             # schema.sql, pool, repositories/
│   ├── llm/            # Gemini client, model catalog, prompts loader
│   ├── prompts/        # Git-tracked system prompts
│   ├── diagrams/       # flow / decision / implementation cards
│   ├── core/           # settings
│   └── main.py         # FastAPI skeleton
├── docs/               # design records
├── tests/              # unit + integration (pytest)
├── docker-compose.yml
└── requirements.txt
```

## Design documents

- [`docs/chat_service.md`](docs/chat_service.md) — chat turn design
- [`docs/chat_service_concurrency_decisions.md`](docs/chat_service_concurrency_decisions.md) — concurrency decisions
- [`docs/deployment.md`](docs/deployment.md) — packaging phases
- [`docs/gemini_api_limits.md`](docs/gemini_api_limits.md) — free-tier limits and quota design

---

## Future scope

- **Live chat wiring** — streaming replies in the TUI with error and
  summarized notices (next slice).
- **Quota-aware errors** — on 429, name the quota hit (RPM/TPM/RPD),
  show exact retry time, suggest a model switch; never auto-switch.
- **One-command packaging** — Docker Compose app + database with
  first-run API-key setup; hosted multi-user version after that.
- **Recovery and admission control** — startup cleanup of stranded
  `streaming` turns; bounded concurrent generations across
  conversations.
- **Context budget + `/compact`** — explicit prompt budget with visible
  behaviour instead of silent trimming.
- **Tools and MCP** — budgeted tool rounds, and ThreadLine as a client
  for external tool servers.
- **Search and memory** — pgvector is already in the database image;
  semantic search over past conversations is a natural extension.
