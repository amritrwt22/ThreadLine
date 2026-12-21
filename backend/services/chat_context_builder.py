"""
Builds conversation context for chat LLM requests.

Retrieves the appropriate conversation summary and completed messages
through the message and conversation summary repositories.

Converts database message records into LangChain message objects
and prepares the history expected by the chat prompt.

It does not:
    - Execute SQL queries directly.
    - Create or manage database connections.
    - Manage transaction boundaries.
    - Call Gemini or any other LLM.
    - Construct or load chat prompt templates.
    - Generate or update conversation summaries.
    - Decide when conversation summarization should occur.

A Psycopg connection is passed by the caller.
The caller owns the connection and transaction boundaries.
"""

from typing import Any

from psycopg import Connection
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
)

from backend.db.repositories.conversation_summary_repository import (
    get_conversation_summary,
)
from backend.db.repositories.message_repository import (
    get_all_completed_messages,
    get_messages_after_id,
)


def _convert_message_records(records: list[dict[str, Any]],) -> list[BaseMessage]:
    """Convert database message records into LangChain message objects.

    User messages are converted to HumanMessage objects.
    Assistant messages are converted to AIMessage objects.

    The input records are expected to be in chronological order.
    Their order is preserved during conversion.
    """

    messages: list[BaseMessage] = []

    for record in records:
        if record["role"] == "user":
            messages.append(HumanMessage(content=record["content"]))

        elif record["role"] == "assistant":
            messages.append(AIMessage(content=record["content"]))

        else:
            raise ValueError(
                f"Unsupported message role: {record['role']}"
            )

    return messages


def build_chat_context(
    conn: Connection,
    conversation_id: int,
    before_message_id: int,
) -> dict[str, str | list[BaseMessage]]:
    """Build the conversation context required for a chat LLM request.

    IN
        conn
            An open Psycopg connection.

        conversation_id
            int, identifier of the conversation whose context is required.

        before_message_id
            int, ID of the current user message for this chat turn.
            It is an exclusive upper boundary: the current message and
            any later messages are excluded from history because the
            current input is supplied separately to the chat prompt.

    OUT
        dict containing:

            summary
                str, existing conversation summary.
                Empty string when no summary exists.

            history
                list[BaseMessage], completed conversation messages
                represented as LangChain HumanMessage and AIMessage objects.

    STEPS
        1. Retrieve the existing conversation summary.
        2. If no summary exists, retrieve completed messages before
           before_message_id.
        3. If a summary exists, retrieve completed messages after its
           through_message_id checkpoint and before before_message_id.
        4. Convert the retrieved records into LangChain messages.
        5. Return the summary and message history separately.

    The summary and message history are kept separate because the summary
    is plain text, whereas the history is a list of LangChain messages.

    The chat prompt receives both independently. The latest user input
    is supplied separately by the chat service.

    This function does not execute SQL directly, manage transactions,
    call an LLM, or construct prompts.
    """

    # Retrieve the existing summary for this conversation.
    summary_record = get_conversation_summary(conn, conversation_id)

    if summary_record is None:
        # No summary exists, so retrieve completed history strictly before
        # the current user message, which the prompt receives separately.
        summary = ""

        message_records = get_all_completed_messages(
            conn,
            conversation_id,
            before_message_id=before_message_id,
        )

    else:
        # Keep the summary separate from the actual message history.
        summary = summary_record["summary"]

        # Retrieve completed messages after the summary checkpoint but
        # strictly before the current user message.
        message_records = get_messages_after_id(
            conn,
            conversation_id,
            summary_record["through_message_id"],
            before_message_id=before_message_id,
        )

    # Convert database records into LangChain HumanMessage and AIMessage
    # objects while preserving their chronological order.
    history = _convert_message_records(message_records)

    return {
        "summary": summary,
        "history": history,
    }