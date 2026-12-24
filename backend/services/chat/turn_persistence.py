
"""
backend/services/chat/turn_persistence.py

Contains database operations for persisting chat turns.

RESPONSIBILITIES

    - Create the completed user message for a new chat turn.
    - Create the streaming assistant placeholder for the same turn.
    - Advance the conversation's latest_turn_id.
    - Update the conversation's activity timestamp.
    - Finalize a successfully generated assistant response.
    - Record successful chat LLM usage metadata.
    - Increment the conversation's unsummarized token counter.
    - Return generated identifiers and updated counter values.

TRANSACTION OWNERSHIP

    This module does not create database connections or manage transactions.

    A Psycopg connection is passed by the caller.

    The calling service (chat_service.py) owns the transaction boundary.

    Repository functions execute SQL using the supplied connection.
    If an operation fails, an exception is raised so the caller can
    roll back the entire transaction.

T1 - INITIAL CHAT-TURN PERSISTENCE

    Before calling this module, chat_service.py:

        1. Locks the active conversation row.
        2. Validates expected_previous_turn_id against latest_turn_id.
        3. Checks that no assistant generation is already active.

    This module then:

        1. Inserts the completed user message.
        2. Inserts the streaming assistant placeholder using the same turn_id.
        3. Advances the conversation's latest_turn_id.
        4. Updates the conversation's activity timestamp.
        5. Returns both message IDs and the shared turn ID.

    All operations happen inside the caller's T1 transaction.

T2 - SUCCESSFUL CHAT-TURN PERSISTENCE

    The calling service invokes persist_completed_chat_turn() after
    Gemini generation succeeds.

    This module then:

        1. Finalizes the assistant message with its complete content,
           resolved token count and completed status.
        2. Records the successful chat LLM invocation and any
           provider-reported token usage.
        3. Increments unsummarized_token_count by the user and
           assistant message token counts.
        4. Returns the updated unsummarized token count.

    All operations happen inside the caller's T2 transaction.

    If any required operation fails, an exception is raised so the
    caller rolls back the entire transaction.

TOKEN ACCOUNTING

    Message token counts:
        Store the resolved token counts used for Threadline's
        conversation context and summarization management.

    LLM call token usage:
        Store only usage values actually reported by the provider.
        Missing provider values remain NULL.

    The provider-reported total_tokens value is stored independently.
    It is not calculated from input_tokens and output_tokens.

DEPENDENCIES

    backend/db/repositories/message_repository.py
        create_message()
            Inserts one message and returns its generated message ID
            and turn ID.

        finalize_assistant_message()
            Atomically saves the assistant response, token count
            and terminal status.

    backend/db/repositories/conversation_repository.py
        update_latest_turn_id()
            Advances the conversation's latest accepted turn ID.

        update_conversation_activity()
            Updates the conversation's activity timestamp.

        increment_unsummarized_token_count()
            Atomically increments the cached token count and returns
            the updated value.

    backend/db/repositories/llm_call_repository.py
        create_llm_call()
            Records the successful LLM invocation and provider usage.

DESIGN BOUNDARIES

    - Does not create database connections.
    - Does not acquire or release connections from the pool.
    - Does not commit or roll back transactions.
    - Does not lock conversations or validate stale submissions.
    - Does not check whether another assistant generation is active.
    - Does not construct prompts or build conversation context.
    - Does not interact with Gemini.
    - Does not calculate token counts.
    - Does not manage response generation or streaming.
    - Does not trigger summarization.

    Conversation locking, request validation, token counting,
    generation and transaction management belong to chat_service.py.
"""

from psycopg import Connection

from backend.db.repositories.conversation_repository import (
    increment_unsummarized_token_count,
    update_conversation_activity,
    update_latest_turn_id,
)
from backend.db.repositories.llm_call_repository import create_llm_call
from backend.db.repositories.message_repository import (
    create_message,
    finalize_assistant_message,
)


# ---------------------------------------------------------------------------
# CREATE CHAT TURN MESSAGES
# ---------------------------------------------------------------------------


def create_chat_turn_messages(
    conn: Connection,
    conversation_id: int,
    user_content: str,
    user_token_count: int,
) -> dict[str, int]:
    """Create both messages belonging to a new chat turn.

    IN
        conn
            An open Psycopg connection.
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

            turn_id
                int, shared ID associating both messages with this turn.

    STEPS
        1. Insert the completed user message.
        2. Retrieve its generated message ID and turn ID.
        3. Insert the streaming assistant placeholder using the same turn ID.
        4. Advance the conversation's latest_turn_id.
        5. Update the conversation's activity timestamp.
        6. Return both message IDs and the shared turn ID.

    IMPORTANT

        - The user message is inserted with status="completed".
        - Its token_count is populated using the supplied token count.
        - PostgreSQL generates its turn_id through the SERIAL default.
        - The assistant placeholder reuses the user's turn_id.
        - The assistant placeholder starts with:
              content = ""
              status = "streaming"
              token_count = None
        - latest_turn_id is advanced only after both messages are inserted.
        - Conversation activity is updated as part of the same transaction.
        - Does not manage the transaction.

    TRANSACTION

        The caller executes this function inside T1:

            BEGIN

                Create completed user message.

                Create streaming assistant placeholder
                using the user's turn_id.

                Update conversation latest_turn_id.

                Update conversation activity.

            COMMIT

        All operations must succeed together.
        If any operation fails, the caller must roll back T1.
    """

    # Insert the user's complete message with its previously calculated
    # token count. PostgreSQL generates a new turn_id for this message.
    user_message = create_message(
        conn=conn,
        conversation_id=conversation_id,
        role="user",
        content=user_content,
        status="completed",
        token_count=user_token_count,
    )

    # A None result means the conversation was unavailable or the
    # repository could not insert the user message.
    if user_message is None:
        raise RuntimeError(
            f"Could not create user message for conversation {conversation_id}."
        )

    # Extract the generated identifiers from the returned message record.
    # The turn_id will be shared by the assistant placeholder.
    user_message_id = user_message["id"]
    turn_id = user_message["turn_id"]

    # Create the assistant placeholder for this same logical turn.
    # Its content is initially empty and its token count is unknown.
    assistant_message = create_message(
        conn=conn,
        conversation_id=conversation_id,
        role="assistant",
        content="",
        status="streaming",
        token_count=None,
        turn_id=turn_id,
    )

    # If placeholder creation fails, raising an exception allows the caller
    # to roll back the user message as part of the same T1 transaction.
    if assistant_message is None:
        raise RuntimeError(
            f"Could not create assistant placeholder for conversation "
            f"{conversation_id}."
        )

    # Extract the generated assistant message ID.
    assistant_message_id = assistant_message["id"]

    # Advance the conversation head only after both messages have been
    # inserted successfully. The service already holds the conversation
    # row lock acquired before T1 validation.
    head_updated = update_latest_turn_id(
        conn=conn,
        conversation_id=conversation_id,
        turn_id=turn_id,
    )

    # Do not allow T1 to commit if the conversation head was not updated.
    if not head_updated:
        raise RuntimeError(
            f"Could not update latest turn ID for conversation {conversation_id}."
        )

    # Refresh conversation activity as part of the same transaction.
    # This ensures the messages, conversation head and activity timestamp
    # are committed or rolled back together.
    activity_updated = update_conversation_activity(
        conn=conn,
        conversation_id=conversation_id,
    )

    # Do not allow T1 to commit if the activity update did not succeed.
    if not activity_updated:
        raise RuntimeError(
            f"Could not update activity for conversation {conversation_id}."
        )

    # Return both message IDs and their shared turn ID so chat_service.py
    # can manage the generation lifecycle and identify the accepted turn.
    return {
        "user_message_id": user_message_id,
        "assistant_message_id": assistant_message_id,
        "turn_id": turn_id,
    }


# ---------------------------------------------------------------------------
# PERSIST COMPLETED CHAT TURN
# ---------------------------------------------------------------------------


def persist_completed_chat_turn(
    conn: Connection,
    conversation_id: int,
    assistant_message_id: int,
    assistant_content: str,
    user_token_count: int,
    assistant_token_count: int,
    input_token_count: int | None,
    output_token_count: int | None,
    total_token_count: int | None,
    model: str,
) -> int:
    """Persist a successful assistant response and update token accounting.

    IN
        conn
            An open Psycopg connection.
            The caller owns the transaction.

        conversation_id
            int, ID of the conversation being updated.

        assistant_message_id
            int, ID of the streaming assistant placeholder being finalized.

        assistant_content
            str, complete generated assistant response.

        user_token_count
            int, resolved token count of the persisted user message.

        assistant_token_count
            int, resolved token count of the assistant response.
            Used for messages.token_count and the summarization counter.

        input_token_count
            int | None, input token count actually reported by Gemini.
            NULL when provider usage is unavailable.

        output_token_count
            int | None, output token count actually reported by Gemini.
            NULL when provider usage is unavailable.

        total_token_count
            int | None, total token count actually reported by Gemini.
            NULL when provider usage is unavailable.

        model
            str, model identifier used for the LLM invocation.

    OUT
        int, updated unsummarized token count returned by the
        conversation counter increment operation.

    STEPS
        1. Finalize the assistant message with completed status,
           complete content and resolved token count.
        2. Insert the successful chat LLM invocation and available
           provider-reported usage metadata.
        3. Increment the conversation's unsummarized token counter
           by the user and assistant message token counts.
        4. Return the updated counter.

    IMPORTANT
        - All operations use the supplied connection.
        - Does not acquire connections or manage transactions.
        - Does not calculate or estimate token counts.
        - Provider usage fields contain actual Gemini usage only.
        - Missing provider usage values remain NULL.
        - The assistant message token count can contain a fallback
          count calculated by the service.
        - Does not update conversation activity.
        - Does not trigger summarization.
        - Any unsuccessful repository operation raises an exception.
          The calling service must allow that exception to escape its
          conn.transaction() block so the complete T2 transaction rolls back.

    TRANSACTION
        The caller executes this function inside T2:

            BEGIN
                Finalize assistant message.
                Record successful chat LLM invocation.
                Increment unsummarized token counter.
            COMMIT

        All operations must succeed together.
    """

    # Persist the complete response, its resolved token count and its
    # completed status through one guarded repository UPDATE.
    message_finalized = finalize_assistant_message(
        conn=conn,
        conversation_id=conversation_id,
        message_id=assistant_message_id,
        content=assistant_content,
        status="completed",
        token_count=assistant_token_count,
    )

    # Do not continue if the expected assistant message was not finalized.
    if not message_finalized:
        raise RuntimeError(
            f"Could not finalize assistant message {assistant_message_id} "
            f"for conversation {conversation_id}."
        )

    # Record the successful Gemini invocation using provider-reported usage.
    llm_call_id = create_llm_call(
        conn=conn,
        conversation_id=conversation_id,
        call_type="chat",
        model=model,
        status="success",
        message_id=assistant_message_id,
        input_tokens=input_token_count,
        output_tokens=output_token_count,
        total_tokens=total_token_count,
    )

    # Raising allows the caller to roll back the assistant finalization too.
    if llm_call_id is None:
        raise RuntimeError(
            f"Could not record successful LLM call for assistant message "
            f"{assistant_message_id}."
        )

    # Increment the counter using message token counts, not LLM usage totals.
    updated_token_count = increment_unsummarized_token_count(
        conn=conn,
        conversation_id=conversation_id,
        token_count=user_token_count + assistant_token_count,
    )

    if updated_token_count is None:
        raise RuntimeError(
            f"Could not increment unsummarized token count for "
            f"conversation {conversation_id}."
        )

    return updated_token_count


# ---------------------------------------------------------------------------
# PERSIST FAILED CHAT TURN
# ---------------------------------------------------------------------------


def persist_failed_chat_turn(
    conn: Connection,
    conversation_id: int,
    assistant_message_id: int,
    partial_content: str,
    error_message: str,
    model: str,
    llm_was_invoked: bool,
) -> None:
    """Persist a failed or cancelled assistant response.

    IN
        conn
            An open Psycopg connection.
            The caller owns the transaction.

        conversation_id
            int, ID of the conversation being updated.

        assistant_message_id
            int, ID of the streaming assistant placeholder being finalized.

        partial_content
            str, response content generated before the failure
            or explicit cancellation.

        error_message
            str, description of the failure or cancellation.
            The caller should sanitize and truncate this value
            before passing it to the repository.

        model
            str, model identifier used for the LLM invocation.

        llm_was_invoked
            bool, indicates whether a Gemini invocation was attempted.
            False when failure occurred before model invocation.

    OUT
        None.

    STEPS
        1. Finalize the assistant message with failed status,
           partial content and NULL token count.
        2. If Gemini was invoked, record the failed LLM invocation.

    IMPORTANT
        - All operations use the supplied connection.
        - Does not acquire connections or manage transactions.
        - Preserves any generated partial response.
        - Keeps the failed assistant token count NULL.
        - Records a failed LLM call only when Gemini was invoked.
        - Does not increment unsummarized_token_count.
        - Does not modify the conversation summary or checkpoint.
        - Raises an exception if a required repository operation fails.
        - The caller must allow exceptions to escape its transaction
          block so all T3 operations roll back together.

    TRANSACTION

        The caller executes this function inside T3:

            BEGIN

                Finalize assistant message as failed.

                If Gemini was invoked:
                    Record failed LLM invocation.

            COMMIT

        All required operations must succeed together.
    """

    # Finalize the assistant message while preserving any generated
    # partial content. Failed messages do not receive a token count.
    message_finalized = finalize_assistant_message(
        conn=conn,
        conversation_id=conversation_id,
        message_id=assistant_message_id,
        content=partial_content,
        status="failed",
        token_count=None,
    )

    # A False result means the expected streaming assistant message
    # was not finalized. Do not continue with T3 persistence.
    if not message_finalized:
        raise RuntimeError(
            f"Could not finalize failed assistant message "
            f"{assistant_message_id} for conversation {conversation_id}."
        )

    # A failure before Gemini invocation must not create an LLM call record.
    if not llm_was_invoked:
        return

    # Record the failed invocation and associate it with the assistant
    # message. Provider usage fields remain NULL because this function
    # does not receive confirmed usage metadata.
    llm_call_id = create_llm_call(
        conn=conn,
        conversation_id=conversation_id,
        call_type="chat",
        model=model,
        status="failed",
        message_id=assistant_message_id,
        error_message=error_message,
    )

    # A None result means the failed LLM call record could not be inserted.
    # Raising allows the caller to roll back the assistant finalization too.
    if llm_call_id is None:
        raise RuntimeError(
            f"Could not record failed LLM call for assistant message "
            f"{assistant_message_id}."
        )
