# Chat Service Terminal MVP — Discussion Decisions

**Discussion date:** 2026-12-23  
**Status:** Decisions from discussion; implementation still requires approval one part at a time.  
**Purpose:** Record the questions, explanations, and choices made while preparing to implement the chat service and automatic summarization using a terminal client. This supplements [chat_service.md](./chat_service.md), [chat_service_concurrency_decisions.md](./chat_service_concurrency_decisions.md), and the summarization design documents.

## Goal for this implementation stage

First make one conversation work end to end through the chat service and an interactive terminal client. The terminal client is a developer-facing way to exercise the same service that a future frontend will use; it is not a second chat implementation.

Do not build the HTTP/SSE or frontend integration in this stage. Defer the application-wide five-generation limit until clients can share one backend process. Continue to require approval before each code change; this document records design decisions, not permission to edit implementation files.

## Questions discussed and answers

### 1. Should the global five-generation limit come before single-conversation chat works?

**Answer:** No. First get a single conversation working end to end. Add cross-conversation capacity control later.

**Reason:** A five-slot gate has no value until an accepted turn can generate and finish. The existing per-conversation T1 lock, stale-head check, and active-generation check remain the baseline.

### 2. Is an HTTP API required to exercise the service?

**Answer:** No. A terminal runner can initialize the database pool and Gemini client and call the Python service directly. Keep the existing FastAPI `main.py` as app setup; put CLI input/output in a separate terminal adapter.

**Sequence chosen:** Service plus direct terminal client first; HTTP/SSE later when integrating a frontend.

**Limitations:** A direct terminal client tests the service path, but it does not prove browser-disconnect behavior. A later HTTP client should connect to a separate, longer-lived backend process to verify those behaviors.

### 3. Should the terminal and future frontend have separate chat implementations?

**Answer:** No. Use one transport-independent chat service. The terminal handles terminal input/output; a future HTTP route will translate HTTP/SSE to and from the same service. Neither adapter should duplicate T1/T2/T3, context construction, Gemini orchestration, or summarization logic.

The chat service must not call `input()` or print. It should expose generated text to its caller in a way that the terminal can print and a future API can translate to SSE.

### 4. How should the terminal client handle conversations?

**Answer:** Use an interactive prompt loop in each terminal.

- A new conversation is created together with the first submitted prompt, not when the CLI starts. This avoids empty conversations if the user exits without sending anything.
- A terminal can resume a conversation by ID.
- When resuming, display the latest 10 saved messages—about five complete user/assistant turns. This display limit does not limit the context supplied to Gemini.
- Separate terminals may work with separate conversations against the same database.

### 5. What happens if a terminal is interrupted during generation?

**Answer:** On graceful Ctrl-C, stop the generation and persist failure through T3. A hard process crash may leave a `streaming` assistant row until a safe recovery mechanism is implemented with the shared backend server.

This temporary direct-CLI limitation does not replace the previously discussed goal for a future browser client: a browser disconnect should not cancel accepted generation when the backend server remains running.

### 6. How should the chat service expose live generated text?

**Answer:** Use plain text chunks, not a larger set of lifecycle event objects. The terminal prints each chunk as it arrives. Service failures are reported explicitly after the failure path is persisted through T3; they must not look like successful completion.

The Python service interface should remain separate from the future SSE wire format. Exact function signatures and how the service reports final metadata still need to be designed before implementation.

### 7. What token-count fallback should be used?

**Answer:** When exact Gemini token counting or response usage is unavailable, estimate with `ceil(character_count / 4)` and store the best available count in the existing token-count field.

- Apply the estimate to user and assistant message counts so a missing exact count does not block T1/T2 accounting.
- Apply the same estimate to generated summary text when its exact count is unavailable.
- Keep provider-reported `llm_calls` usage fields `NULL` when Gemini did not report those values; do not present estimates as provider usage.
- Make the fallback visible in logs/documentation. The count is approximate and can cause summarization to trigger earlier or later than an exact tokenizer would.
- No new schema field for exact-versus-estimated provenance was chosen.

**Important documentation mismatch:** The existing summarization documents say not to estimate from character length and to defer when exact counts remain unavailable. Today’s decision supersedes that behavior for the implementation, but those existing documents have not yet been updated. Reconcile them when documentation changes are authorized.

### 8. When should automatic summarization run?

**Answer:** After T2 has successfully committed the completed assistant response and updated the unsummarized-token counter. Initially await the summary attempt before the same terminal session accepts its next prompt. A summary failure must be logged and must not turn a successfully persisted chat answer into a failure.

The documented initial trigger remains **strictly greater than 4,000** eligible unsummarized tokens. This boundary was carried forward from the design/code rather than changed in this discussion.

### 9. What should the user see while summarization runs?

**Answer:** In the terminal, show a temporary `Summarizing…` indicator. After successful summary persistence, print a terminal-only notice such as `Conversation summarized.` Do not save this notice as a chat message or include it in Gemini context. Do not show the success notice if no summary was persisted.

Because the terminal awaits summarization, it does not prompt for another message during that operation.

### 10. Can another client send to the same conversation while summarization runs?

**Answer:** Yes. Summarization is post-turn maintenance; do not add a conversation-wide “summarizing” lock. The current terminal waits, but a separate client may submit to the same conversation.

**Correctness requirements:**

- Read the summary and messages used for chat context consistently.
- Use the summary checkpoint compare-and-swap so an older summary result cannot overwrite a newer one.
- Keep database connections/transactions closed while Gemini is generating the summary.
- Test counter updates and summary persistence when a new chat turn and summarization overlap.

A future UI may show a progress indicator, but disabling Send must not be the backend correctness mechanism.

### 11. What if assembled chat context is too large for Gemini?

**Answer:** Keep the system prompt and current user message intact, then remove the oldest complete prior user/assistant turns until the context fits the configured model budget. Never split a turn or silently truncate the current message. If the irreducible prompt, summary, and current message still do not fit, fail the accepted turn clearly rather than crash or pretend the request succeeded.

The exact model input budget and output-token reservation still need to be verified before implementation.

## Deferred until the shared HTTP/backend stage

- HTTP routes, SSE transport, frontend integration, and the final HTTP response/event contracts.
- The five-generation cross-conversation cap. Multiple direct CLI processes do not share an in-memory cap; to test a global cap later, multiple clients must use one backend process.
- Browser disconnect/reopen behavior, polling, and partial-output replay.
- Startup recovery for turns stranded by a hard backend-process crash.
- Any backend-wide lock for summarization; current decision is not to block another client’s send during summarization.

## Implementation details still to resolve before their code is written

- Verify the exact behavior of the configured Gemini timeout. The existing client timeout is not assumed to be a whole-turn deadline.
- Define the configured model context budget and output reservation used by the context-trimming policy.
- Finalize how the service reports completion metadata (including whether a summary was saved) while streaming plain text chunks.
- Verify and test the interaction between context reads, summary checkpoint CAS, and atomic counter updates.
- Reconcile the rough-estimate decision with the existing summarization specifications before treating those specifications as current.

## Existing design decisions retained

This discussion did not replace the established chat-service rules in the main design document: T1 persists the user message and assistant placeholder atomically; T1 checks the conversation head and active generation; context includes only complete successful user/assistant turns sharing a `turn_id`; T2/T3 own terminal persistence; and failed turns remain in full history but are excluded from future LLM context and summaries.


### CLI/UX Architecture & Decisions (2026-12-23 — Finalized with Cline)

**Design Objective:** To create a persistent, interactive terminal-first interface that functions as the "Head" of the system, utilizing the existing chat service as a "Headless Engine." This design ensures that the frontend transition remains a "thin client" implementation in the future.

#### 1. Interaction Model
*   **Stateful/Shell-style Loop**: The CLI will launch into an interactive environment (Shell-like). The application lifecycle persists until an explicit `/quit` command is received.
*   **Main Menu**: Upon launch, the user is presented with a list of conversations (sorted by recency). The menu is interactive (allowing Up/Down arrow selection).
*   **Active Chat Session**: Selecting a conversation shifts the prompt state to `[Conversation Name] >`. The CLI maintains the `conversation_id` in its session memory, meaning the user does not need to re-identify the conversation for every message.

#### 2. Operational Behaviors
*   **Generation Blocking**: While the AI is generating (`start_chat_turn` is active), the terminal input will be disabled (UI input blocked) to prevent race conditions. The user will see a visual indicator (e.g., a spinner).
*   **Interrupt Handling (`Ctrl+C`)**: If `Ctrl+C` is pressed during active generation, the CLI will explicitly call `stop_chat_turn`. The backend will then finalize the assistant message as `failed` (T3 transaction), and the CLI will return to the active chat prompt.
*   **Command Syntax**: System commands are prefixed with `/`. 
    *   `/list`: Returns the user to the Main Menu.
    *   `/new`: Initiates conversation creation flow.
    *   `/quit`: Exits the session.
*   **Creation Flow**: "New Conversation" is a dedicated, separate step from messaging.
    1.  User selects `[+] New Conversation` from the menu.
    2.  CLI prompts for a Title.
    3.  CLI creates the conversation via the backend service.
    4.  CLI enters the Active Chat loop for that new ID.

#### 3. Frontend-Proofing Strategy
*   **Thin Adapter Pattern**: The CLI logic is explicitly separated from `chat_service.py`. The service remains a pure Python function set. Any future UI implementation (e.g., React/FastAPI) will treat the service layer as a stateless backend engine, reusing the exact logic defined for this terminal tool.
