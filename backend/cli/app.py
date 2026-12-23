"""
backend/cli/app.py — ThreadLine TUI Application.

This module is the "Traffic Controller" of the ThreadLine CLI. It manages
the full-screen layout, state (chat vs. list view), and delegates all business 
logic and data operations to the `commands.py` controller.

RESPONSIBILITIES
    - Composes the TUI layout (Header, Chat/List containers, Input).
    - Manages state: switching between Chat Mode and List Mode.
    - Routes user input to `commands.py`.
    - Updates UI widgets (RichLog, ListView) based on command results.

COORDINATION
    - styles.py: Provides APP_CSS and semantic color palette.
    - widgets.py: Provides the customized CommandInput and ConversationItem.
    - commands.py: Handles database interactions and data-fetching.
"""

from textual.app import App, ComposeResult
from textual.widgets import Header, Footer, RichLog, ListView
from textual.containers import Container
from textual.binding import Binding

from backend.core.config import get_settings
from backend.db.database import create_pool, open_pool, close_pool
from backend.llm.gemini_langchain_client import GeminiLangChainClient

# Import project modules: Styles, UI Widgets, and Logic Controllers
from backend.cli.styles import APP_CSS, CLI_THEME
from backend.cli.widgets import CommandInput, ConversationItem
from backend.cli.commands import (
    cmd_list_conversations,
    cmd_create_conversation,
    cmd_fetch_history,
)

class ThreadLineApp(App):
    """
    Main application controller for ThreadLine.
    Acts as an event-driven orchestrator for the terminal interface.
    """

    # Apply the CSS defined in styles.py for centralized management
    CSS = APP_CSS
    
    # Global key bindings accessible from anywhere in the app
    BINDINGS = [
        Binding("ctrl+c,ctrl+q", "quit", "Quit", show=True),
    ]

    def __init__(self):
        super().__init__()
        self.settings = get_settings()
        self.pool = create_pool(self.settings)
        self.llm = None
        
        # State: Track the currently active session
        self.current_conversation_id = None
        self.current_conversation_name = "Main Menu"

    def on_mount(self) -> None:
        """Initialize resources when the app starts."""
        open_pool(self.pool)
        self.llm = GeminiLangChainClient(self.settings)
        self.console.push_theme(CLI_THEME)
        
        # Display welcome message in the RichLog
        log = self.query_one("#chat-log", RichLog)
        log.write("[accent]Welcome to ThreadLine CLI![/]")
        log.write("Type [warn]/list[/] to view chats, [warn]/new[/] to create a chat, or /quit to exit.")

    def on_unmount(self) -> None:
        """Clean up database resources when the app exits."""
        close_pool(self.pool)

    def compose(self) -> ComposeResult:
        """Define the layout tree (the structure of the UI)."""
        yield Header(show_clock=True)
        
        # We split the screen into two main containers that we toggle via CSS
        # #chat-container holds the chat log.
        with Container(id="chat-container"):
            yield RichLog(id="chat-log", markup=True, wrap=True)
            
        # #list-container holds our ListView for browsing threads.
        with Container(id="list-container"):
            yield ListView(id="conversation-list")
            
        # Pinned input at the bottom. No Footer() here, so nothing below this.
        yield Container(
            CommandInput(placeholder="Type message or command (/list, /new, /quit)...", id="user-input"),
            id="input-container"
        )


    # --- View Switching Logic ---

    def show_chat_view(self):
        """Switch visibility to the chat log."""
        self.query_one("#chat-container").styles.display = "block"
        self.query_one("#list-container").styles.display = "none"

    def show_list_view(self, items):
        """Switch visibility to the conversation list and populate it."""
        self.query_one("#chat-container").styles.display = "none"
        self.query_one("#list-container").styles.display = "block"
        
        list_view = self.query_one("#conversation-list", ListView)
        list_view.clear()
        for item in items:
            # Populating our custom widget defined in widgets.py
            list_view.append(ConversationItem(item["id"], item["title"]))

    # --- Command Routing (The Traffic Controller) ---

    async def on_input_submitted(self, event: CommandInput.Submitted) -> None:
        """Route input to the appropriate command or chat handler."""
        val = event.value.strip()
        event.input.value = "" # Reset input box
        
        if not val:
            return

        if val.startswith("/"):
            await self.handle_command(val)
        else:
            await self.handle_chat_message(val)

    async def handle_command(self, cmd: str):
        """Dispatch slash-commands to commands.py."""
        log = self.query_one("#chat-log", RichLog)

        if cmd == "/quit":
            self.exit()
            
        elif cmd == "/list":
            msg, convs = cmd_list_conversations(self.pool)
            if not convs:
                log.write(f"[err]{msg}[/]")
            else:
                self.show_list_view(convs)
                
        elif cmd.startswith("/new"):
            # Extract title if provided, otherwise default
            title = cmd.replace("/new", "").strip() or "New Chat"
            msg, conv = cmd_create_conversation(self.pool, title=title)
            self.current_conversation_id = conv["id"]
            self.current_conversation_name = conv["title"]
            log.write(f"[ok]{msg}[/]")
            self.show_chat_view()
            
        else:
            log.write(f"[err]Unknown command: {cmd}[/]")

    async def handle_chat_message(self, msg: str):
        """Route chat messages to the service layer (Future integration)."""
        log = self.query_one("#chat-log", RichLog)
        
        if self.current_conversation_id is None:
            log.write("[warn]Please select a conversation first (/list or /new).[/]")
        else:
            log.write(f"[dim]You:[/dim] {msg}")
            # Placeholder for future chat_service.start_chat_turn integration
            log.write(f"[dim]AI (Stub): Processing message for ID {self.current_conversation_id}...[/]")

    def on_list_view_selected(self, event: ListView.Selected):
        """Handle selection in the list view when user presses Enter."""
        item = event.item
        # Update state
        self.current_conversation_id = item.conversation_id
        self.current_conversation_name = item.title
        
        # Load history via command controller
        history = cmd_fetch_history(self.pool, self.current_conversation_id)
        
        # Switch back to chat view
        self.show_chat_view()
        log = self.query_one("#chat-log", RichLog)
        log.clear()
        log.write(f"[ok]Switched to '{self.current_conversation_name}'[/]")
        
        # Populate history
        for msg in history:
            role = "You" if msg["role"] == "user" else "AI"
            log.write(f"[dim]{role}:[/dim] {msg['content']}")

if __name__ == "__main__":
    app = ThreadLineApp()
    app.run()
