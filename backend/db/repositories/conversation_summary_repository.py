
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


def upsert_conversation_summary(conn: Connection, conversation_id: int, summary: str, through_message_id: int, token_count: int | None = None,) -> dict[str, Any] | None:
    """Create a summary or update an existing conversation summary.

    IN
        conn
            An open Psycopg connection.

        conversation_id
            int, identifier of the conversation.

        summary
            str, generated and validated summary content.

        through_message_id
            int, ID of the last completed message included in the summary.
            The message must belong to the supplied conversation.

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
        or the existing summary has an equal or newer checkpoint.

    STEPS
        1. Lock the active conversation row.
        2. Insert the summary if no summary exists.
        3. Otherwise, update it only if the new checkpoint is greater
           than the existing checkpoint.
        4. Return the saved summary, or None if the operation was not
           performed.

    The parent conversation lock prevents a concurrent soft-delete from
    racing with the summary save.

    The checkpoint condition prevents an older summarization result from
    overwriting a newer summary.

    This function does not commit, roll back, or handle database exceptions.
    Transaction ownership belongs to the service layer.
    """

    with conn.cursor(row_factory=dict_row) as cur:

        # Lock the active conversation while its summary is being saved.
        # The lock remains held until the caller's transaction ends.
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

        # Insert only when the checkpoint belongs to this conversation
        # and references a completed message.
        #
        # ON CONFLICT handles existing summaries. The WHERE condition
        # prevents the checkpoint from moving backwards or staying equal.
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
