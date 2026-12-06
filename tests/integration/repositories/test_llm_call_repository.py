
"""
tests/integration/repositories/test_llm_call_repository.py

Integration tests for Threadline's LLM call repository.

PURPOSE

Verify that LLM call metadata is persisted, retrieved, and aggregated
correctly for active conversations.

TEST COVERAGE

1. Create successful and failed LLM call records.
2. Reject calls associated with unavailable conversations or invalid
   message references.
3. Retrieve LLM call history in descending order with pagination.
4. Aggregate call counts and token usage using successful calls only.
5. Handle incomplete token usage without reporting misleading totals.
6. Handle conversations with no LLM calls and unavailable conversations.

TESTING APPROACH

These tests use the real PostgreSQL test database. Repository functions
are tested directly. SQL is used where appropriate to prepare records
with specific timestamps or token usage values.

Each test removes its test conversations after execution. Dependent
records are removed through the database's foreign-key cascades.

SCOPE

These tests verify repository behaviour only. LLM execution, token
extraction, retry handling, and transaction coordination belong to
the service layer and are not tested here.
"""

from datetime import datetime, timedelta, timezone

from psycopg import Connection

from backend.db.repositories.llm_call_repository import (
    create_llm_call,
    get_conversation_llm_calls,
    get_conversation_token_usage,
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
) -> int:
    """Create a completed assistant message and return its ID."""

    row = conn.execute(
        """
        INSERT INTO messages (
            conversation_id,
            role,
            content,
            status
        )
        VALUES (%s, 'assistant', %s, 'completed')
        RETURNING id
        """,
        (conversation_id, content),
    ).fetchone()

    return row[0]


def _insert_llm_call(
    conn: Connection,
    conversation_id: int,
    call_type: str = "chat",
    model: str = "test-model",
    status: str = "success",
    message_id: int | None = None,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    error_message: str | None = None,
    created_at: datetime | None = None,
) -> int:
    """
    Insert an LLM call directly for test setup.

    This helper is useful when a test needs precise control over
    timestamps or token usage values.
    """

    row = conn.execute(
        """
        INSERT INTO llm_calls (
            conversation_id,
            message_id,
            call_type,
            model,
            input_tokens,
            output_tokens,
            status,
            error_message,
            created_at
        )
        VALUES (
            %s, %s, %s, %s, %s, %s, %s, %s,
            COALESCE(%s, clock_timestamp())
        )
        RETURNING id
        """,
        (
            conversation_id,
            message_id,
            call_type,
            model,
            input_tokens,
            output_tokens,
            status,
            error_message,
            created_at,
        ),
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


# TEST: Verify that successful and failed LLM calls can be created.
# Also verify optional message references, token usage, and error details.
def test_create_llm_call(database_pool):
    with database_pool.connection() as conn:
        conversation_ids = []

        try:
            # Create an active conversation and an assistant message.
            conversation_id = _create_conversation(
                conn, "LLM call creation test"
            )
            conversation_ids.append(conversation_id)

            message_id = _create_message(
                conn,
                conversation_id,
                "A completed assistant response.",
            )

            # Create a successful chat call associated with the message.
            successful_call_id = create_llm_call(
                conn,
                conversation_id,
                call_type="chat",
                model="test-chat-model",
                status="success",
                message_id=message_id,
                input_tokens=120,
                output_tokens=45,
            )

            assert successful_call_id is not None

            # Create a failed summarization call without a message reference.
            failed_call_id = create_llm_call(
                conn,
                conversation_id,
                call_type="summarization",
                model="test-summary-model",
                status="failed",
                error_message="Test summarization failure.",
            )

            assert failed_call_id is not None
            assert failed_call_id != successful_call_id

            # Fetch both records to verify their persisted metadata.
            successful_record = conn.execute(
                """
                SELECT
                    conversation_id,
                    message_id,
                    call_type,
                    model,
                    input_tokens,
                    output_tokens,
                    status,
                    error_message
                FROM llm_calls
                WHERE id = %s
                """,
                (successful_call_id,),
            ).fetchone()

            failed_record = conn.execute(
                """
                SELECT
                    conversation_id,
                    message_id,
                    call_type,
                    model,
                    input_tokens,
                    output_tokens,
                    status,
                    error_message
                FROM llm_calls
                WHERE id = %s
                """,
                (failed_call_id,),
            ).fetchone()

            # Verify the successful call's metadata and message association.
            assert successful_record == (
                conversation_id,
                message_id,
                "chat",
                "test-chat-model",
                120,
                45,
                "success",
                None,
            )

            # Verify the failed call's metadata and nullable fields.
            assert failed_record == (
                conversation_id,
                None,
                "summarization",
                "test-summary-model",
                None,
                None,
                "failed",
                "Test summarization failure.",
            )

        finally:
            # Remove the test conversation and its dependent records.
            _cleanup_conversations(conn, conversation_ids)


# TEST: Verify that an LLM call cannot be created for a missing or
# soft-deleted conversation, or with a message from another conversation.
def test_create_llm_call_rejects_invalid_associations(database_pool):
    with database_pool.connection() as conn:
        conversation_ids = []

        try:
            # Create two active conversations.
            conversation_id = _create_conversation(
                conn, "Target conversation"
            )
            other_conversation_id = _create_conversation(
                conn, "Different conversation"
            )

            conversation_ids.extend(
                [conversation_id, other_conversation_id]
            )

            # Create a message that belongs to the other conversation.
            other_message_id = _create_message(
                conn,
                other_conversation_id,
                "Message from another conversation.",
            )

            # Create a third conversation and soft-delete it.
            deleted_conversation_id = _create_conversation(
                conn, "Deleted conversation"
            )
            conversation_ids.append(deleted_conversation_id)

            conn.execute(
                """
                UPDATE conversations
                SET deleted_at = clock_timestamp()
                WHERE id = %s
                """,
                (deleted_conversation_id,),
            )

            # A message belonging to another conversation must be rejected.
            wrong_message_result = create_llm_call(
                conn,
                conversation_id,
                call_type="chat",
                model="test-model",
                status="success",
                message_id=other_message_id,
            )

            assert wrong_message_result is None

            # A nonexistent message reference must also be rejected.
            missing_message_result = create_llm_call(
                conn,
                conversation_id,
                call_type="chat",
                model="test-model",
                status="success",
                message_id=-1,
            )

            assert missing_message_result is None

            # A soft-deleted conversation must not accept new LLM calls.
            deleted_conversation_result = create_llm_call(
                conn,
                deleted_conversation_id,
                call_type="chat",
                model="test-model",
                status="success",
            )

            assert deleted_conversation_result is None

            # A nonexistent conversation must also be rejected.
            missing_conversation_result = create_llm_call(
                conn,
                -1,
                call_type="chat",
                model="test-model",
                status="success",
            )

            assert missing_conversation_result is None

            # Verify that none of the rejected attempts inserted a record.
            inserted_count = conn.execute(
                """
                SELECT COUNT(*)
                FROM llm_calls
                WHERE conversation_id = %s
                """,
                (conversation_id,),
            ).fetchone()[0]

            assert inserted_count == 0

        finally:
            # Remove all test conversations and their dependent records.
            _cleanup_conversations(conn, conversation_ids)


# TEST: Verify that LLM call history includes successful and failed calls,
# is ordered newest-first, and supports limit/offset pagination.
def test_get_conversation_llm_calls(database_pool):
    with database_pool.connection() as conn:
        conversation_ids = []

        try:
            # Create an active conversation and another conversation.
            conversation_id = _create_conversation(
                conn, "LLM history test"
            )
            other_conversation_id = _create_conversation(
                conn, "Other conversation"
            )

            conversation_ids.extend(
                [conversation_id, other_conversation_id]
            )

            # Use explicit timestamps to make the expected order deterministic.
            base_time = datetime(2026, 1, 1, tzinfo=timezone.utc)

            # The first call is the oldest.
            oldest_call_id = _insert_llm_call(
                conn,
                conversation_id,
                call_type="chat",
                status="success",
                input_tokens=100,
                output_tokens=30,
                created_at=base_time,
            )

            # These two calls share a timestamp, so the higher ID must
            # appear first because the repository uses ID as a tie-breaker.
            second_call_id = _insert_llm_call(
                conn,
                conversation_id,
                call_type="summarization",
                status="success",
                input_tokens=50,
                output_tokens=20,
                created_at=base_time + timedelta(seconds=1),
            )

            third_call_id = _insert_llm_call(
                conn,
                conversation_id,
                call_type="chat",
                status="failed",
                error_message="Test model failure.",
                created_at=base_time + timedelta(seconds=1),
            )

            # The fourth call is the newest.
            newest_call_id = _insert_llm_call(
                conn,
                conversation_id,
                call_type="summarization",
                status="failed",
                error_message="Test summary failure.",
                created_at=base_time + timedelta(seconds=2),
            )

            # Insert a newer record in another conversation.
            # It must not appear in this conversation's history.
            _insert_llm_call(
                conn,
                other_conversation_id,
                created_at=base_time + timedelta(seconds=10),
            )

            # Fetch the complete call history.
            history = get_conversation_llm_calls(
                conn, conversation_id, limit=10
            )

            # Verify newest-first ordering, including the ID tie-breaker.
            assert [call["id"] for call in history] == [
                newest_call_id,
                third_call_id,
                second_call_id,
                oldest_call_id,
            ]

            # Verify both successful and failed calls are included.
            assert {call["status"] for call in history} == {
                "success",
                "failed",
            }

            # Verify that the returned records belong to this conversation.
            assert all(
                call["conversation_id"] == conversation_id
                for call in history
            )

            # Verify the selected record includes its expected metadata.
            failed_call = history[1]
            assert failed_call["call_type"] == "chat"
            assert failed_call["error_message"] == "Test model failure."
            assert failed_call["created_at"] == base_time + timedelta(
                seconds=1
            )

            # Verify pagination starts at the requested offset.
            page = get_conversation_llm_calls(
                conn,
                conversation_id,
                limit=2,
                offset=1,
            )

            assert [call["id"] for call in page] == [
                third_call_id,
                second_call_id,
            ]

            # A nonexistent conversation should return an empty list.
            assert get_conversation_llm_calls(conn, -1) == []

            # Soft-delete the conversation and verify its history is hidden.
            conn.execute(
                """
                UPDATE conversations
                SET deleted_at = clock_timestamp()
                WHERE id = %s
                """,
                (conversation_id,),
            )

            assert get_conversation_llm_calls(
                conn, conversation_id
            ) == []

        finally:
            # Remove both test conversations and their dependent records.
            _cleanup_conversations(conn, conversation_ids)


# TEST: Verify that aggregate counts include all calls, while token totals
# include only successful calls with complete usage information.
def test_get_conversation_token_usage_aggregates_calls(database_pool):
    with database_pool.connection() as conn:
        conversation_ids = []

        try:
            # Create a conversation with successful and failed calls.
            conversation_id = _create_conversation(
                conn, "Token aggregation test"
            )
            conversation_ids.append(conversation_id)

            # Add a successful chat call.
            _insert_llm_call(
                conn,
                conversation_id,
                call_type="chat",
                status="success",
                input_tokens=100,
                output_tokens=30,
            )

            # Add a successful summarization call.
            _insert_llm_call(
                conn,
                conversation_id,
                call_type="summarization",
                status="success",
                input_tokens=40,
                output_tokens=20,
            )

            # Failed calls contribute to call counts, but not token totals.
            _insert_llm_call(
                conn,
                conversation_id,
                call_type="chat",
                status="failed",
                input_tokens=500,
                output_tokens=600,
                error_message="Chat request failed.",
            )

            _insert_llm_call(
                conn,
                conversation_id,
                call_type="summarization",
                status="failed",
                input_tokens=700,
                output_tokens=800,
                error_message="Summarization failed.",
            )

            # Fetch the aggregated statistics.
            usage = get_conversation_token_usage(
                conn, conversation_id
            )

            assert usage is not None

            # All four calls must contribute to call counts.
            assert usage["total_calls"] == 4
            assert usage["successful_calls"] == 2
            assert usage["failed_calls"] == 2

            # Chat and summarization counts include both statuses.
            assert usage["chat_calls"] == 2
            assert usage["summarization_calls"] == 2

            # Token totals must include successful calls only.
            assert usage["total_input_tokens"] == 140
            assert usage["total_output_tokens"] == 50

        finally:
            # Remove the test conversation and its dependent records.
            _cleanup_conversations(conn, conversation_ids)


# TEST: Verify that input and output token totals are evaluated separately.
# A total must be NULL when any successful call is missing that particular
# usage value, but the other complete total should still be calculated.
def test_get_conversation_token_usage_handles_incomplete_usage(database_pool):
    with database_pool.connection() as conn:
        conversation_ids = []

        try:
            # Create two conversations to test missing input and output
            # token usage independently.
            missing_input_conversation = _create_conversation(
                conn, "Missing input usage"
            )
            missing_output_conversation = _create_conversation(
                conn, "Missing output usage"
            )

            conversation_ids.extend(
                [
                    missing_input_conversation,
                    missing_output_conversation,
                ]
            )

            # Both calls succeed, but the second call has no input usage.
            _insert_llm_call(
                conn,
                missing_input_conversation,
                input_tokens=10,
                output_tokens=20,
            )

            _insert_llm_call(
                conn,
                missing_input_conversation,
                input_tokens=None,
                output_tokens=30,
            )

            # Input usage is complete, but the second call has no output usage.
            _insert_llm_call(
                conn,
                missing_output_conversation,
                input_tokens=10,
                output_tokens=20,
            )

            _insert_llm_call(
                conn,
                missing_output_conversation,
                input_tokens=30,
                output_tokens=None,
            )

            # Missing input usage must not produce a misleading partial sum.
            input_usage = get_conversation_token_usage(
                conn, missing_input_conversation
            )

            assert input_usage is not None
            assert input_usage["total_input_tokens"] is None
            assert input_usage["total_output_tokens"] == 50

            # Missing output usage must not affect the complete input total.
            output_usage = get_conversation_token_usage(
                conn, missing_output_conversation
            )

            assert output_usage is not None
            assert output_usage["total_input_tokens"] == 40
            assert output_usage["total_output_tokens"] is None

        finally:
            # Remove both test conversations and their dependent records.
            _cleanup_conversations(conn, conversation_ids)


# TEST: Verify that an active conversation with no LLM calls returns
# zero call counts and NULL token totals. Missing and deleted conversations
# must return None instead.
def test_get_conversation_token_usage_for_empty_or_unavailable_conversation(
    database_pool,
):
    with database_pool.connection() as conn:
        conversation_ids = []

        try:
            # Create an active conversation without any LLM calls.
            empty_conversation_id = _create_conversation(
                conn, "Conversation without LLM calls"
            )
            conversation_ids.append(empty_conversation_id)

            # Create another conversation that will be soft-deleted.
            deleted_conversation_id = _create_conversation(
                conn, "Deleted conversation"
            )
            conversation_ids.append(deleted_conversation_id)

            conn.execute(
                """
                UPDATE conversations
                SET deleted_at = clock_timestamp()
                WHERE id = %s
                """,
                (deleted_conversation_id,),
            )

            # An active conversation without calls should return zero counts.
            empty_usage = get_conversation_token_usage(
                conn, empty_conversation_id
            )

            assert empty_usage is not None
            assert empty_usage["total_calls"] == 0
            assert empty_usage["successful_calls"] == 0
            assert empty_usage["failed_calls"] == 0
            assert empty_usage["chat_calls"] == 0
            assert empty_usage["summarization_calls"] == 0

            # With no successful calls, token totals should be NULL.
            assert empty_usage["total_input_tokens"] is None
            assert empty_usage["total_output_tokens"] is None

            # A soft-deleted conversation should return None.
            assert get_conversation_token_usage(
                conn, deleted_conversation_id
            ) is None

            # A nonexistent conversation should also return None.
            assert get_conversation_token_usage(conn, -1) is None

        finally:
            # Remove both test conversations and their dependent records.
            _cleanup_conversations(conn, conversation_ids)
