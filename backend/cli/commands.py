"""
backend/cli/commands.py — CLI Command Controllers and Data Providers.

This module acts as the centralized controller layer for the ThreadLine CLI.
It bridges the gap between the TUI (app.py) and the database persistence layer
(repositories).

RESPONSIBILITIES
    - cmd_list_conversations(): Fetch recent active conversations from the DB.
    - cmd_create_conversation(): Atomically create new chat threads.
    - cmd_select_conversation(): Validate and retrieve specific thread metadata.
    - cmd_fetch_history(): Fetch message history for a chosen thread.

ARCHITECTURAL BOUNDARY
    - UI-Agnostic: This file contains NO Textual, Rich, or UI code. It is 
      strictly a data provider.
    - Transaction Ownership: Acquires database connections from the pool 
      and manages transaction boundaries for all write operations.
"""

from typing import Any
from psycopg_pool import ConnectionPool
from backend.db.repositories.conversation_repository import (
    list_conversations,
    create_conversation,
    get_conversation,
)
from backend.db.repositories.message_repository import get_conversation_messages


def cmd_list_conversations(pool: ConnectionPool) -> tuple[str, list[dict]]:
    """
    Retrieve the 10 most recent active conversations.

    IN
        pool: Initialized database connection pool.

    OUT
        tuple[str, list[dict]]:
            - A summary status message for the UI.
            - A list of dictionary records containing conversation metadata.
    
    STEPS
        1. Acquire a short-lived connection from the pool.
        2. Call list_conversations repository method with limit=10.
        3. If no conversations exist, return a descriptive error message.
    """
    with pool.connection() as conn:
        conversations = list_conversations(conn, limit=10)
    
    if not conversations:
        return "No conversations found. Use /new to start one.", []
    
    return "Recent Conversations retrieved successfully.", conversations


def cmd_create_conversation(pool: ConnectionPool, title: str = "New Conversation") -> tuple[str, dict]:
    """
    Persist a new conversation thread to the database.

    IN
        pool: Initialized database connection pool.
        title: The desired title for the conversation.

    OUT
        tuple[str, dict]:
            - A success message including the new ID.
            - The newly created conversation dictionary.

    TRANSACTION BOUNDARY
        - Wrapped in conn.transaction() to ensure the insert operation 
          is atomic and persistent.
    """
    with pool.connection() as conn:
        with conn.transaction():
            conv = create_conversation(conn, title=title)
            
    return f"Created & Joined chat '{conv['title']}' (ID: {conv['id']})", conv


def cmd_select_conversation(pool: ConnectionPool, conversation_id: int) -> tuple[str, dict | None]:
    """
    Verify the existence of a conversation by ID for UI selection.

    IN
        pool: Initialized database connection pool.
        conversation_id: The ID of the conversation to switch to.

    OUT
        tuple[str, dict | None]:
            - A status message confirming success or failure.
            - The conversation metadata dictionary if found, otherwise None.
    """
    with pool.connection() as conn:
        conv = get_conversation(conn, conversation_id)
        
    if not conv:
        return f"Conversation ID {conversation_id} not found or inactive.", None
        
    return f"Successfully switched to chat '{conv['title']}' (ID: {conv['id']})", conv


def cmd_fetch_history(pool: ConnectionPool, conversation_id: int, limit: int = 20) -> list[dict]:
    """
    Load message history for a given conversation.

    IN
        pool: Initialized database connection pool.
        conversation_id: The ID of the conversation to load.
        limit: Number of messages to retrieve (defaults to 20).

    OUT
        list[dict]: A list of message records (role, content, etc.) in 
                    chronological order.
    """
    with pool.connection() as conn:
        # Retrieve the most recent N messages
        return get_conversation_messages(conn, conversation_id, limit=limit)
