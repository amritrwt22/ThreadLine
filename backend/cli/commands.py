"""
backend/cli/commands.py — CLI command handlers.

This module contains the logic for system commands used by the Threadline CLI.
Each function corresponds to a command (e.g., /list, /new) and abstracts
interaction logic from the main loop.

RESPONSIBILITIES
    - handle_list_conversations()
        List existing conversations and provide an interactive selection menu.
    - handle_new_conversation()
        Prompt for a title and create a new conversation in the database.

TRANSACTION OWNERSHIP
    - These handlers acquire their own connection from the pool.
    - They do not own long-lived transactions, but individual repository calls
      may be wrapped in transactions if they perform multiple steps.

IMPORTANT
    - Follow the project's documentation standards: IN, OUT, IMPORTANT, FLOW.
    - Keep UI interaction (questionary) separated from data fetching (repository).
    - All command handlers are defined as `async def` and use `await` with 
      asynchronous UI methods (`ask_async`). This ensures they cooperate 
      with the main Event Loop without blocking or triggering runtime crashes.
"""

import questionary
from psycopg_pool import ConnectionPool
from backend.db.repositories.conversation_repository import list_conversations, create_conversation


# WHY ASYNC: This handler is defined as 'async' and uses 'await' to cooperate 
# with the main Event Loop. If this were synchronous, waiting for the user 
# to select from the menu would "freeze the world"—blocking the entire application 
# thread and preventing any concurrent background tasks (like streaming AI responses) from running.
async def handle_list_conversations(pool: ConnectionPool) -> str | None:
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
        - Defined as `async def` so it can yield control back to the Event Loop 
          while waiting for user input, preventing thread blocking.
    
    FLOW
        1. Fetch active conversations from the database.
        2. Format each conversation as 'Title (ID: <id>)'.
        3. Display the interactive selection menu using 'ask_async()'.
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
    
    # WHY ASYNC/AWAIT HERE:
    # 'await' pauses this function while waiting for arrow keys/Enter.
    # It yields control back to the Event Loop so the application remains 
    # responsive and healthy instead of locking up.
    choice = await questionary.select(
        "Select a conversation:",
        choices=choices
    ).ask_async()

    if choice:
        # Extract ID from the choice string, e.g., "Title (ID: 123)"
        conversation_id = choice.split("(ID: ")[-1].replace(")", "")
        print(f"Selected conversation ID: {conversation_id}")
        return conversation_id
    
    return None

# WHY ASYNC: This handler is defined as 'async' and uses 'await' to cooperate 
# with the main Event Loop. If this were synchronous, waiting for user input 
# would "freeze the world"—blocking the entire application thread and preventing 
# any concurrent background tasks (like streaming AI responses) from running.
async def handle_new_conversation(pool: ConnectionPool) -> str | None:
    """
    Create a new conversation and return its ID.

    IN
        pool
            ConnectionPool, initialized database connection pool.

    OUT
        str | None
            The ID of the newly created conversation as a string, or None if cancelled.

    IMPORTANT
        - Prompts the user for a conversation title.
        - Uses create_conversation to persist in the database.
        - Uses `ask_async()` with `await` to stay non-blocking inside the Event Loop.
    
    FLOW
        1. Ask user for a title (or default) using asynchronous text prompt.
        2. Persist the new conversation to the DB.
        3. Return the new ID.
    """
    # The function execution STOPS here until the user types the title and hits Enter.
    # Because of 'await ask_async()', the Event Loop uses this idle time to 
    # keep the application responsive and healthy.
    title = await questionary.text("Enter conversation title:", default="New Conversation").ask_async()
    
    if title:
        with pool.connection() as conn:
            with conn.transaction():
                conversation = create_conversation(conn, title=title)
        
        conversation_id = str(conversation["id"])
        print(f"Created conversation '{title}' with ID: {conversation_id}")
        return conversation_id
    
    return None
