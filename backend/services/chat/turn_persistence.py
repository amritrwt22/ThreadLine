"""
backend/services/chat/turn_persistence.py

Contains database operations for persisting chat turns.

RESPONSIBILITIES

    - Create the user message for a new chat turn.
    - Update the conversation's activity timestamp.
    - Create the assistant placeholder for response generation.
    - Return the generated message IDs to the calling service.

TRANSACTION OWNERSHIP

    This module does not create database connections or manage transactions.

    A Psycopg connection is passed by the caller.

    The calling service (chat_service.py) owns the transaction boundary
    and must execute these operations inside T1.

    If any operation fails, an exception is raised so the caller can
    roll back the entire transaction.

T1 - INITIAL CHAT-TURN PERSISTENCE

    1. Insert the user message with completed status and its token count.
    2. Update the conversation's activity timestamp.
    3. Insert the empty assistant placeholder with streaming status.
    4. Return both generated message IDs.

DEPENDENCIES

    backend/db/repositories/message_repository.py
        create_message()
            Inserts user and assistant messages.

    backend/db/repositories/conversation_repository.py
        update_conversation_activity()
            Updates the conversation's activity timestamp.

DESIGN BOUNDARIES

    - Does not create conversations.
    - Does not acquire database connections.
    - Does not commit or roll back transactions.
    - Does not construct prompts or build conversation context.
    - Does not interact with Gemini.
    - Does not manage response generation or streaming.
    - Does not finalize assistant responses.

    Conversation creation and locking, when required, are coordinated
    by chat_service.py before calling this module.
"""

from psycopg import Connection

from backend.db.repositories.conversation_repository import (
    update_conversation_activity,
)
from backend.db.repositories.message_repository import create_message


# ---------------------------------------------------------------------------
# CREATE CHAT TURN MESSAGES
# ---------------------------------------------------------------------------

def create_chat_turn_messages(
    conn: Connection,
    conversation_id: int,
    user_content: str,
    user_token_count: int,
) -> dict[str, int]:
    """Create the user message and assistant placeholder for a chat turn.

    IN
        conn
            Connection, an open Psycopg connection.
            The caller owns the transaction.

        conversation_id
            int, ID of the active conversation receiving the new turn.

        user_content
            str, complete content of the user's message.

        user_token_count
            int, token count of the user message, calculated before
            this function is called.

    OUT
        dict[str, int] containing:

            user_message_id
                int, ID of the newly created user message.

            assistant_message_id
                int, ID of the newly created assistant placeholder.

    IMPORTANT
        - The user message is inserted with status="completed".
        - Its token_count is populated using the supplied token count.
        - The conversation activity timestamp is updated.
        - The assistant placeholder is inserted with:
              content = ""
              status = "streaming"
              token_count = None
        - Uses existing repository functions rather than executing SQL.
        - Does not manage the transaction.
        - Raises RuntimeError if any repository operation fails.
        - The caller must roll back the transaction when an exception
          propagates.

    TRANSACTION

        The caller executes this function inside T1:

            BEGIN

                Create completed user message.

                Update conversation activity.

                Create streaming assistant placeholder.

            COMMIT

        All three operations must succeed together.
    """

    # Insert the user's complete message with its previously calculated
    # token count. User messages are immediately marked as completed.
    user_message_id = create_message(
        conn=conn,
        conversation_id=conversation_id,
        role="user",
        content=user_content,
        status="completed",
        token_count=user_token_count,
    )

    # A None result means the conversation was unavailable or the
    # repository could not insert the message.
    if user_message_id is None:
        raise RuntimeError(
            f"Could not create user message for conversation {conversation_id}."
        )

    # Update conversation activity as part of the same transaction.
    # This ensures the user message and its activity timestamp are
    # committed or rolled back together.
    activity_updated = update_conversation_activity(
        conn=conn,
        conversation_id=conversation_id,
    )

    # Do not continue creating the assistant placeholder if the
    # conversation activity update did not succeed.
    if not activity_updated:
        raise RuntimeError(
            f"Could not update activity for conversation {conversation_id}."
        )

    # Create an empty assistant message to represent the response
    # currently being generated. Its token count is unknown at this stage.
    assistant_message_id = create_message(
        conn=conn,
        conversation_id=conversation_id,
        role="assistant",
        content="",
        status="streaming",
        token_count=None,
    )

    # A None result means the assistant placeholder could not be inserted.
    # Raising an exception allows the caller to roll back the user message
    # and activity update as part of T1.
    if assistant_message_id is None:
        raise RuntimeError(
            f"Could not create assistant placeholder for conversation "
            f"{conversation_id}."
        )

    # Return both generated IDs so chat_service.py can associate the
    # background generation task with the persisted messages.
    return {
        "user_message_id": user_message_id,
        "assistant_message_id": assistant_message_id,
    }