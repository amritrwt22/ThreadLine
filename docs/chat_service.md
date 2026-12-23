# Threadline — Chat Service Design

**Document status:** Design in progress; implementation plan established  
**Implementation status:** Schema and repository work may begin for the accepted decisions. Do not wait for every deferred service/API detail to be finalized. Implement in small, verified phases and update this document as decisions are made.  
**Scope:** Chat orchestration, its database schema/repositories, and later coordination with the FastAPI chat route, context construction, Gemini, and summarization. The API route does not exist yet.

---

## 1. Purpose

This document is the working design record for Threadline's chat orchestration layer.

It has three purposes:

1. Record decisions that have already been agreed upon.
2. Separate accepted decisions from proposals and deferred questions.
3. Provide a phased implementation plan so accepted work can proceed without waiting for unrelated future decisions.

Do not treat a proposal or an open question in this document as an accepted design decision. Update the decision log when a choice is made, including its rationale and trade-offs.

### Design principles

- `chat_service.py` orchestrates a chat turn; it does not absorb the responsibilities of other components.
- Repositories execute SQL using a supplied connection. They do not acquire connections or commit/roll back transactions.
- Services own transaction boundaries.
- Do not hold a database connection or transaction while waiting for Gemini.
- Normal generation and streaming should share the same business lifecycle rather than become two independent chat implementations.
- Preserve original messages. Summarization must not replace or delete them.
- Keep the MVP straightforward. Do not introduce queues, distributed locks, or execution frameworks without a demonstrated need.
- Frontend controls improve usability; backend/database checks remain the correctness boundary.
- Decide and apply a finite generation timeout so a normally running process cannot leave a generation active forever. Separately decide how the MVP handles records stranded by a process crash.
- Research industry practices, but choose the design that fits Threadline's actual requirements and scale.

---

## 2. Component Responsibilities

| Component | Responsibility | Must not own |
|---|---|---|
| FastAPI chat route | Validate the API request, call the chat service, translate results/errors into HTTP or SSE events. | SQL, transaction orchestration, prompt construction, direct Gemini calls. |
| `chat_service.py` | Coordinate the chat-turn lifecycle, call collaborating components, own chat transaction boundaries, and define the service result/error contract. | Raw SQL, prompt construction, context-selection policy, provider-specific model setup, summary generation. |
| `context_builder.py` | Load the summary and relevant original messages, apply context-selection/budget rules, and build LangChain messages for the model. | Calling Gemini, persisting messages, managing chat-turn transactions. |
| `gemini_client.py` | Expose configured Gemini invocation, streaming, token counting, model metadata, and client cleanup. | Conversation persistence, deciding what context to send, chat workflow decisions. |
| Repositories | Perform database reads/writes using a supplied connection. | Acquiring connections, committing/rolling back, calling Gemini, orchestration. |
| `summary_service.py` | Decide whether summarization is due; select, generate, and persist the rolling summary. | Invalidating or rolling back an already completed chat response. |

The chat service should coordinate these components through explicit, agreed interfaces. It should not duplicate their internal logic.

---

## 3. Accepted Baseline: Chat Turn Lifecycle and Message States

**Decision status:** Accepted as the baseline design for further design work. Validate details against the actual schema and repository contracts before implementation.

### 3.1 User message lifecycle

1. A user submits a message for an existing conversation.
2. The request and conversation are validated.
3. The user message is persisted with a completed status.
4. The accepted user message remains persisted even if the subsequent model generation fails.

A failure in Gemini must not erase a valid user message that the application has already accepted and committed.

### 3.2 Assistant message lifecycle

Create an assistant message record before invoking Gemini. This provides a persistent message ID and a record of an attempted response.

The conceptual state machine is:

```text
                 generation succeeds
    STREAMING --------------------------> COMPLETED
         |
         | generation fails or is
         | interrupted and failure
         | is observed by the application
         v
       FAILED
```

- `STREAMING` is the persisted initial status for an assistant message while a user-facing streamed response is being generated.
- `COMPLETED` means generation finished and the complete assistant response was successfully persisted.
- `FAILED` means generation did not complete successfully. Where partial output exists, it may be retained for display/debugging, but it is not a completed assistant response and must not be treated as one in future model context.

**Accepted clarification:** Keep the existing persisted status `streaming`. Do not rename it to `in_progress`. In Threadline's current chat flow, user-facing responses are streamed; internal operations such as summarization use `ainvoke()` and do not need assistant message records. Revisit a generic `in_progress` state only if a real non-streaming or queued user-facing generation use case is introduced.

### 3.3 Shared lifecycle for normal and streaming generation

Streaming is a delivery mechanism, not a separate chat-turn business workflow.

- Normal generation receives a complete model response.
- Streaming generation receives incremental chunks, forwards them to the caller, and accumulates the response in application memory.
- Both paths converge on the same response-finalization and successful-persistence logic.
- Do not write every streamed token/chunk to PostgreSQL. Persist the completed response once. Partial output persistence on interruption remains an open decision under Section 6.

### 3.4 Failure visibility and conversation history

- A failed/incomplete assistant message must never be represented as a successful response.
- A failed invocation should have a failed LLM-call record, even if no assistant content was generated.
- The user message remains persisted after generation failure.
- Summarization's complete-exchange selector must not count an unsuccessful assistant response as a completed user-assistant exchange.
- Failed turns remain visible in full conversation history, but neither message from a failed turn is included in future LLM context or summarization. Context and summarization selection require a completed user-assistant pair sharing the same `turn_id`.

**Implemented history/context changes**

- `get_conversation_messages()` continues to provide the paginated conversation history, including failed messages, for display in the UI.
- `get_messages_after_id()` and `get_all_completed_messages()` select complete same-`turn_id` pairs for LLM context and accept an exclusive `before_message_id` boundary.
- `get_messages_for_summarization()` selects completed user-assistant pairs by `turn_id`, not message adjacency.
- `build_chat_context()` receives the current user message ID and passes it as `before_message_id`, preventing the current message from being duplicated in prior context.

These changes are recorded in the message-repository and context-builder commits. The context-selection behavior is implemented; context-budget policy remains open under D3.

### 3.5 Initial assistant record and user message transaction

The implemented T1 path persists the user message and assistant placeholder together in one transaction, with both rows sharing a `turn_id`; T1 also advances `conversations.latest_turn_id`. The existing `turn_persistence.py` updates conversation activity in this same flow. Transaction behavior still needs focused verification when tests are addressed.

Token counting must not hold a database transaction open while calling Gemini. Its failure policy remains under D7. If any T1 database operation fails, the entire T1 transaction rolls back.

### 3.6 One active generation per conversation

**Accepted behavior:** A conversation can have at most one active assistant generation at a time. While its assistant message is in the `streaming` state, the frontend disables sending another message in that same conversation and displays a generating state. Whether to provide an explicit Stop control and what it does remain open under D5 and D6.

This is a per-conversation restriction. It does not decide how many different conversations may generate at once; cross-conversation capacity is open under D13. The desired UI state when returning to a conversation with an active generation is part of the reopen behavior in D6.

The frontend state is only a usability measure. The backend must independently reject a second send for a conversation that already has an active generation. T1 locks the conversation row, validates the expected turn head, and checks for an active generation before inserting. A partial unique index is proposed as an additional database safeguard and must be validated against the actual schema.


### 3.7 Strict stale-tab rejection and conversation head

**Accepted behavior:** Threadline has one shared, linear persisted history per conversation. It does not create per-tab histories, branches, merge operations, or last-writer-wins continuations.

Every submission for an existing conversation includes `expected_previous_turn_id`, the latest turn represented in that tab's loaded history. An empty conversation sends `null`. Inside T1, after locking the active conversation row, the service compares this value with `conversations.latest_turn_id`.

- Match: the request may continue through the remaining T1 guards.
- Mismatch: reject as stale before inserting either message and before invoking Gemini.
- The stale tab reloads canonical persisted history and restores the rejected prompt in the composer. It must not automatically resubmit.

`conversations.latest_turn_id` means the latest **accepted** turn, including a turn whose assistant is still `streaming` or has become `failed`. It advances in T1 and does not move backwards on generation failure. An empty conversation has a `NULL` head.

### 3.8 Explicit relationship between the two messages in a turn

**Accepted behavior:** One logical chat turn is represented by exactly two rows in `messages`: one `user` row and one `assistant` row sharing the same `turn_id`.

The rows remain separate because their content, status, and token-count lifecycles differ. T1 inserts both rows atomically. The assistant row starts as `streaming` and later becomes `completed` or `failed`; both rows retain the same `turn_id`.

Do not infer the user/assistant relationship from adjacent message IDs. The exact `turn_id` type/generation mechanism and database constraints must be selected after inspecting the existing schema and migration conventions. The intended invariant is one user row and one assistant row per `(conversation_id, turn_id)`.

### 3.9 T1 conversation lock and accepted-turn transaction

**Accepted behavior:** Every new turn for an existing conversation performs the following short transaction:

1. Begin T1.
2. Lock the active conversation row using `SELECT ... FOR UPDATE`.
3. Resolve a recognized duplicate request before stale-head validation once the D8 request-key contract is implemented. This is required to make retries safe; the exact key/response contract remains open.
4. Compare `expected_previous_turn_id` with `conversations.latest_turn_id`; reject stale requests without inserts.
5. Check whether an assistant generation is already active; reject as busy if so.
6. Allocate a new `turn_id`.
7. Insert the completed user row and streaming assistant placeholder with that same `turn_id`.
8. Update `conversations.latest_turn_id` to the new turn ID.
9. Update user activity timestamp in T1 if confirmed by the existing repository/schema contract; the existing `turn_persistence.py` currently performs this operation as part of turn creation.
10. Commit and release the row lock.
11. Only after commit, build context and invoke Gemini. Do not hold a DB connection, transaction, or row lock during model generation.

If any T1 write fails, the whole transaction rolls back. A stale or busy request inserts neither message and does not invoke Gemini. For a conversation created in the same transaction, its inserted row is already locked; a second lock query is unnecessary.

**Backend enforcement:** Frontend disabling is not sufficient. Keep the conversation row lock and active-generation check in the backend. Validate the proposed partial unique index against the actual schema before adopting it:

```sql
CREATE UNIQUE INDEX one_streaming_assistant_per_conversation
ON messages (conversation_id)
WHERE role = 'assistant' AND status = 'streaming';
```

The index is a proposed additional invariant, not yet an accepted schema decision. A database constraint is useful as a final guard even when the UI is disabled and the service checks first.

---

## 4. Chat Turn Flow

### 4.1 Mermaid sequence / workflow diagram

```mermaid
flowchart TD
    A[Submit prompt + expected_previous_turn_id] --> B[Begin T1]
    B --> C[Lock active conversation row]
    C --> D{Duplicate request already accepted?}
    D -->|Yes| E[Return existing turn; no new generation]
    D -->|No| F{Expected turn ID matches latest_turn_id?}
    F -->|No| G[Reject stale; no inserts]
    F -->|Yes| H{Assistant generation active?}
    H -->|Yes| I[Reject busy; no inserts]
    H -->|No| J[Allocate turn_id]
    J --> K[Insert user completed + assistant streaming]
    K --> L[Advance latest_turn_id and update activity]
    L --> M[Commit T1; release lock]
    M --> N[Build context; invoke Gemini outside transaction]
    N --> O[Stream chunks and accumulate in memory]
    O --> P{Generation outcome?}
    P -->|Success| Q[Successful finalization transaction]
    Q --> R[Persist assistant completed + usage/counter]
    R --> S[Commit; emit completion if subscribed]
    S --> T[Trigger summarization after commit, if due]
    P -->|Failure/timeout| U[Failure-recording transaction]
    U --> V[Persist assistant failed + failed call if Gemini invoked]
    V --> W[Commit; emit error if subscribed]
```

The duplicate-request branch is a required future integration point. Its request-key/replay contract remains open in D8. Startup recovery for a process crash is deferred; see D5.
### 4.2 Plain-text equivalent

```text
SUBMIT PROMPT + expected_previous_turn_id
        |
        v
BEGIN T1 AND LOCK ACTIVE CONVERSATION ROW
        |
        v
RECOGNIZE DUPLICATE REQUEST (D8 CONTRACT TO BE IMPLEMENTED)
        |
        v
COMPARE expected_previous_turn_id WITH latest_turn_id
        |                              |
      MATCH                         MISMATCH
        |                              |
        v                              v
CHECK ACTIVE GENERATION          REJECT STALE; INSERT NOTHING
        |                              |
   +----+----+                         v
   |         |                   FRONTEND REFRESHES HISTORY
  FREE      BUSY                 AND RESTORES PROMPT
   |         |
   v         v
ALLOCATE   REJECT BUSY; INSERT NOTHING
turn_id
   |
   v
INSERT USER + ASSISTANT PLACEHOLDER WITH SAME turn_id
UPDATE latest_turn_id + USER ACTIVITY
   |
 COMMIT; RELEASE LOCK
   |
   v
BUILD CONTEXT + INVOKE GEMINI (NO DB CONNECTION HELD)
   |
   v
STREAM CHUNKS; ACCUMULATE IN MEMORY
   |
   +-----------------------------+
   |                             |
 SUCCESS                    FAILURE / TIMEOUT
   |                             |
   v                             v
FINALIZATION TX             FAILURE TX
- assistant completed       - assistant failed
- successful LLM call       - failed LLM call if invoked
- counter update            - preserve user message
   |                             |
 COMMIT                        COMMIT
   |                             |
   +-------------+---------------+
                 |
                 v
       Emit terminal event if subscribed; disconnect behavior remains open (D6)
       Trigger summarization after success commit if due
```

A stale or busy request inserts neither message and does not start response generation. Browser disconnect, explicit Stop, and process-crash behavior remain separate questions under D5 and D6.
### 4.3 T1 and stale-tab workflow

```mermaid
flowchart TD
    A[Submit prompt + expected_previous_turn_id] --> B[Begin T1]
    B --> C[Lock active conversation row]
    C --> D{Recognized duplicate request?}
    D -->|Yes| E[Return existing accepted turn; do not generate again]
    D -->|No| F{Expected turn ID equals latest_turn_id?}
    F -->|No| G[Reject stale; insert nothing]
    F -->|Yes| H{Assistant generation active?}
    H -->|Yes| I[Reject busy; insert nothing]
    H -->|No| J[Allocate turn_id]
    J --> K[Insert user completed + assistant streaming with same turn_id]
    K --> L[Advance latest_turn_id]
    L --> M[Commit T1 and release lock]
    M --> N[Build context and invoke Gemini outside transaction]
```

The duplicate-request check is an integration point: duplicate recognition must precede stale-head validation, but the exact idempotency key and replay response remain open in D8. Until D8 is implemented, do not claim that HTTP retries are duplicate-safe.

### 4.4 Multi-tab example

All tabs initially show history through Turn 10.

```text
Tab A submits expected_previous_turn_id = 10
  T1 locks conversation; head is 10; accepts Turn 11; commits head = 11.

Tab B submits expected_previous_turn_id = 10
  T1 waits for A's lock; then sees head = 11; rejects as stale.
  No messages are inserted and Gemini is not called.
  Frontend reloads history and restores B's prompt in the composer.

Tab C submits expected_previous_turn_id = 10
  Also rejected as stale; no inserts and no Gemini call.
```

A tab that has already loaded Turn 11 may match the head, but it is still rejected as busy while Turn 11's assistant is `streaming`. The stale-head check and active-generation check solve different problems.


### 4.5 Assistant message state diagram

```mermaid
stateDiagram-v2
    [*] --> STREAMING: assistant record created
    STREAMING --> COMPLETED: generation succeeds and response is persisted
    STREAMING --> FAILED: generation fails or interruption is recorded
    COMPLETED --> [*]
    FAILED --> [*]
```

There is no transition from `FAILED` to `COMPLETED` in the initial design. A user retry is a separate request/attempt unless a later idempotency design explicitly defines otherwise.

---

## 5. Related Existing Design Constraints

The following existing Threadline decisions must be preserved unless deliberately revisited:

- The user message is retained if Gemini generation fails.
- The database connection is released before model invocation.
- Assistant completion and its successful LLM-call record should be persisted consistently.
- Failed LLM calls are recorded in a fresh transaction after any failed transaction has rolled back.
- The assistant message's token count comes from model usage metadata where possible, with token counting as a fallback where required.
- `unsummarized_token_count` represents known tokens in completed exchanges beyond the current summary checkpoint. Do not increment it for an incomplete turn.
- The counter increment returns the updated value. Summarization can be triggered after commit using that returned value without re-reading the counter.
- Summarization happens after the successful chat response has been persisted. A summarization failure must not invalidate that response.
- Adding an assistant message or updating a summary must not refresh `conversations.updated_at`; user activity does.
- Original messages remain available after summarization.

These constraints come from the existing Threadline architecture and repository decisions. Confirm the exact repository function signatures before implementing the orchestrator.

---

## 6. Pending Design Decisions and Research Backlog

Each topic below should be researched and agreed upon before implementation. Add the outcome to the Decision Log (Section 8), then update the relevant diagrams and sections.

### D1. Transaction boundaries and persistence atomicity

**Questions to resolve**

- Should user-message insertion, assistant-placeholder insertion, and conversation activity update occur in one transaction?
- Should user token counting happen before that transaction, inside the request path before persistence, or be handled with a fallback if counting fails?
- Should assistant finalization, successful LLM-call recording, and counter increment be one atomic transaction?
- If assistant finalization succeeds but LLM-call insertion fails, should the whole transaction roll back?
- If generation succeeds but the final database transaction fails, what should the client receive and how should the attempt be represented?
- How should a failed-call record be persisted if the database itself is unavailable?

**Research targets**

- Transactional outbox and unit-of-work concepts (determine whether either is necessary; do not assume it is).
- Database transaction patterns around external API calls.
- Public engineering guidance on durable request acceptance and failure recording.

**Research findings (public documentation)**

- PostgreSQL transactions make related writes atomic: other sessions do not see an intermediate state where only some of the related updates have been applied. A successful `COMMIT` makes the changes visible and durable. See [PostgreSQL `BEGIN`](https://www.postgresql.org/docs/current/sql-begin.html) and [PostgreSQL `COMMIT`](https://www.postgresql.org/docs/current/sql-commit.html).
- Psycopg 3's `Connection.transaction()` commits when its block exits normally and rolls back when an exception escapes. The pool's `connection()` context returns the connection to the pool and commits/rolls back any transaction left open. See [Psycopg transaction management](https://www.psycopg.org/psycopg3/docs/basic/transactions.html) and [Psycopg connection pools](https://www.psycopg.org/psycopg3/docs/advanced/pool.html).
- Psycopg explicitly warns that leaving a connection idle in a transaction for a long time is undesirable; locks may remain held and database maintenance can be affected. This supports releasing the connection before waiting on Gemini.
- OpenAI and Anthropic publish model API streaming/event contracts, but those public API documents do not specify their proprietary internal database transaction design. We should not infer that internal architecture from their API behavior.

**Threadline recommendation (proposed; awaiting agreement)**

Use three short transaction phases, separated by the Gemini network call:

1. **Initial transaction:** validate the active conversation within the transaction; insert the user message as `completed`; insert the assistant placeholder as `streaming`; update `conversations.updated_at`; commit all three writes together. If this transaction fails, roll back all three and do not invoke Gemini.
2. **Generation phase:** build context and invoke Gemini only after the initial transaction has committed. Do not hold a pooled connection or open transaction while awaiting the model. Token counting that calls Gemini is also external work and should happen outside database transactions; its failure policy belongs to D7.
3. **Successful finalization transaction:** atomically finalize the assistant message as `completed`, insert the successful `llm_calls` record, and increment `unsummarized_token_count` by the completed exchange's known user + assistant token counts. If any write fails, roll back the whole transaction so the database cannot show a completed assistant message with a missing call record or an out-of-sync counter.
4. **Generation-failure transaction:** after the generation failure is observed, use a fresh connection/transaction to mark the assistant message `failed` (retaining partial content only if the later interruption decision permits it) and insert a failed LLM-call record. The original user message remains committed. Only create an LLM-call record if a model invocation was actually attempted; a context-building failure is an application failure, not a failed Gemini invocation.
5. **Model success followed by database failure:** do not mislabel the successful Gemini invocation as a model failure. The successful-finalization transaction should roll back as a unit; the assistant placeholder may remain `streaming`, and the client must not receive a durable-completion signal. Retry/reconciliation and stale-placeholder cleanup remain open under D5, D6, and D8.

**Important dependency:** `count_tokens()` itself calls Gemini. Perform it before opening the short initial write transaction; decide separately under D7 whether a token-counting failure blocks message acceptance or permits a missing/estimated count.

**Decision status:** Proposed. Confirm or revise before treating D1 as accepted.

### D2. Request validation, ordering, and conversation semantics

**Accepted behavior**

- At most one assistant generation may be active per conversation. The frontend disables Send while that conversation is generating, but the backend independently enforces the rule.
- Each submission includes `expected_previous_turn_id`, the latest turn shown in the submitting tab (`null` for an empty conversation).
- T1 locks the active conversation row before comparing the expected turn with `conversations.latest_turn_id`.
- A matching head may proceed; a mismatch is rejected as stale without inserting messages or invoking Gemini.
- On stale rejection, the frontend reloads canonical history and restores the rejected prompt for explicit resend. It does not auto-resubmit.
- `latest_turn_id` is the latest accepted turn, including streaming and failed assistant states.
- A user and assistant message share one explicit `turn_id`; both are created atomically in T1.

**Still to define / verify**

- Exact service/API conflict types and response payloads for stale versus busy requests (the route does not exist yet).
- Confirm through tests that a failed generation permits a new turn once its assistant row is no longer `streaming`.
- Exact idempotency key and duplicate-request response (D8). Duplicate recognition must occur before stale-head validation.
- Validate the `turn_id` constraints and the proposed active-generation partial unique index against the actual schema and migration conventions.

**Decision status:** Core behavior accepted. API response contract and schema-level enforcement details are implementation tasks, not reasons to delay the initial schema/repository work.

### D3. Context handoff and failed-turn treatment

**Implemented behavior**

- `build_chat_context()` receives the ID of the newly persisted user message as the exclusive `before_message_id` boundary. The current input is passed to the prompt separately.
- It returns the existing summary separately from chronological LangChain history messages.
- Context history and summarization selection require completed user-assistant pairs with the same `turn_id`. Failed turns remain visible in UI history but are excluded from both.

**Questions to resolve**

- How should the context budget account for the system prompt, current user message, summary, recent history, and output reservation?
- What should happen when the assembled context exceeds the configured model limit: trim older complete turns, reject the request, or use another policy?
- Should provider/model token counting be used on the final assembled messages, and what is the fallback if counting fails?

**Research targets**

- Context-window management and conversation-history patterns from OpenAI, Anthropic, Google, and LangChain.
- Message trimming and complete-turn selection patterns.
- Whether provider/model token counting should be used on the final assembled messages.

**Decision status:** Failed-turn selection and the current-message boundary are implemented. Context budgeting and token-count failure behavior remain open.

### D4. Normal invocation and streaming architecture

**Questions to resolve**

- What should the public service interface look like for normal invocation and streaming?
- Should a single internal orchestration function accept a generation strategy, or should two public functions share smaller lifecycle operations?
- Where should streamed chunks be accumulated?
- What event format should the service emit to FastAPI: raw text chunks, typed events, or another result shape?
- How do we capture final usage metadata when stream chunks do not all carry complete usage information?
- How do we prevent retrying a stream after partial output has already reached the user?

**Research targets**

- OpenAI streaming event conventions.
- Anthropic message/content-block streaming events.
- Gemini streaming response behavior and usage metadata.
- LangChain `astream()` and chunk aggregation semantics.
- SSE event design and terminal completion/error events.

**Decision status:** Open. Accepted principle: one shared business lifecycle, not two independent chat implementations.

### D5. Assistant message states, generation timeout, and process recovery

**Accepted baseline**

- Keep persisted assistant states as `streaming`, `completed`, and `failed`; no separate `in_progress` state is needed.

**Questions to resolve**

- What finite generation timeout is appropriate, and should there also be an idle/no-chunk timeout?
- How should a timeout be recorded when PostgreSQL is available, and what should the client see?
- Should the MVP recover `streaming` rows stranded by an application crash, or explicitly accept that such a row may block the conversation until manually resolved?
- If recovery is required, how can it distinguish genuinely active work from abandoned work?
- Whether explicit Stop uses `failed` or a future `cancelled` state.
- Whether partial assistant output is persisted on timeout, explicit cancellation, or provider failure.

**Decision status:** Assistant status values are accepted. Timeout, process recovery, partial-output, and Stop policies remain open.

### D6. Failure, Stop, and tab close/reopen behavior

**Questions to resolve**

- Which failures are distinguishable at the service boundary: validation, database, timeout, rate limit, provider error, stream interruption, client disconnect, and persistence failure?
- Which failures should be recorded as failed LLM invocations?
- A desired product outcome is that closing/navigating away from a browser tab does not lose an accepted turn: when the user returns, its assistant message should be completed or still generating. What behavior should apply to a transient SSE/network disconnect?
- If the user returns while generation is still active, is a visible generating state sufficient, or must the UI also recover partial text produced while away?
- How should explicit Stop differ from closing a tab or losing the network?
- If generation is cancelled, how do we persist the assistant state and LLM-call record?
- If a client disconnects after the model has completed but before the final database commit, what is the desired behavior?
- What happens if the backend process stops during generation? Is a stuck `streaming` row an acceptable MVP limitation, or is recovery required?
- What safe error information should be returned to the frontend?

**Research targets**

- FastAPI/ASGI cancellation semantics.
- SSE disconnect behavior.
- Cancellation handling for asynchronous generators and LangChain streams.
- Provider timeout and error classifications.

**Decision status:** The user-stated goal is to preserve an accepted turn across browser-tab closure. Disconnect handling, partial-output recovery, explicit Stop, and backend-process failure behavior remain open. No task manager, queue, or stream-resumption architecture is approved.

### D7. LLM call records, usage, and latency

**Questions to resolve**

- Precisely when does an LLM call record get created: before invocation, after success, or in a separate failure path?
- How do we ensure failed invocations are recorded even when no assistant output exists?
- What fields should `llm_calls` capture for chat generation?
- Where should latency timing begin and end?
- Which usage metadata fields are reliable for normal invocation and streaming?
- What is the fallback when input/output usage is missing?
- Should user-message token counting be a separate provider call, and what happens if that call fails?
- How do we avoid accidentally counting the same tokens twice?

**Research targets**

- OpenAI, Anthropic, and Gemini usage metadata semantics.
- LangChain response and streaming metadata behavior.
- LLM observability patterns: operation IDs, duration, usage, status, and error metadata.

**Decision status:** Open. Existing `llm_calls` repository contract and database schema must be inspected before finalizing.

### D8. Idempotency, retries, and duplicate requests

**Questions to resolve**

- How does the backend recognize a frontend retry of the same submitted message?
- Do we need a client-generated request/idempotency key in the MVP?
- What is the difference between retrying a failed HTTP request and intentionally resubmitting a prompt?
- Which operations are safe to retry?
- How do we prevent duplicate user/assistant records?
- Can model generation itself be retried, and under what conditions?
- What should happen when a database commit succeeded but the client never received the response?

**Research targets**

- HTTP idempotency-key patterns.
- At-least-once delivery and duplicate suppression.
- Retry/backoff guidance for external APIs.
- Why retrying after partial streamed output is different from retrying before output.

**Decision status:** Open. Prefer the simplest mechanism that protects actual user-visible workflows.

### D9. Summarization integration and post-response work

**Questions to resolve**

- At precisely which point is `trigger_summarization()` called?
- Is the successful response considered complete before summarization begins?
- Should summarization be awaited before returning from a non-streaming request?
- For streaming, should the completion event be sent before summarization starts?
- How are summarization exceptions isolated and logged?
- What happens if the process exits after the chat commit but before summarization is triggered?
- Is a missed summarization trigger acceptable for the MVP, given the counter is persisted and can be checked later?

**Research targets**

- Post-commit hooks and best-effort post-response work.
- In-process background execution versus durable task queues.
- FastAPI background task limitations and lifecycle behavior.

**Decision status:** Open in detail. Existing principle: summarization failure must not invalidate a completed chat response; summarization follows successful persistence.

### D10. Service interface and return/event contracts

**Questions to resolve**

- What public functions should `chat_service.py` expose?
- Should normal chat return a structured result containing user message, assistant message, and usage metadata?
- Should streaming expose typed events such as started, token, completed, and error?
- Which IDs and metadata does the API need?
- Which exceptions should the service raise versus encode as terminal stream events?
- How will API routes distinguish a model failure from a persistence failure?
- Is authenticated user ownership in MVP scope? The current schema defers user ownership; if authentication is added, the API must verify access to the requested conversation.
- What input-size and validation errors must be returned before a turn is accepted?

**Research targets**

- Service-layer result contracts in Python applications.
- Typed event models and SSE serialization patterns.
- FastAPI exception handling and streaming response design.

**Decision status:** Open.

### D11. Database enforcement of per-conversation concurrency and turn ordering

**Accepted behavior**

- T1 locks the active conversation row with `SELECT ... FOR UPDATE` before head validation or message insertion.
- T1 compares `expected_previous_turn_id` with `conversations.latest_turn_id` while holding the lock.
- T1 inserts one user row and one assistant placeholder sharing a `turn_id`, advances `latest_turn_id`, and commits these changes atomically.
- The lock is released at T1 commit and is never held during Gemini generation.
- The frontend disables Send while generating, but backend enforcement remains mandatory.

**Proposed additional database guard**

```sql
CREATE UNIQUE INDEX one_streaming_assistant_per_conversation
ON messages (conversation_id)
WHERE role = 'assistant' AND status = 'streaming';
```

This partial unique index would make it impossible to persist two `streaming` assistant rows for one conversation, even if an application-level check is bypassed. Verify existing data and migration conventions before adding it. The row lock and expected-head comparison solve stale/concurrent acceptance; the partial unique index is an additional active-generation invariant, not a replacement for those checks.

**Implementation checks**

- Verify all paths that create chat messages follow the same conversation-lock protocol.
- Verify one user and one assistant row per `(conversation_id, turn_id)` with appropriate constraints.
- Verify how the `conversations.latest_turn_id` reference is represented without introducing an invalid circular FK or migration ordering problem.
- Resolve startup-recovery scope under D5; it is not yet agreed as either an MVP requirement or a deferral.

**Decision status:** Row-lock/head-validation/turn-insertion behavior accepted. Partial unique index and exact constraints remain to be validated against the actual schema.

### D12. Observability and correlation

**Questions to resolve**

- What identifiers should tie together an API request, user message, assistant message, and LLM call?
- Which events should be logged at INFO, WARNING, and ERROR?
- Should latency be stored in `llm_calls`, logs, or both?
- What content must never be written to logs?
- Which metrics are needed for the MVP?

**Research targets**

- Correlation IDs and structured logging.
- LangChain callbacks and tracing.
- Privacy-aware LLM observability practices.

**Decision status:** Open. Basic application logging and persisted LLM-call records are in scope; a full metrics platform is not.

### D13. Concurrency across different conversations and capacity

**Questions to resolve**

- Should separate conversations generate independently at the same time? The per-conversation lock does not impose an application-wide limit.
- Is there a maximum number of simultaneous generations per user or across the application, based on Gemini limits and available server resources?
- If capacity is reached, should the request be rejected before T1 accepts the turn, or wait in a queue? A queue would require representing an accepted-but-not-yet-generating turn and is not part of the current status model.
- How should provider rate limits (for example, HTTP 429 responses) be reported and retried?
- Does token counting before T1 need to be included in the same capacity/rate-limit policy?

**Research targets**

- Gemini API rate limits and quota behavior for the configured model/account.
- Simple bounded-concurrency/backpressure patterns suitable for the current deployment.
- User-visible behavior in comparable chat products when multiple conversations are generating.

**Decision status:** Open. No global limit, queue, or cross-conversation lock has been selected.

---

## 7. Phased Implementation Plan

The goal is to implement accepted decisions in a safe order, not to finish every design discussion before writing code. Keep each phase small, inspect the actual repository/schema before changing it, and update this plan when a real codebase detail changes the design.

### Phase 0 — Inspect the current codebase and establish the baseline

Before editing schema or repositories, inspect the actual files and record their current interfaces. Do not infer signatures from this document.

Required files/context:

- Database schema and migration files for `conversations`, `messages`, `summaries`, and `llm_calls`.
- Migration configuration and the latest migration(s), including how constraints/indexes are added.
- `backend/db/repositories/message_repository.py`.
- `backend/db/repositories/conversation_repository.py`.
- `backend/services/chat/turn_persistence.py` (creates the user + assistant pair with a shared `turn_id` and updates conversation activity; `chat_service.py` owns the T1 lock/stale/busy checks).
- Existing `context_builder.py` and its tests.
- Existing `gemini_client.py` and its tests.
- `summary_service.py` and summarization/message-selection repository functions.
- Database pool/settings/lifespan setup and test fixtures.
- Existing tests for conversations, messages, summaries, and LLM calls.

Confirm the actual schema, FK relationships, ID types, transaction patterns, repository return values, and test conventions. No API route exists yet; do not plan around an existing route.

### Phase 1 — Review schema support for accepted turn semantics

The current `backend/db/schema.sql` already defines `messages.turn_id`, `conversations.latest_turn_id`, and uniqueness for one message per role per conversation turn. Review those definitions against the accepted behavior rather than adding them again. Before the schema becomes persistent production data:

1. Confirm the existing `turn_id` generation and `latest_turn_id` relationship are valid for the intended data lifecycle.
2. Define safe backfill behavior if existing messages must be migrated; do not assume adjacent rows are valid pairs.
3. Validate the existing `(conversation_id, turn_id, role)` uniqueness constraint.
4. Decide whether to add the proposed partial unique index for one `streaming` assistant per conversation after checking existing data.
5. Keep the current message status values unless a separate accepted decision changes them.

The schema setup script currently drops and recreates tables for MVP development. Numbered migrations and safe data backfills are needed before treating stored data as durable.

### Phase 2 — Review repository support

The current code already provides the T1 lock/head/active-generation checks and turn-pair persistence using supplied connections. Repositories must continue not to acquire connections or commit/rollback. Verify the following against the current schema and tests when validation work begins:

- Missing/deleted conversation behavior and row-lock semantics.
- Head updates and shared-turn insertion within T1.
- Active-generation checks and the proposed database-level safeguard.
- Assistant finalization/failure and rollback behavior at the service transaction boundary.

### Phase 3 — T1 orchestration (implemented; verification remains)

`turn_persistence.py` already creates both messages with a shared `turn_id`; `start_chat_turn()` currently performs T1 in this order:

1. Begin transaction and lock active conversation row.
2. Resolve duplicate request if/when the D8 request-key contract is implemented; duplicate recognition must precede stale-head validation.
3. Compare request `expected_previous_turn_id` with the locked `latest_turn_id`; reject stale submissions with no inserts.
4. Reject if an assistant generation is already active; do not rely only on frontend disabling.
5. Allocate `turn_id`.
6. Insert user `completed` + assistant `streaming` rows with the same `turn_id`.
7. Advance `latest_turn_id` and update user activity in the same transaction.
8. Commit. Only then begin context building and Gemini generation.

Focused tests remain to prove: stale and busy requests insert nothing; same-head concurrent requests serialize so only one is accepted; both messages and the head roll back together on failure; and no database connection/lock is held during Gemini.

### Phase 4 — Generation lifecycle and timeout

Implement the generation path after T1 is committed:

1. Build context through `context_builder.py`; do not duplicate context-selection logic in the service.
2. Invoke Gemini through the existing `gemini_client.py` interface, using `astream()` for user-facing chat.
3. Accumulate chunks in memory and deliver them to the subscriber through a service event contract to be finalized before route integration.
4. Decide and apply a finite generation timeout. Do not hold a database connection while waiting.
5. On success, use a fresh short transaction to persist the complete assistant response and associated usage/call/counter data according to the finalized D1/D7 transaction contract.
6. On observed timeout/provider/context failure, use a fresh transaction to mark the assistant failed; record a failed LLM call only if Gemini was actually invoked.
7. Honor the product goal that tab closure does not lose an accepted turn. Decide separately how SSE disconnect, explicit Stop, partial output, and process failure affect generation and persisted state; do not assume a particular task-ownership mechanism.

The timeout duration and restart-recovery policy remain open.

### Phase 5 — Context and summarization compatibility

- Complete-turn selection now uses `turn_id`, not message adjacency; failed turns are excluded from context and summarization while remaining in UI history.
- Ensure only completed user-assistant pairs count toward `unsummarized_token_count` and summarization.
- Verify how legacy rows with no `turn_id` are handled by the selectors.
- Keep `NULL token_count` as unknown, not zero.
- Preserve original messages; summary updates do not delete them.
- Keep summarization failure isolated from a successfully persisted chat response.

### Phase 6 — Service contract, API route, and frontend integration

The route does not exist yet. Design it only after the service contract is concrete.

- Define typed service inputs/results/events and errors for accepted, stale, busy, generation failure, and persistence failure.
- Add the FastAPI route and translate service events into SSE; keep SQL and direct Gemini calls out of the route. Decide the generation lifetime/ownership as part of D6 rather than assuming an architecture.
- Frontend sends `expected_previous_turn_id` with every submission.
- Disable Send for a conversation while its assistant is `streaming`; other conversations remain usable.
- On stale conflict, reload canonical history and restore the rejected prompt without auto-resubmitting.
- On busy conflict, preserve the prompt and show the generating state.
- Add request idempotency before exposing automatic HTTP retry behavior. The exact key/storage/replay contract remains D8; do not invent it or silently assume duplicate safety.
- Define the behavior for tab navigation, SSE disconnect, reconnecting to an active response, and explicit Stop under D6.
- Define safe request-size/context limits and validate that the conversation exists and is active before accepting a turn. Add user-ownership checks if authentication becomes part of MVP scope; the current schema defers ownership.

### Phase 7 — Potential later reliability work

These are not automatic deferrals; decide their scope based on the agreed MVP reliability requirements:

- **Startup recovery:** the need is open under D5. If deferred, document that a crash can leave a conversation blocked by a stale `streaming` row; a generation timeout cannot handle a process that is no longer running.
- **Durable background execution:** no queue or durable worker is selected. Revisit only if the agreed browser-close, process-restart, or deployment requirements cannot be met with a simpler design.
- **Durable post-commit summarization trigger/outbox:** revisit only if best-effort triggering plus the persisted counter is insufficient.
- **Advanced observability/metrics:** add only what is useful for debugging and operational confidence.

### LangChain usage boundaries

Use LangChain where it already provides meaningful model/message abstractions, not as a replacement for Threadline's service or persistence architecture:

- Keep `context_builder.py` returning LangChain `BaseMessage` objects (or the already established context structure) for model input.
- Use the configured chat model's `astream()` for incremental generation and `ainvoke()` for internal summarization.
- Aggregate streaming chunks using LangChain's supported chunk/message aggregation semantics where useful; inspect the installed LangChain version and actual Gemini integration behavior before choosing exact APIs.
- Use `AIMessage`/`AIMessageChunk` metadata and usage metadata where the provider integration exposes them; validate which fields are populated for the configured Gemini model.
- Consider LangChain callbacks/tracing for observability later, but do not make LangSmith or a tracing service a runtime dependency for the MVP.
- Do not introduce LangGraph, an agent, or a queue for this straightforward single-turn orchestration flow.

### What is allowed to remain open while implementation starts

The following do not block Phase 0–3 schema/repository/T1 work, provided interfaces are kept narrow and the open decisions are not silently guessed:

- Exact HTTP status codes and response payloads (needed before route integration).
- Exact idempotency key and duplicate replay contract (needed before automatic request retries/route production use).
- Partial-output persistence and explicit Stop terminal semantics (needed before finalizing cancellation UX).
- Exact startup-recovery scope (but the accepted limitation must be explicit before production use).
- Cross-conversation capacity policy (needed before enabling generation for multiple conversations).
- Durable task execution, durable summarization trigger, and advanced observability (deferred unless a concrete need appears).

The following must be settled at the point they become implementation dependencies: context-budget and token-count failure policies before relying on counts; finalization/failure transaction grouping before implementing those writes; timeout behavior before generation integration; and duplicate-request behavior before enabling automatic retries.

---

## 8. Decision Log

Use this table to record final choices. Add a short rationale and note the alternatives rejected.

| ID | Topic | Decision | Status |
|---|---|---|---|
| CHAT-001 | User message persistence | Persist accepted user message as completed; retain it if later generation fails. | Accepted baseline |
| CHAT-002 | Assistant record creation | Create assistant placeholder before model generation. | Accepted baseline |
| CHAT-003 | Assistant lifecycle | Persisted states: `streaming` → `completed` or `failed`. No failed → completed transition for the same attempt. No separate `in_progress` state in the current MVP. | Accepted |
| CHAT-004 | Streaming persistence | Accumulate streamed chunks in memory; do not persist every chunk/token. | Accepted baseline; interruption handling open |
| CHAT-005 | Shared normal/streaming workflow | Normal and streaming generation share the same business lifecycle and finalization logic. | Accepted baseline |
| CHAT-006 | Failed assistant output | Failed or partial output is never treated as a successful assistant response. | Accepted baseline |
| CHAT-007 | Summarization eligibility | Only completed user-assistant exchanges contribute to the summarization counter/selector. | Accepted and implemented in repository selection |
| CHAT-008 | Initial transaction composition | User + assistant placeholder and conversation activity update are performed atomically in T1. | Implemented; transaction verification remains |
| CHAT-009 | Context treatment of failed turns | Failed turns remain visible in full conversation history but are excluded from future LLM context and summarization; require a completed same-`turn_id` pair. | Accepted and implemented in repository selection |
| CHAT-010 | Generation termination and recovery | Decide finite/idle timeout behavior, partial-output and Stop semantics, and how to handle crash-stranded `streaming` rows. | Open |
| CHAT-011 | Per-conversation concurrency | At most one active assistant generation per conversation; T1 serializes acceptance, checks staleness and rejects an active generation. Frontend disabling is usability only. | Accepted; service guard implemented; DB guard pending |
| CHAT-012 | Active-generation database guard | A partial unique index on one `streaming` assistant per conversation is proposed as an additional safeguard; validate existing data and migrations before adding it. | Proposed |
| CHAT-013 | Browser tab closure | User-stated goal: closing/navigating away from a tab should not lose an accepted turn; on return the response may be completed or still generating. | Product goal recorded; disconnect details open |
| CHAT-014 | Generation lifetime and reconnect behavior | Decide what a network/SSE disconnect does, how a returning tab observes an active response, and whether partial output must be recovered. No execution architecture is approved. | Open |
| CHAT-015 | Cross-tab product observations | User-observed ChatGPT tab behavior is recorded as context only; it does not establish ChatGPT internals or change Threadline's strict stale-tab policy. | Observation recorded |
| CHAT-016 | Stale-tab submission validation | Send `expected_previous_turn_id`; compare it with `conversations.latest_turn_id` under the T1 conversation lock. Reject stale requests without inserts/model calls; refresh history and restore the prompt for explicit resend. | Accepted |
| CHAT-017 | T1 row lock and atomic turn acceptance | Lock the active conversation row before validating the head or inserting messages; insert the pair and advance the head in one transaction; release the lock before Gemini. | Accepted |
| CHAT-018 | Explicit turn relationship | Exactly one user row and one assistant row share a `turn_id` per logical turn; separate rows retain independent content/status/token lifecycles. | Accepted behavior; schema details to validate |
| CHAT-019 | Conversation-head semantics | `latest_turn_id` is the latest accepted turn, including streaming/failed turns; it advances in T1 and does not revert. Empty head is `NULL`. | Accepted |
| CHAT-020 | Duplicate request protection | A retry of an already accepted request must not create another turn or invoke Gemini again. Exact request key and replay contract remain open in D8. | Required behavior accepted; mechanism open |
| CHAT-021 | Generation timeout | Select a finite timeout and define how timeout failures are persisted and reported. | Open |
| CHAT-022 | Startup recovery | Decide whether the MVP must recover `streaming` rows stranded by process crashes or may accept the known blocked-conversation limitation. | Open |
| CHAT-023 | Current-message context boundary | Pass the current user message ID as exclusive `before_message_id`; context queries exclude it because the prompt supplies it separately. | Implemented in repository and context builder |
| CHAT-024 | Cross-conversation concurrency | Decide parallel-generation capacity across distinct conversations, any per-user/application limit, and reject-versus-queue behavior at capacity. | Open |

---

## 9. Research Notes Template

For each pending topic, add research findings using this template. Distinguish public documentation from inference about proprietary systems.

```text
### Topic: <decision ID and title>

#### Problem
<What problem are we solving and what can go wrong?>

#### Conventional approach
<How would we implement this with Python, SQL, and standard application code?>

#### Industry/public references
- <Source, date/version, link, relevant finding>
- <Source, date/version, link, relevant finding>

#### Alternatives
1. <Option A — behavior, advantages, disadvantages>
2. <Option B — behavior, advantages, disadvantages>

#### Threadline recommendation
<Recommended approach and why it fits the MVP>

#### Decision
<Final agreed behavior>

#### Consequences / trade-offs
<What this makes easier and what limitations remain>

#### Implementation implications
<Required schema, repository, service, API, or test changes>

Status: Open / Proposed / Accepted / Deferred
```

---

## 10. Implementation Readiness Checklist

Implementation can proceed incrementally. A checked item means it has been verified against the actual codebase and tests, not merely described in this document.

### Before schema/repository changes

- [ ] Inspect the current schema and migration conventions for all four tables.
- [ ] Inspect current repository interfaces and `turn_persistence.py`; do not invent function signatures.
- [ ] Decide safe migration/backfill behavior for existing messages before adding `turn_id` constraints.
- [ ] Confirm the `turn_id` type/generation mechanism and how `latest_turn_id` will reference it.
- [ ] Check existing data before adding the partial unique index for `streaming` assistants.

### T1 verification (implementation exists; tests are deferred)

- [ ] Repository can lock an active conversation row and expose its current head.
- [ ] Repository can insert both messages with one shared `turn_id`.
- [ ] T1 compares `expected_previous_turn_id` with `latest_turn_id` under the lock.
- [ ] Stale and busy requests roll back without inserting either message.
- [ ] T1 advances `latest_turn_id` atomically with the message pair.
- [ ] Tests cover rollback and concurrent same-head submissions.

### Before generation/finalization implementation

- [ ] Tests verify the implemented context boundary and failed-turn selection; context-budget policy remains open.
- [ ] Generation runs without a DB connection/transaction held.
- [ ] Timeout duration and failure policy are decided, then implemented and tested.
- [ ] Success/failure transaction composition and token-accounting policy are defined.
- [ ] Only completed turns contribute to summarization accounting.
- [ ] Summarization selector uses explicit turn relationships and handles legacy rows.

### Before API/frontend integration

- [ ] Service inputs/results/events/errors are defined.
- [ ] Stale versus busy response contract is defined.
- [ ] Idempotency key and duplicate replay behavior are defined before automatic retries are enabled.
- [ ] Tab-close, SSE-disconnect, reconnect, and explicit Stop behavior are defined.
- [ ] Cross-conversation capacity and at-capacity behavior are defined.
- [ ] API validates an active conversation and enforces request/context limits; add ownership checks if authentication is in MVP scope.
- [ ] Frontend refreshes stale history and restores the prompt without auto-resubmitting.

### Open or potentially deferred

- [ ] Startup recovery for crash-stranded `streaming` rows; defer only after explicitly accepting the resulting limitation.
- [ ] Durable background execution/queue, unless deployment requirements prove it necessary.
- [ ] Durable post-commit summarization delivery/outbox, unless best-effort triggering proves insufficient.
- [ ] Advanced tracing/metrics.

Startup recovery is not a prerequisite for the initial schema/T1 work, but its absence means a process crash can leave a conversation blocked by a stale `streaming` row. Decide whether this limitation is acceptable before production use.

## 11. Reference Documents

- Threadline project requirements and architecture: see the project requirements document, especially the service-layer responsibilities, chat-turn transaction flow, streaming requirements, context construction, and implementation rules.
- OpenAI API streaming guide: <https://platform.openai.com/docs/guides/streaming-responses>
- Anthropic Messages streaming guide: <https://docs.anthropic.com/en/api/messages-streaming>
- Gemini text generation guide: <https://ai.google.dev/gemini-api/docs/text-generation>
- LangChain streaming guide: <https://docs.langchain.com/oss/python/langchain/streaming>

These are research starting points, not claims that Threadline should copy any provider's internal architecture. Verify current documentation and package-version behavior when researching each decision.
