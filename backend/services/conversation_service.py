"""
backend/services/conversation_service.py

Application service for managing conversations.

Coordinates standalone conversation-management operations using the
conversation repository.

RESPONSIBILITIES

    - Create new conversations.
    - Retrieve an existing active conversation.
    - List active conversations with pagination.
    - Rename an active conversation.
    - Soft-delete an active conversation.
    - Manage database connections and transaction boundaries.

This service does not:
    - Execute SQL directly.
    - Handle HTTP requests or responses.
    - Generate conversation titles using an LLM.
    - Retrieve or manage messages.
    - Manage conversation activity during chat operations.
    - Perform conversation summarization.

CONNECTION MANAGEMENT

    Every public function receives the application's connection pool.

    The service borrows a connection when it needs database access and
    returns it to the pool when the operation finishes.

    Repositories receive the borrowed connection and execute SQL.
    They never create or manage database connections.

TRANSACTION OWNERSHIP

    Write operations explicitly manage their transaction using
    conn.transaction().

    T1  create a conversation
        create_conversation

    T2  rename a conversation
        update_conversation_title

    T3  delete a conversation
        delete_conversation

    Read operations execute their queries without an explicit transaction.

    If a database operation fails, the transaction is rolled back and
    the exception propagates to the caller.

CHAT WORKFLOW

    chat_service.py owns the orchestration of a complete chat turn.

    When creating a conversation and its first user message together,
    chat_service.py must use one connection and one transaction.

    It coordinates the conversation and message repositories directly
    in that transaction rather than calling this service's
    create_conversation(), which owns an independent transaction.

RETURN VALUES

    create_conversation
        dict[str, Any]
        Newly created conversation details.

    get_conversation
        dict[str, Any] | None
        Conversation details, or None if unavailable.

    list_conversations
        list[dict[str, Any]]
        Active conversations, possibly an empty list.

    rename_conversation
        dict[str, Any] | None
        Updated conversation details, or None if unavailable.

    delete_conversation
        bool
        True if deleted, False if no active conversation was found.
"""

from typing import Any

from psycopg_pool import ConnectionPool

from backend.db.repositories import conversation_repository


# ---------------------------------------------------------------------------
# CREATE CONVERSATION
# ---------------------------------------------------------------------------

def create_conversation(
    pool: ConnectionPool,
    title: str = "New Conversation",
) -> dict[str, Any]:
    """Create a new conversation.

    Opens a database connection, creates the conversation inside a
    transaction, and returns its generated details.
    """

    # Borrow a connection from the pool.
    with pool.connection() as conn:

        # Commit the creation if successful; otherwise roll it back.
        with conn.transaction():
            return conversation_repository.create_conversation(
                conn,
                title,
            )


# ---------------------------------------------------------------------------
# GET CONVERSATION
# ---------------------------------------------------------------------------

def get_conversation(
    pool: ConnectionPool,
    conversation_id: int,
) -> dict[str, Any] | None:
    """Retrieve an active conversation by its ID.

    Returns None if the conversation does not exist or has been deleted.
    """

    # Borrow a connection for the read operation.
    with pool.connection() as conn:
        return conversation_repository.get_conversation(
            conn,
            conversation_id,
        )


# ---------------------------------------------------------------------------
# LIST CONVERSATIONS
# ---------------------------------------------------------------------------

def list_conversations(
    pool: ConnectionPool,
    limit: int = 50,
    offset: int = 0,
) -> list[dict[str, Any]]:
    """Retrieve active conversations with pagination.

    Conversations are ordered by their most recent activity.
    Returns an empty list if no conversations match.
    """

    # Borrow a connection for the read operation.
    with pool.connection() as conn:
        return conversation_repository.list_conversations(
            conn,
            limit,
            offset,
        )


# ---------------------------------------------------------------------------
# RENAME CONVERSATION
# ---------------------------------------------------------------------------

def rename_conversation(
    pool: ConnectionPool,
    conversation_id: int,
    title: str,
) -> dict[str, Any] | None:
    """Update the title of an active conversation.

    Returns the updated conversation, or None if it does not exist
    or has been deleted.
    """

    # Borrow a connection from the pool.
    with pool.connection() as conn:

        # Commit the title update if successful; otherwise roll it back.
        with conn.transaction():
            return conversation_repository.update_conversation_title(
                conn,
                conversation_id,
                title,
            )


# ---------------------------------------------------------------------------
# DELETE CONVERSATION
# ---------------------------------------------------------------------------

def delete_conversation(
    pool: ConnectionPool,
    conversation_id: int,
) -> bool:
    """Soft-delete an active conversation.

    Returns True if the conversation was deleted, or False if it
    does not exist or has already been deleted.
    """

    # Borrow a connection from the pool.
    with pool.connection() as conn:

        # Commit the deletion if successful; otherwise roll it back.
        with conn.transaction():
            return conversation_repository.delete_conversation(
                conn,
                conversation_id,
            )