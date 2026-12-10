
"""
backend/db/repositories/conversation_summary_repository.py

The only module responsible for reading and writing records in the
conversation_summaries table.

Each conversation can have one summary representing its older messages.
The through_message_id column identifies the last message included in
that summary and acts as the context-management checkpoint.

Functions:
    1. get_conversation_summary()
       Fetch the stored summary for an active conversation.

    2. upsert_conversation_summary()
       Create a summary or update an existing summary when the new
       checkpoint is ahead of the current one.

REPOSITORY RESPONSIBILITIES
    - Retrieve conversation summaries.
    - Insert and update summary records.
    - Ensure summaries belong to active conversations.
    - Ensure the checkpoint belongs to the same conversation and
      references a completed message.
    - Prevent an existing summary's checkpoint from moving backwards.

SERVICE LAYER RESPONSIBILITIES
    - Decide when summarization is needed.
    - Generate summaries using the LLM.
    - Validate generated summary content.
    - Handle LLM failures and retries.
    - Coordinate database operations and transactions.

TRANSACTION OWNERSHIP
    This repository does not commit or roll back transactions.

    The service layer owns transactions and coordinates operations
    across repositories.

    Summary generation should happen outside a database transaction.
    The transaction should be opened only when persisting the result.
"""

from typing import Any

from psycopg import Connection
from psycopg.rows import dict_row


def get_conversation_summary(conn: Connection, conversation_id: int,) -> dict[str, Any] | None:
    """Fetch the stored summary for an active conversation.

    IN
        conn
            An open Psycopg connection.

        conversation_id
            int, identifier of the conversation whose summary is requested.

    OUT
        dict[str, Any] containing:
            conversation_id     int
            summary             str
            through_message_id  int
            token_count         int | None
            updated_at          datetime

        None if the conversation does not exist, is soft-deleted,
        or does not have a stored summary.

    STEPS
        1. SELECT the summary matching the supplied conversation ID.
        2. JOIN conversations to ensure the parent conversation is active.
        3. Return the summary as a dictionary, or None if no row matched.

    A conversation does not necessarily have a summary. New conversations
    normally start without one.
    """

    with conn.cursor(row_factory=dict_row) as cur:

        # JOIN excludes summaries belonging to soft-deleted conversations.
        cur.execute(
            """
            SELECT
                cs.conversation_id,
                cs.summary,
                cs.through_message_id,
                cs.token_count,
                cs.updated_at
            FROM conversation_summaries AS cs
            JOIN conversations AS c
              ON c.id = cs.conversation_id
            WHERE cs.conversation_id = %s
              AND c.deleted_at IS NULL
            """,
            (conversation_id,),
        )

        return cur.fetchone()


def upsert_conversation_summary(
    conn: Connection,
    conversation_id: int,
    summary: str,
    through_message_id: int,
    expected_checkpoint: int,
    token_count: int | None = None,
) -> dict[str, Any] | None:
    """Create a summary or update an existing conversation summary.

    IN
        conn
            An open Psycopg connection.

        conversation_id
            int, identifier of the conversation.

        summary
            str, generated and validated summary content.

        through_message_id
            int, ID of the last completed message included in the new summary.
            The message must belong to the supplied conversation.

        expected_checkpoint
            int, checkpoint originally read by the calling service.
            Zero represents a conversation that does not yet have a summary.

        token_count
            int | None, token count of the generated summary.

    OUT
        dict[str, Any] containing the saved summary:
            conversation_id
            summary
            through_message_id
            token_count
            updated_at

        None if the conversation is unavailable, the checkpoint is invalid,
        the expected checkpoint is stale, or the new checkpoint cannot
        advance the existing checkpoint.

    STEPS
        1. Lock the active conversation row.
        2. Retrieve the current summary checkpoint.
        3. Compare it with expected_checkpoint using CAS.
        4. Insert the summary if no summary exists, or update the existing one.
        5. Return the saved summary, or None if the operation was not performed.

    CAS (COMPARE-AND-SWAP)
        The service supplies the checkpoint it originally read.

        The update is allowed only when the current database checkpoint
        still matches that expected checkpoint.

        This prevents a summarization result generated from an outdated
        summary from overwriting a newer result.

        The conversation row lock ensures concurrent summary operations
        using this repository function are serialized until the caller's
        transaction ends.

    The additional SQL condition ensures the new checkpoint always moves
    forward.

    This function does not commit, roll back, or handle database exceptions.
    Transaction ownership belongs to the service layer.
    """

    with conn.cursor(row_factory=dict_row) as cur:

        # Lock the active conversation while its summary is being saved.
        # Concurrent summary operations must wait until this transaction ends.
        cur.execute(
            """
            SELECT id
            FROM conversations
            WHERE id = %s
              AND deleted_at IS NULL
            FOR UPDATE
            """,
            (conversation_id,),
        )

        if cur.fetchone() is None:
            return None

        # Retrieve the current summary checkpoint.
        # The row is locked when an existing summary is found.
        cur.execute(
            """
            SELECT through_message_id
            FROM conversation_summaries
            WHERE conversation_id = %s
            FOR UPDATE
            """,
            (conversation_id,),
        )

        # Existing checkpoint, or zero when no summary exists yet.
        current_summary = cur.fetchone()
        current_checkpoint = (
            current_summary["through_message_id"]
            if current_summary is not None
            else 0
        )

        # CAS: Save only if the checkpoint is still the one originally
        # read by the calling service.
        #
        # Example:
        #   Expected checkpoint = 10
        #   Current checkpoint  = 30
        #
        # Another summarization job has already advanced the summary.
        # This result is stale, so it must not overwrite the newer summary.
        if current_checkpoint != expected_checkpoint:
            return None

        # Insert only when the new checkpoint belongs to this conversation
        # and references a completed message.
        #
        # ON CONFLICT handles existing summaries. The WHERE condition
        # provides an additional safeguard against equal or backward
        # checkpoint updates.
        cur.execute(
            """
            INSERT INTO conversation_summaries (
                conversation_id,
                summary,
                through_message_id,
                token_count,
                updated_at
            )
            SELECT
                m.conversation_id,
                %s,
                m.id,
                %s,
                clock_timestamp()
            FROM messages AS m
            WHERE m.id = %s
              AND m.conversation_id = %s
              AND m.status = 'completed'

            ON CONFLICT (conversation_id)
            DO UPDATE SET
                summary = EXCLUDED.summary,
                through_message_id = EXCLUDED.through_message_id,
                token_count = EXCLUDED.token_count,
                updated_at = clock_timestamp()
            WHERE conversation_summaries.through_message_id
                  < EXCLUDED.through_message_id

            RETURNING
                conversation_id,
                summary,
                through_message_id,
                token_count,
                updated_at
            """,
            (
                summary,
                token_count,
                through_message_id,
                conversation_id,
            ),
        )

        return cur.fetchone()