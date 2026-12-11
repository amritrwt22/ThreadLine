# Threadline — Chat Service Design

**Document status:** Design in progress  
**Implementation status:** Not started. `chat_service.py` implementation begins after the required design decisions are researched and agreed upon.  
**Scope:** `backend/services/chat_service.py` and its coordination with the FastAPI chat route, context construction, Gemini, repositories, and summarization.

This is the working design record for Threadline's chat orchestration layer. It records accepted decisions, keeps proposals separate from decisions, and tracks the remaining questions that must be resolved before implementation.

> **Status convention:** `Accepted` means explicitly agreed. `Proposed` means a recommendation exists but has not been accepted. `Open` means the behavior still needs research and a decision. Do not implement a proposal as though it were accepted.

---

## 1. Responsibilities and architectural constraints

`chat_service.py` orchestrates a chat turn. It must not absorb the responsibilities of the components it coordinates.

| Component | Owns | Must not own |
|---|---|---|
| FastAPI chat route | Validate API input, start/attach to a chat operation, and translate service events/results into HTTP or SSE. | SQL, transaction orchestration, prompt construction, direct Gemini calls, or the lifetime of generation after a client disconnects. |
| `chat_service.py` | Coordinate the chat-turn lifecycle, invoke collaborators, own chat transaction boundaries, manage generation independently of an SSE subscriber, and define service result/error contracts. | Raw SQL, prompt construction, context-selection policy, provider-specific model setup, or summary generation. |
| `context_builder.py` | Load the summary and relevant original messages, apply context-selection/budget rules, and build LangChain messages. | Calling Gemini, persisting chat messages, or managing chat-turn transactions. |
| `gemini_client.py` | Expose Gemini invocation, streaming, token counting, model metadata, and client cleanup. | Conversation persistence or chat workflow decisions. |
| Repositories | Execute database reads/writes using a supplied connection. | Acquiring connections, committing/rolling back, calling Gemini, or orchestration. |
| `summary_service.py` | Decide whether summarization is due; select, generate, and persist the rolling summary. | Invalidating or rolling back an already completed chat response. |

### Constraints to preserve

- Repositories use a supplied connection; they do not acquire connections or commit/roll back transactions.
- Services own transaction boundaries.
- Do not hold a database connection or transaction while waiting for Gemini.
- User-facing chat uses `astream()`; internal summarization uses `ainvoke()` and does not create assistant rows in `messages`.
- Keep the persisted assistant status `streaming` for the current user-facing flow. Do not rename it to `in_progress`.
- Streaming is a delivery mechanism, not a separate business lifecycle.
- Preserve original messages. Summarization must not replace or delete them.
- Keep the MVP straightforward. Do not introduce queues, distributed locks, or execution frameworks without a demonstrated need. However, generation must outlive an SSE connection; the mechanism for doing so remains a design item.
- Keep one shared, linear persisted history for each conversation. For same-conversation multi-tab submissions, the frontend sends `expected_previous_turn_id`, representing the latest turn shown in that tab. The backend validates it against `conversations.latest_turn_id` inside the locked initial transaction. Reject stale submissions rather than creating user-facing branches or merging divergent tab histories. See Sections 2.5–2.6.
- Every existing-conversation chat T1 must acquire the active conversation row lock before validating `expected_previous_turn_id` or inserting messages. T1 creates the user message and assistant placeholder as the two records of one logical turn, sharing a `turn_id`, and advances `latest_turn_id` in the same transaction. Do not hold the lock during Gemini generation.
- A logical turn is represented by exactly two message rows: one `user` row and one `assistant` row sharing the same `turn_id`. The rows retain separate content, status, and token-count lifecycles. The exact column type, ID-generation mechanism, and database constraints must be checked against the current schema before implementation.
- `conversations.latest_turn_id` represents the latest accepted turn shown in the conversation history, including when its assistant row is still `streaming` or has become `failed`. It is not the latest completed turn. For an empty conversation, the head is `NULL`.

---

## 2. Decisions agreed so far

### 2.1 Chat-turn lifecycle

**Accepted baseline:** Persist the user message when the application accepts the request. Create the assistant placeholder before invoking Gemini.

- User message is inserted with status `completed`.
- Assistant placeholder is inserted with status `streaming`.
- If generation succeeds and the final persistence transaction succeeds, the assistant becomes `completed`.
- If generation fails and the failure is observed and recorded, the assistant becomes `failed`.
- An accepted user message remains persisted even if the subsequent model generation fails.
- There is no `failed` → `completed` transition for the same attempt. A deliberate retry after a failed attempt is a new attempt; a network retry of a request that T1 already accepted must be recognized through idempotency and must not create another turn. The exact idempotency mechanism remains open in D8.

#### Assistant state machine

```mermaid
stateDiagram-v2
    [*] --> Streaming: assistant placeholder created
    Streaming --> Completed: generation succeeds and response is persisted
    Streaming --> Failed: generation fails and failure is recorded
    note right of Streaming
      Current user-facing chat status.
      Do not rename to in_progress.
    end note
```

**Text diagram**

```text
Assistant placeholder created
             |
             v
         STREAMING
          /     \
         /       \
 generation     generation fails
 succeeds       and is recorded
    |                |
    v                v
COMPLETED          FAILED
```

`COMPLETED` means the complete assistant response has been persisted. `FAILED` means the attempt did not complete successfully. Partial content may be retained only according to the interruption policy still to be finalized; partial output must never be treated as a completed answer or normal assistant context.

### 2.2 Streaming and persistence

**Accepted baseline:** Accumulate streamed chunks in application memory and do not write every token/chunk to PostgreSQL.

1. Gemini produces chunks.
2. The backend accumulates chunks into the full response.
3. Chunks are delivered to the connected frontend while it is subscribed.
4. Once generation finishes, persist the complete assistant response.
5. Normal finalization logic is shared; streaming must not become a separate chat-turn implementation.

Only completed user-assistant exchanges count toward the summarization counter/selector. An unsuccessful assistant response is not a completed exchange.

### 2.3 Generation survives navigation and browser disconnection

**Accepted behavior:** Conversation navigation, tab closure, or SSE disconnection does not cancel generation.

- Generation continues on the backend even when no browser is currently viewing that conversation.
- The backend continues collecting Gemini chunks and, when generation succeeds, persists the complete response and marks the assistant message `completed`.
- Returning to the conversation shows the completed response if generation has finished. If it is still active, the conversation remains in its generating state.
- Only an explicit **Stop generating** action requests cancellation.
- The SSE connection is a delivery/subscription channel; it must not own the generation lifecycle.
- The generation operation must be managed independently of the SSE request handler so that a disconnected handler does not cancel the underlying work.

The user's observed ChatGPT behavior is the product reference for this desired UX. Public provider API documentation can illustrate background execution and persistent response concepts, but it does not establish the proprietary internals of the ChatGPT consumer application.

#### Navigation/disconnection flow

```mermaid
flowchart TD
    A[User submits message] --> B[Backend accepts turn]
    B --> C[Create assistant placeholder: streaming]
    C --> D[Start generation independently of SSE subscriber]
    D --> E[Gemini streams chunks]
    E --> F{Client still connected?}
    F -- Yes --> G[Forward chunks to frontend]
    F -- No: tab closed or conversation changed --> H[Detach/disconnect subscriber]
    G --> I[Continue collecting chunks]
    H --> I
    I --> J{Generation outcome?}
    J -- Success --> K[Persist complete response]
    K --> L[Mark assistant completed]
    J -- Failure --> M[Record failure and mark assistant failed]
    L --> N[Available when user returns]
    M --> N
    O[Explicit Stop generating] -. cancellation request .-> D
```

**Text diagram**

```text
User submits message
        |
        v
Backend accepts turn and creates assistant placeholder
        |
        v
Generation starts independently of the SSE request handler
        |
        v
Gemini streams chunks; backend accumulates them
        |
        +---- Browser stays connected ----------------+
        |                                              |
        |                                      Forward chunks
        |                                      through SSE
        |
        +---- User navigates away / closes tab --------+
                                                       |
                                               SSE subscriber ends
                                                       |
                                      Generation continues in backend
                                                       |
                                                       v
                                         Gemini finishes successfully
                                                       |
                                                       v
                                         Persist complete response
                                                       |
                                                       v
                                         Mark assistant completed
                                                       |
                                                       v
                                 User sees completed response on return

Only explicit Stop generating requests cancellation.
```

**Still open:** how an active stream is reattached/replayed when the user returns before generation finishes; what happens to partial output on explicit cancellation; and which execution mechanism lets generation outlive the request while handling application shutdown/restarts. The accepted behavior does not, by itself, choose an in-process task manager, durable job table, or external queue.

### 2.4 One active generation per conversation

**Accepted behavior:** At most one assistant generation may be active in a conversation.

- While the assistant message is `streaming`, disable that conversation's send control and show a generating/loading state in place of the normal send arrow. The control may expose the explicit Stop action separately.
- The restriction is per conversation, not global. A generation in Conversation A does not block sending in Conversation B.
- Navigating away and returning does not clear the generating state. If A is still generating, A's send control remains disabled.
- When generation is no longer active, the conversation can become sendable again. The exact behavior after a failed/cancelled attempt is still part of the failure-policy decision.
- Frontend disabling is only a usability measure. The backend must independently prevent a second send for the same conversation.

#### Per-conversation behavior

```mermaid
sequenceDiagram
    participant UI as Frontend
    participant API as Backend
    participant A as Conversation A generation
    participant B as Conversation B

    UI->>API: Send message in A
    API->>A: Accept one active generation
    API-->>UI: A is generating
    Note over UI: Send is disabled in A while it generates
    UI->>API: Navigate to B and send message
    API->>B: Accept B independently
    Note over A,B: A and B may generate independently
    UI->>API: Return to A
    API-->>UI: A is still streaming
    Note over UI: Keep Send disabled in A
    A-->>API: Finish and persist response
    API-->>UI: A is completed when viewed/refreshed
```

**Text diagram**

```text
Conversation A: send message
        |
        v
A enters STREAMING ---------------> Disable Send in A
        |                                  |
        |                                  v
        |                           User switches to B
        |                                  |
        |                                  v
        |                           B can accept a message
        |                                  |
        |                           User returns to A
        |                                  |
        |                                  v
        |                           A still STREAMING?
        |                                  |
        |                           Yes -> Send stays disabled
        |                                  |
        v                                  v
A finishes and is persisted ------> A becomes sendable

A's generation does not globally lock B.
```

#### Backend enforcement proposal

A PostgreSQL partial unique index is the current recommendation for enforcing at most one `streaming` assistant row per conversation:

```sql
CREATE UNIQUE INDEX one_streaming_assistant_per_conversation
ON messages (conversation_id)
WHERE role = 'assistant' AND status = 'streaming';
```

If two requests race, only one can create the active assistant placeholder. The conflicting transaction should roll back, including its user-message insert if both inserts are in that transaction. The service/API should translate the specific conflict into a clear “conversation is already generating” response.

**Status:** The behavioral rule is accepted. The partial unique index is proposed, not yet accepted for implementation. Verify the actual schema, existing data, and migration conventions first. A stale `streaming` row after a process crash would continue to block new sends until the recovery policy resolves it.

### 2.5 Same-conversation multi-tab behavior

**Accepted behavior — strict stale-turn rejection:** Threadline keeps one shared, linear persisted history for each conversation. It does not persist independent tab histories or expose branch-selection, branch-merging, or last-writer-wins behavior.

Each chat submission includes `expected_previous_turn_id`: the ID of the latest turn represented in the submitting tab's currently loaded conversation history. For a new, empty conversation, the value is `null`.

The backend validates this value inside T1, after acquiring the active conversation row lock. It compares the request value with `conversations.latest_turn_id`:

- Match: the request is based on the current conversation head and may proceed to the remaining T1 guards.
- Mismatch: reject as stale before inserting either message or starting Gemini generation.

**Conversation-head semantics — accepted:** `latest_turn_id` means the latest accepted turn, not the latest successfully completed turn. It advances when T1 accepts a new turn and remains on that turn while the assistant is streaming or after the assistant fails. The head therefore reflects the latest turn displayed in the persisted conversation history. It does not move backward when generation fails. The empty-conversation head is `NULL`.

**Stale-tab frontend behavior:** When the backend rejects a stale submission, the frontend fetches the latest persisted conversation history and replaces the stale message view. It restores the rejected prompt in the composer so the user can review it and explicitly send it again. The frontend must not automatically resubmit it.

#### Three-tab example

All three tabs initially show the same history ending at Turn `10`.

```text
Tab A submits with expected_previous_turn_id = 10
    T1 locks the conversation
    latest_turn_id is 10 -> ACCEPT
    Create Turn 11: user A + assistant placeholder A
    Set latest_turn_id = 11 -> COMMIT

Tab B submits with expected_previous_turn_id = 10
    T1 waits for A's lock, then acquires it
    latest_turn_id is now 11 -> REJECT AS STALE
    Insert nothing; do not invoke Gemini
    Refresh Tab B's history and restore its prompt in the composer

Tab C submits with expected_previous_turn_id = 10
    latest_turn_id is 11 -> REJECT AS STALE
    Insert nothing; do not invoke Gemini
    Refresh Tab C's history and restore its prompt in the composer
```

After refresh, all tabs load the same persisted conversation. The user may choose to resend a restored prompt against the refreshed history.

#### Cases this decision handles

- **A tab submits from outdated history:** Its expected turn ID differs from `latest_turn_id`, so the request is rejected before any message is persisted or Gemini is invoked.
- **Two tabs submit from the same old head at nearly the same time:** The conversation row lock serializes their T1 transactions. The first request that acquires the lock and matches the head can be accepted; the next request checks after the first commit and sees that the head has advanced.
- **A stale tab submits while another tab is generating:** The accepted turn advances `latest_turn_id` as soon as T1 commits, even though its assistant is still streaming. A tab still showing the previous turn fails the head check and refreshes. A tab that already shows the new streaming turn matches the head but is rejected by the separate active-generation guard.
- **The user should not lose rejected text:** The frontend refreshes the conversation but restores the rejected prompt in the composer for an explicit resend.
- **A new empty conversation:** `expected_previous_turn_id` is `null`; it matches only when `conversations.latest_turn_id` is also `NULL`.
- **The latest assistant response fails:** The head remains on that accepted turn. A failed turn is still part of the visible conversation history; failure does not revert the head to an earlier turn.

#### Deliberate MVP limits and remaining details

- No per-tab history versions, `parent_message_id`, conversation branches, branch merging, or last-writer-wins persistence are introduced.
- The expected previous turn ID is a request precondition; this does not require a per-tab identifier.
- A stale request inserts neither the user message nor the assistant placeholder and does not start Gemini.
- The precise API status code and response payload for stale versus busy conflicts remain to be defined in D10.
- Idempotency is required so a retry after a successful T1 commit cannot create another turn or invoke Gemini again. The request-key format, storage, duplicate-payload validation, and replay response remain open in D8. Once implemented, duplicate-request recognition must happen before stale-head validation; otherwise a legitimate retry carrying its original expected turn ID would be mistaken for a stale tab.
- The active-generation guard separately prevents a new turn while an assistant row is `streaming`.

### 2.6 T1 conversation row lock and turn insertion

**Accepted behavior:** For an existing conversation, the initial chat transaction (`T1`) locks the active conversation row before validating the expected previous turn or inserting chat messages. The lock is held until T1 commits or rolls back.

The row lock serializes the check-and-create operation for a particular conversation. It prevents two concurrent T1 transactions from both validating against the same old `latest_turn_id`. The lock is per conversation; it does not prevent independent conversations from accepting turns concurrently.

#### Complete T1 workflow

The following captures the accepted workflow. The exact idempotency-key mechanism and duplicate-request response remain open in D8; that duplicate check must be integrated before stale-head validation once its contract is finalized.

1. **Begin T1.** The chat service starts the transaction.
2. **Lock the active conversation.** The repository executes `SELECT ... FOR UPDATE` for the active conversation row using the supplied connection.
3. **Resolve an already-accepted duplicate request (D8 integration point).** If the request identifier is already associated with this same submission, return/reuse its existing turn without inserting another pair or invoking Gemini. The exact key, comparison, and response contract remain open. This check must precede stale-head validation for retries.
4. **Validate the expected head.** Compare `expected_previous_turn_id` from the frontend with `conversations.latest_turn_id` while the lock is held. If they differ, reject as stale and make no message inserts.
5. **Check active generation.** If the conversation already has an assistant row with status `streaming`, reject as busy. Do not create a second turn.
6. **Allocate a new `turn_id`.** The specific ID-generation mechanism and data type are still to be chosen against the actual schema.
7. **Insert the user message.** Insert one `user` row with status `completed` and the new `turn_id`.
8. **Insert the assistant placeholder.** Insert one `assistant` row with status `streaming` and the same `turn_id`.
9. **Advance the conversation head.** Set `conversations.latest_turn_id` to the new `turn_id` in the same transaction. This happens when the turn is accepted, not when Gemini completes.
10. **Commit T1.** Both message rows and the new head become visible together. The conversation lock is released.
11. **Start generation after commit.** Build context and invoke Gemini without holding the T1 connection, transaction, or row lock.

If any insert or the head update fails before commit, the transaction rolls back; neither message row nor the head advance becomes visible.

#### What the row lock prevents

Without the lock, two T1 transactions for the same conversation could both read the same old head and both pass validation, or their initial writes could interleave.

With the lock:

```text
Initial state: latest_turn_id = 10

T1-A: lock conversation
T1-A: validate expected_previous_turn_id = 10
T1-A: allocate turn 11
T1-A: insert user A (turn_id 11)
T1-A: insert assistant A (turn_id 11, streaming)
T1-A: update latest_turn_id = 11
T1-A: COMMIT and release lock

T1-B: acquire conversation lock after A commits
T1-B: expected_previous_turn_id = 10, latest_turn_id = 11
T1-B: reject as stale; insert nothing
```

The lock makes head validation and the accepted-turn creation one serialized operation for that conversation. It is not held during Gemini generation.

#### Turn relationship and atomicity

A logical turn is represented by exactly two message rows sharing a `turn_id`:

| Turn ID | Role | Status | Meaning |
|---:|---|---|---|
| 11 | `user` | `completed` | Accepted user submission |
| 11 | `assistant` | `streaming` | Placeholder created before generation |

The assistant row later transitions from `streaming` to `completed` or `failed`; it does not become a different turn. Both rows are inserted in T1, so they are committed or rolled back together. A failed assistant response still belongs to the same turn as its user message.

The accepted invariant is one user row and one assistant row per `turn_id` within a conversation. Database constraints to enforce that invariant, the `turn_id` data type/sequence, and whether any additional relational structure is useful must be verified against the current four-table schema before implementation. Do not rely on adjacent message IDs to infer the user-assistant relationship.

#### Scope and limitations

- The lock serializes only the short initial transactions. It is released at commit; it must not be held while waiting for Gemini.
- The one-active-generation-per-conversation rule separately prevents a new turn while an assistant row is `streaming`.
- `latest_turn_id` is the latest accepted turn, including streaming and failed turns. It is not the latest message ID and is not updated when generation later succeeds or fails.
- The lock protects same-conversation T1 operations only if all message-creation paths follow the same lock protocol.
- The lock and `turn_id` relationship do not settle how failed turns should be included in future context or summarization. Those questions remain in D3/D6 and the deferred summarization work.
- For a conversation created in the same transaction, the inserted conversation row is already locked until that transaction ends; a separate lock-acquisition query is unnecessary for that new row.

**Repository/service ownership:** The repository performs the `SELECT ... FOR UPDATE` using the supplied connection. The service owns T1 and therefore owns commit/rollback and lock lifetime. A proposed repository interface is `lock_active_conversation(conn, conversation_id) -> bool`; verify the current repository code before implementation.

### 2.7 Cross-tab observations from ChatGPT

**These are user-observed behaviors, not confirmed details of ChatGPT's internal implementation.** They explain the product behavior that prompted this design discussion; they are not Threadline's chosen persistence mechanism. Threadline's accepted MVP behavior is the strict stale-tab validation in Section 2.5, not independent per-tab generation followed by last-writer-wins persistence.

#### Observation 1 — two tabs, same conversation

The same conversation was opened in two tabs. A message was submitted in Tab A first, followed by a different message in Tab B. Both tabs generated responses that matched the messages submitted in their respective tabs. After reloading both tabs, both showed the message submitted later in Tab B; the earlier Tab A message was no longer present in the reloaded conversation.

```mermaid
flowchart TD
    H[Both tabs initially load history H]
    H --> A[Tab A submits heyyy whats uppp]
    H --> B[Tab B submits later how was ur day]
    A --> AR[Tab A generates a response matching its prompt]
    B --> BR[Tab B generates a response matching its prompt]
    AR --> R[Reload both tabs]
    BR --> R
    R --> V[Both tabs show the later Tab B message]
```

**Text diagram**

```text
                 Same conversation: history H
                           /       \
                          /         \
                       Tab A       Tab B
                         |            |
                "heyyy whats uppp"  "how was ur day"
                         |            |
                 Correct response  Correct response
                          \         /
                           \       /
                         Reload both tabs
                                |
                                v
                  Both show the later Tab B message
```

#### Observation 2 — three tabs, interleaved submissions

The same conversation was opened in three tabs. Messages were submitted in this order:

1. Tab 1: `a`
2. Tab 2: `b`
3. Tab 3: `c`
4. Tab 1: `d`
5. Tab 2: `e`
6. Tab 3: `f`

After reloading all three tabs, only Tab 3's messages (`c` and `f`) were visible; the messages entered in Tabs 1 and 2 were no longer present in the reloaded conversation.

```mermaid
flowchart TD
    H[Same conversation initially loaded in 3 tabs]
    H --> T1[Tab 1 local sequence: a, then d]
    H --> T2[Tab 2 local sequence: b, then e]
    H --> T3[Tab 3 local sequence: c, then f]
    T1 --> R[Reload all three tabs]
    T2 --> R
    T3 --> R
    R --> V[All tabs show Tab 3's sequence: c, f]
```

**Text diagram**

```text
Submissions in order:
Tab 1: a ---------------- d --------------> local sequence [a, d]
Tab 2:     b ---------------- e ----------> local sequence [b, e]
Tab 3:         c ---------------- f ------> local sequence [c, f]

                         Reload all tabs
                                |
                                v
                  All tabs show only: [c, f]
```

**Tentative interpretation:** These observations are consistent with each tab temporarily working from its own client-side conversation state, while one tab's later-persisted state becomes the version returned after reload. This resembles last-writer-wins behavior, but the observations do not establish ChatGPT's internal persistence or conflict-resolution mechanism.

#### Threadline MVP scope

- Keep one shared persisted history and use the `expected_previous_turn_id` check plus the T1 conversation lock described in Sections 2.5–2.6.
- Reject stale submissions, refresh the submitting tab's conversation view, and restore the rejected prompt in the composer for an explicit resend.
- Keep at most one active assistant generation per conversation; other conversations remain independent.
- Do not implement per-tab branches, branch merging, or last-writer-wins persistence.

This is the deliberately simpler Threadline policy. It does not claim to reproduce the observed ChatGPT cross-tab internals or every aspect of the observed UX.

---

## 3. High-level chat-turn flow

This flow combines the accepted chat lifecycle, per-conversation generation limit, strict stale-turn validation, conversation-row locking, and the explicit user-assistant `turn_id` relationship. The idempotency requirement is included as an integration point; its exact request-key and response contract remain open in D8. Successful finalization, failure recording, and recovery details remain subject to the open transaction and failure-policy topics.

```mermaid
flowchart TD
    A[User submits prompt with expected previous turn ID] --> B[Begin initial transaction T1]
    B --> C[Lock active conversation row]
    C --> D{Conversation exists and is active?}
    D -- No --> E[Reject request]
    D -- Yes --> F[Resolve duplicate request if already accepted]
    F --> G{Recognized duplicate?}
    G -- Yes --> H[Return existing turn without new inserts or generation]
    G -- No --> I{Expected turn ID matches latest_turn_id?}
    I -- No --> J[Rollback T1 and reject as stale]
    J --> K[Frontend reloads history and restores prompt]
    I -- Yes --> L{Assistant generation already active?}
    L -- Yes --> M[Reject as conversation busy]
    L -- No --> N[Allocate new turn_id]
    N --> O[Insert user completed and assistant streaming with same turn_id]
    O --> P[Set latest_turn_id to new turn_id]
    P --> Q[Commit T1 and release lock]
    Q --> R[Start generation independently of SSE subscriber]
    R --> S[Build context and invoke Gemini without DB connection]
    S --> T[Stream chunks when subscribed and accumulate in backend]
    T --> U{Generation outcome?}
    U -- Success --> V[Successful finalization transaction]
    V --> W[Assistant completed and usage/counter writes]
    W --> X[Commit]
    X --> Y[Emit completion if subscriber is connected]
    Y --> Z[Trigger summarization after commit if due]
    U -- Failure --> AA[Failure-recording transaction]
    AA --> AB[Assistant failed and failed LLM call when applicable]
    AB --> AC[Commit and emit error if subscriber is connected]
    AD[Explicit Stop generating] -. cancellation request .-> R
```

**T1 text diagram**

```text
USER SUBMITS PROMPT + EXPECTED PREVIOUS TURN ID
        |
        v
BEGIN INITIAL TRANSACTION (T1)
        |
        v
LOCK ACTIVE CONVERSATION ROW
        |
        v
CHECK CONVERSATION EXISTS AND IS ACTIVE
        |
        v
RESOLVE ALREADY-ACCEPTED DUPLICATE REQUEST (D8 CONTRACT OPEN)
        |                                      |
   NEW REQUEST                             DUPLICATE
        |                                      |
        v                                      v
COMPARE EXPECTED_PREVIOUS_TURN_ID       RETURN EXISTING TURN
WITH conversations.latest_turn_id      WITHOUT NEW INSERTS/GENERATION
        |
   +----+----+
   |         |
 MATCH    MISMATCH
   |         |
   v         v
CHECK NO   ROLLBACK T1; REJECT STALE
ACTIVE    REFRESH HISTORY; RESTORE PROMPT
GENERATION
   |
+--+--+
|     |
FREE  BUSY
|     |
|     v
|   REJECT AS BUSY
v
ALLOCATE NEW turn_id
        |
        v
INSERT USER (completed) + ASSISTANT PLACEHOLDER (streaming)
WITH THE SAME turn_id
        |
        v
UPDATE latest_turn_id TO THE NEW turn_id
        |
        v
COMMIT T1; RELEASE CONVERSATION LOCK
        |
        v
START GENERATION INDEPENDENT OF SSE
        |
        v
BUILD CONTEXT + INVOKE GEMINI (NO DB CONNECTION HELD)
        |
        v
STREAM / ACCUMULATE CHUNKS
        |
        +-------------------+-------------------+
        |                                       |
      SUCCESS                                 FAILURE
        |                                       |
        v                                       v
FINALIZATION TX                         FAILURE-RECORDING TX
- Assistant completed                   - Assistant failed
- Successful LLM call                   - Failed LLM call, if applicable
- Increment counter                     
        |                                       |
      COMMIT                                  COMMIT
        |                                       |
        +-------------------+-------------------+
                            |
                            v
             Emit terminal event if subscriber is connected
                            |
                            v
             Trigger summarization after success commit, if due

A stale request creates no user/assistant rows and does not invoke Gemini.
A duplicate request reuses the already accepted turn; it does not create another turn.
Tab closure/navigation only detaches the SSE subscriber.
Explicit Stop generating requests cancellation.
```

This is the high-level baseline, not a final transaction or recovery specification. In particular, the idempotency mechanism, process-crash recovery, and exact finalization/failure transaction behavior remain open.

## 4. Transaction boundaries and persistence — partially accepted, remaining phases proposed

### Research findings already reviewed

- PostgreSQL transactions make related writes atomic: other sessions do not observe a partially committed group of writes. A successful `COMMIT` makes the transaction's changes visible and durable.
- Psycopg 3 transaction contexts commit on normal exit and roll back when an exception escapes. The connection-pool context returns the connection to the pool and resolves any open transaction.
- Psycopg documentation warns against leaving a connection idle in an open transaction for a long time. This supports releasing the connection before waiting for Gemini.
- Public OpenAI and Anthropic API streaming contracts do not reveal their proprietary internal database transaction design. Do not infer the internals of ChatGPT from public API behavior.

### Accepted initial-T1 guard and insertion order

The following initial-transaction behavior is accepted:

1. Begin T1 and lock the active conversation row with `SELECT ... FOR UPDATE`.
2. Resolve an already-accepted duplicate request before stale-head validation once the D8 idempotency contract is implemented. The requirement to prevent duplicate turns is accepted; the request-key mechanism and replay response remain open.
3. Compare the request's `expected_previous_turn_id` with `conversations.latest_turn_id`. If they differ, reject the stale request before inserting anything.
4. If the head matches, check whether another assistant generation is already active. If so, reject the request as busy.
5. Allocate a new logical `turn_id` and insert exactly one user row (`completed`) and one assistant placeholder (`streaming`) sharing that ID.
6. Update `conversations.latest_turn_id` to the newly accepted turn in the same transaction.
7. Commit T1 and release the lock before building/invoking Gemini.

The conversation lock serializes the head check and new-turn creation. The two message rows and the conversation-head update commit or roll back together. The head advances at acceptance time, even when the assistant is still streaming; it remains on that turn if generation later fails. For a newly created conversation, the inserted conversation row is already locked by its creation transaction.

### Remaining transaction proposal

1. **Initial activity update — still to confirm.** Whether `conversations.updated_at` is updated in the same T1 as the accepted user/assistant pair remains part of D1. If included, it should be in that transaction.
2. **Generation — no database connection.** Build context and invoke Gemini only after the initial transaction commits. Do not hold a pooled connection or transaction while awaiting the model. Token counting that calls Gemini also happens outside database transactions; its failure policy is tracked separately.
3. **Successful finalization transaction.** Atomically finalize the assistant message as `completed`, insert the successful `llm_calls` record, and increment `unsummarized_token_count` by the completed exchange's known user + assistant token counts. Roll back the whole transaction if any write fails.
4. **Generation-failure transaction.** Use a fresh transaction to mark the assistant message `failed` and insert a failed LLM-call record, where a Gemini invocation was actually attempted. A context-building failure is an application failure, not a failed Gemini invocation.
5. **Gemini succeeds, PostgreSQL finalization fails.** Do not mislabel the Gemini invocation as a model failure. Roll back the finalization transaction; do not signal durable completion. The assistant placeholder may remain `streaming` until a recovery mechanism handles it.

A transactional outbox is not currently recommended for the MVP. Revisit it only if reliable post-commit background work requires durable delivery.

### Transaction questions still open

- Should the conversation activity update be included in the same T1 as the already-agreed user/assistant placeholder inserts?
- Should user token counting happen before the transaction, and what if counting fails?
- Should finalization, successful LLM-call recording, and counter increment be atomic exactly as proposed?
- What should the client receive if Gemini succeeds but final persistence fails?
- How can a failed-call record be written if PostgreSQL itself is unavailable?

**Status:** The initial T1 lock, expected-head validation, and atomic user/assistant-placeholder insertion are accepted. The remaining transaction proposal (activity-update placement, successful finalization, failure recording, and persistence-failure handling) has not yet been explicitly accepted.

---

## 5. Remaining design topics

The items below are deliberately unresolved. Research and agree on them before implementation.

### D1 — Transaction boundaries and persistence

**Status:** Partially accepted. The locked initial-T1 validation and atomic user/assistant-placeholder insertion are accepted; remaining transaction composition is proposed. See Section 4.

Confirm whether the conversation activity update belongs in the initial T1, then resolve successful finalization, failure recording, and the response when model generation succeeds but persistence fails. Research PostgreSQL/Psycopg transaction patterns, unit-of-work concepts, and whether an outbox is actually necessary.

### D2 — Request ordering and conversation concurrency

**Status:** Core behavior accepted; API conflict contract and recovery details open.

The stale-tab behavior and expected-head validation are accepted in Section 2.5. Each request carries `expected_previous_turn_id`, which is compared with `conversations.latest_turn_id` while T1 holds the active conversation row lock. The head means the latest accepted turn, including one whose assistant is still `streaming` or has become `failed`. T1 creates one user row and one assistant placeholder sharing a `turn_id`, then advances `latest_turn_id` in the same transaction. The MVP uses one shared persisted history, refreshes stale tabs, and restores rejected prompts for explicit resend. At most one assistant generation may be active per conversation.

Still to define: the exact service/API response for stale versus busy conflicts; the frontend refresh response contract; the exact idempotency mechanism and duplicate response; failed/cancelled-turn behavior; and recovery from stale `streaming` rows after a crash. Validate schema constraints and ID generation against the real schema and migration process. Do not add branches, merging, or last-writer-wins persistence.

### D3 — Context-builder handoff and failed-turn treatment

**Status:** Open.

- What exact input does `context_builder.py` receive from `chat_service.py`?
- Does it receive the newly persisted user-message ID, or load that message itself?
- Does it return LangChain messages directly or a context object?
- How are the summary checkpoint and messages after it combined?
- How are prior unmatched user messages handled after assistant generation fails?
- Are failed assistant messages excluded from context? Are their user messages retained, retried, or omitted?
- How does the context budget account for the system prompt, new user message, summary, recent history, and output reservation?

Research context-window management and conversation-history patterns from OpenAI, Anthropic, Google, and LangChain, plus complete-turn selection and provider token counting.

### D4 — Streaming and invocation contract

**Status:** Open. Accepted principle: one shared business lifecycle.

- What public service interface should be exposed?
- Should one internal orchestration function support generation strategies, or should two public functions share common lifecycle operations?
- Where are streamed chunks accumulated?
- What event shape should the service emit: raw text chunks or typed events?
- How is final usage metadata captured when stream chunks do not all carry complete usage information?
- How do we prevent unsafe retries after partial output has reached the user?

Research OpenAI, Anthropic, Gemini, LangChain `astream()` aggregation, and SSE event conventions.

### D5 — Execution lifetime, cancellation, and process recovery

**Status:** Partially decided.

**Accepted:** Client navigation, tab closure, and SSE disconnection do not cancel generation. Only an explicit Stop action requests cancellation. Generation must outlive the SSE request handler.

**Still open:**

- Which execution mechanism owns the generation task independently of the request handler?
- Is an in-process task manager sufficient for the MVP, or is durable job execution required?
- What happens on application shutdown or process restart?
- How are stale `streaming` messages detected and recovered?
- Can generation ever resume after a crash, or must the user start a new attempt?
- Does the MVP need a separate `cancelled` status, or is `failed` sufficient?
- How are races between Stop and successful completion resolved?

Research FastAPI/ASGI cancellation semantics, SSE disconnect behavior, async task lifecycle, provider cancellation, and durable job/recovery patterns. Do not conflate a disconnected SSE subscriber with an explicit cancellation request.

### D6 — Partial output and failure semantics

**Status:** Open.

- Should partial assistant content be persisted after an observed generation failure or explicit cancellation?
- How is a client notified of terminal failure if it is still connected?
- What should happen if generation finishes after the client disconnects?
- Which failures should mark the assistant `failed`: provider error, timeout, task cancellation, context-building error, or persistence error?
- What safe error details should be returned to the frontend?
- What happens if the process crashes before failure cleanup can run?

Research provider error classifications, LangChain streaming cancellation, and interrupted long-running request patterns.

### D7 — Token accounting, usage, and LLM-call records

**Status:** Open.

- When is an LLM-call record created: after success or in a separate failure path?
- How are failed invocations recorded when no assistant output exists?
- Which fields are stored for chat generation, and where is latency measured?
- Which usage metadata fields are reliable for normal invocation and streaming?
- What fallback applies when input/output usage is missing?
- Should user token counting be a separate Gemini call? What happens if it fails?
- How do we avoid counting the same tokens twice?

Existing Threadline constraints: assistant token count comes from usage metadata where possible, with token counting as a fallback where required. `unsummarized_token_count` represents known tokens in completed exchanges beyond the summary checkpoint. Do not increment it for incomplete turns. The counter increment returns the updated value so summarization can be triggered after commit without another read.

### D8 — Idempotency and retries

**Status:** Required behavior agreed; implementation contract open. A retry of an already accepted submission must not create a second turn or invoke Gemini again.

- How does the backend recognize a frontend retry of the same submission?
- What request/idempotency key should the frontend generate and send for each intentional submission?
- How do HTTP retries differ from intentionally resubmitting a prompt?
- Which operations are safe to retry?
- How are duplicate user/assistant records prevented when a commit succeeds but the client never receives the response?
- Can model generation be retried, and under what conditions?

Research HTTP idempotency-key patterns, duplicate suppression, retry/backoff guidance, and the difference between retrying before versus after partial stream delivery.

### D9 — Post-response summarization

**Status:** Open in detail. Existing principle accepted: summarization failure must not invalidate a completed chat response.

- At precisely which point is `trigger_summarization()` called?
- Is the chat response complete before summarization begins?
- Is summarization awaited for non-streaming operations?
- For streaming, is the completion event sent before summarization starts?
- How are summarization exceptions isolated and logged?
- What happens if the process exits after chat commit but before the trigger runs?
- Is a missed trigger acceptable for the MVP, given the persisted counter can be checked later?

Research post-commit hooks, in-process background execution, durable task queues, and FastAPI background-task lifecycle behavior.

### D10 — Chat service API and event contract

**Status:** Open.

- Which public functions does `chat_service.py` expose?
- Does normal chat return a structured result with user message, assistant message, and usage metadata?
- Does streaming expose typed events such as started, token, completed, and error?
- Which IDs and metadata does the API need?
- Which exceptions should the service raise versus encode as terminal stream events?
- How does the route distinguish model failure from persistence failure?

Research service-layer result contracts, typed event models, SSE serialization, and FastAPI streaming response design.

### D11 — Database enforcement of per-conversation concurrency

**Status:** Proposed implementation mechanism; behavioral rule accepted.

The conversation row lock used by T1 is accepted for serializing same-conversation submissions. The expected-turn-head comparison, shared `turn_id` insertion, and `latest_turn_id` update happen while that lock is held (Sections 2.5–2.6). The partial unique index in Section 2.4 remains a proposed additional database safeguard, not an accepted implementation requirement. Validate it and the per-turn uniqueness constraints against the real schema, existing data, and migration conventions. Also define recovery for a stale `streaming` row after a process crash. Avoid distributed coordination unless a concrete requirement appears.

### D12 — Observability and correlation

**Status:** Open.

- What identifiers tie together the API request, user message, assistant message, and LLM call?
- Which events should be logged at INFO, WARNING, and ERROR?
- Should latency be stored in `llm_calls`, logs, or both?
- What content must never be written to logs?
- Which metrics are needed for the MVP?

Research correlation IDs, structured logging, LangChain callbacks/tracing, and privacy-aware LLM observability. A full metrics platform is out of scope for the MVP unless a requirement emerges.

---

## 6. Existing Threadline decisions and constraints to preserve

- The user message remains persisted if Gemini generation fails.
- Assistant placeholder is created before generation.
- Persisted assistant statuses for the current flow are `streaming`, `completed`, and `failed`; no current use case requires `in_progress`.
- The database connection is released before model invocation.
- Assistant completion and its successful LLM-call record should be persisted consistently.
- Failed LLM calls are recorded in a fresh transaction after any failed transaction has rolled back, when the model was actually invoked.
- The assistant token count comes from usage metadata where possible, with token counting as a fallback where required.
- `unsummarized_token_count` represents known tokens in completed exchanges beyond the current summary checkpoint. Do not increment it for an incomplete turn.
- The counter increment returns the updated value. Summarization can be triggered after commit using that returned value without re-reading the counter.
- Summarization happens after the successful chat response has been persisted. A summarization failure must not invalidate that response.
- Adding an assistant message or updating a summary must not refresh `conversations.updated_at`; user activity does.
- Original messages remain available after summarization.
- The chat generation continues after SSE disconnection/navigation; explicit Stop is the cancellation signal.
- At most one assistant generation can be active per conversation; other conversations remain usable.
- Each chat submission includes the latest turn ID represented in the tab's UI (`expected_previous_turn_id`; `null` for an empty conversation).
- `conversations.latest_turn_id` is the latest accepted turn, including streaming and failed turns. The backend validates the expected turn ID against this head while holding the T1 conversation row lock. A stale request is rejected without inserting messages or invoking Gemini; the frontend refreshes history and restores the rejected prompt for explicit resend.
- T1 creates exactly one user message and one assistant placeholder sharing a `turn_id`, and updates `latest_turn_id` in the same transaction. The lock serializes the expected-head check and accepted-turn creation; message adjacency is not used to infer the relationship.
- Duplicate submissions must not create a second turn or invoke Gemini again. The idempotency-key mechanism and duplicate response remain open in D8.

Confirm exact repository function signatures, schema constraints, and migration behavior before implementation.

---

## 7. Recommended order for the remaining design work

1. **D1 — Transaction boundaries and persistence.** Confirm whether the activity update belongs in T1 and settle the still-proposed finalization/failure transactions.
2. **D2/D11 — Request ordering and backend concurrency guard.** The turn-head check, T1 row lock, shared `turn_id`, and head update are accepted. Define stale/busy API responses, finalize idempotency, verify the proposed per-conversation/per-turn constraints, and settle stale-generation recovery.
3. **D5 — Execution lifetime, Stop, and process recovery.** The accepted disconnect behavior requires generation to outlive the SSE handler.
4. **D6 — Partial output and failure semantics.** Settle failed/cancelled turn behavior and stale records.
5. **D3 — Context-builder handoff and failed-turn treatment.**
6. **D4/D10 — Streaming, service interfaces, and event contracts.**
7. **D7 — Token accounting and LLM-call records.**
8. **D8 — Idempotency and retries.** Finalize this before implementing the complete T1 request path because duplicate recognition must precede stale-head validation.
9. **D9 — Post-response summarization.**
10. **D12 — Observability and correlation.**

Later research may expose dependencies that require revisiting an earlier decision. Record the reason rather than silently changing it.

---

## 8. Decision log

| ID | Topic | Decision | Status |
|---|---|---|---|
| CHAT-001 | User-message persistence | Persist an accepted user message as `completed`; retain it if later generation fails. | Accepted baseline |
| CHAT-002 | Assistant record creation | Create the assistant placeholder before model generation. | Accepted baseline |
| CHAT-003 | Assistant lifecycle | `streaming` → `completed` or `failed`. No `failed` → `completed` transition for the same attempt; no `in_progress` state in the current MVP. | Accepted |
| CHAT-004 | Streaming persistence | Accumulate chunks in memory; do not persist each token/chunk. | Accepted baseline; partial-output policy open |
| CHAT-005 | Shared generation lifecycle | Streaming and non-streaming/internal generation should share lifecycle/finalization logic rather than separate chat workflows. | Accepted baseline |
| CHAT-006 | Failed assistant output | Partial/failed output is never treated as a completed answer. | Accepted baseline |
| CHAT-007 | Summarization eligibility | Only completed user-assistant exchanges contribute to the summarization counter/selector. | Accepted baseline; verify SQL behavior |
| CHAT-008 | Transaction composition | User + assistant-placeholder inserts in one locked T1 are accepted (CHAT-017); inclusion of activity update and the successful-finalization/failure transaction groupings remain proposed. | Partially accepted; remaining composition proposed |
| CHAT-009 | Failed-turn context | Decide how unmatched user messages and failed assistant rows affect later context. | Open |
| CHAT-010 | Cancellation and crash recovery | Explicit Stop requests cancellation; decide partial-content persistence, final state, and stale-message recovery. | Partially decided; details open |
| CHAT-011 | Per-conversation concurrency | At most one active generation per conversation; disable Send while generating; backend enforcement required; other conversations remain usable. | Accepted behavior |
| CHAT-012 | Backend concurrency mechanism | PostgreSQL partial unique index on one `streaming` assistant row per conversation. | Proposed; schema/migration validation pending |
| CHAT-013 | Disconnect/navigation behavior | Navigation, tab closure, and SSE disconnection do not cancel generation; backend completes and persists response. Only explicit Stop requests cancellation. | Accepted behavior; execution mechanism open |
| CHAT-014 | Generation/SSE ownership | Generation lifecycle is independent of the SSE request handler/subscriber. | Accepted architectural requirement; implementation mechanism open |
| CHAT-015 | Cross-tab behavior observations | Two-tab and three-tab experiments showed tab-specific responses during generation, followed by reloaded tabs displaying one later tab's sequence. These are user-observed product behaviors only, not evidence of ChatGPT's internals or Threadline's chosen implementation. | Observation recorded |
| CHAT-016 | Stale-tab submission validation | Each request sends `expected_previous_turn_id`, the latest turn represented in that tab's UI. Inside T1, compare it with `conversations.latest_turn_id` while holding the conversation lock. Accept on match; otherwise reject without inserting messages or invoking Gemini, refresh the tab's history, and restore the prompt for explicit resend. | Accepted |
| CHAT-017 | T1 conversation lock and atomic turn creation | Lock the active conversation row before validating the head or creating messages. Insert the user message and assistant placeholder in the same T1, update `latest_turn_id`, and release the lock at commit before generation. | Accepted |
| CHAT-018 | Explicit user-assistant turn relationship | One logical turn is represented by exactly one user row and one assistant row sharing a `turn_id`. The two records retain separate content/status/token lifecycles and are created atomically in T1. Exact schema types and constraints require validation against the current schema. | Accepted behavior; schema details pending |
| CHAT-019 | Conversation-head semantics | `conversations.latest_turn_id` represents the latest accepted turn shown in conversation history, including when its assistant is streaming or failed. It advances in T1 and does not revert on generation failure. Empty conversation head is `NULL`. | Accepted |
| CHAT-020 | Idempotency requirement | A retry of an already accepted submission must not create another chat turn or invoke Gemini a second time. The request key, storage, duplicate-payload validation, and response/replay contract remain to be designed in D8. | Required behavior agreed; implementation open |

---

## 9. Research template

For each pending topic, distinguish public documentation from inference about proprietary systems.

### Topic: <decision ID and title>

#### Problem
What problem are we solving, and what can go wrong?

#### Conventional approach
How would this be implemented with Python, SQL, and standard application code?

#### Industry/public references
- Source, date/version, link, and relevant finding.
- Source, date/version, link, and relevant finding.

#### Alternatives
1. Option A — behavior, advantages, disadvantages.
2. Option B — behavior, advantages, disadvantages.

#### Threadline recommendation
Recommended approach and why it fits the MVP.

#### Decision
Final agreed behavior.

#### Consequences / trade-offs
What this makes easier and what limitations remain.

#### Implementation implications
Required schema, repository, service, API, or test changes.

**Status:** Open / Proposed / Accepted / Deferred

---

## 10. Implementation-readiness checklist

Do not start implementing `chat_service.py` until these are complete:

- [ ] Chat-turn lifecycle and message state machine are finalized.
- [ ] Transaction boundaries and atomicity are finalized.
- [ ] Message ordering and concurrent-send behavior are defined, including backend enforcement. (Behavior is accepted; implementation and verification remain.)
- [ ] The request carries `expected_previous_turn_id`; stale submissions are rejected without inserts, and the frontend refreshes history while restoring the prompt.
- [ ] T1 acquires the conversation row lock before validating `latest_turn_id`, creating the user/assistant pair with one shared `turn_id`, and advancing the head; all message writers follow the same lock invariant.
- [ ] The schema enforces at most one user and one assistant row for a given `(conversation_id, turn_id)`; validate the exact constraints and ID-generation mechanism against the current schema.
- [ ] Idempotency prevents an already accepted submission from creating another turn or invoking Gemini again; the key and response contract are defined.
- [ ] Context-builder input/output contract is defined.
- [ ] Failed-turn context behavior is defined.
- [ ] Update summarization selection to use explicit turn relationships rather than message adjacency, and define how failed/incomplete turns interact with its checkpoint.
- [ ] Normal and streaming service contracts are defined.
- [ ] Generation lifetime independent of SSE, reconnection, and explicit cancellation behavior are defined.
- [ ] Partial-output and process-crash recovery behavior is defined.
- [ ] Failure recording and database-failure behavior are defined.
- [ ] Token accounting and LLM-call recording are defined.
- [ ] Idempotency and retry behavior are defined for the MVP.
- [ ] Post-commit summarization behavior is defined.
- [ ] Public service functions, return values, and errors are defined.
- [ ] Relevant schema, repository contracts, and migration setup have been inspected.
- [ ] Mermaid and text diagrams reflect the final decisions.

Once these are checked, use this document as the implementation specification for `chat_service.py`.
