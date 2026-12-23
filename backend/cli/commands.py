"""
backend/cli/commands.py — CLI command handlers.

This module contains the logic for system commands used by the Threadline CLI.
Each function corresponds to a command (e.g., /list, /new) and abstracts
interaction logic from the main loop.

RESPONSIBILITIES
    - handle_list_conversations()
        List existing conversations and provide an interactive selection menu.

TRANSACTION OWNERSHIP
    - These handlers acquire their own connection from the pool.
    - They do not own long-lived transactions, but individual repository calls
      may be wrapped in transactions if they perform multiple steps.

IMPORTANT
    - Follow the project's documentation standards: IN, OUT, IMPORTANT, FLOW.
    - Keep UI interaction (questionary) separated from data fetching (repository).
"""

import questionary
from psycopg_pool import ConnectionPool
from backend.db.repositories.conversation_repository import list_conversations

def handle_list_conversations(pool: ConnectionPool) -> str | None:
    """
    List conversations and provide an interactive selection menu.

    IN
        pool
            ConnectionPool, initialized database connection pool.

    OUT
        str | None
            The ID of the selected conversation as a string, or None if 
            the user cancelled the selection.

    IMPORTANT
        - Fetches only the 10 most recent conversations to keep the UI fast.
        - The interactive menu is built using 'questionary'.
        - Parses the conversation ID from the formatted choice string.
    
    FLOW
        1. Fetch active conversations from the database.
        2. Format each conversation as 'Title (ID: <id>)'.
        3. Display the interactive selection menu.
        4. Return the ID of the selected conversation.
    """
    with pool.connection() as conn:
        conversations = list_conversations(conn, limit=10)
    
    if not conversations:
        print("No conversations found.")
        return None

    # Create choices for questionary
    choices = [
        f"{c['title']} (ID: {c['id']})" for c in conversations
    ]
    
    choice = questionary.select(
        "Select a conversation:",
        choices=choices
    ).ask()

    if choice:
        # Extract ID from the choice string, e.g., "Title (ID: 123)"
        conversation_id = choice.split("(ID: ")[-1].replace(")", "")
        print(f"Selected conversation ID: {conversation_id}")
        return conversation_id
    
    return None
