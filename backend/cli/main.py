"""
backend/cli/main.py — Terminal interface for Threadline.

This module provides the interactive command-line interface for the Threadline
application. It serves as an adapter that consumes the backend services,
providing a stateful loop for chat orchestration.

RESPONSIBILITIES

    1. Initialize the application's resources (database pool, Gemini client).
    2. Provide a main menu loop for listing, creating, and opening conversations.
    3. Manage the active chat session (the "Shell" loop).
    4. Handle terminal-specific interaction (e.g., streaming chunks).
    5. Ensure graceful resource cleanup on shutdown.

LIFECYCLE

    When launched:
        - The CLI initializes the connection pool and Gemini client using 
          the application's configuration.
        - The user is presented with the Main Menu.

    While running:
        - The CLI maintains a loop for user input and command dispatching.
        - Errors are caught and reported without crashing the application.

    When exiting:
        - The connection pool and Gemini client are explicitly closed.

PUBLIC FUNCTIONS

    main()
        Entry point that bootstraps the CLI and runs the interactive loop.

    interactive_loop()
        The core command-processing loop.
"""

import asyncio
import logging
import sys

from backend.core.config import get_settings
from backend.db.database import create_pool, open_pool, close_pool
from backend.llm.gemini_langchain_client import GeminiLangChainClient
from backend.cli.commands import handle_list_conversations, handle_new_conversation

# Setup basic logging to stderr so it doesn't interfere with the chat interface
logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
logger = logging.getLogger(__name__)


async def interactive_loop(pool, llm):
    """
    Run the interactive CLI session.

    IN
        pool
            ConnectionPool, initialized database connection pool.
        llm
            GeminiLangChainClient, initialized LLM client.

    OUT
        None.

    IMPORTANT
        - This is the main blocking loop of the CLI.
        - All system commands (e.g., /list, /quit) are handled here.
        - Chat-turn workflows are dispatched to service-layer functions.
    """
    print("Welcome to ThreadLine CLI!")
    print("Commands: /list, /new, /quit")

    while True:
        try:
            cmd = input("> ").strip()

            if cmd == "/quit":
                print("Exiting...")
                break
            
            elif cmd == "/list":
                handle_list_conversations(pool)
            
            elif cmd == "/new":
                handle_new_conversation(pool)
            
            elif cmd.startswith("/"):
                print(f"Unknown command: {cmd}")
            
            else:
                print("Please use a command or /quit to exit.")

        except (KeyboardInterrupt, EOFError):
            print("\nUse /quit to exit.")
            continue


async def main():
    """
    Bootstrap the CLI application.
    
    This function acts as the bridge between the Event Loop and our app logic.
    Everything here runs within the infrastructure provided by asyncio.
    """
    # Initialize resources.
    settings = get_settings()
    pool = create_pool(settings)
    open_pool(pool)
    
    gemini_client = GeminiLangChainClient(settings)

    try:
        # We start our user-flow loop here.
        await interactive_loop(pool, gemini_client)
    finally:
        # The 'finally' block ensures cleanup runs even if the app crashes.
        await gemini_client.aclose()
        close_pool(pool)


if __name__ == "__main__":
    try:
        # THIS IS THE STARTUP COMMAND: 
        # It creates the 'Event Loop' (The Manager) which manages the 
        # execution of all 'async' functions defined above.
        asyncio.run(main())
    except KeyboardInterrupt:
        # Graceful exit if the user presses Ctrl+C at the root level.
        sys.exit(0)
