"""
backend/cli/styles.py — Design system for the ThreadLine terminal UI.

PURPOSE
    This module is the single source of truth for how the CLI looks.
    Every colour, the Rich markup theme and the complete Textual CSS
    live here, so app.py and widgets.py contain layout and behaviour
    only — never hard-coded colours.

THE LOOK (from the approved mockup)
    - Near-black background inside a thin, rounded grey frame.
    - Neon pink for the ThreadLine name, prompts, labels and the
      selected conversation row (dark-pink band behind it).
    - Cyan only for the cat logo's eyes.
    - Muted grey for secondary text: path, model, timestamps, hints.
    - A dashed rule above and below the input line, with a muted
      italic hint line under it that changes per screen.

RESPONSIBILITIES
    - Palette constants (PINK, CYAN, MUTED, ...).
    - CLI_THEME: Rich semantic styles ("accent", "dim", "err", ...)
      used when writing styled text into the RichLog transcript.
    - APP_CSS: the Textual stylesheet applied by ThreadLineApp.

RELATION TO OTHER FILES
    - backend/cli/widgets.py imports palette constants for the header
      logo and conversation rows.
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
# Neutral dark grey background instead of near-black. Pink carries
# every interactive accent, grey is kept for text the eye should skip
# over (path, model name, timestamps, footer hints).

BACKGROUND = "#1e1e1e"    # Outside the frame.
SURFACE = "#252525"       # Inside the frame, slightly lighter.
FRAME_BORDER = "#3f3f3f"  # Thin rounded border around everything.
HAIRLINE = "#333333"      # Faint rule under the header.
DASHED_RULE = "#555555"   # Dashed rules around the input line.

PINK = "#ff5c8a"          # Brand / interactive accent.
PINK_BAND = "#331423"     # Dark-pink background of the selected row.
PINK_DARK = "#6e1f3f"     # Inner-ear fill of the pixel cat.
CYAN = "#4de3ff"          # Cat logo eyes only.
FOREGROUND = "#ececf1"    # Primary text.
MUTED = "#a3a3a3"         # Secondary text.
FAINT = "#737373"         # Separators ("|") in the header.

# -----------------------------------------------------------------------------
# RICH THEME (semantic styles for transcript text)
# -----------------------------------------------------------------------------
# app.py writes Rich Text objects using these style names into the
# RichLog, so transcript colours stay in sync with the CSS below.

CLI_THEME = Theme(
    {
        "accent": Style(color=PINK, bold=True),
        "dim": Style(color=MUTED),
        "err": Style(color=PINK, bold=True),
        "ok": Style(color=PINK, bold=True),
        "warn": Style(color=PINK, bold=True),
    }
)

# -----------------------------------------------------------------------------
# TEXTUAL CSS
# -----------------------------------------------------------------------------
# One stylesheet for the whole app. Selector names match the widget
# ids/classes created in app.py and widgets.py:
#
#   #frame             outer bordered container
#   #header            logo + name + path + model row
#   .body              one screen's content area (welcome/list/new/chat)
#   .hidden            display:none toggle used to swap screens
#   #conversation-list selector list; ConversationItem rows (.row-*)
#   #chat-log          RichLog transcript
#   #input-row         dashed input area (#prompt + #user-input)
#   #footer            per-screen hint line / status messages

APP_CSS = f"""
Screen {{
    background: {BACKGROUND};
    padding: 1;
}}

#frame {{
    background: {SURFACE};
    border: round {FRAME_BORDER};
    padding: 0 2;
    height: 1fr;
}}

/* Header ------------------------------------------------------------ */
#header {{
    height: 3;
    align-vertical: middle;
    border-bottom: solid {HAIRLINE};
}}
#logo {{ width: 9; height: 2; }}
#app-name {{ width: auto; color: {PINK}; text-style: bold; }}
.header-sep {{ width: auto; color: {FAINT}; }}
#header-path {{ width: 1fr; color: {MUTED}; }}
#header-model {{ width: auto; color: {MUTED}; }}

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
    height: 1;
    layout: horizontal;
}}
#conversation-list > ConversationItem.--highlight {{
    background: {PINK_BAND};
}}
.row-marker {{ width: 2; color: {PINK}; text-style: bold; }}
.row-title {{ width: 1fr; color: {FOREGROUND}; }}
.row-time {{ width: auto; color: {MUTED}; }}
ConversationItem.--highlight .row-title {{ color: {PINK}; }}
ConversationItem.--highlight .row-time {{ color: {PINK}; }}

/* Chat transcript ------------------------------------------------------ */
#chat-log {{
    background: transparent;
    border: none;
    height: 1fr;
    padding: 0;
    scrollbar-size: 0 0;
}}

/* Input row + footer --------------------------------------------------- */
#input-row {{
    height: 3;
    align-vertical: middle;
    border-top: dashed {DASHED_RULE};
    border-bottom: dashed {DASHED_RULE};
}}
#prompt {{ width: 2; color: {PINK}; text-style: bold; }}
#user-input {{
    width: 1fr;
    background: transparent;
    border: none;
    padding: 0;
    color: {FOREGROUND};
}}
#user-input:focus {{ border: none; }}
#user-input.command-mode {{ color: {PINK}; }}
#footer {{
    height: 1;
    color: {MUTED};
    text-style: italic;
}}
#footer.status {{ color: {PINK}; }}
"""
