"""
Select older complete conversation exchanges for summarization.

The selector leaves the most recent exchanges outside the summary so they
can remain available as original messages in the LLM context.

Responsibilities:
    - Calculate how many tokens should be included in the summary.
    - Retrieve the oldest complete exchanges after the existing checkpoint.
    - Return the repository's selection status and selected message records.
    - Preserve missing-token-count and insufficient-token statuses.

The repository handles SQL queries and complete-exchange selection.
This module only calculates the selection target and delegates retrieval.
The database connection is supplied by the calling service.
"""

from psycopg import Connection

from backend.db.repositories.message_repository import (
    get_messages_for_summarization,
)


# Retain approximately the latest 2,000 tokens of complete exchanges
# outside the summary for recent conversation context.
RECENT_RETENTION_TOKENS = 2_000


def select_messages_for_summarization(
    conn: Connection,
    conversation_id: int,
    checkpoint: int,
    unsummarized_token_count: int,
) -> dict:
    """Select older complete exchanges while retaining recent messages.

    IN
        conn
            Connection, active Psycopg database connection.

        conversation_id
            int, ID of the conversation being summarized.

        checkpoint
            int, ID of the last message already represented in the summary.
            Zero when no summary exists.

        unsummarized_token_count
            int, cached token count of completed exchanges not yet
            represented in the summary.

    OUT
        dict containing:

            status
                str, outcome of message selection:

                "selected"
                    The target token count was reached or exceeded by selecting
                    complete exchanges. The selected messages and their combined
                    token count are returned.

                "missing_token_count"
                    A message required to determine the selection boundary has a
                    NULL token_count. The selector cannot safely determine whether
                    that message belongs in the summary. Its ID is returned so the
                    calling service can calculate and persist its token count before
                    retrying selection.

                "insufficient_tokens"
                    The available complete exchanges after the checkpoint do not
                    contain enough tokens to reach the selection target. No messages
                    are selected, so summarization is deferred.

            messages
                list[dict], selected messages in chronological order.
                Each record contains id, conversation_id, role, content,
                status, token_count, and created_at.

            total_token_count
                int | None, exact combined token count of selected messages.

            last_message_id
                int | None, ID of the last selected message.
                Becomes the proposed summary checkpoint.

            missing_message_id
                int | None, ID of a message with an unknown token count.

    IMPORTANT
        - Calculates the target by subtracting the recent retention budget
          from the cached unsummarized token count.
        - Delegates complete-exchange selection to the repository.
        - Does not treat NULL token counts as zero.
        - Does not acquire or release database connections.
        - Does not calculate missing token counts or update message records.
    """

    # Tokens to select from older exchanges, leaving recent exchanges
    # outside the summary.
    target_token_count = (
        unsummarized_token_count - RECENT_RETENTION_TOKENS
    )

    # Record containing the selection status, selected message records,
    # exact selected token total, proposed checkpoint, and any missing
    # token-count message ID.
    selection_record = get_messages_for_summarization(
        conn=conn,
        conversation_id=conversation_id,
        through_message_id=checkpoint,
        target_token_count=target_token_count,
    )

    return selection_record