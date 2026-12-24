# ThreadLine CLI

A full-screen terminal UI for ThreadLine, built with
[Textual](https://textual.textualize.io/) + Rich. The look is the
final sleek design: neutral-dark frame, white headings, muted grey
text, orange only in tiny spots, and a hollow-mask logo (click it:
stripes rest at level 2; click spreads them further, eyes shine
orange, blink, back to level 2; it also blinks when idle).

## Run it

From the repository root (virtualenv active):

```bash
pip install rich==13.9.4 textual==0.85.0
python -m backend.cli
```

No `.env`, database or API key is needed right now — see
[Stub phase](#stub-phase-current-state) below.

## The four screens

One persistent frame and header (mask, name, model — never
changes); only the body swaps.

| Screen | How you get there | What happens |
|---|---|---|
| **Landing** | Launch, `/home` | "Welcome back" + title box. `Enter` creates the conversation and starts its chat. **No bottom input, no chat without a conversation.** Fully keyboard-operable: `↓` from the title box selects recent rows / "View all", `↑`/`↓` move, `Enter` opens, `Esc` back to the title box (mouse click also works). Empty title is rejected. |
| **Conversation list** | View-all, `/list` | Conversations, most recent first, relative times (`2h ago`). `↑`/`↓` to move, `Enter` to open, `Esc` to go back. |
| **New conversation** | `/new` in chat | Title box; `Enter` creates and enters its chat, `Esc` cancels. |
| **Active chat** | Create/pick | Claude style: title in the header meta line, user messages on a full-width grey band (`>`), AI replies plain white, pink italic `::` status, amber warnings, green `✓` success. Bottom input between hairlines; `/home` landing, `/new` new chat, `/list` switch, `/quit` exit. Input locks while a reply is generating. |

Notes:

- Plain messages never create a conversation implicitly.
- While typing a slash-command the input text turns orange
  (command mode), like Claude Code.
- Errors (unknown command, missing conversation, empty title)
  show as a hint instead of crashing or shifting the layout.
- `Ctrl+C` hints at `/quit` rather than killing the TUI.

## Architecture

```text
 [ User in Terminal ]
        │  types a message or /command
        ▼
 backend/cli/main.py        entry point: create app, run it
        │
        ▼
 backend/cli/app.py         screens, state, input routing
        │                   (landing / list / new / chat)
        ├── widgets.py      MaskLogo, ThreadLineHeader, RecentRow,
        │                   ConversationItem, MessageBlock, ChatInput
        ├── styles.py       palette, Rich theme, Textual CSS
        │
        ▼  cmd_* calls only
 backend/cli/commands.py    data controllers + stub store
        │
        ▼  (future wiring)
 backend/services/…         conversation_service, chat_service
 backend/db/repositories/…  PostgreSQL via psycopg
 backend/llm/…              Gemini client
```

### Module responsibilities

| File | Role | Depends on |
|---|---|---|
| `main.py` | Thin launcher; logging to a temp file so it never corrupts the TUI | `app.py` |
| `__main__.py` | Makes `python -m backend.cli` work | `main.py` |
| `app.py` | Screen orchestration: layout, mode state, input dispatch, transcript rendering | `commands.py`, `widgets.py`, `styles.py` |
| `widgets.py` | Reusable widgets + pure formatting helpers (relative time, model name, path) | `styles.py` |
| `styles.py` | The look: palette constants, Rich `CLI_THEME`, Textual `APP_CSS`. Pure data, no logic | — |
| `commands.py` | UI-agnostic data controllers (`cmd_list_conversations`, `cmd_create_conversation`, `cmd_select_conversation`, `cmd_fetch_history`, `cmd_send_message`) | — (stub phase) |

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

## Stub phase (current state)

The chat and summarization services are not finished yet, so the CLI
is deliberately **not wired to them**:

- `commands.py` works against `StubConversationStore`, an in-memory
  store seeded with the mockup's sample conversations (timestamps
  relative to launch, so `/list` shows `2h ago`, `1d ago`, …).
- Sending a message appends your message plus **one fixed stub
  reply** (`STUB_REPLY` in `commands.py`) — not an echo.
- No database pool is opened and no Gemini client is created, so the
  TUI starts anywhere. State resets on restart; that is expected.

The stub is shaped to make wiring a swap, not a rewrite:

- Conversation/message dicts use the **same keys** as the real
  repository rows (`id`, `title`, `created_at`, `updated_at`,
  `latest_turn_id`; `role`, `content`, `status`, `turn_id`, …).
- Each `cmd_*` function maps to its future counterpart:

  | Stub controller | Future implementation |
  |---|---|
  | `cmd_list_conversations` | `conversation_service.list_conversations(pool)` |
  | `cmd_create_conversation` | `conversation_service.create_conversation(pool, title)` |
  | `cmd_select_conversation` | `conversation_service.get_conversation(pool, id)` |
  | `cmd_fetch_history` | `message_repository.get_conversation_messages(conn, id)` |
  | `cmd_send_message` | `chat_service.start_chat_turn(pool, id, expected_turn, text, llm, on_chunk)` — streamed rendering in app.py |

- In the wiring phase, `main.py` will create `Settings`, the
  PostgreSQL pool and the Gemini client, inject them into the
  commands layer, and close them after `app.run()` returns.

## Dependency order (bottom-up)

1. `styles.py` — no project imports.
2. `widgets.py` — needs `styles.py`.
3. `commands.py` — standalone in stub phase; services/repositories later.
4. `app.py` — orchestrates widgets, styles and commands.
5. `main.py` / `__main__.py` — launchers.
