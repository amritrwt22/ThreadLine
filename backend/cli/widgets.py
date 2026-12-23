"""
backend/cli/widgets.py — Custom TUI Widgets.

This module defines modular, reusable UI components for the ThreadLine CLI.
By encapsulating widget logic here (rendering, visual feedback, event handling),
we ensure that the main application (app.py) stays focused on orchestration
rather than implementation details.

RESPONSIBILITIES
    - ConversationItem: A row component for the conversation selector list.
    - CommandInput: An enhanced text input that provides visual feedback 
      when the user is in 'Command Mode'.

ARCHITECTURAL BOUNDARY
    - UI-specific: Heavily relies on Textual widgets.
    - Style-Driven: Imports design constants from `styles.py` to ensure 
      the TUI remains consistent with the Aizen-Zen aesthetic.
"""

from textual.app import ComposeResult
from textual.widgets import ListItem, Label, Input
from backend.cli.styles import AIZEN_PURPLE, MINT

class ConversationItem(ListItem):
    """
    A specialized list item used in the conversation selector view.
    
    This widget encapsulates the conversation data (ID and Title) within 
    the UI component itself. It uses semantic colors from styles.py.
    """

    def __init__(self, conversation_id: int, title: str):
        super().__init__()
        self.conversation_id = conversation_id
        self.title = title

    def compose(self) -> ComposeResult:
        # We use the MINT color for the ID to keep it distinct but sleek
        yield Label(f"{self.title} [{MINT}](ID: {self.conversation_id})[/]")


class CommandInput(Input):
    """
    An enhanced Input widget for command and chat entry.
    
    This widget automatically detects 'Command Mode' (input starting with '/')
    and updates the UI border dynamically. 
    """

    def on_input_changed(self, event: Input.Changed) -> None:
        """
        Triggered on every keystroke. 
        """
        if event.value.startswith("/"):
            # Command Mode: Purple border (valid command)
            # You could add logic here to check if the command exists 
            # and switch to PINK if it's invalid.
            self.styles.border = ("thick", AIZEN_PURPLE)
        else:
            # Chat Mode: Reset
            self.styles.border = ("none", "transparent")

