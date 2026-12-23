# Chat Service Concurrency Decisions

**Status:** Discussion decisions recorded; implementation has not been authorized.  
**Purpose:** Preserve the concurrency, background-generation, reconnect, and reliability decisions made for the Threadline chat-service MVP. This supplements [chat_service.md](./chat_service.md); it does not replace or update that broader design record.

## 1. Goal and existing baseline

The goal is to support generation in multiple conversations at once without allowing multiple active generations in the same conversation, and without losing an accepted turn merely because its browser tab closes.

The existing same-conversation design remains the baseline:

- T1 serializes submissions for a conversation by locking the conversation row.
- A stale tab is rejected by comparing its expected turn ID with the latest turn ID in the database.
- A new turn is rejected while that conversation already has an active assistant generation.
- T1 inserts the user message and assistant placeholder together.
- T2 persists successful completion; T3 persists failure.

The cross-conversation limit described here is separate from those per-conversation checks.

## 2. Decisions

| Topic | Decision | Reason / consequence |
|---|---|---|
| Backend process scope | Use one backend process for the MVP. | A process-local limit then covers the whole running application. Multiple worker processes would each have their own limit and could exceed five in total, so multi-process deployment requires revisiting this choice. |
| Concurrent generations | Allow at most five generations across different conversations at once. | This is an application limit, not a database-connection-pool setting or a claim about Gemini's quota. |
| At-capacity behavior | Reject a new send before saving it when all five slots are occupied. Do not wait and do not accept it into a queue. | Avoids an accepted-but-not-running state and keeps the MVP straightforward. The client should keep the prompt available so the user can retry. |
| Slot reservation | Reserve a slot before token counting and before T1. Hold it through generation until T2 or T3 completes. | Token counting itself calls Gemini. Counting it inside the same admission limit avoids provider work when the app is already at capacity. |
| Slot release | Release immediately if token counting or T1 fails. After T1 accepts the turn, release only after a terminal success/failure path has been persisted. | Prevents failed submissions from leaking capacity and prevents a slot from being freed while its accepted turn is still active. Every terminal path must release exactly once. |
| Generation lifetime | Use a tracked in-process background task per accepted turn. Start it after T1 commits; do not make generation depend on the browser's HTTP connection. | Closing the browser tab should disconnect delivery, not cancel accepted generation. This does not introduce Redis, Celery, or a durable job queue. |
| External queue | Do not add Redis/Celery for the MVP. | The app rejects work when five slots are full instead of accepting jobs to wait in a backlog. There is one backend process, and the agreed restart behavior does not require work to resume after a crash. |
| Browser closes and reopens | Keep generating after the submitting tab closes. On reopening, show a `Generating...` placeholder; do not replay text generated while the user was away. | The final completed response or failure is loaded after it is persisted. Partial-output replay would require retaining and replaying chunks, which is not part of this MVP. |
| Live output in original tab | Stream tokens live to the tab that submitted the message while it remains connected. | Live streaming and task ownership are separate: the background generation continues if the stream subscriber disconnects. The exact chunk-delivery mechanism remains an implementation detail to verify. |
| Reopen updates | Poll while the turn is generating, every two seconds. Stop polling once it is completed or failed. | The page can notice completion without a long-lived stream reconnect/replay mechanism. The API endpoint and response contract still need to be designed against the actual code. |
| Process restart | On startup, mark leftover assistant turns in `streaming` as interrupted/failed. Do not resume them or add durable recovery. | An in-process task is lost when its process exits. Startup cleanup prevents a persisted turn from remaining stuck in `streaming` forever. |
| Gemini failures and quota | Do not automatically retry. Persist failure through T3, release the slot, and show an actionable error so the user can try again later. | Automatic retries can increase delay, cost, and quota pressure. A user retry is a separate attempt. |
| Timeout | Use the existing configured 60-second Gemini-client timeout as the initial target; if a Gemini request times out, fail through T3 and release the slot. | The exact semantics must be checked before implementation. This setting is known to be passed to the Gemini client; it is not yet confirmed to be a maximum duration for the whole turn or the HTTP/SSE stream. |

## 3. Why an in-process task rather than Redis/Celery?

A long task does not by itself require a broker. The relevant questions are whether the work must wait in a backlog, run on separate/multiple worker processes, or survive application-process failure.

### Request-bound generation

If the HTTP request itself owns generation, a browser disconnect or request cancellation can interrupt it. That conflicts with the requirement to keep an accepted turn generating after its tab closes.

### In-process background task

After T1 commits, the API starts a coroutine in the backend process and can return/stream independently. The task continues when the browser disconnects. A five-slot admission limit bounds the number of active tasks; when full, new work is rejected rather than queued.

This is the simplest fit for the agreed MVP, but it is not durable: if the backend process exits, its tasks are lost. The accepted behavior is to mark their persisted turns failed on the next startup, not to resume them.

### Redis and a worker system such as Celery

A broker and separate workers are useful when jobs need a backlog, independent scaling, cross-process coordination, retries, or recovery after a web-process restart. They add infrastructure and additional failure-handling decisions. They also do not automatically make the database T1 commit and job publication atomic; that requires additional reliability design.

Because this MVP rejects at capacity, uses one backend process, and accepts process-restart interruption, a broker's main benefits are not currently required. Revisit this if those requirements change.

## 4. Streaming, disconnect, and polling flow

1. The client submits a message.
2. The backend reserves a slot, performs token counting, and runs T1.
3. If T1 rejects the request, no turn is accepted and the slot is released.
4. After T1 commits, the backend starts the tracked background generation task.
5. While the submitting tab is connected, it receives generated chunks live.
6. If that tab closes, chunk delivery ends but generation continues.
7. If the conversation is reopened during generation, the page displays the persisted `Generating...` assistant placeholder and checks for status updates every two seconds.
8. When generation succeeds, T2 persists the completed assistant response; polling then retrieves and displays the full response.
9. If generation fails or times out, T3 persists failure; polling then displays the failure.
10. The task releases its slot after the terminal persistence path.

There is no partial-chunk replay after reconnect in this design. The database remains the source of truth for the turn's current status and final content.

## 5. Timeout learning notes

“Timeout” can refer to different waits; they should not be conflated:

- **Gemini request timeout:** maximum time the client waits for a provider request. The existing 60-second setting is passed to the Gemini client, but its precise behavior must be verified.
- **HTTP/SSE connection lifetime:** how long the browser's connection remains open. A disconnect should stop delivery to that client without cancelling the independent generation task.
- **Whole-turn deadline:** a maximum duration for the complete background generation lifecycle. It is not yet established that the existing Gemini setting provides this.

Before implementation, inspect the Gemini client and installed integration to determine whether the 60-second setting applies to token counting, streaming generation, idle time between chunks, or total request duration. Then explain the selected timeout behavior and its failure path before writing code.

## 6. Implementation sequence

The user wants each step explained and agreed before code. The assistant must not edit implementation files or run commands unless explicitly asked; the user will request code in chat when ready to paste or run it.

1. **Read-only code inspection:** Verify current service, T1/T2/T3, Gemini client, app lifespan, route structure, frontend data flow, and tests. Confirm actual timeout semantics and existing status field names.
2. **Capacity gate:** Add or specify a process-local, concurrency-safe five-slot admission mechanism. Make its full-capacity result explicit and reject before token counting/T1.
3. **Reservation lifecycle:** Reserve before token counting; release on token-count/T1 rejection; transfer responsibility to the accepted generation task after T1 commit.
4. **Background generation and live stream:** Start a tracked in-process task after T1. Keep generation independent of the client connection, and deliver chunks to the original connected tab. Choose the simplest safe per-turn event handoff after inspecting the current API/SSE patterns.
5. **Terminal paths and slot cleanup:** Route success through T2 and failures/timeouts through T3. Handle unexpected task errors explicitly and release the slot exactly once after terminal persistence.
6. **Startup recovery:** At app startup, mark turns left in `streaming` as interrupted/failed. Verify the update is scoped safely to the single-process startup lifecycle.
7. **Reopen polling:** Add the smallest API/frontend path to check the active turn and retrieve its terminal response/failure. Poll every two seconds only while generating, then stop.
8. **Validation and docs:** After behavior is agreed and implemented, add focused tests for admission, slot release, disconnect continuation, restart cleanup, failure, and polling. Update the main design document only when requested.

The sequence is a working outline, not authorization to implement. Details such as the API response shape, SSE event contract, task tracking data structure, timeout edge cases, and idempotency remain to be examined in the code and discussed.

## 7. Open details for later discussion

- Exact service/API response when the five slots are full.
- How to transfer streamed chunks from the background task to the original SSE subscriber without buffering/replaying them after disconnect.
- Behavior if more than one tab subscribes to the same active turn.
- Exact status-poll endpoint and payload; avoid repeatedly fetching unnecessary conversation history.
- Exact handling if T1 commits but the process exits before the background task starts; startup cleanup should cover the persisted placeholder.
- Whether a failure response distinguishes quota/rate-limit, timeout, provider, and application errors while avoiding unsafe provider details.
- Idempotency behavior for a client retry after T1 committed but before the client received the response.
- Exact timeout semantics after inspecting the Gemini client.

These are not additional features approved for the MVP; they are implementation details or correctness questions to resolve before the affected code is written.
