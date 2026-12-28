"""
backend/cli/styles.py — Design system for the ThreadLine terminal UI.

PURPOSE
    This module is the single source of truth for how the CLI looks.
    Every colour, the Rich markup theme and the complete Textual CSS
    live here, so app.py and widgets.py contain layout and behaviour
    only — never hard-coded colours.

THE LOOK (final sleek design, agreed 2026-12-24)
    - Neutral dark grey frame, white headings, muted grey secondary
      text. Deliberately low-colour: orange appears only in tiny
      spots (logo stripes, selected-row marker, "You" label, links).
    - Hollow-mask logo top-left in a persistent header that never
      changes across screens.
    - Landing page has NO bottom input: a title box creates the
      conversation (no chat without a conversation), recent
      conversations are clickable, "View all" opens the full list.
    - Chat page follows Claude Code's colour rules: user message
      on a full-width grey band, AI reply plain white, pink italic
      "::" status/error, amber warnings, green success. Other
      pages keep the sleek design unchanged.

RESPONSIBILITIES
    - Palette constants (ORANGE, USER_BAND, STATUS_PINK, ...).
    - CLI_THEME: Rich semantic styles used for styled text.
    - APP_CSS: the Textual stylesheet applied by ThreadLineApp.

RELATION TO OTHER FILES
    - backend/cli/widgets.py imports palette constants for the mask
      logo and message blocks.
    - backend/cli/app.py applies APP_CSS and CLI_THEME.
    - Nothing in this file imports from the rest of the project, so
      it can never create an import cycle.

IMPORTANT
    - This file is pure data. No widgets, no state, no logic.
    - To restyle the whole CLI, edit this file only.
"""

from rich.style import Style
from rich.theme import Theme

# -----------------------------------------------------------------------------
# PALETTE
# -----------------------------------------------------------------------------
# Sleek, low-colour. White/grey carries the UI; orange is a tiny
# accent. The three chat bands differ so heading, user and AI are
# distinguishable at a glance.

BACKGROUND = "#1e1e1e"    # Outside the frame.
SURFACE = "#252527"       # Inside the frame, slightly lighter.
FRAME_BORDER = "#3e3e3e"  # Thin rounded border around everything.
HAIRLINE = "#343434"      # Faint rules under header / heading.
INPUT_BORDER = "#555555"  # Title-box and input hairlines.
INPUT_SURFACE = "#2a2a2c" # Title-box fill, barely above surface.

ORANGE = "#ff7a1a"        # Tiny accent only (see module docstring).
FOREGROUND = "#ececf1"    # Primary text and headings (white).
MUTED = "#969696"         # Secondary text.
FAINT = "#737373"         # Timestamps, hints, placeholders.

USER_BAND = "#343437"     # User message band (Claude-style grey).
SELECTED_BAND = "#343437" # Highlighted row (list + landing recent).
# Claude Code colour roles: pink = status/error, amber = warning,
# green = success. Never decoration.
STATUS_PINK = "#ff7896"
WARN_AMBER = "#f0c83c"
OK_GREEN = "#78dc96"
COMMAND_BLUE = "#64b4ff"  # Commands only: footer + typed command.

# -----------------------------------------------------------------------------
# RICH THEME (semantic styles for styled text)
# -----------------------------------------------------------------------------

CLI_THEME = Theme(
    {
        "accent": Style(color=ORANGE, bold=True),
        "dim": Style(color=MUTED),
        "err": Style(color=STATUS_PINK, italic=True),
        "ok": Style(color=OK_GREEN),
        "warn": Style(color=WARN_AMBER),
    }
)

# -----------------------------------------------------------------------------
# TEXTUAL CSS
# -----------------------------------------------------------------------------
# Selector names match widget ids/classes in app.py and widgets.py:
#   #frame          outer bordered container
#   #header         mask logo + name + model (never changes)
#   .body           one screen's content (landing/list/new/chat)
#   .hidden         display:none toggle used to swap screens
#   .title-input    conversation-title box (landing + /new)
#   .recent-row     clickable recent conversation on landing
#   #view-all       "View all conversations" link
#   #conversation-list / ConversationItem (.row-*)  /list selector
#   #transcript     scrolling messages (user band / AI plain)
#   #input-row      bottom input (chat screen only)
#   #footer         per-screen hint / status line

APP_CSS = f"""
Screen {{
    background: {BACKGROUND};
    padding: 0 1;
}}

/* No border (Claude style): 1-cell padding, content from edge. */
#frame {{
    background: {BACKGROUND};
    border: none;
    padding: 0;
    height: 1fr;
}}

/* Header (persistent, never changes) ------------------------------- */
#header {{
    height: 9;
}}
#mask-logo {{ width: 26; height: 8; }}
#brand {{ width: 1fr; padding: 1 0 0 2; }}
#app-name {{ color: {FOREGROUND}; text-style: bold; }}
#header-meta {{ color: {FAINT}; }}

/* Screen bodies ------------------------------------------------------ */
.body {{
    height: 1fr;
    padding: 1 0;
    scrollbar-size: 0 0;
}}
.hidden {{ display: none; }}
.heading {{
    text-style: bold;
    color: {FOREGROUND};
    margin-bottom: 1;
}}
.subheading {{ color: {MUTED}; }}
.section-label {{
    color: {MUTED};
    text-style: bold;
    margin-top: 2;
}}

/* Title box (landing + /new) ----------------------------------------- */
.title-input {{
    width: 70%;
    background: {INPUT_SURFACE};
    border: round {INPUT_BORDER};
    color: {FOREGROUND};
    margin: 1 0;
    height: 3;
}}
.title-input:focus {{ border: round {ORANGE}; }}
.title-input.command-mode {{ color: {COMMAND_BLUE}; }}
.enter-hint {{ color: {FAINT}; }}
.enter-hint .key {{ color: {ORANGE}; }}

/* Landing recent rows + view-all link -------------------------------- */
#body-landing {{ align-horizontal: center; }}
#landing-column {{ width: 76; height: auto; margin-top: 2; }}
.landing-center {{ width: 100%; text-align: center; }}
.landing-title {{ width: 100%; }}
#recent-label {{ margin: 2 0 1 0; }}
#recent-rows {{ height: auto; }}
.recent-row {{
    height: 1;
    padding: 0 1;
    margin-bottom: 1;
}}
.recent-row:hover {{ background: {SELECTED_BAND}; }}
.recent-row.selected {{ background: {SELECTED_BAND}; }}
.recent-marker {{ width: 2; color: {FOREGROUND}; text-style: bold; }}
.recent-title {{ width: 1fr; color: {FOREGROUND}; }}
.recent-row.selected .recent-title {{ text-style: bold; }}
.recent-time {{ width: auto; color: {FAINT}; }}
#view-all {{
    color: {ORANGE};
    width: 100%;
    text-align: center;
    margin: 1 0 0 0;
    height: 1;
}}
#view-all:hover {{ text-style: bold; }}
#view-all.selected {{ background: {SELECTED_BAND}; text-style: bold; }}

/* Conversation selector (/list) -------------------------------------- */
#conversation-list {{
    background: transparent;
    border: none;
    height: 1fr;
    scrollbar-size: 0 0;
}}
#conversation-list > ConversationItem {{
    background: transparent;
    padding: 0 1;
    height: 2;
    layout: horizontal;
}}
#conversation-list > ConversationItem.--highlight {{
    background: {SELECTED_BAND};
}}
.row-marker {{ width: 2; color: {ORANGE}; text-style: bold; }}
.row-title {{ width: 1fr; color: {FOREGROUND}; }}
ConversationItem.--highlight .row-title {{ text-style: bold; }}
.row-time {{ width: auto; color: {FAINT}; }}

/* Chat: Claude-style (user band, AI plain, status colours) ------ */
#body-chat {{ padding: 1 0; }}
#transcript {{
    height: 1fr;
    scrollbar-size: 0 0;
    padding: 0;
}}
.msg-user {{
    background: {USER_BAND};
    padding: 0 1;
    margin-bottom: 1;
    height: auto;
}}
.msg-ai {{
    padding: 0 1;
    margin-bottom: 1;
    height: auto;
}}
.msg-body {{ color: {FOREGROUND}; }}
.msg-user .msg-body {{ text-style: bold; }}
.msg-ai .msg-body {{ color: #d8d8de; }}
.status-line {{ padding: 0 1; margin-bottom: 1; }}
.status-pink {{ color: {STATUS_PINK}; text-style: italic; }}
.status-warn {{ color: {WARN_AMBER}; }}
.status-ok {{ color: {OK_GREEN}; }}
.boot-warning {{ color: {WARN_AMBER}; margin-bottom: 1; }}
#loading-line {{ color: {ORANGE}; text-style: italic; padding: 0 1; }}
.sub-line {{ color: {MUTED}; padding: 0 1; margin-bottom: 1; }}
.thinking-spinner {{ color: {ORANGE}; text-style: italic; padding: 0 1; margin-bottom: 1; }}
.msg-markdown {{ background: transparent; padding: 0; margin: 0; }}
#command-menu {{ height: auto; padding: 0 1; }}
.menu-row {{ height: 1; padding: 0 1; }}
.menu-row.selected {{ background: {SELECTED_BAND}; }}

/* Bottom input + footer (chat screen; hints elsewhere) --------------- */
#input-row {{
    height: 3;
    align-vertical: middle;
    border-top: solid {INPUT_BORDER};
    border-bottom: solid {INPUT_BORDER};
}}
#prompt {{ width: 3; color: {ORANGE}; text-style: bold; }}
#user-input {{
    width: 1fr;
    background: transparent;
    border: none;
    padding: 0;
    color: {FOREGROUND};
}}
#user-input:focus {{ border: none; }}
#user-input.command-mode {{ color: {COMMAND_BLUE}; }}
#footer {{ height: 1; }}
#footer.selected {{ background: {SELECTED_BAND}; }}
#footer-left {{ width: 1fr; color: {MUTED}; text-style: italic; }}
#footer-left.status {{ color: {STATUS_PINK}; }}
#footer-left.commands {{ color: {COMMAND_BLUE}; }}
#footer-right {{
    width: auto;
    color: {COMMAND_BLUE};
    text-style: italic;
}}
#footer-right.model-limits {{ color: {FAINT}; }}
"""
