"""
backend/cli/widgets.py — Reusable widgets for the ThreadLine CLI.

PURPOSE
    Every custom widget the TUI is built from lives here, so app.py
    reads as screen orchestration (which screen is showing, where
    input goes) instead of widget construction details.

RESPONSIBILITIES
    - MaskLogo: the hollow-mask logo (block-pixel art, exact
      24x16 picture grid). Stripes rest at level 2; clicking plays
      the locked animation — stripes spread further, eyes shine
      orange, blink, back to level 2 — and it blinks when idle.
    - ThreadLineHeader: persistent top area — mask, "ThreadLine",
      model + directory. Never changes across screens.
    - RecentRow: one clickable recent conversation on the landing
      page.
    - ConversationItem: one row of the /list selector.
    - MessageBlock: one chat message, Claude style (user on a
      grey band with ">", AI plain white).
    - StatusLine: "::" pink status/error, amber warning, green
      success — Claude Code's colour roles.
    - ChatInput: message/command input; turns orange while typing
      a slash-command.
    - Pure formatting helpers: format_relative_time,
      format_model_name, format_path, truncate_title.

RELATION TO OTHER FILES
    - styles.py supplies every colour used here.
    - app.py composes these widgets and handles their events.
    - commands.py is never imported here: widgets receive plain
      dicts/strings, they do not fetch data themselves.

IMPORTANT
    - Widgets render and report; they hold no application state.
      The active conversation and current screen live in app.py.
      (MaskLogo's animation frame is purely visual state.)
"""

from __future__ import annotations

import math
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.message import Message
from textual.widgets import Input, ListItem, Markdown, Static

from backend.cli.styles import ORANGE

# -----------------------------------------------------------------------------
# FORMATTING HELPERS (pure functions, no widget state)
# -----------------------------------------------------------------------------

def format_relative_time(
    moment: datetime,
    now: datetime | None = None,
) -> str:
    """
    Format a timestamp the way the list screens show it.

    IN
        moment: when the conversation was last active.
        now: reference time; defaults to the current UTC time.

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
        model_id: e.g. "gemini-3.1-flash-lite".

    OUT
        "Gemini 3.1 Flash-Lite".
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
        "~/projects/threadline" style string.
    """
    try:
        return "~/" + str(path.resolve().relative_to(Path.home()))
    except ValueError:
        return str(path)


def truncate_title(title: str, limit: int = 48) -> str:
    """
    Truncate a conversation title for headings and rows.

    IN
        title: full conversation title.
        limit: maximum characters to show.

    OUT
        Title unchanged, or cut with a trailing ellipsis.
    """
    if len(title) <= limit:
        return title
    return title[: limit - 1].rstrip() + "…"


# -----------------------------------------------------------------------------
# HOLLOW-MASK LOGO (locked design + click animation)
# -----------------------------------------------------------------------------
# The mask is the exact 24x16 pixel grid from the approved picture,
# rendered with half-block characters ("▀" = top pixel foreground,
# bottom pixel background), so it occupies 24 columns x 8 rows of
# terminal cells — exactly what the header reserves. Stripes rest
# at level 2 (locked); animation redraws the grid with greater
# stripe reach / eye colour / blink, one frame per timer tick.

_MASK_W = 24
_MASK_H = 16
_MASK_REST_LEVEL = 2
_MASK_WHITE = "#f5f5f5"
_MASK_DARK = "#191919"
# Eye shine ramp: dark -> bright orange -> back (locked: orange,
# same family as the stripes).
_EYE_RAMP = ["#191919", "#78461a", "#c86e1e", "#ffa032", "#ffbe5a"]


def mask_text(
    stripe_level: int = _MASK_REST_LEVEL,
    eye_colour: str = _MASK_DARK,
    blink: bool = False,
) -> Text:
    """
    Render one frame of the hollow mask as Rich Text.

    IN
        stripe_level: resting level is 2 (locked); higher spreads
                      the orange stripes further across the mask
                      (click animation), then settles back to 2.
        eye_colour: current eye colour from the shine ramp.
        blink: True draws closed-eye lines instead of eye dots.

    OUT
        8 lines of half-block characters, 24 cells wide.
    """

    def pixel(x: int, y: int) -> str | None:
        """Colour of mask pixel (x, y), or None outside the mask."""
        # Ellipse body (same geometry as the approved picture).
        if ((x - 11.5) / 7.5) ** 2 + ((y - 7.5) / 7.5) ** 2 > 1:
            return None
        colour = _MASK_WHITE
        # Eyes (or blink lines).
        for eye_x in (8, 15):
            if blink:
                if y == 6 and abs(x - eye_x) <= 2:
                    colour = _MASK_DARK
            elif math.hypot(x - eye_x, (y - 6) * 1.35) <= 1.9:
                colour = eye_colour
        # Teeth: dark vertical stripes along the bottom.
        if y >= 11 and x in (7, 9, 11, 13, 15):
            colour = _MASK_DARK
        # Orange stripes from the top-left; reach grows with level.
        if x <= 4 + stripe_level * 3 and y <= 4 + stripe_level:
            if (x + y) % 3 == 0:
                colour = ORANGE
        return colour

    lines: list[Text] = []
    for row in range(0, _MASK_H, 2):
        line = Text()
        for x in range(_MASK_W):
            top, bottom = pixel(x, row), pixel(x, row + 1)
            if top and bottom:
                line.append("▀", style=f"{top} on {bottom}")
            elif top:
                line.append("▀", style=top)
            elif bottom:
                line.append("▄", style=bottom)
            else:
                line.append(" ")
        lines.append(line)
    return Text("\n").join(lines)


class MaskLogo(Static):
    """
    Clickable hollow-mask logo with the locked animation.

    Behaviour (locked design, do not change casually):
        - Rest: stripes at level 2.
        - Click: stripes spread further, eyes shine orange,
          blink, then settle back to level 2.
        - Idle: an occasional single blink.
    """

    # (stripe_level, eye_ramp_index, blink) per animation frame.
    _CLICK_FRAMES = [
        (3, 1, False),
        (4, 2, False),
        (5, 3, False),
        (5, 4, True),
        (5, 3, False),
        (4, 2, False),
        (3, 1, True),
        (_MASK_REST_LEVEL, 0, False),
    ]

    def __init__(self, **kwargs: Any) -> None:
        """Start at rest; animation state is visual only."""
        super().__init__(mask_text(), id="mask-logo", **kwargs)
        self._frame = 0
        self._animating = False

    def on_mount(self) -> None:
        """Start the idle-blink timer (every ~4 seconds)."""
        self.set_interval(4.0, self._idle_blink)

    def on_click(self) -> None:
        """Play the animation on click."""
        self.play_animation()

    def play_animation(self) -> None:
        """
        Play the one-shot mask animation (ignored while playing).

        Triggered by clicking the logo and by sending a message;
        runs once through the frames, never loops.
        """
        if self._animating:
            return
        self._animating = True
        self._frame = 0
        self.set_interval(0.09, self._next_frame, name="mask-click")

    def _next_frame(self) -> None:
        """Advance one click-animation frame; stop at the end."""
        if self._frame >= len(self._CLICK_FRAMES):
            self._animating = False
            self.update(mask_text())
            for timer in self._timers:
                if timer.name == "mask-click":
                    timer.stop()
            return
        level, eye, blink = self._CLICK_FRAMES[self._frame]
        self.update(mask_text(level, _EYE_RAMP[eye], blink))
        self._frame += 1

    def _idle_blink(self) -> None:
        """One blink, unless the click animation is running."""
        if self._animating:
            return
        self.update(mask_text(blink=True))
        self.set_timer(0.15, lambda: self.update(mask_text()))


# -----------------------------------------------------------------------------
# HEADER
# -----------------------------------------------------------------------------

class ThreadLineHeader(Horizontal):
    """
    Persistent header shown on every screen; never changes.

    Layout:
        [mask]  ThreadLine  v0.1.0
                Gemini 3.1 Flash-Lite  ·  ~/threadline

    Inside a chat the meta line gains the conversation title
    (Claude style — no separate heading band); the header itself
    never moves or resizes.
    """

    def __init__(
        self,
        cwd: Path,
        model_id: str,
        **kwargs: Any,
    ) -> None:
        """
        IN
            cwd: directory shown in the meta line.
            model_id: raw model id, formatted for display here.
        """
        super().__init__(id="header", **kwargs)
        self.cwd = cwd
        self.model_id = model_id

    def compose(self) -> ComposeResult:
        """Mask left; name + meta stacked beside it."""
        yield MaskLogo()
        with Vertical(id="brand"):
            yield Static("ThreadLine  v0.1.0", id="app-name")
            yield Static(self._meta_text(None), id="header-meta")

    def _meta_text(self, conversation_title: str | None) -> str:
        """Meta line, with conversation title inside a chat."""
        # Model + limits live in the chat footer (2026-12-26);
        # header meta is path + conversation only.
        meta = format_path(self.cwd)
        if conversation_title:
            meta += (
                f"  ·  Conversation - "
                f"{truncate_title(conversation_title)}"
            )
        return meta

    def set_conversation(self, title: str | None) -> None:
        """
        Show/hide the active conversation in the meta line.

        IN
            title: conversation title in chat, None elsewhere.
        """
        self.query_one("#header-meta", Static).update(
            self._meta_text(title)
        )


# -----------------------------------------------------------------------------
# LANDING RECENT ROW (clickable)
# -----------------------------------------------------------------------------

class RecentRow(Horizontal):
    """
    One recent conversation on the landing page; click to open.

    Posts RecentRow.Opened with the conversation id; app.py owns
    what opening means. Keyboard users use /list instead.
    """

    class Opened(Message):
        """User clicked this recent conversation."""

        def __init__(self, conversation_id: int) -> None:
            super().__init__()
            self.conversation_id = conversation_id

    def __init__(self, conversation: dict[str, Any]) -> None:
        """
        IN
            conversation: dict with id, title, updated_at.
        """
        super().__init__(classes="recent-row")
        self.conversation = conversation

    def compose(self) -> ComposeResult:
        """Marker, title left (flexible), relative time right."""
        yield Static(" ", classes="recent-marker")
        yield Static(
            Text(truncate_title(self.conversation["title"])),
            classes="recent-title",
        )
        updated_at = self.conversation.get("updated_at")
        label = (
            format_relative_time(updated_at)
            if isinstance(updated_at, datetime)
            else ""
        )
        yield Static(label, classes="recent-time")

    def on_click(self) -> None:
        """Tell app.py this conversation was picked."""
        self.post_message(self.Opened(self.conversation["id"]))

    def set_selected(self, selected: bool) -> None:
        """
        Keyboard selection: grey band + ">" marker (Claude style).

        IN
            selected: True when landing keyboard focus is here.
        """
        self.set_class(selected, "selected")
        markers = self.query(".recent-marker")
        if markers:
            markers.first(Static).update(">" if selected else " ")


class ViewAllLink(Static):
    """
    "View all conversations →" link on the landing page.

    Posts ViewAllLink.Pressed; app.py opens the full list.
    """

    class Pressed(Message):
        """User clicked view-all."""

    def __init__(self) -> None:
        super().__init__("View all conversations  →", id="view-all")

    def on_click(self) -> None:
        """Tell app.py to open the full conversation list."""
        self.post_message(self.Pressed())


# -----------------------------------------------------------------------------
# CONVERSATION SELECTOR ROW (/list)
# -----------------------------------------------------------------------------

class ConversationItem(ListItem):
    """
    One row of the /list conversation selector.

    Layout:
        › Fix database bug                              2h ago
          ThreadLine Features                           1d ago

    The "›" marker + grey band mark the highlighted row. The full
    conversation dict rides on the widget so app.py reads the id
    straight off the selected row.
    """

    def __init__(self, conversation: dict[str, Any]) -> None:
        """
        IN
            conversation: dict with id, title, updated_at.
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
        yield Static(
            Text(truncate_title(self.conversation["title"])),
            classes="row-title",
        )
        updated_at = self.conversation.get("updated_at")
        label = (
            format_relative_time(updated_at)
            if isinstance(updated_at, datetime)
            else ""
        )
        yield Static(label, classes="row-time")

    def set_marker(self, highlighted: bool) -> None:
        """
        Show or hide the "›" marker on this row.

        IN
            highlighted: True when this is the selected row.
        """
        markers = self.query(".row-marker")
        if markers:
            markers.first(Static).update(
                "›" if highlighted else " "
            )


# -----------------------------------------------------------------------------
# CHAT MESSAGE BLOCK
# -----------------------------------------------------------------------------

class MessageBlock(Vertical):
    """
    One chat message, Claude style.

    User: full-width grey band, "> " prefix, bold, no label.
    AI: markdown rendered (headings, lists, code), no band.
    """

    def __init__(self, role: str, content: str) -> None:
        """
        IN
            role: "user" or "assistant".
            content: user text renders literally via Text() so
                     markup can never break the transcript;
                     assistant text is markdown (Gemini replies
                     in markdown) rendered by Textual's Markdown.
        """
        self._is_user = role == "user"
        super().__init__(
            classes="msg-user" if self._is_user else "msg-ai"
        )
        self._raw = content
        if self._is_user:
            # Orange ">" arrow, one space, then bold white text.
            self._content = Text()
            self._content.append("> ", style=f"bold {ORANGE}")
            self._content.append(content)

    def update_content(self, content: str) -> None:
        """
        Replace assistant markdown while a reply streams in.

        IN
            content: full text received so far (not just the
                latest chunk); Markdown re-renders from it.
        """
        self._raw = content
        if not self._is_user:
            # Fast reply may finish before compose mounts the
            # Markdown child; compose reads _raw, so skip safely.
            blocks = self.query(Markdown)
            if blocks:
                blocks.first(Markdown).update(content)

    def compose(self) -> ComposeResult:
        """User: literal text. Assistant: rendered markdown."""
        if self._is_user:
            yield Static(self._content, classes="msg-body")
        else:
            yield Markdown(self._raw, classes="msg-markdown")


class StatusLine(Static):
    """
    One status line in the transcript, Claude colour roles.

    Kinds:
        "pink" — "::" italic status/error/interrupted.
        "warn" — amber warning.
        "ok"   — green success with a check mark.
    """

    _PREFIX = {"pink": ":: ", "warn": "⚠ ", "ok": "✓ "}

    def __init__(self, kind: str, message: str) -> None:
        """
        IN
            kind: "pink", "warn" or "ok".
            message: text after the prefix.
        """
        super().__init__(
            Text(self._PREFIX[kind] + message),
            classes=f"status-line status-{kind}",
        )


class ErrorLine(StatusLine):
    """
    Permanent pink send-error line in the transcript.

    Session-only (decided 2026-12-28): never saved to DB, gone
    on reopen, other tabs never see it. Sits under the user
    band that failed to send so the message never silently
    disappears; replaces the 2s footer flash for send errors.
    """

    def __init__(self, message: str) -> None:
        """IN message: error text after the "::" prefix."""
        super().__init__("pink", message)
        self._raw = message


class SubLine(Static):
    """
    Grey "⎿" detail line under a message (Claude style).

    For system results: summarized, saved, loaded history,
    generation stopped — details tucked under, transcript clean.
    """

    def __init__(self, message: str) -> None:
        """
        IN
            message: detail text after the "⎿" marker.
        """
        super().__init__(
            Text(f"  ⎿  {message}"), classes="sub-line"
        )


class ThinkingSpinner(Static):
    """
    Animated "✻ Thinking… (Ns)" line while a reply generates.

    No stop/interrupt (locked decision): input stays locked and
    the reply always completes; this only shows progress.
    """

    _FRAMES = ["✻", "✽", "✳", "✢"]

    def __init__(self) -> None:
        """Start the clock; animation starts on mount."""
        super().__init__("", classes="thinking-spinner")
        self._started = time.monotonic()
        self._frame = 0

    def on_mount(self) -> None:
        """Tick 8x/second: rotate symbol, update elapsed."""
        self._tick()
        self.set_interval(0.12, self._tick)

    def _tick(self) -> None:
        """Redraw one animation frame with elapsed seconds."""
        self._frame = (self._frame + 1) % len(self._FRAMES)
        elapsed = int(time.monotonic() - self._started)
        self.update(
            Text(
                f"{self._FRAMES[self._frame]} Thinking… "
                f"({elapsed}s)"
            )
        )


class CommandMenu(Vertical):
    """
    Slash-command autocomplete menu above the chat input.

    app.py owns filtering/selection state and calls show() with
    the matching (command, description) pairs; this widget only
    renders rows, highlighting the selected one.
    """

    def show(
        self, items: list[tuple[str, str]], selected: int,
        name_width: int = 8,
    ) -> None:
        """
        Render matching commands.

        IN
            items: (command, description) pairs to display.
            selected: index of the highlighted row.
        """
        self.remove_children()
        for i, (command, description) in enumerate(items):
            row = Text()
            row.append(f"  {command:<{name_width}}", style="bold #64b4ff")
            row.append(description, style="#969696")
            self.mount(
                Static(
                    row,
                    classes=(
                        "menu-row selected"
                        if i == selected
                        else "menu-row"
                    ),
                )
            )
        self.set_class(not items, "hidden")


# -----------------------------------------------------------------------------
# CHAT / COMMAND INPUT
# -----------------------------------------------------------------------------

class ChatInput(Input):
    """
    The bottom input line (chat screen only).

    Text starting with "/" is a command; while typing one, the
    text turns blue ("command mode") as a visual cue. This
    widget only styles itself — app.py decides what a submitted
    command or message means.
    """

    def on_input_changed(self, event: Input.Changed) -> None:
        """
        Toggle command-mode styling on every keystroke.

        IN
            event: carries the input's current value.
        """
        self.set_class(event.value.startswith("/"), "command-mode")
