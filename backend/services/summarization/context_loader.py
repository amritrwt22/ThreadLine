"""
Load the existing conversation summary and its checkpoint.

The checkpoint (through_message_id) identifies the last message already
represented in the stored summary. The message selector uses it to
retrieve only messages that have not yet been summarized.

Responsibilities:
    - Retrieve the existing summary and checkpoint.
    - Handle conversations that do not have an existing summary.
    - Defer summarization if an existing summary has no valid checkpoint.

Database access is delegated to conversation_summary_repository.
The database connection is provided by the calling service.
"""

from psycopg import Connection

from backend.db.repositories.conversation_summary_repository import (
    get_conversation_summary,
)


def load_summarization_context(
    conn: Connection,
    conversation_id: int,
) -> tuple[str, int | None]:
    """Retrieve the existing conversation summary and its checkpoint.

    IN
        conn
            Connection, active Psycopg database connection.

        conversation_id
            int, ID of the conversation whose summary is requested.

    OUT
        tuple[str, int | None] containing:

            existing_summary
                str, stored conversation summary. Empty string if no
                summary exists.

            checkpoint
                int, ID of the last message represented in the summary.
                Zero if no summary exists.
                None if an existing summary has no valid checkpoint.

    IMPORTANT
        - Uses get_conversation_summary() to retrieve the summary.
        - Does not acquire or release database connections.
        - A missing summary means initial summarization can start from
          checkpoint zero.
        - An existing summary without a checkpoint must be deferred because
          its summarized message boundary cannot be determined.
    """

    # Record containing conversation_id, summary, through_message_id,
    # token_count, and updated_at. None if no summary exists.
    summary_record = get_conversation_summary(conn, conversation_id)

    if summary_record is None:
        return "", 0

    existing_summary = summary_record["summary"]
    checkpoint = summary_record["through_message_id"]

    if checkpoint is None:
        return existing_summary, None

    return existing_summary, checkpoint