"""
backend/cli/widgets.py — Reusable widgets for the ThreadLine CLI.

PURPOSE
    Every custom widget the TUI is built from lives here, so app.py
    reads as screen orchestration (which screen is showing, where
    input goes) instead of widget construction details.

RESPONSIBILITIES
    - ThreadLineHeader: the persistent top row — neon cat logo,
      "ThreadLine", current directory, and the model name.
    - ConversationItem: one row of the /list selector (marker,
      title, relative time), carrying its conversation dict.
    - ChatInput: the message/command input; turns pink while the
      user is typing a slash-command, like Claude Code.
    - Small pure formatting helpers used by the widgets:
      format_relative_time, format_model_name, format_path.

RELATION TO OTHER FILES
    - styles.py supplies every colour used here.
    - app.py composes these widgets into the four screens and
      handles their events (input submitted, list selected).
    - commands.py is never imported here: widgets receive plain
      dicts/strings, they do not fetch data themselves.

IMPORTANT
    - Widgets render and report; they hold no application state.
      The active conversation, current screen etc. live in app.py.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.widgets import Input, ListItem, Static

from backend.cli.styles import CYAN, PINK


# -----------------------------------------------------------------------------
# FORMATTING HELPERS (pure functions, no widget state)
# -----------------------------------------------------------------------------

def format_relative_time(
    moment: datetime,
    now: datetime | None = None,
) -> str:
    """
    Format a timestamp the way the /list screen shows it.

    IN
        moment: when the conversation was last active.
        now: reference time; defaults to the current UTC time.
             Passed explicitly in tests for deterministic output.

    OUT
        "just now", "5m ago", "2h ago", "1d ago", "1w ago", ...
    """
    now = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    seconds = max(0, int((now - moment).total_seconds()))
    if seconds < 60:
        return "just now"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes}m ago"
    hours = minutes // 60
    if hours < 24:
        return f"{hours}h ago"
    days = hours // 24
    if days < 7:
        return f"{days}d ago"
    weeks = days // 7
    if weeks < 5:
        return f"{weeks}w ago"
    months = days // 30
    if months < 12:
        return f"{months}mo ago"
    return f"{days // 365}y ago"


def format_model_name(model_id: str) -> str:
    """
    Turn a model id into the header's display name.

    IN
        model_id: e.g. "gemini-3.1-flash-lite" (Settings.GEMINI_MODEL).

    OUT
        "Gemini 3.1 Flash-Lite" — version numbers kept as-is, the
        trailing "lite" hyphenated onto the previous word.
    """
    parts: list[str] = []
    for part in model_id.split("-"):
        if part.replace(".", "").isdigit():
            parts.append(part)
        elif part.lower() == "lite" and parts:
            parts[-1] = f"{parts[-1]}-Lite"
        else:
            parts.append(part.capitalize())
    return " ".join(parts)


def format_path(path: Path) -> str:
    """
    Contract the home directory to "~" for the header.

    IN
        path: directory the CLI was launched from.

    OUT
        "~/projects/threadline" style string, or the full path when
        it is not under the home directory.
    """
    try:
        return "~/" + str(path.resolve().relative_to(Path.home()))
    except ValueError:
        return str(path)


def cat_logo() -> Text:
    """
    The two-line neon cat shown at the left of the header.

    OUT
        Rich Text: pink outline/ears, cyan eyes. A terminal cannot
        render the mockup's image logo, so this is its text form.
    """
    logo = Text()
    logo.append(" /\\_/\\\n", style=f"bold {PINK}")
    logo.append("(", style=f"bold {PINK}")
    logo.append(" o", style=f"bold {CYAN}")
    logo.append(".", style=f"bold {PINK}")
    logo.append("o ", style=f"bold {CYAN}")
    logo.append(")", style=f"bold {PINK}")
    return logo


# -----------------------------------------------------------------------------
# HEADER
# -----------------------------------------------------------------------------

class ThreadLineHeader(Horizontal):
    """
    Persistent header row shown on every screen.

    Layout (from the mockup):
        [cat]  ThreadLine  |  ~/projects/threadline  |  Gemini 3.1 Flash-Lite

    The path segment flexes, which pushes the model name to the
    right edge at any terminal width.
    """

    def __init__(
        self,
        cwd: Path,
        model_id: str,
        **kwargs: Any,
    ) -> None:
        """
        IN
            cwd: directory shown in the middle segment.
            model_id: raw model id, formatted for display here.
        """
        super().__init__(id="header", **kwargs)
        self.cwd = cwd
        self.model_id = model_id

    def compose(self) -> ComposeResult:
        """Build the header segments left to right."""
        yield Static(cat_logo(), id="logo")
        yield Static("ThreadLine", id="app-name")
        yield Static("  |  ", classes="header-sep")
        yield Static(format_path(self.cwd), id="header-path")
        yield Static("|  ", classes="header-sep")
        yield Static(format_model_name(self.model_id), id="header-model")


# -----------------------------------------------------------------------------
# CONVERSATION SELECTOR ROW
# -----------------------------------------------------------------------------

class ConversationItem(ListItem):
    """
    One row of the /list conversation selector.

    Layout (from the mockup):
        > Fix database bug                              2h ago
          ThreadLine Features                           1d ago

    The ">" marker and pink band mark the highlighted row; app.py
    updates markers when the highlight moves, and styles.py paints
    the band via the .--highlight class Textual adds automatically.

    IMPORTANT
        - The full conversation dict rides on the widget, so when
          Enter is pressed app.py reads the id straight off the
          selected row instead of tracking row indexes separately.
    """

    def __init__(self, conversation: dict[str, Any]) -> None:
        """
        IN
            conversation: dict with at least id, title, updated_at
                          (the shape commands.py returns).
        """
        super().__init__()
        self.conversation = conversation

    @property
    def conversation_id(self) -> int:
        """Id of the conversation this row represents."""
        return self.conversation["id"]

    def compose(self) -> ComposeResult:
        """Marker, flexible title, right-aligned relative time."""
        yield Static(" ", classes="row-marker")
        # Text() (not markup) so titles containing [ ] render safely.
        yield Static(Text(self.conversation["title"]), classes="row-title")
        updated_at = self.conversation.get("updated_at")
        label = (
            format_relative_time(updated_at)
            if isinstance(updated_at, datetime)
            else ""
        )
        yield Static(label, classes="row-time")

    def set_marker(self, highlighted: bool) -> None:
        """
        Show or hide the ">" marker on this row.

        IN
            highlighted: True when this is the selected row.
        """
        self.query_one(".row-marker", Static).update(
            ">" if highlighted else " "
        )


# -----------------------------------------------------------------------------
# CHAT / COMMAND INPUT
# -----------------------------------------------------------------------------

class ChatInput(Input):
    """
    The single input line used by every screen.

    Behaviour:
        - Plain text is a chat message (or a title on /new screen).
        - Text starting with "/" is a command; while typing one, the
          text turns pink ("command mode") as a visual cue, the same
          idea as Claude Code's slash-command highlighting.

    IMPORTANT
        - This widget only styles itself. Deciding what a submitted
          command or message means is app.py's job.
    """

    def on_input_changed(self, event: Input.Changed) -> None:
        """
        Toggle command-mode styling on every keystroke.

        IN
            event: carries the input's current value.
        """
        self.set_class(event.value.startswith("/"), "command-mode")
