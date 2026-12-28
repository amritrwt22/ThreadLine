"""
backend/cli/app.py — ThreadLine TUI application (screen orchestration).

PURPOSE
    This module is the "traffic controller" of the CLI. It composes
    the four screens inside one persistent frame, tracks which
    screen is showing and which conversation is active, and routes
    every keystroke/click to the right place. All data comes from
    commands.py; all widgets come from widgets.py; all colours come
    from styles.py.

THE FOUR SCREENS (final sleek design, agreed 2026-12-24)
    1. landing  "Welcome back" + title box. Enter creates the
                conversation and starts its chat — there is NO
                bottom input here and NO chat without a
                conversation. Recent 3 conversations are clickable;
                "View all conversations" opens the full list.
    2. list     All conversations, most recent first; Up/Down to
                move, Enter to open, Esc to go back.
    3. new      Title box (from /new inside chat); Enter creates,
                Esc cancels back to the chat.
    4. chat     Claude style: title in header meta, user message
                on a grey band, AI reply plain, pink "::" status,
                bottom input between hairlines.
                Commands: /home (landing), /new, /list, /quit.
                Landing is fully keyboard-operable: Down from the
                title box selects recent rows / view-all, Enter
                opens, Esc returns to the title box.

    The header (hollow mask, name, model, directory) never changes.
    Only the body swaps; the bottom input + footer exist on the
    chat screen (footer hints also show on list/new).

INPUT ROUTING
    - Landing/new title box submitted -> create conversation
      (empty title is rejected with a hint, nothing is created).
    - Recent row / view-all clicked -> open conversation / list.
    - Chat input: slash-commands dispatch; anything else is a
      message to the active conversation. Plain messages can never
      create a conversation implicitly.

CURRENT STATE: REAL DATA, REAL CHAT (2026-12-27)
    Conversations/messages come from commands.RealConversationStore
    and replies stream live from Gemini via chat_service. Database
    down at boot means UnavailableStore: empty lists plus error
    messages, never fake data or fake replies.

RELATION TO OTHER FILES
    - main.py instantiates ThreadLineApp and runs it.
    - widgets.py: ThreadLineHeader, RecentRow, ConversationItem,
      MaskLogo,
    MessageBlock, ChatInput.
    - styles.py: APP_CSS stylesheet + CLI_THEME Rich styles.
    - commands.py: cmd_* controllers; the only data source.
"""

from __future__ import annotations

import asyncio
import time
import json
from pathlib import Path
from typing import Any

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Input, ListView, Static

from backend.cli import commands
from backend.llm.model_catalog import MODELS, ModelInfo, get_model
from backend.cli.commands import (
    ConversationBusyError,
    DatabaseUnavailableError,
    NoGeminiClientError,
    StaleConversationError,
    UnavailableStore,
)
from backend.cli.styles import APP_CSS, CLI_THEME
from backend.cli.widgets import (
    ChatInput,
    CommandMenu,
    ConversationItem,
    ErrorLine,
    MaskLogo,
    MessageBlock,
    StatusLine,
    SubLine,
    RecentRow,
    ThinkingSpinner,
    ThreadLineHeader,
    ViewAllLink,
)

# Slash commands shown in the autocomplete menu (chat input).
# Ordered by importance/frequency of use (2026-12-26).
COMMANDS = [
    ("/new", "new conversation"),
    ("/list", "all conversations"),
    ("/model", "switch model"),
    ("/home", "back to landing"),
    ("/rename", "rename this conversation"),
    ("/delete", "delete this conversation"),
    ("/quit", "exit"),
]

# Footer per screen: (left hint, right commands). The footer
# doubles as the pink status line on every screen, landing
# included (2026-12-25: landing footer replaces enter-hint status).
FOOTERS = {
    "landing": ("", "/quit"),
    "list": ("↑↓ navigate  ·  Enter open  ·  Esc back", ""),
    "new": ("Esc cancel", ""),
    "rename": ("Esc cancel", ""),
    # Chat: "/ commands" teaches the slash menu (rename/delete
    # live there); only the important commands stay in footer.
    "chat": ("/ commands  ·  /home   /new   /list   /model   /quit", ""),
}

# How many recent conversations the landing page shows.
RECENT_LIMIT = 3

# Generation timeouts (decided 2026-12-28): kill if no chunk
# for 30s (stall), or at 180s total regardless of chunks.
GENERATION_STALL_SECONDS = 30.0
GENERATION_TOTAL_SECONDS = 180.0

# Default model label for the header. In the wiring phase this
# comes from Settings.GEMINI_MODEL; the format is identical.
DEFAULT_MODEL_ID = "gemini-3.1-flash-lite"


CONFIG_PATH = Path.home() / ".threadline" / "config.json"


def _load_saved_model() -> str | None:
    """Saved /model choice id, or None (first run/corrupt)."""
    try:
        data = json.loads(CONFIG_PATH.read_text())
        model_id = data.get("model_id")
        return model_id if get_model(model_id or "") else None
    except Exception:
        return None


def _save_model(model_id: str) -> None:
    """Persist /model choice; failure never breaks switching."""
    try:
        CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        CONFIG_PATH.write_text(json.dumps({"model_id": model_id}))
    except Exception:
        pass


class ThreadLineApp(App):
    """
    Root application: frame layout, screen state, input routing.

    State owned here (and nowhere else):
        mode / previous_mode — current screen, where Esc returns.
        store — data store handed to commands.py.
        current_conversation_id / _title — the active chat, if any.
        _thinking — True while a reply is being generated;
                    the chat input is locked meanwhile.
    """

    CSS = APP_CSS
    TITLE = "ThreadLine"

    BINDINGS = [
        Binding("escape", "cancel", show=False),
        Binding("ctrl+c", "interrupt", show=False, priority=True),
        # Landing Up/Down is handled in on_key (landing only), so
        # the /list selector keeps its native arrow navigation.
    ]

    def __init__(
        self,
        store: Any = None,
        model_id: str = DEFAULT_MODEL_ID,
        cwd: Path | None = None,
        boot_warnings: list[str] | None = None,
    ) -> None:
        """
        IN
            store: RealConversationStore normally; unavailable store when
                   boot could not reach the database (main.py
                   decides) or in tests.
            model_id: model identifier shown in the header.
            cwd: directory shown in the header.
            boot_warnings: amber warning lines shown on landing
                   when the database was unreachable at boot.
        """
        super().__init__()
        self.store = store or UnavailableStore()
        self.boot_warnings = boot_warnings or []
        self._confirm_delete = False
        # Double Ctrl+C quit: timestamp of first press + reset timer.
        self._last_ctrl_c: float | None = None
        self._ctrl_c_timer: Any = None
        self._status_timer: Any = None
        # Saved /model choice wins over the boot default.
        self.model_id = _load_saved_model() or model_id
        self._model_picker = False
        self.cwd = cwd or Path.cwd()
        self.mode = "landing"
        self.previous_mode = "landing"
        self.current_conversation_id: int | None = None
        # Head of the open conversation: latest accepted turn id,
        # or None for a new/empty conversation. Copied from the DB
        # row on open; sent to start_chat_turn as
        # expected_previous_turn_id so a stale view is rejected.
        # RAM only, one open conversation at a time; the DB column
        # latest_turn_id is the source of truth across restarts.
        self._expected_previous_turn_id: int | None = None
        self.current_conversation_title: str | None = None
        self._thinking = False
        # Generation worker task while a reply streams; double
        # Ctrl+C cancels it (T3 failed + partial) then exits.
        self._generation_worker: Any = None
        # Landing keyboard selection: -1 = title box, 0..n-1 =
        # recent rows, n = view-all link.
        self._landing_selection = -1
        self._recent_ids: list[int] = []
        # Command menu + message history (chat screen).
        self._menu_items: list[tuple[str, str]] = []
        self._menu_selected = 0
        self._history: list[str] = []
        self._history_index: int | None = None

    # ------------------------------------------------------------------
    # LAYOUT
    # ------------------------------------------------------------------

    def compose(self) -> ComposeResult:
        """
        Build the persistent frame and the four screen bodies.

        IMPORTANT
            - All bodies mount once and toggle with .hidden, so the
              transcript and list position survive screen switches.
            - Landing has no bottom input (locked design); the
              input row belongs to the chat screen only.
        """
        with Vertical(id="frame"):
            yield ThreadLineHeader(cwd=self.cwd, model_id=self.model_id)

            # Screen 1: landing — title box + recent + view all.
            with Vertical(id="body-landing", classes="body"):
                # Centered column (2026-12-28 redesign): fixed
                # width, heading/hint/label centered, rows flush.
                with Vertical(id="landing-column"):
                    for warning in self.boot_warnings:
                        yield Static(
                            f"⚠ {warning}", classes="boot-warning"
                        )
                    yield Static(
                        "Welcome back",
                        classes="heading landing-center",
                    )
                    yield Input(
                        placeholder="Conversation title…",
                        id="landing-title",
                        classes="title-input landing-title",
                    )
                    yield Static(
                        "Enter ↵ to create  ·  ↓ recent  ·  "
                        "type /quit to exit",
                        classes="enter-hint landing-center",
                    )
                    yield Static(
                        "RECENT", id="recent-label",
                        classes="section-label landing-center",
                    )
                    yield Vertical(id="recent-rows")
                    yield ViewAllLink()

            # Screen 2: full conversation list.
            with Vertical(id="body-list", classes="body hidden"):
                yield Static("Conversations", classes="heading")
                yield ListView(id="conversation-list")
                yield Static("", id="list-empty", classes="subheading hidden")

            # Screen 3: /new title entry (from inside chat).
            with Vertical(id="body-new", classes="body hidden"):
                yield Static("New conversation", classes="heading")
                yield Static("Give it a title", classes="subheading")
                yield Input(
                    placeholder="Conversation title…",
                    id="new-title",
                    classes="title-input",
                )
                yield Static(
                    "Enter ↵  to create", classes="enter-hint"
                )

            # Screen 3b: /rename title entry (like /new).
            with Vertical(id="body-rename", classes="body hidden"):
                yield Static("Rename conversation", classes="heading")
                yield Static("New title", classes="subheading")
                yield Input(
                    placeholder="Conversation title…",
                    id="rename-title",
                    classes="title-input",
                )
                yield Static(
                    "Enter ↵  to rename", classes="enter-hint"
                )

            # Screen 4: active chat — Claude-style transcript.
            with Vertical(id="body-chat", classes="body hidden"):
                yield VerticalScroll(id="transcript")

            yield Static("", id="loading-line", classes="hidden")

            # Command autocomplete menu (chat, while typing "/").
            yield CommandMenu(id="command-menu", classes="hidden")

            # Bottom input: chat screen only.
            with Horizontal(id="input-row", classes="hidden"):
                yield Static(">", id="prompt")
                yield ChatInput(
                    id="user-input", placeholder="Message…"
                )
            with Horizontal(id="footer"):
                yield Static("", id="footer-left")
                yield Static("", id="footer-right")

    async def _db(self, fn: Any, *args: Any) -> Any:
        """
        Run one sync service call in the single worker thread.

        Locked threading design: 1 main UI thread + 1 worker at a
        time (app handles one request at a time). Shows the
        loading spinner line while waiting.
        """
        loading = self.query_one("#loading-line", Static)
        loading.update("✻ Loading…")
        loading.remove_class("hidden")
        try:
            return await asyncio.to_thread(fn, *args)
        except Exception as exc:
            # DB down / store error: pink status, stay on screen,
            # never crash the TUI. Callers check for None.
            self.set_status(str(exc))
            return None
        finally:
            loading.add_class("hidden")

    async def on_mount(self) -> None:
        """Apply the Rich theme, load recents, focus the title box."""
        self.console.push_theme(CLI_THEME)
        self.clear_status()
        await self._refresh_recent()
        self.query_one("#landing-title", Input).focus()

    # ------------------------------------------------------------------
    # SCREEN SWITCHING
    # ------------------------------------------------------------------

    def show_mode(self, mode: str) -> None:
        """
        Switch the visible screen.

        IN
            mode: "landing", "list", "new" or "chat".

        IMPORTANT
            - Entering list/new remembers the screen we came from
              so Esc returns there.
            - Bottom input shows only in chat; footer shows on
              every screen, landing included.
            - Focus lands on the screen's primary control.
        """
        if mode in ("list", "new", "rename") and self.mode in ("landing", "chat"):
            self.previous_mode = self.mode
        self.mode = mode

        for name in ("landing", "list", "new", "rename", "chat"):
            self.query_one(f"#body-{name}").set_class(
                name != mode, "hidden"
            )
        self.query_one(ThreadLineHeader).set_conversation(
            self.current_conversation_title if mode == "chat" else None
        )
        self.query_one("#input-row").set_class(mode != "chat", "hidden")
        if mode != "chat":
            self._close_menu()

        self.clear_status()

        if mode == "landing":
            self._set_landing_selection(-1)
            self.query_one("#landing-title", Input).focus()
        elif mode == "list":
            self.query_one("#conversation-list", ListView).focus()
        elif mode == "new":
            title_input = self.query_one("#new-title", Input)
            title_input.value = ""
            title_input.focus()
        elif mode == "rename":
            title_input = self.query_one("#rename-title", Input)
            title_input.value = self.current_conversation_title or ""
            title_input.cursor_position = len(title_input.value)
            title_input.focus()
        else:  # chat
            user_input = self.query_one("#user-input", ChatInput)
            user_input.value = ""
            user_input.focus()

    def set_status(
        self, message: str, timeout: float | None = 2.0
    ) -> None:
        """
        Show a pink one-line notice replacing the whole footer.

        Auto-clears after `timeout` seconds back to the normal
        footer (commands/hints). Pass timeout=None for notices
        that must stay until answered (delete y/n, Ctrl+C hint
        has its own timer).
        """
        if self._status_timer is not None:
            self._status_timer.stop()
            self._status_timer = None
        left = self.query_one("#footer-left", Static)
        left.update(message)
        left.add_class("status")
        self.query_one("#footer-right", Static).update("")
        if timeout is not None:
            self._status_timer = self.set_timer(
                timeout, self.clear_status
            )

    def clear_status(self) -> None:
        """Restore the current screen's footer hint + commands."""
        hint = self.query_one("#body-landing .enter-hint", Static)
        hint.update(
            "Enter ↵ to create  ·  ↓ recent  ·  type /quit to exit"
        )
        left_text, right_text = FOOTERS[self.mode]
        left = self.query_one("#footer-left", Static)
        if self.mode == "chat":
            left.update(
                "[#969696]/ commands[/]  [#737373]·[/]  "
                "[#64b4ff]/home   /new   /list   /model   /quit[/]"
            )
        else:
            left.update(left_text)
        left.remove_class("status")
        left.remove_class("commands")
        if self.mode == "chat":
            info = get_model(self.model_id)
            right_text = (
                f"{info.label} · {info.limits_text()}"
                if info else self.model_id
            )
        right = self.query_one("#footer-right", Static)
        right.update(right_text)
        right.set_class(self.mode == "chat", "model-limits")

    def action_cancel(self) -> None:
        """
        Esc: leave list/new; on landing, back to the title box.
        """
        if self.mode in ("list", "new", "rename"):
            self.show_mode(self.previous_mode)
        elif self.mode == "landing":
            self._set_landing_selection(-1)
            self.query_one("#landing-title", Input).focus()

    def action_interrupt(self) -> None:
        """
        Ctrl+C twice within 2s quits; once only shows the hint.

        IMPORTANT
            - Works on every screen (priority binding).
            - During generation a single press never stops the
              reply (locked no-stop rule); the double press quits
              and the turn is cancelled cleanly by app shutdown,
              so it is marked failed with partial content kept.
            - Any other key, or the 2s timer, resets the window.
        """
        now = time.monotonic()
        if (
            self._last_ctrl_c is not None
            and now - self._last_ctrl_c <= 2.0
        ):
            worker = self._generation_worker
            if worker is not None and worker.is_running:
                # Cancel generation first so service T3 persists
                # failed + partial, then exit after a brief wait.
                worker.cancel()
                self.set_timer(0.5, self.exit)
            else:
                self.exit()
            return
        self._last_ctrl_c = now
        self.set_status(
            ":: Press Ctrl+C again to quit", timeout=None
        )
        if self._ctrl_c_timer is not None:
            self._ctrl_c_timer.stop()
        self._ctrl_c_timer = self.set_timer(
            2.0, self._reset_ctrl_c
        )

    def _reset_ctrl_c(self) -> None:
        """Close the double Ctrl+C window and restore the footer."""
        self._last_ctrl_c = None
        self._ctrl_c_timer = None
        self.clear_status()

    # ------------------------------------------------------------------
    # LANDING
    # ------------------------------------------------------------------

    async def _refresh_recent(self) -> None:
        """
        Reload the landing page's recent conversations (max 3).

        With no conversations yet, the Recent section and the
        view-all link hide — only the title box remains.
        """
        result = await self._db(
            commands.cmd_list_conversations, self.store
        )
        if result is None:
            return
        _message, conversations = result
        recent = conversations[:RECENT_LIMIT]
        self._recent_ids = [c["id"] for c in recent]
        container = self.query_one("#recent-rows", Vertical)
        await container.remove_children()
        for conversation in recent:
            await container.mount(RecentRow(conversation))
        has_recent = bool(recent)
        self.query_one("#recent-label").set_class(
            not has_recent, "hidden"
        )
        container.set_class(not has_recent, "hidden")
        self.query_one("#view-all").set_class(
            not has_recent, "hidden"
        )

    # -- Landing keyboard navigation --------------------------------
    # Selection index: -1 title box, 0..n-1 recent, n view-all.

    def _set_landing_selection(self, index: int) -> None:
        """Paint the grey band + ">" on the selected landing row."""
        self._landing_selection = index
        for i, row in enumerate(self.query(RecentRow)):
            row.set_selected(i == index)
        self.query_one("#view-all").set_class(
            index == len(self._recent_ids) and bool(self._recent_ids),
            "selected",
        )
        # Quit is the stop after view-all: full-width grey band
        # on the footer, consistent with recent-row selection.
        quit_index = len(self._recent_ids) + 1 if self._recent_ids else 0
        self.query_one("#footer").set_class(
            index == quit_index, "selected"
        )

    async def on_event(self, event: Any) -> None:
        """Any key other than Ctrl+C closes the quit window.

        Runs before focused widgets consume the key (typing in an
        input never reaches on_key), then normal dispatch continues.
        """
        from textual.events import Key

        if (
            isinstance(event, Key)
            and event.key != "ctrl+c"
            and self._last_ctrl_c is not None
        ):
            if self._ctrl_c_timer is not None:
                self._ctrl_c_timer.stop()
            self._reset_ctrl_c()
        await super().on_event(event)

    def on_key(self, event: Any) -> None:
        """
        Landing Up/Down; chat command-menu + history keys.

        IMPORTANT
            - /list keeps native arrow keys (never intercepted).
            - Chat: menu open -> Up/Down/Tab/Esc drive the menu;
              menu closed -> Up/Down recall message history.
        """
        if self.mode == "chat":
            self._chat_key(event)
            return
        if self.mode != "landing":
            return
        if event.key == "down":
            event.prevent_default()
            event.stop()
            self.action_landing_down()
        elif event.key == "up":
            event.prevent_default()
            event.stop()
            self.action_landing_up()

    # -- Chat: command menu + history -------------------------------

    def _close_menu(self) -> None:
        """Hide the command menu and clear its state."""
        self._model_picker = False
        self._menu_items = []
        self._menu_selected = 0
        menu = self.query("#command-menu")
        if menu:
            menu.first().set_class(True, "hidden")

    def on_input_changed(self, event: Input.Changed) -> None:
        """Title-box command colour; filter chat command menu."""
        if event.input.id == "landing-title":
            # Typing a command (e.g. /quit) turns blue, like chat.
            event.input.set_class(
                event.value.startswith("/"), "command-mode"
            )
            return
        if event.input.id != "user-input" or self.mode != "chat":
            return
        if self._model_picker:
            return  # picker owns the menu until Enter/Esc
        value = event.value
        if value.startswith("/") and " " not in value:
            self._menu_items = [
                c for c in COMMANDS if c[0].startswith(value)
            ]
            self._menu_selected = 0
            self.query_one(CommandMenu).show(
                self._menu_items, self._menu_selected
            )
        else:
            self._close_menu()

    def _chat_key(self, event: Any) -> None:
        """Menu keys when open; history recall when closed."""
        user_input = self.query_one("#user-input", ChatInput)
        if self._menu_items:
            if event.key in ("down", "up"):
                event.prevent_default(); event.stop()
                step = 1 if event.key == "down" else -1
                self._menu_selected = (
                    self._menu_selected + step
                ) % len(self._menu_items)
                self.query_one(CommandMenu).show(
                    self._menu_items, self._menu_selected,
                    name_width=26 if self._model_picker else 8,
                )
            elif event.key == "enter":
                event.prevent_default(); event.stop()
                if self._model_picker:
                    info = MODELS[self._menu_selected]
                    self.run_worker(self._switch_model(info))
                else:
                    # Enter runs the highlighted command, not the
                    # partial text typed so far. Bare /rename opens
                    # the rename title screen (like /new).
                    chosen = self._menu_items[self._menu_selected][0]
                    self._close_menu()
                    user_input.value = ""
                    self.run_worker(
                        self.on_input_submitted(
                            Input.Submitted(user_input, chosen)
                        )
                    )
            elif event.key == "tab" and not self._model_picker:
                event.prevent_default(); event.stop()
                user_input.value = self._menu_items[
                    self._menu_selected
                ][0]
                user_input.cursor_position = len(user_input.value)
            elif event.key == "escape":
                event.prevent_default(); event.stop()
                self._close_menu()
            return
        # History: Up recalls older, Down newer, Esc clears.
        if event.key == "up" and self._history:
            event.prevent_default(); event.stop()
            if self._history_index is None:
                self._history_index = len(self._history) - 1
            else:
                self._history_index = max(
                    0, self._history_index - 1
                )
            user_input.value = self._history[self._history_index]
            user_input.cursor_position = len(user_input.value)
        elif event.key == "down" and self._history_index is not None:
            event.prevent_default(); event.stop()
            self._history_index += 1
            if self._history_index >= len(self._history):
                self._history_index = None
                user_input.value = ""
            else:
                user_input.value = self._history[
                    self._history_index
                ]
            user_input.cursor_position = len(user_input.value)

    def action_landing_down(self) -> None:
        """Down: title box -> recent -> view-all -> /quit."""
        if self.mode != "landing":
            return
        # Last stop is /quit in the footer (index 0 if no recents).
        last = len(self._recent_ids) + 1 if self._recent_ids else 0
        self._set_landing_selection(
            min(self._landing_selection + 1, last)
        )

    def action_landing_up(self) -> None:
        """Up: back toward the title box."""
        if self.mode != "landing":
            return
        self._set_landing_selection(
            max(self._landing_selection - 1, -1)
        )
        if self._landing_selection == -1:
            self.query_one("#landing-title", Input).focus()

    async def on_recent_row_opened(
        self, event: RecentRow.Opened
    ) -> None:
        """A recent conversation was clicked: open it."""
        await self.open_conversation(event.conversation_id)

    async def on_view_all_link_pressed(
        self, event: ViewAllLink.Pressed
    ) -> None:
        """View-all link clicked: open the full list."""
        await self.open_list()

    # ------------------------------------------------------------------
    # INPUT ROUTING
    # ------------------------------------------------------------------

    async def on_input_submitted(self, event: Input.Submitted) -> None:
        """
        Route one submitted line by which input sent it.

        FLOW
            1. Title boxes (landing/new): create the conversation.
               Empty title -> hint, nothing created.
            2. Chat input: slash-commands dispatch; anything else
               is a message to the active conversation.
        """
        text = event.value.strip()
        event.input.value = ""

        if event.input.id == "landing-title" and (
            self._landing_selection >= 0
        ):
            # Enter on a keyboard-selected row/link opens it
            # instead of creating from the (empty) title box.
            quit_index = (
                len(self._recent_ids) + 1 if self._recent_ids else 0
            )
            if self._landing_selection == quit_index:
                self.exit()
            elif self._landing_selection < len(self._recent_ids):
                await self.open_conversation(
                    self._recent_ids[self._landing_selection]
                )
            else:
                await self.open_list()
            return

        if event.input.id == "landing-title" and text.lower() in (
            "/quit", "/list",
        ):
            # Title-box commands act instead of creating a
            # conversation literally titled "/quit" or "/list".
            if text.lower() == "/quit":
                self.exit()
            else:
                await self.open_list()
            return

        if event.input.id == "rename-title":
            if not text:
                self.set_status("Give it a title first.")
                event.input.focus()
                return
            await self._rename_current(text)
            return

        if event.input.id in ("landing-title", "new-title"):
            if not text:
                self.set_status("Give it a title first.")
                event.input.focus()
                return
            self.clear_status()
            await self.create_conversation(text)
            return

        # Chat input from here on.
        if not text or self._thinking:
            return
        self.clear_status()
        command = text.lower()
        if self._confirm_delete:
            self._confirm_delete = False
            if command in ("y", "yes"):
                result = await self._db(
                    commands.cmd_delete_conversation, self.store,
                    self.current_conversation_id,
                )
                if result is None:
                    return
                _msg, deleted = result
                if deleted:
                    self.current_conversation_id = None
                    await self._refresh_recent()
                    self.show_mode("landing")
                    return
            self.set_status("Delete cancelled.")
            return
        if command == "/rename":
            self.show_mode("rename")
            return
        if command.startswith("/rename "):
            title = text[len("/rename"):].strip()
            await self._rename_current(title)
            return
        if command == "/model":
            self._open_model_picker()
            return
        if command.startswith("/model "):
            wanted = text[len("/model "):].strip()
            info = get_model(wanted)
            if info is None:
                self.set_status(
                    f"Unknown model: {wanted}  ·  /model lists models"
                )
            else:
                await self._switch_model(info)
            return
        if command == "/delete":
            self._confirm_delete = True
            self.set_status(
                f":: Delete '{self.current_conversation_title}'? "
                "(y/n)",
                timeout=None,
            )
            return
        if command == "/quit":
            self.exit()
        elif command == "/home":
            await self._refresh_recent()
            self.show_mode("landing")
        elif command == "/list":
            await self.open_list()
        elif command == "/new":
            self.show_mode("new")
        elif command.startswith("/"):
            self.set_status(
                f"Unknown command: {text}  ·  "
                "use /home, /new, /list, /rename, /delete, /model or /quit"
            )
        else:
            await self.send_message(text)

    async def _rename_current(self, title: str) -> None:
        """Rename open conversation; back to chat with sub-line."""
        result = await self._db(
            commands.cmd_rename_conversation, self.store,
            self.current_conversation_id, title,
        )
        if result is None:
            return
        message, conversation = result
        if conversation is not None:
            self.current_conversation_title = title
            self.show_mode("chat")
            transcript = self.query_one(
                "#transcript", VerticalScroll
            )
            await transcript.mount(
                SubLine(f"Renamed to '{title}'")
            )
            transcript.scroll_end(animate=False)
        else:
            self.set_status(message)

    # -- Model picker (/model) -------------------------------------

    def _open_model_picker(self) -> None:
        """Show catalog models in the menu above chat input."""
        self._model_picker = True
        self._menu_items = [
            (
                ("✓ " if m.id == self.model_id else "  ") + m.label,
                m.limits_text(),
            )
            for m in MODELS
        ]
        self._menu_selected = next(
            (i for i, m in enumerate(MODELS) if m.id == self.model_id),
            0,
        )
        self.query_one(CommandMenu).show(
            self._menu_items, self._menu_selected, name_width=26
        )

    async def _switch_model(self, info: ModelInfo) -> None:
        """
        Switch active model; persist; refresh footer.

        Store rebuilds its Gemini client for the new model, so
        the next send uses it immediately, no restart needed.
        Input is locked during generation, so a switch can
        never cancel an in-flight request.
        """
        self.model_id = info.id
        _save_model(info.id)
        await self.store.switch_model(info.id)
        self._close_menu()
        self.clear_status()
        transcript = self.query_one("#transcript", VerticalScroll)
        await transcript.mount(SubLine(
            f"Model switched to {info.id} · "
            f"{info.limits_text()} (free tier)"
        ))
        transcript.scroll_end(animate=False)

    # ------------------------------------------------------------------
    # LIST FLOW
    # ------------------------------------------------------------------

    async def open_list(self) -> None:
        """
        Load conversations and show the full selector.

        Rows rebuild on every open so new conversations and
        updated relative times always show.
        """
        result = await self._db(
            commands.cmd_list_conversations, self.store
        )
        if result is None:
            return
        message, conversations = result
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
                "No conversations yet. Esc, then give one a title."
            )
            empty_note.remove_class("hidden")

        self.show_mode("list")
        if not conversations:
            self.set_status(message)
        self._refresh_row_markers(list_view.index)

    def on_list_view_highlighted(
        self, event: ListView.Highlighted
    ) -> None:
        """Move the "›" marker when the highlight moves."""
        self._refresh_row_markers(event.list_view.index)

    def _refresh_row_markers(self, highlighted: int | None) -> None:
        """Set the "›" marker on exactly the highlighted row."""
        for index, row in enumerate(self.query(ConversationItem)):
            row.set_marker(index == highlighted)

    async def on_list_view_selected(
        self, event: ListView.Selected
    ) -> None:
        """Open the conversation chosen with Enter in the list."""
        row = event.item
        if isinstance(row, ConversationItem):
            await self.open_conversation(row.conversation_id)

    # ------------------------------------------------------------------
    # OPEN / CREATE CONVERSATION
    # ------------------------------------------------------------------

    async def _load_conversation_state(
        self, conversation_id: int
    ) -> bool:
        """
        Load a conversation from DB into UI state + transcript.

        INTENT
            Shared by open_conversation (opening) and stale-error
            reload (multi-tab: DB has turns screen does not).
            Fetches conversation row + history first; only then
            updates id/title/head and re-renders, so a failed
            fetch never blanks the transcript or half-updates
            state.

        IN
            conversation_id: conversation to load.
        OUT
            True if loaded; False if fetch failed or the
            conversation does not exist (screen untouched).
        """
        # Fetch conversation row (head, title).
        result = await self._db(
            commands.cmd_select_conversation, self.store,
            conversation_id,
        )
        if result is None:
            return False
        message, conversation = result
        if conversation is None:
            self.set_status(message)
            return False
        # Fetch history before mutating anything.
        history = await self._db(
            commands.cmd_fetch_history, self.store,
            conversation["id"],
        )
        if history is None:
            return False
        # Both fetches ok: update state + screen together.
        self.current_conversation_id = conversation["id"]
        self.current_conversation_title = conversation["title"]
        self._expected_previous_turn_id = conversation.get(
            "latest_turn_id"
        )
        await self._render_history(history)
        return True

    async def open_conversation(self, conversation_id: int) -> None:
        """
        Make a conversation active and show its chat.

        IN
            conversation_id: id from a recent row or list row.
        """
        if await self._load_conversation_state(conversation_id):
            self.show_mode("chat")

    async def create_conversation(self, title: str) -> None:
        """
        Create a conversation from a title box and enter its chat.

        IN
            title: non-empty title (empty is rejected earlier).
        """
        result = await self._db(
            commands.cmd_create_conversation, self.store, title
        )
        if result is None:
            return
        _message, conversation = result
        self.current_conversation_id = conversation["id"]
        self.current_conversation_title = conversation["title"]
        # New conversation has no turns yet, so head is None.
        self._expected_previous_turn_id = None
        await self._render_history([])
        self.show_mode("chat")

    # ------------------------------------------------------------------
    # CHAT FLOW
    # ------------------------------------------------------------------

    async def _resync_head(self) -> None:
        """
        Re-read the open conversation head from the database.

        INTENT
            After a failed turn, the DB head may have advanced
            (T1 saved the turn) while the UI still expects the
            old head, which would make every later send fail the
            stale check. Copying latest_turn_id from a fresh
            fetch fixes the expected value; the stale check
            itself stays in force for the next send.

        IMPORTANT
            Best effort: if the fetch fails (database down),
            keep the old head; the original send error is the
            one shown to the user.
        """
        if self.current_conversation_id is None:
            return
        try:
            result = await self._db(
                commands.cmd_select_conversation, self.store,
                self.current_conversation_id,
            )
            if result is None:
                return
            _message, conversation = result
        except Exception:
            return
        if conversation is not None:
            self._expected_previous_turn_id = conversation.get(
                "latest_turn_id"
            )

    async def send_message(self, text: str) -> None:
        """
        Start one message turn; generation runs as a worker task.

        IN
            text: the user's message, stripped and non-empty.

        FLOW
            Mount user band + spinner, lock input, start
            _generate as a Textual worker and return immediately
            so key events (Ctrl+C) process during generation.
            Worker = asyncio task on UI thread, not a thread.
        """
        if self.current_conversation_id is None:
            self.set_status("Start a conversation first.")
            return
        self._history.append(text)
        self._history_index = None
        # One-shot mask animation on send, same as clicking it.
        self.query_one("#mask-logo", MaskLogo).play_animation()
        transcript = self.query_one("#transcript", VerticalScroll)
        await transcript.mount(MessageBlock("user", text))
        thinking = ThinkingSpinner()
        await transcript.mount(thinking)
        transcript.scroll_end(animate=False)
        self._thinking = True
        user_input = self.query_one("#user-input", ChatInput)
        user_input.disabled = True
        self._generation_worker = self.run_worker(
            self._generate(text, transcript, thinking)
        )

    async def _generate(
        self, text: str, transcript: VerticalScroll,
        thinking: ThinkingSpinner,
    ) -> None:
        """
        Stream one reply (worker task body).

        INTENT
            Same streaming logic as before, moved out of the
            submit handler. Service calls on_text_chunk per chunk;
            callback buffers and re-renders markdown throttled
            ~50ms, first chunk swaps spinner for reply block.
            Success: final render, head updated, summarized
            notice. Error/timeout: resync head, pink status,
            partial stays. Input always unlocked at the end.
            No fake reply on any failure.

        IMPORTANT
            Timeouts (2026-12-28): no chunk for
            GENERATION_STALL_SECONDS kills the turn; every chunk
            resets that timer. GENERATION_TOTAL_SECONDS caps the
            whole turn. Both cancel send_turn, so service T3
            persists failed + partial. Double Ctrl+C cancels
            this worker the same way, then app exits.
        """
        user_input = self.query_one("#user-input", ChatInput)
        reply_block: MessageBlock | None = None
        buffer = ""
        last_render = 0.0
        last_chunk_at = time.monotonic()

        def on_text_chunk(chunk_text: str) -> None:
            """Buffer streamed text; repaint throttled; reset stall."""
            nonlocal reply_block, buffer, last_render, last_chunk_at
            buffer += chunk_text
            now = time.monotonic()
            last_chunk_at = now
            if reply_block is None:
                thinking.remove()
                reply_block = MessageBlock("assistant", buffer)
                transcript.mount(reply_block)
                last_render = now
            elif now - last_render >= 0.05:
                reply_block.update_content(buffer)
                last_render = now
            transcript.scroll_end(animate=False)

        async def run_turn() -> dict[str, Any]:
            """send_turn with stall + total timeout enforcement."""
            send_task = asyncio.ensure_future(
                self.store.send_turn(
                    self.current_conversation_id,
                    self._expected_previous_turn_id,
                    text,
                    on_text_chunk,
                )
            )
            started = time.monotonic()
            try:
                while True:
                    now = time.monotonic()
                    stall_left = (
                        GENERATION_STALL_SECONDS - (now - last_chunk_at)
                    )
                    total_left = (
                        GENERATION_TOTAL_SECONDS - (now - started)
                    )
                    wait = min(stall_left, total_left)
                    if wait <= 0:
                        send_task.cancel()
                        await asyncio.gather(
                            send_task, return_exceptions=True
                        )
                        if total_left <= 0:
                            raise TimeoutError(
                                "Generation timed out after "
                                f"{int(GENERATION_TOTAL_SECONDS)}s"
                            )
                        raise TimeoutError(
                            "Generation stalled: no reply chunk for "
                            f"{int(GENERATION_STALL_SECONDS)}s"
                        )
                    done, _pending = await asyncio.wait(
                        {send_task}, timeout=wait
                    )
                    if send_task in done:
                        return send_task.result()
            except asyncio.CancelledError:
                # Double Ctrl+C: cancel inner turn so service T3
                # persists failed + partial before we exit.
                send_task.cancel()
                await asyncio.gather(
                    send_task, return_exceptions=True
                )
                raise

        try:
            result = await run_turn()
        except asyncio.CancelledError:
            thinking.remove()
            raise
        except StaleConversationError as exc:
            thinking.remove()
            # Other tab saved a turn; this send saved nothing.
            # Reload screen from DB: unsaved band gone, other
            # tab turns visible, head copied.
            if self.current_conversation_id is not None:
                await self._load_conversation_state(
                    self.current_conversation_id
                )
            # Keep the unsent band visible (session-only, not
            # in DB) with the error under it, so the typed
            # message never silently disappears.
            await transcript.mount(MessageBlock("user", text))
            await transcript.mount(ErrorLine(
                "Not sent — conversation was updated in "
                "another tab. Refreshed; press ↑ and Enter "
                "to resend."
            ))
            transcript.scroll_end(animate=False)
            return
        except ConversationBusyError as exc:
            thinking.remove()
            # Other tab generating now; reload would show half
            # state and go stale again. ErrorLine only, wait.
            # retry_after_seconds is the worst case until the
            # streaming row expires; live replies finish sooner.
            wait = getattr(exc, "retry_after_seconds", None)
            if wait is not None:
                message = (
                    "Not sent — another tab is generating in "
                    f"this conversation. Try again in up to "
                    f"~{wait}s (↑ Enter)."
                )
            else:
                message = (
                    "Not sent — another tab is generating in "
                    "this conversation. Wait, then press ↑ "
                    "and Enter to resend."
                )
            await transcript.mount(ErrorLine(message))
            transcript.scroll_end(animate=False)
            return
        except (
            DatabaseUnavailableError, NoGeminiClientError
        ) as exc:
            thinking.remove()
            # Blocked before T1: nothing saved, head unmoved.
            # No resync, no reload; ErrorLine under the band.
            await transcript.mount(ErrorLine(
                f"Not sent — {exc}"
            ))
            transcript.scroll_end(animate=False)
            return
        except Exception as exc:
            thinking.remove()
            # Own generation failure: T1 advanced DB head,
            # partial on screen. Resync head only so next send
            # is not rejected as stale forever.
            await self._resync_head()
            await transcript.mount(ErrorLine(str(exc)))
            transcript.scroll_end(animate=False)
            return
        finally:
            self._thinking = False
            self._generation_worker = None
            user_input.disabled = False
            user_input.focus()

        if reply_block is not None:
            reply_block.update_content(buffer)
        if result.get("turn_id") is not None:
            self._expected_previous_turn_id = result["turn_id"]
        if result.get("summarized"):
            await transcript.mount(SubLine("Conversation summarized"))
        transcript.scroll_end(animate=False)

    async def _render_history(
        self, messages: list[dict[str, Any]]
    ) -> None:
        """
        Re-render the transcript (title lives in header meta).

        IN
            messages: message dicts in chronological order.
        """
        transcript = self.query_one("#transcript", VerticalScroll)
        await transcript.remove_children()
        for message in messages:
            content = message["content"]
            failed = (
                message["role"] == "assistant"
                and message.get("status") == "failed"
            )
            if content:
                await transcript.mount(
                    MessageBlock(message["role"], content)
                )
            if failed:
                # Partial/empty failed reply must not look
                # complete or blank in history.
                await transcript.mount(
                    SubLine("generation failed — incomplete")
                )
        if messages:
            await transcript.mount(
                SubLine(f"Loaded {len(messages)} previous messages")
            )
        transcript.scroll_end(animate=False)
