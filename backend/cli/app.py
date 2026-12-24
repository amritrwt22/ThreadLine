"""
backend/cli/app.py — ThreadLine TUI application (screen orchestration).

PURPOSE
    This module is the "traffic controller" of the CLI. It composes
    the four screens from the mockup inside one persistent frame,
    tracks which screen is showing and which conversation is active,
    and routes every keystroke to the right place. All data comes
    from commands.py; all widgets come from widgets.py; all colours
    come from styles.py.

THE FOUR SCREENS (one frame, the body swaps)
    1. welcome  "Welcome to ThreadLine" — type a message to start,
                or /list, /new, /quit.
    2. list     /list — conversations, most recent first, relative
                times; Up/Down to move, Enter to open, Esc to go back.
    3. new      /new — "New conversation title" entry; Enter creates
                the conversation and enters its chat, Esc goes back.
    4. chat     You / ThreadLine transcript in a RichLog; the input
                placeholder shows the active conversation's title.

    The header (cat, name, directory, model), the dashed input line
    and the footer hint stay mounted across screens; only the body
    container and footer text change. That is what makes screen
    switches instant and keeps the chat transcript intact when the
    user detours into /list and comes back with Esc.

INPUT ROUTING
    Submitted text is dispatched by screen first, then by content:
        - On the "new" screen, submitted text is a title.
        - "/quit" exits, "/list" opens the selector, "/new" opens
          title entry, any other "/..." is reported as unknown.
        - Anything else is a chat message. On the welcome screen it
          first creates a conversation (titled from the message),
          then sends — matching "Type a message to start".

CURRENT STATE: STUB DATA, REAL UI
    Conversations/messages come from commands.StubConversationStore
    and replies are one fixed stub string. No database pool is
    opened and no Gemini client is created here yet, so the TUI runs
    standalone. When the services are ready, commands.py swaps its
    internals and this file only gains streaming render updates.

RELATION TO OTHER FILES
    - main.py instantiates ThreadLineApp and runs it.
    - widgets.py: ThreadLineHeader, ConversationItem, ChatInput.
    - styles.py: APP_CSS stylesheet + CLI_THEME Rich styles.
    - commands.py: cmd_* controllers; the only data source.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import Input, ListView, RichLog, Static

from backend.cli import commands
from backend.cli.commands import StubConversationStore
from backend.cli.styles import APP_CSS, CLI_THEME, PINK
from backend.cli.widgets import ChatInput, ConversationItem, ThreadLineHeader

# Footer hint per screen, copied from the mockup. The footer doubles
# as the status line: errors replace the hint in pink until the next
# action, so the layout never shifts.
FOOTERS = {
    "welcome": "/list - view conversations  |  /new - create new  |  /quit - exit",
    "list": "↑/↓ to navigate  •  Enter to select  •  Esc to cancel",
    "new": "Press Enter to create  •  Esc to cancel",
    "chat": "/list - switch conversations  |  /new - new chat  |  /quit - exit",
}

# Default model label for the header. In the wiring phase this comes
# from Settings.GEMINI_MODEL; the string format is identical.
DEFAULT_MODEL_ID = "gemini-3.1-flash-lite"


class ThreadLineApp(App):
    """
    Root application: frame layout, screen state, input routing.

    State owned here (and nowhere else):
        mode / previous_mode — current screen, and where Esc returns.
        store — the stub data store handed to commands.py.
        current_conversation_id / _title — the active chat, if any.
    """

    CSS = APP_CSS
    TITLE = "ThreadLine"

    BINDINGS = [
        Binding("escape", "cancel", show=False),
        Binding("ctrl+c", "interrupt", show=False, priority=True),
    ]

    def __init__(
        self,
        store: StubConversationStore | None = None,
        model_id: str = DEFAULT_MODEL_ID,
        cwd: Path | None = None,
    ) -> None:
        """
        IN
            store: stub data store; a seeded one is created when not
                   supplied (tests inject their own).
            model_id: model identifier shown in the header.
            cwd: directory shown in the header; defaults to the
                 directory the CLI was launched from.
        """
        super().__init__()
        self.store = store or StubConversationStore()
        self.model_id = model_id
        self.cwd = cwd or Path.cwd()
        self.mode = "welcome"
        self.previous_mode = "welcome"
        self.current_conversation_id: int | None = None
        self.current_conversation_title: str | None = None

    # ------------------------------------------------------------------
    # LAYOUT
    # ------------------------------------------------------------------

    def compose(self) -> ComposeResult:
        """
        Build the persistent frame and the four screen bodies.

        IMPORTANT
            - All four bodies are mounted once and toggled with the
              .hidden class. Nothing is rebuilt on screen switches,
              so the RichLog transcript and list position survive.
        """
        with Vertical(id="frame"):
            yield ThreadLineHeader(cwd=self.cwd, model_id=self.model_id)

            # Screen 1: welcome / fresh launch.
            with Vertical(id="body-welcome", classes="body"):
                yield Static("Welcome to ThreadLine", classes="heading")
                yield Static(
                    "Type a message to start, or use /list and /new.",
                    classes="subheading",
                )

            # Screen 2: /list conversation selector.
            with Vertical(id="body-list", classes="body hidden"):
                yield Static("Your Conversations", classes="heading")
                yield ListView(id="conversation-list")
                yield Static("", id="list-empty", classes="subheading hidden")

            # Screen 3: /new title entry.
            with Vertical(id="body-new", classes="body hidden"):
                yield Static("New conversation title", classes="heading")
                yield Static(
                    "e.g. Build a RAG pipeline", classes="subheading"
                )

            # Screen 4: active conversation transcript.
            with Vertical(id="body-chat", classes="body hidden"):
                yield RichLog(
                    id="chat-log",
                    markup=False,
                    wrap=True,
                    highlight=False,
                )

            # Persistent input row + footer hint.
            with Horizontal(id="input-row"):
                yield Static(">", id="prompt")
                yield ChatInput(id="user-input")
            yield Static(FOOTERS["welcome"], id="footer")

    def on_mount(self) -> None:
        """Apply the Rich theme and focus the input on startup."""
        self.console.push_theme(CLI_THEME)
        self.query_one("#user-input", ChatInput).focus()

    # ------------------------------------------------------------------
    # SCREEN SWITCHING
    # ------------------------------------------------------------------

    def show_mode(self, mode: str) -> None:
        """
        Switch the visible screen.

        IN
            mode: one of "welcome", "list", "new", "chat".

        IMPORTANT
            - Entering list/new remembers the screen we came from so
              Esc returns there (welcome or the active chat).
            - The input is cleared, disabled on the list screen
              (arrows + Enter drive it), and its placeholder becomes
              the conversation title on the chat screen.
        """
        if mode in ("list", "new") and self.mode in ("welcome", "chat"):
            self.previous_mode = self.mode
        self.mode = mode

        for name in ("welcome", "list", "new", "chat"):
            body = self.query_one(f"#body-{name}")
            body.set_class(name != mode, "hidden")

        self.clear_status()
        user_input = self.query_one("#user-input", ChatInput)
        user_input.value = ""
        user_input.disabled = mode == "list"
        user_input.placeholder = (
            self.current_conversation_title or ""
        ) if mode == "chat" else ""

        if mode == "list":
            self.query_one("#conversation-list", ListView).focus()
        else:
            user_input.focus()

    def set_status(self, message: str) -> None:
        """Show a one-line notice in the footer, in pink."""
        footer = self.query_one("#footer", Static)
        footer.update(message)
        footer.add_class("status")

    def clear_status(self) -> None:
        """Restore the current screen's footer hint."""
        footer = self.query_one("#footer", Static)
        footer.update(FOOTERS[self.mode])
        footer.remove_class("status")

    def action_cancel(self) -> None:
        """Esc: leave /list or /new, back to the previous screen."""
        if self.mode in ("list", "new"):
            self.show_mode(self.previous_mode)

    def action_interrupt(self) -> None:
        """Ctrl+C: hint at /quit instead of killing the TUI."""
        self.set_status("Use /quit to exit.")

    # ------------------------------------------------------------------
    # INPUT ROUTING
    # ------------------------------------------------------------------

    async def on_input_submitted(self, event: Input.Submitted) -> None:
        """
        Route one submitted line by screen, then by content.

        FLOW
            1. On the "new" screen the line is a conversation title.
            2. Slash-commands dispatch to their handlers.
            3. Anything else is a chat message.
        """
        text = event.value.strip()
        event.input.value = ""
        if not text:
            return
        self.clear_status()

        if self.mode == "new":
            self.create_conversation(text)
            return

        command = text.lower()
        if command == "/quit":
            self.exit()
        elif command == "/list":
            await self.open_list()
        elif command == "/new":
            self.show_mode("new")
        elif command.startswith("/"):
            self.set_status(
                f"Unknown command: {text}  •  use /list, /new or /quit"
            )
        else:
            self.send_message(text)

    # ------------------------------------------------------------------
    # /list FLOW
    # ------------------------------------------------------------------

    async def open_list(self) -> None:
        """
        Load conversations from commands.py and show the selector.

        IMPORTANT
            - Rows are rebuilt on every open so new conversations
              and updated relative times always show.
            - An empty store shows a hint instead of a blank list.
        """
        message, conversations = commands.cmd_list_conversations(self.store)
        list_view = self.query_one("#conversation-list", ListView)
        await list_view.clear()
        for conversation in conversations:
            await list_view.append(ConversationItem(conversation))

        empty_note = self.query_one("#list-empty", Static)
        if conversations:
            empty_note.add_class("hidden")
            list_view.index = 0
        else:
            empty_note.update(
                "No conversations yet. Esc, then /new to create one."
            )
            empty_note.remove_class("hidden")

        self.show_mode("list")
        if not conversations:
            self.set_status(message)
        self._refresh_row_markers(list_view.index)

    def on_list_view_highlighted(
        self, event: ListView.Highlighted
    ) -> None:
        """Move the ">" marker when the highlight moves."""
        self._refresh_row_markers(event.list_view.index)

    def _refresh_row_markers(self, highlighted: int | None) -> None:
        """Set the ">" marker on exactly the highlighted row."""
        for index, row in enumerate(self.query(ConversationItem)):
            row.set_marker(index == highlighted)

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        """
        Open the conversation chosen with Enter in /list.

        FLOW
            1. Validate the pick through commands.py.
            2. Remember it as the active conversation.
            3. Re-render its history into the RichLog, show chat.
        """
        row = event.item
        if not isinstance(row, ConversationItem):
            return
        message, conversation = commands.cmd_select_conversation(
            self.store, row.conversation_id
        )
        if conversation is None:
            self.set_status(message)
            return
        self.current_conversation_id = conversation["id"]
        self.current_conversation_title = conversation["title"]
        history = commands.cmd_fetch_history(
            self.store, conversation["id"]
        )
        self._render_history(history)
        self.show_mode("chat")

    # ------------------------------------------------------------------
    # /new FLOW
    # ------------------------------------------------------------------

    def create_conversation(self, title: str) -> None:
        """
        Create a conversation from the /new title and enter it.

        IN
            title: non-empty title typed on the "new" screen.
        """
        _message, conversation = commands.cmd_create_conversation(
            self.store, title
        )
        self.current_conversation_id = conversation["id"]
        self.current_conversation_title = conversation["title"]
        self._render_history([])
        self.show_mode("chat")

    # ------------------------------------------------------------------
    # CHAT FLOW
    # ------------------------------------------------------------------

    def send_message(self, text: str) -> None:
        """
        Send one chat message and render the completed turn.

        IN
            text: the user's message, stripped and non-empty.

        IMPORTANT
            - From the welcome screen there is no active conversation
              yet, so one is created first, titled from the message
              (truncated) — "Type a message to start".
            - Stub phase: commands.cmd_send_message returns the
              finished turn, including the fixed stub reply. In the
              wiring phase this becomes a streamed render.
        """
        if self.current_conversation_id is None:
            title = text if len(text) <= 40 else text[:37].rstrip() + "..."
            _message, conversation = commands.cmd_create_conversation(
                self.store, title
            )
            self.current_conversation_id = conversation["id"]
            self.current_conversation_title = conversation["title"]
            self._render_history([])

        if self.mode != "chat":
            self.show_mode("chat")

        message, turn = commands.cmd_send_message(
            self.store, self.current_conversation_id, text
        )
        if turn is None:
            self.set_status(message)
            return
        user_message, assistant_message = turn
        self._write_message("You", user_message["content"])
        self._write_message("ThreadLine", assistant_message["content"])

    def _render_history(self, messages: list[dict[str, Any]]) -> None:
        """
        Clear the transcript and re-render a conversation's history.

        IN
            messages: message dicts in chronological order, as
                      returned by commands.cmd_fetch_history.
        """
        log = self.query_one("#chat-log", RichLog)
        log.clear()
        for message in messages:
            label = "You" if message["role"] == "user" else "ThreadLine"
            content = message["content"]
            if message.get("status") == "failed" and not content:
                content = "(generation failed)"
            self._write_message(label, content)

    def _write_message(self, label: str, content: str) -> None:
        """
        Append one labelled message block to the transcript.

        IN
            label: "You" or "ThreadLine" (rendered pink + bold).
            content: message text, rendered literally — Rich Text
                     objects are used throughout so brackets or
                     markup in user/model text can never break or
                     restyle the transcript.
        """
        log = self.query_one("#chat-log", RichLog)
        log.write(Text(label, style=f"bold {PINK}"))
        log.write(Text(content))
        log.write(Text(""))
