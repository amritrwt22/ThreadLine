-- Threadline schema — four tables: conversations, messages,
-- conversation_summaries, llm_calls.
--
-- What it holds: persistent chat history for a context-aware assistant. Each
-- conversation has ordered messages, an optional rolling summary of older
-- turns, Git-tracked system prompts, and a log of every LLM call (with token
-- counts and failure reasons).
--
-- Shape: `conversations` is the root. Messages, summaries, and LLM calls
-- point back to it. LLM calls optionally link to a message. System prompts
-- are maintained as files in the Git repository, outside PostgreSQL.
--
--   conversations 1 ──< messages
--                 1 ── 1 conversation_summaries (optional)
--                 1 ──< llm_calls >── messages (optional)
--
-- Generated IDs use SERIAL, which creates an INTEGER column backed by a
-- PostgreSQL sequence. PostgreSQL automatically generates the next ID.
-- SERIAL is sufficient for Threadline's expected scale; its maximum positive
-- value is 2,147,483,647. BIGSERIAL uses BIGINT instead, allowing a much
-- larger range at the cost of twice the storage per ID.
--
-- Foreign keys referencing SERIAL columns use INTEGER, not SERIAL, because
-- foreign keys reference existing IDs and must not generate their own.
--
-- Apply into the Threadline database:
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f backend/db/schema.sql
--
-- This file drops and recreates. That's safe while data is throwaway during
-- MVP development. Remove the DROP statements before data matters, and move
-- to numbered migrations.


DROP TABLE IF EXISTS llm_calls, conversation_summaries, messages, conversations CASCADE;


-- One row per chat thread. The root for messages, summaries, and LLM calls.
--
-- updated_at tracks the last user-visible activity in the thread so the
-- sidebar can list recent conversations first. The service layer sets it
-- explicitly when a user message is added or the conversation title changes.
-- Assistant response completion and summary updates do not change it.
--
-- latest_turn_id identifies the most recently accepted logical turn.
-- It is updated in the same transaction that inserts the user message and
-- assistant placeholder. This allows the service to detect submissions from
-- stale browser tabs by comparing their expected turn ID with the current
-- conversation head.
--
-- The head represents the latest accepted turn, not the latest completed
-- turn. It therefore remains unchanged if the assistant is still streaming
-- or generation eventually fails. An empty conversation has a NULL head.
--
-- unsummarized_token_count stores the running sum of tokens in completed
-- user-assistant exchanges that have not yet been covered by the latest
-- conversation summary. It is used to determine when summarization should
-- be triggered, avoiding the need to fetch messages and calculate their
-- total token count on every chat turn.
--
-- The service increments this counter by the combined user and assistant
-- message token counts when an assistant response successfully transitions
-- from streaming to completed. This happens in the same transaction as
-- assistant message completion. The updated counter is returned directly
-- by the increment query.
--
-- When a new summary is successfully persisted, the service decrements this
-- counter by the token counts of the messages covered by the new summary.
-- Original message records remain the source of truth; this column stores
-- their cached aggregate.
--
-- deleted_at implements soft deletion. When a conversation is deleted from
-- the frontend, the service layer sets deleted_at instead of physically
-- deleting the row. This keeps the conversation and its associated messages,
-- summary, and LLM call history in the database.
--
-- Normal conversation listing and retrieval must exclude rows where
-- deleted_at IS NOT NULL. A NULL value means the conversation is active.
--
-- Authentication and user ownership are deferred to post-MVP, so there is no
-- user_id column yet.


CREATE TABLE conversations (
    id                          SERIAL PRIMARY KEY,
    title                       TEXT NOT NULL DEFAULT 'New Conversation',
                                        -- starts generic until a title is
                                        -- generated from the first user prompt
    created_at                  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at                  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                                        -- bump on a new user message or title
                                        -- change so recently active threads sort first
    latest_turn_id              INTEGER,
                                        -- latest accepted logical turn;
                                        -- NULL until the first turn is accepted
    unsummarized_token_count    INTEGER NOT NULL DEFAULT 0
                                CHECK (unsummarized_token_count >= 0),
    deleted_at                  TIMESTAMPTZ DEFAULT NULL
                                        -- NULL means active; non-NULL means
                                        -- soft-deleted and hidden from normal
                                        -- conversation listing and retrieval
);

-- Supports sidebar listing of active conversations in most-recently-active
-- order. This is a partial index, so soft-deleted conversations are excluded.
CREATE INDEX idx_conversations_active_updated
ON conversations (updated_at DESC, created_at DESC, id DESC)
WHERE deleted_at IS NULL;


-- One row per individual message.
--
-- A logical chat turn consists of one user message and its corresponding
-- assistant message. Both rows share the same turn_id, while retaining
-- separate message IDs, content, status, and token counts.
--
-- turn_id is generated automatically when the user message is inserted.
-- The service retrieves it using RETURNING and explicitly supplies the same
-- value when inserting the assistant placeholder.
--
-- This explicit relationship avoids inferring which assistant response
-- belongs to which user message from adjacent message IDs. That inference
-- becomes unreliable when generation fails or messages have different
-- lifecycle states.
--
-- Message IDs are also generated by PostgreSQL. They provide the ordering
-- used when loading conversation history and applying summary cutoffs.
-- Sequence allocation order is not necessarily the same as transaction
-- commit order.
--
-- Original messages are never deleted or overwritten when summarization runs.
-- The context builder reads the summary plus recent messages above a cutoff,
-- while full history stays intact for inspection and restarts.
--
-- status tracks whether an assistant message finished cleanly, stayed stuck
-- mid-stream, or failed during generation.
--
-- token_count stores the token count for this individual message's content.
-- User-message counts are obtained through Gemini's token-counting capability;
-- assistant-message counts come from the generation response's usage metadata.
-- NULL means the count is unavailable, not zero.


CREATE TABLE messages (
    id               SERIAL PRIMARY KEY,
    conversation_id  INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,

    turn_id          SERIAL,
                                        -- shared by the user and assistant
                                        -- messages belonging to one logical turn

    role             TEXT NOT NULL
                     CHECK (role IN ('user', 'assistant')),
    content          TEXT NOT NULL,
    token_count      INTEGER
                     CHECK (token_count IS NULL OR token_count >= 0),
    status           TEXT NOT NULL DEFAULT 'completed'
                     CHECK (status IN ('streaming', 'completed', 'failed')),
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    -- A turn can have at most one message for each role in a conversation.
    -- The service inserts the user message and assistant placeholder together
    -- in T1, using the same turn_id for both.
    CONSTRAINT uq_messages_conversation_turn_role
        UNIQUE (conversation_id, turn_id, role)
);

CREATE INDEX idx_messages_conversation_id
ON messages (conversation_id, id);

-- Partial index: only streaming assistant rows are indexed (usually zero
-- or one), so startup recovery finds interrupted generations without
-- scanning the whole messages table.
CREATE INDEX idx_messages_streaming
ON messages (id)
WHERE role = 'assistant' AND status = 'streaming';


-- One current rolling summary per conversation, covering older messages so we
-- don't resend the whole thread on every request and blow the token budget.
--
-- Kept in its own table rather than a column on `conversations` so summary
-- state, cutoff tracking, and token estimates stay isolated from basic thread
-- metadata.
--
-- There can only be one summary per conversation, so conversation_id itself
-- is the primary key. A separate generated ID would not provide any additional
-- value.
--
-- through_message_id marks the highest message id already folded into `summary`.
-- The next summarization pass only reads messages with id > through_message_id
-- and merges them into the existing summary. ON DELETE SET NULL keeps the
-- summary usable if a referenced message row is ever removed.

CREATE TABLE conversation_summaries (
    conversation_id     INTEGER PRIMARY KEY
                        REFERENCES conversations(id) ON DELETE CASCADE,

    summary             TEXT NOT NULL,
    through_message_id  INTEGER REFERENCES messages(id) ON DELETE SET NULL,
                                        -- last message id included in `summary`;
                                        -- next pass starts after this id
    token_count         INTEGER
                        CHECK (token_count IS NULL OR token_count >= 0),
                                        -- cached token estimate for context budgeting
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);


-- One row per external LLM invocation (chat replies or summarization).
--
-- Kept separate from `messages` because summarization calls don't produce chat
-- messages, and failed calls can happen before or without a saved message.
--
-- message_id uses ON DELETE SET NULL so usage history survives even if the
-- associated message is later deleted.
--
-- error_message holds failure details when status = 'failed' and stays NULL on
-- success. Truncate/sanitize exception text in Python before storing.

CREATE TABLE llm_calls (
    id               SERIAL PRIMARY KEY,
    conversation_id  INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    message_id       INTEGER REFERENCES messages(id) ON DELETE SET NULL,

    call_type        TEXT NOT NULL
                     CHECK (call_type IN ('chat', 'summarization')),
    model            TEXT NOT NULL,     -- e.g. gemini-3.1-flash-lite
    input_tokens     INTEGER
                     CHECK (input_tokens IS NULL OR input_tokens >= 0),
    output_tokens    INTEGER
                     CHECK (output_tokens IS NULL OR output_tokens >= 0),
    total_tokens     INTEGER
                     CHECK (total_tokens IS NULL OR total_tokens >= 0),
    status           TEXT NOT NULL
                     CHECK (status IN ('success', 'failed')),
    error_message    TEXT,              -- populated on 'failed', NULL on 'success'
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_llm_calls_conversation_created
ON llm_calls (conversation_id, created_at);


-- ---------------------------------------------------------------------------
-- NOT STORED, AND WHY
-- ---------------------------------------------------------------------------
--   users / auth tables      authentication and multi-user isolation are deferred
--   embeddings / vectors     pgvector stays in the image for later; RAG is out of MVP
--   raw SSE chunk stream     only the final message content and status are persisted
--   system prompts           maintained as Git-tracked files under
--                             backend/prompts/


-- ---------------------------------------------------------------------------
-- INDEXES
-- ---------------------------------------------------------------------------
-- Postgres automatically creates an index for every PRIMARY KEY and UNIQUE
-- constraint. Those already cover:
--
--   conversations (id)
--   messages (id)
--   messages (conversation_id, turn_id, role)
--   conversation_summaries (conversation_id)
--   llm_calls (id)
--
-- Explicit indexes created above for application queries:
--
--   conversations (updated_at, created_at, id)
--       WHERE deleted_at IS NULL             supports active conversation
--                                            listing ordered by most recent
--                                            activity. Its leftmost-prefix
--                                            structure also supports ordering
--                                            by updated_at alone or by
--                                            updated_at and created_at.
--                                            Soft-deleted conversations are
--                                            excluded from this partial index.
--
--   messages (conversation_id, id)           loads a thread's messages in ID
--                                            order and supports cutoff queries
--                                            such as id > through_message_id.
--
--   llm_calls (conversation_id, created_at)  fetches per-conversation usage
--                                            and call history chronologically.
--
-- Not added yet — wait until the query exists and check with EXPLAIN ANALYZE:
--
--   llm_calls (message_id)                   DEFERRED: reverse lookup from a
--                                            message to its LLM call. Not needed
--                                            until a UI or debug endpoint inspects
--                                            per-message calls.
-- ---------------------------------------------------------------------------
