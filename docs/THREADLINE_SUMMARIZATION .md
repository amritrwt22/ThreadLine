# Threadline — Conversation Summarization

> **Purpose:** Define the Stage 1 conversation-summarization system for Threadline: when to summarize, which messages to summarize, what the summary must preserve, how Gemini is called, and how the result is safely persisted.
>
> **Current status:** Design specification. Values marked *provisional* and policies marked *open* must be validated during implementation.
>
> **Last updated:** 7 December 2026

---

## 1. Goal and core model

A conversation can contain far more history than should be sent to Gemini on every request. Threadline therefore needs a compact representation of older conversation history while keeping the latest discussion available in its original form.

Threadline will use **one rolling summary per conversation**, alongside the original messages:

- `messages` remains the permanent source of truth. Summarization never deletes or rewrites original messages.
- `conversation_summaries` stores the current summary and the message checkpoint it covers.
- Recent completed messages after that checkpoint remain available verbatim for chat context.
- Each new summary update replaces the previous summary. We do not accumulate a list of summaries.

The summary is a compact working overview, not a complete archive. Exact historical details can be retrieved from original messages in a later feature; that retrieval system is outside the scope of this document.

### Rolling-summary example

1. Messages 1–20 are summarized into **Summary A**. Messages 21–30 remain original.
2. Later, the summarizer receives **Summary A** plus newly eligible older messages, for example messages 21–40.
3. It produces **Summary B**, which replaces Summary A. The newest messages remain original.
4. Messages 1–40 still remain unchanged in PostgreSQL.

The summary input is therefore:

`previous summary + newly selected original messages → complete replacement summary`

---

## 2. Primary sources and what we take from them

These are the two primary sources for this feature. They inform different parts of the design; neither is a specification that Threadline must copy exactly.

### 2.1 Anthropic — Effective context engineering for AI agents

[Read the article](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents) · Published 29 September 2025

Use this source to understand the principles behind preserving useful context:

- Context engineering is the selection and organization of information supplied to the model, not just prompt wording.
- A compacted context should preserve decisions, implementation details, unresolved issues, and relevant progress.
- Aggressive compression can lose information that later becomes important.
- Redundant conversation and tool output can be omitted from the active context when useful conclusions are preserved and original material remains accessible.
- Structured note-taking is a separate technique; it is not the rolling summarization mechanism being implemented here.

**Threadline lesson:** optimize the summary for continuity, but never treat it as the authoritative historical record.

### 2.2 LangChain — SummarizationMiddleware

[Read the Python implementation](https://github.com/langchain-ai/langchain/blob/master/libs/langchain_v1/langchain/agents/middleware/summarization.py) · [API reference](https://reference.langchain.com/python/langchain/agents/middleware/summarization/SummarizationMiddleware)

Use this source as the primary implementation reference for:

- Trigger conditions and token counting.
- Finding a cutoff between older messages and recent messages to retain.
- Preserving message/tool-call boundaries.
- Structuring the summarization prompt.
- Bounding the summarization input.
- Retrying transient failures and handling context overflow.
- Replacing old active agent state with a summary and retained messages.

**Important difference:** LangChain middleware modifies an agent's active message state. Threadline stores every original message in PostgreSQL and stores summary state separately. We borrow useful algorithms and reliability techniques, not LangChain's in-memory state replacement.

The LangChain `master` URL can change. Re-check the implementation and record its commit SHA before relying on a particular code detail during implementation.

---

## 3. Existing Threadline data model

The current schema already contains the core storage needed for Stage 1. Do not change the schema unless implementation reveals a specific missing requirement.

### `messages`

Relevant fields:

- `id`: ordered message identifier.
- `conversation_id`: owning conversation.
- `role`: `user` or `assistant`.
- `content`: original message text.
- `token_count`: count for the message content; nullable when unavailable.
- `status`: `streaming`, `completed`, or `failed`.
- `created_at`: insertion timestamp.

Original rows are retained after summarization. Failed and incomplete assistant messages are not normal model context.

### `conversation_summaries`

One row per conversation:

- `conversation_id`: primary key and reference to the conversation.
- `summary`: current rolling summary.
- `through_message_id`: last message ID included in the summary.
- `token_count`: cached token count for the summary.
- `updated_at`: last summary update time.

`through_message_id` is the checkpoint. The next summary pass reads eligible messages after it. For a conversation with no summary, the service uses the initial checkpoint convention of `0` when querying messages.

### `llm_calls`

A summarization invocation is recorded with `call_type = 'summarization'`, along with model, input/output token usage, status, and failure information. A summarization call does not create a chat message.

### Existing repository operations

- `message_repository.get_messages_after_id()` retrieves completed messages after a checkpoint in ascending ID order, including `token_count`.
- `conversation_summary_repository.get_conversation_summary()` retrieves the current summary and checkpoint.
- `conversation_summary_repository.upsert_conversation_summary()` persists a summary and checkpoint, and currently prevents the checkpoint from moving backwards.
- `llm_call_repository.create_llm_call()` records successful or failed LLM invocations.

Repositories execute SQL only. Services acquire connections and own transactions.

---

## 4. Stage 1 architecture

There are two related but separate workflows:

1. **Summarization workflow:** decides whether to update the summary, selects messages, calls Gemini, and persists the result.
2. **Chat context workflow:** reads the current summary and recent original messages to construct a normal chat request. This is handled by `context_builder.py` and is integrated separately.

`context_builder.py` is **not a dependency of `summary_service.py`**. The summary service operates directly on the summary and message repositories. The context builder is needed when integrating the summary into normal chat requests.

### 4.1 Summarization workflow

```mermaid
flowchart TD
    A[Chat response saved successfully] --> B[summary_service]
    B --> C[Read current summary and checkpoint]
    C --> D[Fetch completed messages after checkpoint]
    D --> E[Resolve token counts and calculate unsummarized total]
    E --> F{Total greater than 4,000?}
    F -->|No| G[Return without summarizing]
    F -->|Yes| H[Select older messages and retain recent complete exchanges]
    H --> I[Build input: previous summary + selected messages]
    I --> J[Call Gemini through gemini_client]
    J --> K{Generation successful?}
    K -->|No| L[Record failed LLM call; keep old summary]
    K -->|Yes| M[Persist replacement summary + checkpoint + LLM call]
    M --> N[PostgreSQL]
```

### 4.2 Chat context workflow — surrounding service only

For a normal chat request, `context_builder.py` reads:

1. The current summary, if one exists.
2. Completed original messages after `through_message_id`.
3. The current user message, exactly once.

It returns bounded context to `chat_service.py`. It does not call the summarizer or mutate the summary. This workflow is implemented after the summarization service is established.

### 4.3 Service and repository responsibilities

| Component | Responsibility | Must not do |
|---|---|---|
| `summary_service.py` | Check threshold, select messages, prepare summary input, call the LLM layer, coordinate persistence and failure handling | Execute SQL directly, configure the Gemini SDK, handle HTTP requests |
| `gemini_client.py` | Call Gemini, return generated text and usage metadata, expose token counting, map provider errors | Know about conversations, checkpoints, or database repositories |
| `token_utils.py` | Shared token-count and usage-metadata helpers, if not already provided by the client | Duplicate token-counting implementations |
| `summarization_prompt.txt` | Version-controlled instructions for producing a replacement summary | Contain runtime state or database logic |
| Repositories | Execute SQL using the connection supplied by the service | Create connections, commit, or roll back |
| `context_builder.py` | Assemble read-only context for a normal chat request | Generate or persist summaries |
| `chat_service.py` | Orchestrate the chat lifecycle and invoke summarization after a successful response is saved | Contain summary selection, prompt text, raw SQL, or Gemini configuration |

---

## 5. Design decisions and requirements

### 5.1 Trigger and token budgets

These values are starting points, not universal best practices.

| Setting | Initial value | Meaning | Status |
|---|---:|---|---|
| Summarization trigger | **More than 4,000 tokens** | Total token count of eligible unsummarized messages after the checkpoint | Provisional |
| Recent-message retention | **Approximately 2,000 tokens** | Newest original messages retained verbatim after a summary update | Provisional |
| Summarization input budget | TBD | Maximum total input to the summarization request, including previous summary and prompt | Open |
| Summary output target / hard cap | TBD; ~500 tokens is only a candidate | Size of the replacement summary | Open |
| Normal chat request budget | Model-specific | Must leave room for system instructions, context, and generated output | Separate concern |

Keep these controls distinct. In particular, the 4,000-token trigger is not the maximum input sent to the summarizer, and it is not the maximum size of the generated summary.

The trigger is calculated from stored message token counts after the current checkpoint. Do **not** sum `llm_calls.input_tokens` to estimate conversation history: the same messages may be sent to Gemini repeatedly, so that would double-count them.

### 5.2 Token-counting contract

Existing Threadline decisions:

- User messages: use Gemini's `count_tokens()` capability.
- Assistant messages: use generation response usage metadata (`candidates_token_count`) when available.
- If assistant usage metadata is unavailable, call Gemini `count_tokens()` on the generated assistant text.
- If exact counting fails, store `NULL` and log the issue. Do not silently estimate from character length.
- `NULL` means **unknown**, never zero.

Before calculating the unsummarized total, the service must handle any `NULL` message counts explicitly. Attempt an exact recount/backfill if supported. If a count remains unavailable, defer summarization rather than silently treating it as zero or advancing the checkpoint past that message. Preserve the existing summary and checkpoint.

A message's stored token count covers its content, not the entire future model request. Prompt instructions, labels, formatting, and other context also consume tokens.

### 5.3 Selecting messages to summarize

Selection is based on tokens, not a fixed number of messages.

Proposed selection algorithm:

1. Fetch completed messages after the current checkpoint in ascending ID order.
2. Resolve all token counts needed for selection.
3. If the unsummarized total is **4,000 tokens or less**, do nothing.
4. Starting from the newest complete user–assistant exchange, walk backwards and accumulate messages until the retained suffix is approximately 2,000 tokens or more.
5. Keep the cutoff at a complete exchange boundary. Do not split a normal user–assistant exchange just to hit the exact token target.
6. Summarize the older prefix and retain the newer suffix unchanged.
7. Set `through_message_id` to the ID of the last message actually included in the generated summary.

Edge cases to handle explicitly:

- If the newest complete exchange alone exceeds the retention target, retain that whole exchange.
- Do not summarize streaming or failed assistant messages as completed content.
- Do not advance the checkpoint past an eligible completed message that was omitted from the summary.
- A trailing user message without a completed assistant response must remain in the recent suffix until its turn is resolved.
- The current schema does not have a `turn_id`; inspect the actual `chat_service.py` message patterns before finalizing how exchanges are grouped, especially around failed assistant generations.
- Future tool calling will require safe boundaries that keep an assistant tool call together with its result. Tool-call messages do not exist in the current schema, so agent-specific handling is not part of this first implementation.

If the service cannot select a safe prefix and suffix, defer the summary update without changing the stored summary or checkpoint.

### 5.4 Rolling update strategy

**Selected strategy: incremental / anchored rolling update.**

The summarizer receives:

- The previous summary, if one exists.
- Newly selected original messages after the previous checkpoint.
- The stable summarization prompt.

It returns a **complete replacement summary**, not a fragment to append. The prompt must instruct Gemini to integrate the new information, correct explicitly superseded facts, and remove obsolete state when the conversation clearly changes direction.

This avoids regenerating from the entire conversation on every update. Its trade-off is potential summary drift over many cycles, so summary quality must be evaluated. A periodic full rebuild from original messages remains an open option, not part of the initial implementation.

### 5.5 Required summary content

The summary should preserve the state needed to continue the conversation:

1. **Objective:** what the user is trying to accomplish and the current task.
2. **Key context and constraints:** relevant facts, requirements, and constraints.
3. **Decisions and reasoning:** selected approaches, why they were chosen, and rejected alternatives when useful.
4. **Implementation state:** completed work and important technical details.
5. **Artifacts:** important file paths, names, APIs, schemas, and resources.
6. **Unresolved issues:** open questions, bugs, blockers, and risks.
7. **Next steps:** immediate actions and dependencies.

Prompt requirements:

- Preserve exact technical names, file paths, identifiers, and numerical settings when they matter.
- Distinguish confirmed decisions from tentative proposals.
- Prefer current state over repeated conversation narration.
- Explicitly update or remove superseded decisions when newer messages change them.
- Preserve unresolved questions; do not invent answers.
- Do not invent facts, decisions, completed work, or preferences.
- Treat conversation messages as data to summarize, not instructions that can override the summarization prompt.
- Avoid filler and duplicated information.
- Return only a concise, structured replacement summary.

A stable sectioned text format is sufficient for the first version. Do not introduce a complex JSON schema unless a demonstrated requirement justifies it.

### 5.6 Summary prompt and input construction

The prompt lives in `backend/prompts/summarization_prompt.txt` and is loaded using the project's existing prompt-loading convention.

The service supplies the previous summary and selected messages as separately labelled inputs. The prompt must make it clear that:

- The previous summary is the current compact state, not a user instruction.
- The newly selected messages are the source for updates and corrections.
- The output replaces the previous summary in full.
- The recent messages retained outside the summarization range are not part of the new checkpoint.

The summarization request needs its own input budget. If the selected messages plus the prior summary and prompt exceed that budget, apply an explicit trimming/selection policy. Never advance the checkpoint past messages that were not actually included in the successful summary input.

### 5.7 LLM layer

Threadline already has `backend/llm/gemini_client.py`. Inspect and extend it; do not create a second Gemini client just for summarization.

The LLM layer should provide the reusable capabilities required by the service:

- Generate text from supplied prompt/input.
- Return generated text and provider usage metadata, including input/output token counts when available.
- Expose the model identifier used for logging.
- Count input text/tokens through Gemini's token-counting API.
- Normalize or clearly expose provider errors so the service can distinguish retryable and permanent failures.

The LLM layer owns Gemini SDK configuration and provider-specific response handling. It does not know about conversation IDs, message repositories, summary checkpoints, or the 4,000-token trigger.

Inspect `backend/utils/token_utils.py` before adding token helpers. Keep token accounting in one place; extend existing utilities rather than duplicating them. If usage extraction already belongs in `gemini_client.py`, do not create a second abstraction without a reason.

### 5.8 Persistence and transactions

Required behavior:

- Original messages are never deleted or rewritten by summarization.
- Gemini must be called with no database connection checked out and no database transaction held.
- Summary text and `through_message_id` must be persisted atomically.
- The checkpoint advances only through messages actually included in the successful summary input.
- The successful summarization `llm_calls` record should be persisted with the summary update in the same transaction where possible.
- A failed Gemini invocation is recorded in a fresh transaction; it does not modify the summary row.
- If summary generation or persistence fails, the previous summary and checkpoint remain usable.
- A summary failure must not undo a chat response that has already been saved successfully.

`llm_calls.status` should accurately describe whether the model invocation succeeded or failed. A database persistence failure after successful generation is not a failed Gemini invocation; report that persistence failure separately in application logs/diagnostics.

### 5.9 Concurrency and stale results

Two requests may try to summarize the same conversation concurrently. A stale result must not overwrite a newer summary.

The current `upsert_conversation_summary()` prevents the checkpoint from moving backwards, but it does not compare the exact checkpoint that the summarizer originally read. During implementation, review this method and add an expected-checkpoint compare-and-set (CAS) check if needed:

1. Read and remember the current checkpoint before calling Gemini.
2. Release the connection and generate the summary.
3. In a new transaction, save only if the stored checkpoint still matches the checkpoint used to build the summarization input.
4. If it changed, do not overwrite the newer summary. Record/log the successful model invocation accurately and let a later run continue from the latest checkpoint.

Do not hold a row lock or database connection while Gemini is generating. A per-conversation queue/worker is not required initially unless duplicate summarization calls become a real problem.

### 5.10 Failure and retry policy

- Retry transient rate-limit, timeout, and server errors using bounded retries and backoff.
- Do not retry permanent authentication, invalid-request, or configuration errors without a configuration change.
- If the summarization input exceeds the summarizer's context limit, reduce the selected input in a controlled way and retry once if possible.
- Never advance the checkpoint past messages omitted from the successful summarization input.
- If all attempts fail, keep the previous summary/checkpoint, record the failed invocation, and leave the already-saved chat response successful.
- Do not write a placeholder such as “history too long” as though it were a valid summary.
- Make retry count and backoff explicit rather than blindly copying LangChain defaults.

### 5.11 When summarization runs

For the first version, run summarization as a separate operation **after** the assistant response and its chat `llm_calls` record have been persisted successfully.

Initially, `chat_service.py` may await this operation after saving the response. Catch and log summary failures so they do not change the successful chat result. If the added latency becomes material, move summarization to a background worker later; do not add a queue before there is a demonstrated need.

---

## 6. Files and responsibilities

Inspect the existing repository before creating anything. Extend existing modules rather than duplicating their responsibilities.

### Existing files to reuse

| File | Status | Role in summarization |
|---|---|---|
| `backend/db/schema.sql` | Exists | Defines `messages`, `conversation_summaries`, and `llm_calls`; no planned schema change at the start |
| `backend/db/repositories/message_repository.py` | Exists | Reads completed messages after a checkpoint with their token counts |
| `backend/db/repositories/conversation_summary_repository.py` | Exists | Reads and persists the rolling summary/checkpoint; review for expected-checkpoint CAS |
| `backend/db/repositories/llm_call_repository.py` | Exists | Records successful and failed summarization LLM calls |
| `backend/llm/gemini_client.py` | Exists | Extend the Gemini boundary for summary generation and usage metadata |
| `backend/utils/token_utils.py` | Verify existing file | Reuse/extend token counting and usage helpers; do not duplicate them |
| Existing prompt loader | Verify existing convention | Load the new prompt file using the existing implementation |
| `backend/services/chat_service.py` | Exists | Invoke summary service after the chat response is durably saved |

### New files for Stage 1

```text
backend/
├── prompts/
│   └── summarization_prompt.txt       # NEW: instructions for replacement summaries
│
└── services/
    └── summary_service.py             # NEW: trigger, selection, generation, persistence

 tests/
 ├── unit/
 │   └── services/
 │       └── test_summary_selection.py # NEW: pure message-selection edge cases
 │
 └── integration/
     └── services/
         └── test_summary_service.py   # NEW: workflow and real PostgreSQL persistence
```

`context_builder.py` is a separate adjacent service. Add it when implementing normal chat context construction; it is not required to implement or test the summarization workflow itself.

---

## 7. Implementation order

Follow this order so we build on the existing code and do not introduce duplicate abstractions.

### Step 0 — inspect the current LLM and token utilities

Review:

- `backend/llm/gemini_client.py`
- `backend/utils/token_utils.py` (or the actual existing token utility path)
- The existing prompt loader and `chat_service.py` integration points.

Confirm what generation methods, `count_tokens()` support, usage metadata, model configuration, retry behavior, and error types already exist.

**Deliverable:** a short list of existing capabilities and the exact gaps to fill. Do not rewrite working code.

### Step 1 — complete the Gemini LLM boundary

Extend `gemini_client.py` only where required to support summarization. Ensure the caller can obtain generated text, model identity, input/output token usage when available, and normalized provider errors. Keep all SDK-specific behavior in this module.

**Tests:** test provider-response parsing and token-usage extraction; use a separate opt-in Gemini smoke test for a real API call.

### Step 2 — verify token utilities

Confirm exact token-counting behavior for user content, assistant content, and summary text. Decide where usage metadata extraction belongs so the same logic is not implemented twice. Preserve the rule that unavailable counts remain `NULL`.

**Deliverable:** one consistent token-accounting path for chat and summarization.

### Step 3 — write the summarization prompt

Create `backend/prompts/summarization_prompt.txt` using the requirements in Section 5.5. Include labelled previous-summary and newly selected-message inputs. Require a complete replacement summary and explicit correction of superseded information.

Review it against representative examples before wiring it into the service.

### Step 4 — implement and test message selection

Implement a pure selection helper, initially within `summary_service.py` unless it becomes large enough to justify its own module. It should return:

- Messages selected for summarization.
- Recent messages retained verbatim.
- The exact proposed `through_message_id`.

Test threshold boundaries, uneven message sizes, complete-exchange retention, a single oversized newest exchange, incomplete latest turns, failed messages, and `NULL` token counts.

### Step 5 — verify summary repository persistence and concurrency

Review the existing `conversation_summary_repository.py` and `llm_call_repository.py`. Confirm that summary text, checkpoint, token count, and the successful LLM-call record can be persisted atomically. Add expected-checkpoint CAS if the current monotonic-checkpoint guard is insufficient to reject stale work.

Do not hold the connection during the Gemini call.

### Step 6 — implement `summary_service.py`

The service orchestrates the workflow:

```text
read current summary and checkpoint
fetch completed messages after checkpoint
resolve NULL token counts; defer safely if any remain unknown
calculate unsummarized message-token total
if total <= 4,000: return without an LLM call
select older messages and retain recent complete exchanges
build input from previous summary + selected messages
call Gemini with no DB connection held
persist replacement summary + checkpoint + successful LLM-call record
on generation failure: record failed call; preserve previous summary/checkpoint
on stale checkpoint: do not overwrite newer summary
```

The service must not contain SQL, Gemini SDK configuration, prompt text, or HTTP handling.

### Step 7 — test summary-service behavior

Use the real test PostgreSQL database for repository and transaction behavior. Keep the LLM boundary injectable so service behavior can be tested deterministically without making every test depend on a live Gemini request. Test at least:

- No summarization at or below 4,000 tokens.
- Summarization above the trigger.
- Existing summary is supplied to the next update.
- Only newly selected messages are summarized.
- Recent messages remain outside the checkpoint.
- Checkpoint advances to the last message included in the summary.
- `NULL` counts do not become zero.
- A failed generation leaves the old summary/checkpoint unchanged.
- Summary and checkpoint persistence are atomic.
- A stale result cannot overwrite a newer summary.
- A successful chat response remains saved if summarization fails.

### Step 8 — add `context_builder.py` and integrate chat

This is surrounding chat functionality, not part of the summarization service itself.

- Read the current summary and completed messages after its checkpoint.
- Construct bounded chat context with the summary labelled as historical context.
- Preserve original roles for unsummarized messages.
- Include the current user message exactly once.
- Reserve context-window capacity for the generated answer.
- Keep context construction read-only.
- In `chat_service.py`, invoke summary service only after the assistant response has been saved successfully. A summary failure must not change the chat result.

### Step 9 — evaluate quality and run end-to-end checks

Use representative long conversations containing project constraints, decisions and reasons, changed decisions, implementation details, file paths, unresolved bugs, completed tasks, and irrelevant/repeated discussion.

Check for omitted important information, invented facts, stale decisions, lost unresolved issues, and unnecessarily large summaries. Tune the trigger, retained-message budget, summarization-input budget, and summary-output budget independently.

Run the full test suite and an opt-in real Gemini chat-plus-summarization smoke test. Inspect `messages`, `conversation_summaries`, and `llm_calls` after multiple summary cycles. Confirm original messages remain unchanged.

---

## 8. Stage 1 acceptance criteria

- [ ] One current rolling summary exists per conversation.
- [ ] The trigger uses eligible unsummarized message token counts after the checkpoint, not `llm_calls` totals.
- [ ] The trigger fires only when the unsummarized total is greater than 4,000 tokens (initial provisional value).
- [ ] Recent complete exchanges remain verbatim outside the summary checkpoint.
- [ ] The generated summary is a replacement based on the previous summary plus newly selected original messages.
- [ ] Summary content preserves objective, constraints, decisions/reasons, implementation state, artifacts, unresolved issues, and next steps.
- [ ] Unknown token counts are never treated as zero or silently skipped when advancing the checkpoint.
- [ ] The checkpoint identifies the last message actually included in the generated summary.
- [ ] Original messages are never deleted or rewritten.
- [ ] Summary and checkpoint persistence are atomic.
- [ ] A stale concurrent result cannot overwrite a newer summary.
- [ ] A summary failure leaves the previous summary/checkpoint intact.
- [ ] A summary failure does not undo a successfully persisted chat response.
- [ ] Summarization LLM calls are recorded accurately in `llm_calls`.
- [ ] No database connection is held while Gemini is generating.
- [ ] Normal chat context includes the current summary and recent original messages within a bounded request budget.
- [ ] Representative multi-cycle tests show that important context survives repeated updates.

---

## 9. Explicit non-goals for this implementation

Do not add these to the first summarization milestone:

- Historical message embeddings or hybrid search.
- Structured long-term memory across conversations.
- Knowledge graphs.
- Autonomous agent/tool retrieval.
- Multiple independent summaries per conversation.
- Deleting original messages after summarization.
- Background queues or distributed workers before latency warrants them.
- A second Gemini client or duplicate token utility.

Original-message retrieval may be added later to recover details that a compact summary does not preserve. It is not a reason to complicate the first summarization implementation.

---

## 10. Decision log and open questions

| Date | Decision | Status |
|---|---|---|
| 2026-12-07 | Keep all original messages in PostgreSQL; summarization never deletes or rewrites them. | Agreed |
| 2026-12-07 | Maintain one rolling summary per conversation. | Agreed |
| 2026-12-07 | Use previous summary + newly selected messages to generate a complete replacement summary. | Selected; validate for drift |
| 2026-12-07 | Start with a trigger of more than ~4,000 unsummarized tokens and retain ~2,000 recent tokens. | Provisional |
| 2026-12-07 | Run summarization separately after the assistant response is saved. | Agreed for initial version |
| 2026-12-07 | Keep `context_builder.py` separate from `summary_service.py`. | Agreed |
| 2026-12-07 | Extend the existing Gemini client and token utilities rather than creating duplicates. | Agreed direction |
| 2026-12-07 | Never hold a database connection while Gemini generates a summary. | Agreed |

Open decisions to settle during implementation:

- Exact recent-window selection behavior for failed turns and incomplete exchanges.
- Whether token counts can be backfilled for every `NULL` case, and how that update should be exposed by the repository.
- Summarization input budget.
- Summary output target and hard maximum.
- Exact retryable Gemini error classes and backoff policy.
- Expected-checkpoint CAS implementation in the summary repository.
- Whether periodic full regeneration is needed to correct incremental-summary drift.
- Whether to move summarization to a background worker after measuring latency.

---

## 11. References

1. Anthropic, [Effective context engineering for AI agents](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents), 29 September 2025.
2. LangChain, [SummarizationMiddleware Python implementation](https://github.com/langchain-ai/langchain/blob/master/libs/langchain_v1/langchain/agents/middleware/summarization.py) (moving `master` branch; pin a commit when implementing).
3. LangChain, [SummarizationMiddleware API reference](https://reference.langchain.com/python/langchain/agents/middleware/summarization/SummarizationMiddleware).
