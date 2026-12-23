"""
backend/cli/styles.py — Centralized 'Aizen-Zen' CLI Design System.

This module defines the core visual language of the ThreadLine CLI.
By centralizing the theme here, we ensure that the TUI remains 
visually consistent across widgets, logs, and interactive states.

DESIGN PHILOSOPHY:
    - Backgrounds: Deep, charcoal surfaces (Canvas/Surface).
    - Accents: Sharp Aizen-Purple for interactivity.
    - Semantic States:
        - Mint (#00E676) for success/confirmations.
        - Pink (#FF6B9D) for errors and system failures.
        - Yellow (#F7DC6F) for highlights and attention.
        - Dim (#757575) for boilerplate and timestamps.

USAGE:
    - Import APP_CSS for Textual styling in app.py.
    - Import CLI_THEME to initialize the Rich Console/Log theme.
"""

from rich.theme import Theme
from rich.style import Style

# -----------------------------------------------------------------------------
# PALETTE (Aizen-Zen)
# -----------------------------------------------------------------------------
CANVAS = "#1c1c1c"      # Softer Grey
SURFACE = "#252525"     # Dark Grey
AIZEN_PURPLE = "#9B30FF"
MINT = "#00E676"
PINK = "#FF6B9D"
YELLOW = "#F7DC6F"
DIM = "#757575"
WHITE = "#FFFFFF"

# -----------------------------------------------------------------------------
# RICH THEME (Semantic Markup)
# -----------------------------------------------------------------------------
CLI_THEME = Theme({
    "ok": Style(color=MINT, bold=True),
    "err": Style(color=PINK, bold=True),
    "warn": Style(color=YELLOW, bold=True),
    "model_err": Style(color=PINK, bold=True, italic=True),
    "dim": Style(color=DIM),
    "accent": Style(color=AIZEN_PURPLE, bold=True),
})

# -----------------------------------------------------------------------------
# TEXTUAL CSS
# -----------------------------------------------------------------------------
APP_CSS = f"""
    Screen {{ background: {CANVAS}; }}
    
    #chat-container {{ height: 1fr; }}
    #list-container {{ height: 1fr; display: none; }}
    
    /* Chat Log */
    #chat-log {{
        background: {SURFACE};
        border: none;
        height: 1fr;
        margin: 1;
        padding: 1;
    }}
    
    /* Input Container Enclosed */
    #input-container {{
        dock: bottom;
        height: 3;
        background: {SURFACE};
        border-top: solid {AIZEN_PURPLE};
        border-bottom: solid {AIZEN_PURPLE};
        margin: 0 1 0 1;
        margin: 0 1 3 1;
        padding: 0 1;
    }}
    
    ListView {{ background: {SURFACE}; margin: 1; }}
    ListItem {{ padding: 1; }}
    ListItem:focus {{ background: {AIZEN_PURPLE}; color: {WHITE}; }}
"""

