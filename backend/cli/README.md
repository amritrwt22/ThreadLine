# ThreadLine CLI

A full-screen terminal UI for ThreadLine, built with
[Textual](https://textual.textualize.io/) + Rich. The look is the
borderless Claude-style design: neutral-dark background, ~1-cell
padding, white headings, muted grey text, orange only in tiny spots
(user `>` arrow, logo stripes), blue for commands only, green
success, pink `::` status/error, amber warnings, and a hollow-mask
logo (click it: stripes rest at level 2; click spreads them
further, eyes shine orange, blink, back to level 2; idle blink).

## Run it

From the repository root (virtualenv active):

```bash
pip install rich==13.9.4 textual==0.85.0
python -m backend.cli
```

Conversations are real (PostgreSQL via Docker, `.env` with
`DATABASE_URL`); sending still returns a stub reply. If the
database is unreachable the app still opens in stub mode with
amber warnings — nothing is saved then.

## The four screens

One persistent header (mask, name, model — never changes); only
the body swaps. No border.

| Screen | How you get there | What happens |
|---|---|---|
| **Landing** | Launch, `/home` | "Welcome back" + title box. `Enter` creates the conversation and starts its chat. **No bottom input, no chat without a conversation.** Fully keyboard-operable: `↓` from the title box selects recent rows / "View all", `↑`/`↓` move, `Enter` opens, `Esc` back to the title box (mouse click also works). Empty title is rejected. |
| **Conversation list** | View-all, `/list` | Conversations, most recent first, relative times (`2h ago`). `↑`/`↓` to move, `Enter` to open, `Esc` to go back. |
| **New conversation** | `/new` in chat | Title box; `Enter` creates and enters its chat, `Esc` cancels. |
| **Active chat** | Create/pick | Claude style: title in the header meta line, user messages on a full-width grey band (`>`), AI replies rendered as markdown, pink italic `::` status, amber warnings, green `✓` success, `⎿` sub-lines, animated thinking spinner (no stop). Bottom input between hairlines; typing `/` opens the command menu; `↑` recalls message history; `/home` landing, `/new` new chat, `/list` switch, `/rename <title>`, `/delete` (y/n confirm), `/quit` exit. Input locks while a reply is generating. |

Notes:

- Plain messages never create a conversation implicitly.
- While typing a slash-command the input text turns blue
  (command mode) and the autocomplete menu opens.
- Errors (unknown command, missing conversation, empty title)
  show as a hint instead of crashing or shifting the layout.
- `Ctrl+C` hints at `/quit` rather than killing the TUI.

## Architecture

```text
 [ User in Terminal ]
        │  types a message or /command
        ▼
 backend/cli/main.py        boot: settings + pool, stub fallback
        │
        ▼
 backend/cli/app.py         screens, state, input routing
        │                   (landing / list / new / chat)
        ├── widgets.py      MaskLogo, ThreadLineHeader, RecentRow,
        │                   ConversationItem, MessageBlock, ChatInput
        ├── styles.py       palette, Rich theme, Textual CSS
        │
        ▼  cmd_* calls only
 backend/cli/commands.py    data controllers + real/stub stores
        │  (sync calls in ONE worker thread; UI thread draws)
        ▼
 backend/services/…         conversation_service (all 5 functions)
 backend/db/repositories/…  message history, PostgreSQL via psycopg
 backend/llm/…              Gemini client (next phase: chat)
```

### Module responsibilities

| File | Role | Depends on |
|---|---|---|
| `main.py` | Boot: settings + pool + stub fallback; logging to a temp file | `app.py`, `commands.py` |
| `__main__.py` | Makes `python -m backend.cli` work | `main.py` |
| `app.py` | Screen orchestration: layout, mode state, input dispatch, transcript rendering | `commands.py`, `widgets.py`, `styles.py` |
| `widgets.py` | Reusable widgets + pure formatting helpers (relative time, model name, path) | `styles.py` |
| `styles.py` | The look: palette constants, Rich `CLI_THEME`, Textual `APP_CSS`. Pure data, no logic | — |
| `commands.py` | UI-agnostic data controllers + `RealConversationStore` / `StubConversationStore` (same interface) | `conversation_service`, `message_repository` |

Rules the code follows:

- **app.py never touches data directly.** It calls `commands.cmd_*`
  and renders the result. Each controller returns
  `(status_message, payload)`.
- **widgets.py never fetches data.** Widgets receive plain dicts and
  strings; the active conversation and current screen live in app.py.
- **styles.py is the only place colours exist.** Restyle = edit one file.
- **Every file** opens with a docstring covering purpose,
  responsibilities and relations to other files; every function has
  an intent / IN / OUT / IMPORTANT docstring.

## Current state

- **Conversations are real:** create / list / open / rename /
  delete + history read go to PostgreSQL through
  `conversation_service` (all 5 functions) and
  `message_repository.get_conversation_messages`.
- **Chat is still stub:** sending returns one fixed reply
  (`STUB_REPLY`), nothing is saved. Next phase wires
  `chat_service.start_chat_turn` + Gemini streaming.
- **Boot failure is Claude-style:** app opens anyway, amber
  warnings on landing, stub store, nothing saved.
- **Threading:** 1 main UI thread + 1 worker thread at a time
  for sync service calls (`asyncio.to_thread`). The app handles
  one message request at a time (input locks while thinking),
  so no parallel threads are needed. Backend stays sync; no
  async rewrite.

## Workflows

- **Launch:** `main.py` loads settings, opens pool, pings DB →
  real store; any failure → stub store + warnings. Landing shows
  recent 3 (ordered by `updated_at`, last activity).
- **New chat:** title box → `create_conversation(title)` → chat.
  No title, no chat; plain messages never create a conversation.
  Empty conversations are kept.
- **Open chat:** `get_conversation` + latest 10 messages displayed
  (display limit only; Gemini context is separate).
- **Rename/delete:** `/rename <title>`; `/delete` asks y/n.
- **Send (stub):** spinner → fixed reply → `⎿ Stub reply · not saved`.

---

## Slice 1 — Terminal UI (2026-12-24)

Decisions and changes, in order:

- Four screens (landing / list / new / chat), TUI only, stub data,
  one fixed stub reply, structure shaped for later wiring.
- Landing redesign: direct title box (no bottom input), recent 3 +
  view-all directly below, keyboard-only navigation
  (↓/↑/Enter/Esc), `/home` back to landing.
- Logo: white Bleach hollow mask, orange stripes resting at
  level 2, click spreads stripes + eyes shine orange + blink,
  idle blink; exact 24×16 picture grid.
- Sleek low-colour design, then Claude-style chat page only:
  title in header meta, bold user text on one-line full-width grey
  band with orange `>`, softer AI text, pink `::` status, amber
  warnings, green `✓` success.
- Border removed on all pages, ~1-cell padding; blue for commands
  only (footer + typed command); green stays success-only.
- Claude minor details: markdown AI replies, `⎿` sub-line,
  animated thinking spinner with elapsed seconds and **no stop**
  (input locked till reply completes), slash-command autocomplete
  menu, ↑ message history.
- Process rule: discuss/agree scope before coding; code only on
  explicit "code it"; change only what was told; small commits in
  Amrit's name, he pushes himself.

## Slice 2 — Real conversations (2026-12-24)

Requirement interview decisions (Amrit approved each):

1. **Boot failure:** Claude-style — opens anyway, amber warnings,
   pink stub-mode reminder, usable; never exits, never hides it.
2. **Empty conversations:** keep (title was intentional).
3. **Ordering:** Recent/List by `updated_at` (last activity) desc.
4. **History display:** latest 10 messages.
5. **Rename/delete:** now — `/rename <title>`, `/delete` with
   y/n confirmation prompt.
6. **Loading:** spinner line while DB calls run.
7. **Setup:** Postgres on Docker, schema applied, `.env` ready.
8. **Sync + threads:** backend stays sync (no async rewrite);
   1 main UI thread + 1 worker thread for service calls; one
   request at a time, so no multiple threads needed.
9. **Docs:** decisions appended here per slice with dates; top
   architecture/design/workflows always updated to latest.

Scope: `conversation_service` connected (all 5 functions) +
history read. Messaging still stub, not saved.

## Slice 3 — Double Ctrl+C quit (2026-12-25)

- Ctrl+C once shows `:: Press Ctrl+C again to quit`; a second press
  within 2 seconds exits cleanly (DB pool closes via main.py).
- Works on every screen. Any other key or the 2s timer resets.
- During generation a single press never stops the reply (no-stop
  rule); double press quits and the turn is cancelled cleanly,
  marked failed with partial content kept.
- `/quit` still works. Esc remains navigation only, not interrupt.
- Landing now has a footer like other screens: hints left,
  `/quit` blue right; Ctrl+C pink replaces the whole
  footer and restores after 2s.
- Title box commands: `/quit` quits, `/list` opens the list,
  instead of creating a conversation with that title.
- Tests: `tests/test_cli_flows.py` (unittest, stub store).

## Slice 4 — Model switching (2026-12-26)

- Hardcoded catalog `backend/llm/model_catalog.py`: 7 free-tier
  Gemini text models with RPM/TPM/RPD (display only, not
  enforced; no 429 handling yet). `provider` field reserved
  for future non-Gemini providers.
- `/model` picker above chat input (✓ current, limits per row);
  `/model <id>` direct switch; unknown id is a pink error.
- Header meta is path + conversation only; chat footer right
  shows `Model · RPM · TPM · RPD`, updated on switch.
- Choice persists in `~/.threadline/config.json`; `.env`
  GEMINI_MODEL is the first-run default.
- Input locked during generation, so switching never cancels
  an in-flight request. Chat still stub: model_id is the state
  the wiring phase builds the Gemini client from.

## Slice 5 — Chat turn wiring (2026-12-27, in progress)

Goal: replace the stub reply with real turns through
`chat_service.start_chat_turn` (T1 accept, stream via
`on_text_chunk`, T2/T3 persist, summarization trigger).

Decisions locked:
- HTTP/SSE stubs (`stream_chat_turn`, `stop_chat_turn`) deleted;
  CLI calls services directly in-process. Future pause button =
  cancel the generation task; `CancelledError` T3 handling
  already exists in `_run_chat_turn`.
- Startup recovery implemented: assistant rows left `streaming`
  by a crashed run are marked `failed` at boot, backed by partial
  index `idx_messages_streaming`.
- Step 1 (done): Gemini client built at boot in `main.py` with the
  saved `/model` choice, passed to the store as `gemini_client`.
- No API key = degraded mode, not stub mode: real conversations
  readable/writable; sending blocked with amber warning,
  no stub reply, nothing saved.
  Pool decides real vs stub; key only decides sending.
- Dead database falls back to stub mode fast (3s pool timeout).
- `/model` switch must rebuild the client (model is baked into
  the LangChain object); lands later in this slice, before the
  slice is committed as complete.

- Step 2 (done): conversation head tracking. App keeps one RAM
  variable `_expected_previous_turn_id` for the open conversation
  only: copied from the DB row's `latest_turn_id` when opening a
  conversation, `None` when creating one (no turns yet). Nothing
  is saved to disk by the frontend; reopening re-reads the DB
  column, which is the source of truth. Sending will pass this
  as `expected_previous_turn_id` so a stale view (same
  conversation advanced elsewhere) is rejected by the service
  instead of corrupting turn order.

- Step 3 (done): `RealConversationStore.send_turn` in
  `commands.py` bridges UI to `chat_service.start_chat_turn`,
  forwarding pool + gemini_client and the `on_text_chunk`
  callback. Streaming: Gemini sends chunks over an open
  connection, service accumulates full text for DB save and
  calls the callback per chunk; app.py will append + re-render
  markdown throttled (~50ms), final render exact. UI still on
  stub `send_message` until next step.

- Step 4 (done): UI streaming + stub removal. `app.py`
  send_message awaits `store.send_turn`, callback buffers chunks
  and re-renders markdown throttled ~50ms (first chunk swaps
  spinner for reply block), final render exact, head updated,
  `⎿ Conversation summarized` when reported. Errors: pink status
  only, partial reply stays, input always unlocked. Stub store,
  stub seeds and stub reply deleted completely: database down =
  UnavailableStore (empty lists, "Database unavailable" error on
  create/send); missing API key = error on send, nothing saved
  (check runs before T1, typed message not persisted either).

- Step 5 (done): `/model` client rebuild. Store keeps boot
  `settings` and `switch_model()` builds a new Gemini client
  from them, swaps it in, closes the old; app.py calls it on
  switch. No restart needed; degraded/unavailable modes no-op.
  Helium/Hydrogen removed from catalog (hang/too slow, 20 RPD).

Slice 5 complete pending: DB-down-mid-session guard, generation
timeout, double Ctrl+C during generation.
- Head resync on send error: failed turn may advance DB head
  in T1 while UI expects old head, bricking later sends as
  stale. Except path re-reads latest_turn_id (_resync_head).

## Dependency order (bottom-up)

1. `styles.py` — no project imports.
2. `widgets.py` — needs `styles.py`.
3. `commands.py` — conversation_service + message_repository (real store); stub store for fallback/tests.
4. `app.py` — orchestrates widgets, styles and commands.
5. `main.py` / `__main__.py` — launchers.

- Chat footer shows `/home /new /list /model /quit`; slash menu
  ordered by importance: new, list, model, home, rename, delete, quit.

Command workflow fixes (2026-12-27): _db catches store/DB errors, pink status, stay on current screen, callers abort on None — no TUI crash on DB-down create/list/open/rename/delete/home. Row marker and streaming markdown updates guard against unmounted children (list highlight race, fast-reply race).
Rename screen (2026-12-27): bare /rename opens title screen like /new, prefilled with current title, Enter saves, Esc cancels to chat. Inline /rename <title> still works.

## Generation worker + timeout (decided and implemented 2026-12-28)

### Problem
`on_input_submitted` awaits `send_message`, which awaits
`store.send_turn(...)` inside the handler. While generation runs, Ctrl+C
events queue behind that handler: first press shows no pink hint, second
press does not quit until generation ends. There is also no app-level
timeout: `GEMINI_TIMEOUT_SECONDS=60` is an HTTP client timeout and did not
kill a stalled stream (172s+ hang observed). Lite replies are instant,
Flash is slow but streams, so a plain total deadline would kill legit
long replies.

### Decisions (Amrit approved 2026-12-28)
1. Generation runs as a worker task, not inside the submit handler.
   `on_input_submitted` calls `send_message(text)`, which mounts the user
   band + spinner, locks input, starts
   `self._generation_worker = self.run_worker(self._generate(text))`,
   and returns immediately. Handler done, event queue free.
2. New `_generate(text)` holds today's streaming logic unchanged:
   `on_text_chunk` callback with 50ms-throttled markdown repaint, success
   final render + head update + summarized notice, error resync, input
   unlock in `finally`. Worker = asyncio task on the same UI thread and
   same event loop, not a thread. While it awaits network chunks,
   Textual processes keys between chunks.
3. First Ctrl+C during generation: `action_interrupt` runs instantly,
   pink ":: Press Ctrl+C again to quit" hint shows. Single press never
   stops the reply (locked no-stop rule).
4. Second Ctrl+C within 2s: cancel the worker task, then exit.
   Cancellation raises `CancelledError` inside generation;
   `backend/services/chat_service.py` already catches it, T3 persists
   failed + partial content, re-raises. Worker `finally` unlocks input.
   Exit waits briefly for the T3 write; startup recovery next boot is
   the backup if the process dies first.
5. Timeout, two limits:
   - Stall: kill generation if no chunk arrives for 30 seconds.
     Every chunk resets the stall timer, so a slow-but-streaming Flash
     reply is never killed by this limit.
   - Total cap: kill generation at 180 seconds regardless of chunks.
   Timeout uses the same cancellation path as double Ctrl+C (T3 failed +
   partial kept), then shows an error and unlocks input. Timeout does
   not quit the app. Implementation: wrap `send_turn` with
   `asyncio.timeout` for the total cap and track last-chunk time for
   the stall limit (exact mechanism chosen at coding time, behaviour
   above is the contract).

### Flow after change
Enter → band + spinner + input locked → worker task starts, handler
returns → chunks stream, keys still process → success: final render,
head updated, unlock. Failure/timeout: T3 failed + partial, resync head,
error shown, unlock, app stays open. Double Ctrl+C: cancel worker, T3
failed + partial, exit.


## Send-error display (decided 2026-12-28)

Send errors show as a permanent pink `::` ErrorLine in the
transcript under the user band, never a 2s footer flash.
Session-only: not saved to DB, gone on reopen, other tabs
never see it.

- Stale (other tab saved a turn): reload conversation from DB,
  then re-mount the unsent band + ErrorLine ("Not sent —
  conversation was updated in another tab. Refreshed; press
  ↑ and Enter to resend."). Typed message never silently
  disappears; manual resend only, no auto-resend.
- Busy (other tab generating): band stays, ErrorLine says wait
  and resend. No reload, no resync.
- DB down / no API key: band stays, ErrorLine with reason.
  Nothing saved, head unmoved.
- Own generation failure/timeout: partial stays, ErrorLine
  under it, head resynced only.

Routing by exception type (`backend/services/chat/errors.py`),
never by matching error text.

## Streaming expiry / busy handling (decided 2026-12-28, part 1)

A crashed tab leaves its assistant row `streaming` forever:
open tabs got ConversationBusyError forever (recovery ran
only at boot), and boot recovery marked ALL streaming rows
failed, killing live generations in other tabs.

Fix: age decides. Generation caps at 180s, so a streaming
row older than MAX_STREAMING_AGE_SECONDS = 240 (180 + 60
buffer) belongs to a dead process. Age from
messages.created_at (placeholder insertion = streaming
start), DB clock, no schema change.

- Repository `get_streaming_generation_age_seconds(conn,
  conversation_id) -> float | None`: one SELECT serving
  busy check, expiry decision and wait estimate. Replaces
  has_active_assistant_generation.
- Repository `mark_expired_streaming_messages_failed(conn,
  max_age_seconds, conversation_id=None)`: optional id =
  one conversation (T1 send path, row lock held), omitted
  = all conversations (boot recovery). Replaces
  mark_streaming_assistant_messages_failed.
- T1: age None -> proceed; age > 240 -> mark failed,
  proceed same attempt; age <= 240 -> ConversationBusyError
  with retry_after_seconds = ceil(240 - age), rollback.
- Boot recovery: same function unscoped; live rows
  untouched.
- ConversationBusyError carries retry_after_seconds
  (worst-case wait; UI display is part 2).

### The two problems this solves

Problem 1: a tab that stops mid-generation (crash, killed
terminal) leaves its assistant message `streaming` in the
DB. That blocks every other already-open tab on the same
conversation with "busy" forever, because the only cleanup
was boot recovery marking streaming messages failed — an
open tab never re-runs boot recovery.

Problem 2: that boot behaviour itself was harmful. Marking
ALL streaming messages failed at boot also fails a message
that is truly still generating in another tab.

Fix: expiry factor. Only expired streaming messages are
marked failed — older than MAX_STREAMING_AGE_SECONDS (240s;
generation caps at 180s, so older means owner is dead).
This now runs at two times:
- At sending a chat (inside T1): only that single
  conversation's expired streaming message is marked
  failed, then the send proceeds. A young streaming message
  means another tab is truly generating: busy error with
  worst-case wait (retry_after_seconds), shown in the
  ErrorLine as "Try again in up to ~Ns".
- At boot: expired streaming messages in ALL conversations
  are marked failed; live generations are untouched.

History display: failed assistant messages show their
partial content (if any) plus a sub-line
"generation failed — incomplete", never blank or
fake-complete.
