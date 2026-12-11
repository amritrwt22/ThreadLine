# Threadline --- Incremental Summarization Trigger Design

> **Status:** Proposed design update for the Stage 1
> conversation-summarization specification.\
> **Purpose:** Avoid fetching all unsummarized messages and summing
> their token counts after every chat turn.

## 1. Decision: maintain a cached unsummarized-token counter

Instead of retrieving the summary checkpoint, fetching every
unsummarized message, and summing their token counts after each
response, maintain a running counter on the `conversations` row:

``` sql
unsummarized_token_count INTEGER NOT NULL DEFAULT 0
    CHECK (unsummarized_token_count >= 0)
```

The counter represents the sum of `token_count` for completed user and
assistant messages that are eligible for summarization but are not yet
covered by the current summary.

It is a cached aggregate used for the inexpensive trigger check. The
`messages` table remains the source of truth.

### Why this is cheaper

The trigger check becomes a single-column read:

``` sql
SELECT unsummarized_token_count
FROM conversations
WHERE id = %s
  AND deleted_at IS NULL;
```

There is no need to fetch all message rows or calculate
`SUM(token_count)` on every turn. The more expensive message retrieval
and selection happen only after the counter crosses the configured
threshold.

## 2. When the counter changes

Update the counter only when a complete user--assistant exchange has
been successfully persisted.

### Successful chat turn

The user message is inserted when the request arrives. Its token count
is stored on that message.

The assistant message is initially inserted with empty content,
`status = 'streaming'`, and `token_count = NULL`.

After Gemini finishes successfully, the service persists the final
assistant content, its final token count, and `status = 'completed'`. In
that same database transaction, increment the conversation counter by:

``` text
user message token_count + assistant message token_count
```

The increment must happen only once. Prefer a guarded repository
operation that changes the assistant message from `streaming` to
`completed` and updates the counter within the same transaction. If the
assistant message is already completed, a retry must not increment the
counter again.

### Failed or incomplete generation

Do not increment the counter for a turn whose assistant response failed
or never completed. Its user message remains in the original history,
but it is not included in the counter under this policy.

This keeps the counter aligned with the current selection policy:
summarization operates on complete successful exchanges. If the product
later decides that user messages from failed turns should be summarized,
the accounting and turn-selection rules must be changed together.

### Successful summary persistence

When a new summary is successfully persisted, decrease the counter by
the sum of the token counts for the messages actually included in that
summary.

The summary replacement, checkpoint update, and counter decrement must
happen in the same transaction. Do not decrement the counter when
generation fails, the summary is empty, or a stale checkpoint causes the
update to be rejected.

The decrement must use the exact selected messages included in the
successful summarization input---not the entire fetched message set.

## 3. Updated workflow

The normal post-chat trigger path reads only the cached counter. It
fetches message history only when summarization is actually required.

``` mermaid
flowchart TD
    A[User sends a message] --> B[Persist user message and its token count]
    B --> C[Create empty streaming assistant message]
    C --> D[Generate assistant response]
    D --> E{Generation successful?}
    E -->|No| F[Mark assistant message failed]
    F --> G[Do not increment counter]
    E -->|Yes| H[Persist final assistant content, token count and completed status]
    H --> I[Atomically add user + assistant token counts]
    I --> J[Read unsummarized_token_count]
    J --> K{Counter > trigger threshold?}
    K -->|No| L[Return; no message-history fetch]
    K -->|Yes| M[Load summary/checkpoint and eligible completed messages]
    M --> N[Select older complete exchanges; retain recent exchanges]
    N --> O[Generate replacement summary]
    O --> P{Generation successful and result valid?}
    P -->|No| Q[Record failure; leave summary and counter unchanged]
    P -->|Yes| R[Atomically save summary, checkpoint, LLM call and decrement counter]
```

## 4. Repository/service responsibilities

Keep SQL in repositories and workflow decisions in services.

  --------------------------------------------------------------------------
  Component                              Responsibility
  -------------------------------------- -----------------------------------
  `message_repository.py`                Insert user/assistant messages;
                                         persist assistant completion;
                                         expose the user message token count
                                         needed for turn accounting if it is
                                         not already available to the
                                         service

  `conversation_repository.py`           Read the cached counter and
                                         atomically increment it for a
                                         successfully completed exchange

  `conversation_summary_repository.py`   Persist the replacement
                                         summary/checkpoint and decrement
                                         the counter in the same
                                         transaction, or expose a repository
                                         operation that supports this atomic
                                         update

  `summary_service.py`                   Read the counter and decide whether
                                         to load messages; only perform full
                                         selection and summarization when
                                         the threshold is exceeded

  `chat_service.py`                      Coordinate the successful turn
                                         transaction and supply the two
                                         message token counts to the counter
                                         update
  --------------------------------------------------------------------------

A repository operation should not open its own connection or commit. The
service owns the transaction and passes the connection into repository
functions.

## 5. Trigger and summarization flow

Split the workflow into two clear operations:

### `trigger_summarization(...)`

1.  Read `unsummarized_token_count` for the active conversation.
2.  Compare it with `SUMMARIZATION_TRIGGER_TOKENS`.
3.  If the value is at or below the threshold, return without fetching
    messages.
4.  If the value is above the threshold, invoke
    `summarize_conversation(...)`.

This operation is intentionally cheap. It does not fetch the summary,
checkpoint, or message history.

### `summarize_conversation(...)`

1.  Read the existing summary and checkpoint.
2.  Fetch completed messages after the checkpoint.
3.  Verify that token counts are known and consistent with the counter.
4.  Select an older prefix while retaining recent complete exchanges.
5.  Build the summarization prompt using the previous summary and
    selected messages.
6.  Call Gemini without holding a database connection.
7.  Persist the replacement summary, checkpoint, successful LLM-call
    record, and counter decrement atomically.
8.  On generation or persistence failure, preserve the existing summary
    and do not decrement the counter.

The trigger check is an optimization, not the source of truth. The
summarization workflow must still validate the actual messages and token
counts before advancing the checkpoint.

## 6. Transaction and concurrency requirements

### Exactly-once counter increment

The assistant completion and counter increment must be one transaction.
The update must be conditional on the assistant message still having
`status = 'streaming'`, so retrying the completion operation cannot add
the same turn twice.

The service must know which user message belongs to the assistant
response. Pass its message ID or its already validated token count
explicitly; do not guess based on the latest message in the
conversation.

### Atomic summary decrement

The summary row update, checkpoint advancement, successful `llm_calls`
insert, and counter decrement must commit or roll back together.

Use the existing expected-checkpoint/concurrency protection when
persisting a summary. If another summarization run has already advanced
the checkpoint, reject the stale update and leave the counter unchanged.

### Counter bounds

The counter must never become negative. A guarded update or database
constraint should reject an invalid decrement. A mismatch should be
logged and investigated rather than silently clamped to zero.

### Reconciliation

Because the counter is denormalized state, provide a way to verify or
rebuild it from the source tables during development or maintenance:

``` sql
SELECT COALESCE(SUM(m.token_count), 0)
FROM messages AS m
WHERE m.conversation_id = %s
  AND m.status = 'completed'
  AND m.token_count IS NOT NULL
  AND m.id > %s;
```

The query above is only a starting point: production reconciliation must
apply the same complete-exchange eligibility policy as the counter.
Unknown token counts must be surfaced, not silently omitted.

Run reconciliation in tests and optionally as an administrative
maintenance operation. Do not run this aggregate query on every chat
turn.

## 7. Schema change

Add the counter to `conversations`:

``` sql
ALTER TABLE conversations
ADD COLUMN unsummarized_token_count INTEGER NOT NULL DEFAULT 0
CHECK (unsummarized_token_count >= 0);
```

For a fresh MVP database, add the column directly to the
`CREATE TABLE conversations` definition instead of applying the
`ALTER TABLE`.

The counter starts at zero for new conversations. If existing
development data is retained when the schema changes, backfill the
counter from eligible completed exchanges before relying on it.

## 8. Important limitation: unknown token counts

The counter can be maintained accurately only when both message token
counts are known at the time the successful turn is committed.

-   User message token count should be obtained before or during
    user-message persistence.
-   Assistant token count should come from Gemini usage metadata, with
    an exact Gemini token-counting fallback if required.
-   If either count is unavailable, do not pretend it is zero.

For the initial implementation, the safest policy is to leave the
counter unchanged and mark the accounting as needing reconciliation when
a completed turn has an unknown count. The trigger may then undercount,
so the service should log this condition and provide a repair path. A
more robust later design could add a separate
`token_count_pending`/accounting state or calculate a fallback exact
count before committing the completed turn.

Do not advance a summary checkpoint over messages whose token counts are
unknown.

## 9. Updated implementation order

1.  Add `unsummarized_token_count` to the `conversations` schema.
2.  Add repository methods to read and atomically increment the counter.
3.  Update assistant completion persistence so completion and counter
    increment happen in one transaction and only once.
4.  Update summary persistence so summary/checkpoint/LLM-call/counter
    decrement are atomic.
5.  Implement `trigger_summarization()` as the cheap counter check.
6.  Implement `summarize_conversation()` for message retrieval,
    selection, generation, and persistence.
7.  Test duplicate completion attempts, failed turns, unknown token
    counts, stale summary writes, rollback behavior, and counter
    reconciliation.

## 10. Decision summary

-   Maintain a cached `unsummarized_token_count` on each conversation.
-   Increment it once, after a complete user--assistant exchange is
    successfully persisted.
-   Do not count failed or incomplete assistant turns under the current
    complete-exchange policy.
-   Check only the counter after each successful chat turn.
-   Fetch the summary, checkpoint, and message records only after the
    trigger threshold is exceeded.
-   Decrement the counter only when the corresponding summary and
    checkpoint are successfully committed.
-   Keep the original `messages` rows as the source of truth and retain
    a reconciliation path for the cached counter.
