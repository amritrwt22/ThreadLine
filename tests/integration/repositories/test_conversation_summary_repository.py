
"""
tests/integration/repositories/test_conversation_summary_repository.py

Integration tests for Threadline's conversation summary repository.

PURPOSE

Verify that conversation summaries are retrieved and persisted correctly,
and that the summary checkpoint always moves forward.

TEST COVERAGE

1. Retrieve summaries for active conversations.
2. Insert a summary using a valid completed message as its checkpoint.
3. Update a summary only when the new checkpoint is ahead.
4. Reject checkpoints that are missing, incomplete, or belong to
   another conversation.
5. Reject summary creation for deleted or nonexistent conversations.

TESTING APPROACH

These tests use the real PostgreSQL test database. SQL is used to create
test conversations and messages, while the repository functions are
tested directly.

Each test removes its test conversations after execution. Dependent
records are removed through the database's foreign-key cascades.

SCOPE

These tests verify repository behaviour only. LLM summarization,
summary generation decisions, and transaction coordination belong
to the service layer and are not tested here.
"""

from datetime import datetime

from psycopg import Connection

from backend.db.repositories.conversation_summary_repository import (
    get_conversation_summary,
    upsert_conversation_summary,
)


def _create_conversation(conn: Connection, title: str) -> int:
    """Create a conversation and return its generated ID."""

    row = conn.execute(
        """
        INSERT INTO conversations (title)
        VALUES (%s)
        RETURNING id
        """,
        (title,),
    ).fetchone()

    return row[0]


def _create_message(
    conn: Connection,
    conversation_id: int,
    content: str,
    status: str = "completed",
) -> int:
    """Create a message and return its generated ID."""

    row = conn.execute(
        """
        INSERT INTO messages (
            conversation_id,
            role,
            content,
            status
        )
        VALUES (%s, 'user', %s, %s)
        RETURNING id
        """,
        (conversation_id, content, status),
    ).fetchone()

    return row[0]


def _cleanup_conversations(
    conn: Connection,
    conversation_ids: list[int],
) -> None:
    """Physically delete test conversations and their dependent records."""

    for conversation_id in conversation_ids:
        conn.execute(
            "DELETE FROM conversations WHERE id = %s",
            (conversation_id,),
        )


# TEST: Verify that an active conversation's summary is returned correctly.
# Also verify that missing summaries and summaries of deleted conversations
# are not returned.
def test_get_conversation_summary(database_pool):
    with database_pool.connection() as conn:
        conversation_ids = []

        try:
            # Create an active conversation that has a summary.
            conversation_with_summary = _create_conversation(
                conn, "Conversation with summary"
            )
            conversation_ids.append(conversation_with_summary)

            # Create a completed message to use as the summary checkpoint.
            message_id = _create_message(
                conn,
                conversation_with_summary,
                "This message is included in the summary.",
            )

            # Insert a summary directly so this test focuses on retrieval.
            conn.execute(
                """
                INSERT INTO conversation_summaries (
                    conversation_id,
                    summary,
                    through_message_id,
                    token_count
                )
                VALUES (%s, %s, %s, %s)
                """,
                (
                    conversation_with_summary,
                    "The conversation discusses testing.",
                    message_id,
                    42,
                ),
            )

            # Create an active conversation without a summary.
            conversation_without_summary = _create_conversation(
                conn, "Conversation without summary"
            )
            conversation_ids.append(conversation_without_summary)

            # Create a conversation with a summary that will be soft-deleted.
            deleted_conversation = _create_conversation(
                conn, "Deleted conversation"
            )
            conversation_ids.append(deleted_conversation)

            deleted_message_id = _create_message(
                conn,
                deleted_conversation,
                "This message belongs to a deleted conversation.",
            )

            conn.execute(
                """
                INSERT INTO conversation_summaries (
                    conversation_id,
                    summary,
                    through_message_id,
                    token_count
                )
                VALUES (%s, %s, %s, %s)
                """,
                (
                    deleted_conversation,
                    "This summary should not be returned.",
                    deleted_message_id,
                    20,
                ),
            )

            # Soft-delete the conversation while preserving its records.
            conn.execute(
                """
                UPDATE conversations
                SET deleted_at = clock_timestamp()
                WHERE id = %s
                """,
                (deleted_conversation,),
            )

            # Verify that the active conversation's summary is returned.
            result = get_conversation_summary(
                conn, conversation_with_summary
            )

            assert result is not None
            assert result["conversation_id"] == conversation_with_summary
            assert result["summary"] == "The conversation discusses testing."
            assert result["through_message_id"] == message_id
            assert result["token_count"] == 42
            assert isinstance(result["updated_at"], datetime)

            # A conversation without a stored summary should return None.
            assert get_conversation_summary(
                conn, conversation_without_summary
            ) is None

            # A summary belonging to a soft-deleted conversation is hidden.
            assert get_conversation_summary(
                conn, deleted_conversation
            ) is None

            # A nonexistent conversation should also return None.
            assert get_conversation_summary(conn, -1) is None

        finally:
            # Remove all test conversations and their dependent records.
            _cleanup_conversations(conn, conversation_ids)


# TEST: Verify that a summary can be inserted when its checkpoint references
# a completed message belonging to the active conversation.
def test_upsert_conversation_summary_inserts_summary(database_pool):
    with database_pool.connection() as conn:
        conversation_ids = []

        try:
            # Create an active conversation and a completed message.
            conversation_id = _create_conversation(
                conn, "Summary insertion test"
            )
            conversation_ids.append(conversation_id)

            message_id = _create_message(
                conn,
                conversation_id,
                "A completed message to summarize.",
            )

            # Insert a new summary using that message as its checkpoint.
            result = upsert_conversation_summary(
                conn,
                conversation_id,
                "The conversation discusses a completed task.",
                message_id,
                token_count=30,
            )

            # Verify that the repository returns the saved summary.
            assert result is not None
            assert result["conversation_id"] == conversation_id
            assert result["summary"] == (
                "The conversation discusses a completed task."
            )
            assert result["through_message_id"] == message_id
            assert result["token_count"] == 30
            assert isinstance(result["updated_at"], datetime)

        finally:
            # Remove the test conversation and its dependent records.
            _cleanup_conversations(conn, conversation_ids)


# TEST: Verify that an existing summary is updated only when the new
# checkpoint is ahead. Equal and older checkpoints must not overwrite it.
def test_upsert_updates_only_when_checkpoint_advances(database_pool):
    with database_pool.connection() as conn:
        conversation_ids = []

        try:
            # Create a conversation with three completed messages.
            conversation_id = _create_conversation(
                conn, "Summary checkpoint test"
            )
            conversation_ids.append(conversation_id)

            first_message_id = _create_message(
                conn, conversation_id, "First message."
            )
            second_message_id = _create_message(
                conn, conversation_id, "Second message."
            )
            third_message_id = _create_message(
                conn, conversation_id, "Third message."
            )

            # Insert the initial summary at the first message checkpoint.
            initial = upsert_conversation_summary(
                conn,
                conversation_id,
                "Initial summary.",
                first_message_id,
                token_count=10,
            )

            assert initial is not None
            assert initial["through_message_id"] == first_message_id

            # Advance the summary checkpoint to the third message.
            advanced = upsert_conversation_summary(
                conn,
                conversation_id,
                "Updated summary.",
                third_message_id,
                token_count=25,
            )

            assert advanced is not None
            assert advanced["summary"] == "Updated summary."
            assert advanced["through_message_id"] == third_message_id
            assert advanced["token_count"] == 25
            assert advanced["updated_at"] > initial["updated_at"]

            # An equal checkpoint must not cause another update.
            equal_checkpoint = upsert_conversation_summary(
                conn,
                conversation_id,
                "This should not replace the summary.",
                third_message_id,
                token_count=50,
            )

            assert equal_checkpoint is None

            # An older checkpoint must not move the summary backwards.
            older_checkpoint = upsert_conversation_summary(
                conn,
                conversation_id,
                "This older summary should also be rejected.",
                second_message_id,
                token_count=5,
            )

            assert older_checkpoint is None

            # Verify that the stored summary remains at the latest checkpoint.
            stored = get_conversation_summary(conn, conversation_id)

            assert stored is not None
            assert stored["summary"] == "Updated summary."
            assert stored["through_message_id"] == third_message_id
            assert stored["token_count"] == 25
            assert stored["updated_at"] == advanced["updated_at"]

        finally:
            # Remove the test conversation and its dependent records.
            _cleanup_conversations(conn, conversation_ids)


# TEST: Verify that the repository rejects checkpoints that do not reference
# a completed message belonging to the supplied conversation.
def test_upsert_rejects_invalid_checkpoint(database_pool):
    with database_pool.connection() as conn:
        conversation_ids = []

        try:
            # Create two conversations.
            conversation_id = _create_conversation(
                conn, "Checkpoint owner"
            )
            other_conversation_id = _create_conversation(
                conn, "Different conversation"
            )

            conversation_ids.extend(
                [conversation_id, other_conversation_id]
            )

            # Create a streaming message in the target conversation.
            streaming_message_id = _create_message(
                conn,
                conversation_id,
                "This message is not completed.",
                status="streaming",
            )

            # Create a completed message in a different conversation.
            other_message_id = _create_message(
                conn,
                other_conversation_id,
                "This message belongs to another conversation.",
            )

            # Checkpoints from another conversation, incomplete messages,
            # and nonexistent messages must all be rejected.
            invalid_checkpoints = [
                other_message_id,
                streaming_message_id,
                -1,
            ]

            for checkpoint_id in invalid_checkpoints:
                result = upsert_conversation_summary(
                    conn,
                    conversation_id,
                    "This summary should not be saved.",
                    checkpoint_id,
                )

                assert result is None

            # None of the invalid attempts should have created a summary.
            assert get_conversation_summary(conn, conversation_id) is None

        finally:
            # Remove both test conversations and their dependent records.
            _cleanup_conversations(conn, conversation_ids)


# TEST: Verify that summaries cannot be saved for soft-deleted or
# nonexistent conversations.
def test_upsert_rejects_unavailable_conversation(database_pool):
    with database_pool.connection() as conn:
        conversation_ids = []

        try:
            # Create a conversation and a valid completed message.
            conversation_id = _create_conversation(
                conn, "Deleted conversation test"
            )
            conversation_ids.append(conversation_id)

            message_id = _create_message(
                conn,
                conversation_id,
                "A valid completed message.",
            )

            # Soft-delete the conversation.
            conn.execute(
                """
                UPDATE conversations
                SET deleted_at = clock_timestamp()
                WHERE id = %s
                """,
                (conversation_id,),
            )

            # A soft-deleted conversation must not accept a new summary.
            deleted_result = upsert_conversation_summary(
                conn,
                conversation_id,
                "This summary should not be saved.",
                message_id,
            )

            assert deleted_result is None

            # A nonexistent conversation must also be rejected.
            missing_result = upsert_conversation_summary(
                conn,
                -1,
                "This summary should not be saved either.",
                message_id,
            )

            assert missing_result is None

            # Verify that no summary was stored for the deleted conversation.
            assert get_conversation_summary(conn, conversation_id) is None

        finally:
            # Physically remove the test conversation and its dependent records.
            _cleanup_conversations(conn, conversation_ids)
