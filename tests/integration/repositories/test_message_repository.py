
"""
tests/integration/repositories/test_message_repository.py

Integration tests for Threadline's message repository.

PURPOSE

Verify that the message repository correctly persists, retrieves, and
updates conversation messages using a real PostgreSQL database.

TESTING APPROACH

1. Use the shared database_pool fixture to connect to the dedicated
   threadline_test database.
2. Execute the actual repository functions without mocking database
   operations.
3. Inspect persisted records to verify that database changes are correct.
4. Create test conversations and remove them after each test.
   Physical deletion during cleanup also removes their dependent messages.

TEST COVERAGE

1. Message Creation
   Verify message insertion, generated IDs, default status, and handling
   of nonexistent or soft-deleted conversations.

2. Message Retrieval
   Verify retrieval by message ID and conversation ID, including
   failed messages and unavailable conversations.

3. Conversation Message History
   Verify chronological ordering, pagination, and inclusion of messages
   regardless of their processing status.

4. Recent Context Messages
   Verify that only completed messages are returned for LLM context,
   in chronological order, subject to the requested limit.

5. Messages After Summary Cutoff
   Verify exclusive summary checkpoints and exclusion of incomplete
   or failed messages.

6. Streaming Message Content Updates
   Verify accumulated content replacement and restrictions on which
   messages can be updated.

7. Message Status Updates
   Verify streaming-to-completed and streaming-to-failed transitions,
   including rejection of invalid or repeated transitions.

8. Message Token Counts
   Verify that token counts are correctly returned for messages,
   including messages whose token count is NULL.

SCOPE

These tests focus on message persistence and retrieval at the
repository layer. They do not test HTTP endpoints, LLM generation,
streaming orchestration, or service-level transaction workflows.
"""

from datetime import datetime

from backend.db.repositories.conversation_repository import (
    create_conversation,
)
from backend.db.repositories.message_repository import (
    create_message,
    get_message_by_id,
    get_conversation_messages,
    get_recent_context_messages,
    get_messages_after_id,
    update_streaming_message_content,
    update_message_status,
)


# Test 1: Verify that messages are created with generated IDs,
# the expected content and role, and the correct initial status.
def test_create_message(database_pool):
    with database_pool.connection() as conn:

        # Create an active conversation to hold the test messages.
        conversation = create_conversation(conn)
        conversation_id = conversation["id"]

        # Create a user message without explicitly supplying a status.
        # The repository should use its default status: completed.
        user_message_id = create_message(
            conn,
            conversation_id,
            "user",
            "Hello Threadline",
        )

        # Create an empty assistant message with streaming status.
        streaming_message_id = create_message(
            conn,
            conversation_id,
            "assistant",
            "",
            status="streaming",
        )

        # Both insertions must return distinct integer message IDs.
        assert isinstance(user_message_id, int)
        assert isinstance(streaming_message_id, int)
        assert user_message_id != streaming_message_id

        # Read the persisted records directly from PostgreSQL.
        messages = conn.execute(
            """
            SELECT id, conversation_id, role, content, status, created_at
            FROM messages
            WHERE id IN (%s, %s)
            ORDER BY id;
            """,
            (user_message_id, streaming_message_id),
        ).fetchall()

        # Both messages must have been persisted.
        assert len(messages) == 2

        # Verify the user message and its default status.
        assert messages[0][:5] == (
            user_message_id,
            conversation_id,
            "user",
            "Hello Threadline",
            "completed",
        )

        # Verify the empty streaming assistant message.
        assert messages[1][:5] == (
            streaming_message_id,
            conversation_id,
            "assistant",
            "",
            "streaming",
        )

        # PostgreSQL must generate the message creation timestamp.
        assert isinstance(messages[0][5], datetime)
        assert isinstance(messages[1][5], datetime)

        # A message cannot be created for a nonexistent conversation.
        assert create_message(
            conn,
            -1,
            "user",
            "Invalid conversation",
        ) is None

        # Create another conversation and mark it as soft-deleted.
        deleted_conversation = create_conversation(conn)
        deleted_conversation_id = deleted_conversation["id"]

        conn.execute(
            """
            UPDATE conversations
            SET deleted_at = clock_timestamp()
            WHERE id = %s;
            """,
            (deleted_conversation_id,),
        )

        # A message cannot be created for a soft-deleted conversation.
        assert create_message(
            conn,
            deleted_conversation_id,
            "user",
            "Message for deleted conversation",
        ) is None

        # Remove both test conversations and their dependent messages.
        conn.execute(
            """
            DELETE FROM conversations
            WHERE id IN (%s, %s);
            """,
            (conversation_id, deleted_conversation_id),
        )


# Test 2: Verify that a message can be retrieved using both its message ID
# and conversation ID, and that unavailable messages return None.
def test_get_message_by_id(database_pool):
    with database_pool.connection() as conn:

        # Create two conversations to verify conversation-level scoping.
        conversation = create_conversation(conn)
        other_conversation = create_conversation(conn)

        conversation_id = conversation["id"]
        other_conversation_id = other_conversation["id"]

        # Create a failed assistant message.
        message_id = create_message(
            conn,
            conversation_id,
            "assistant",
            "Partial response before failure",
            status="failed",
        )

        # Retrieve the message using its correct conversation and message IDs.
        message = get_message_by_id(
            conn,
            conversation_id,
            message_id,
        )

        # Verify the returned record.
        assert message is not None
        assert message["id"] == message_id
        assert message["conversation_id"] == conversation_id
        assert message["role"] == "assistant"
        assert message["content"] == "Partial response before failure"
        assert message["status"] == "failed"
        assert isinstance(message["created_at"], datetime)

        # A valid message ID must not be retrievable through another
        # conversation's ID.
        assert get_message_by_id(
            conn,
            other_conversation_id,
            message_id,
        ) is None

        # A nonexistent message ID must return None.
        assert get_message_by_id(
            conn,
            conversation_id,
            -1,
        ) is None

        # Soft-delete the parent conversation.
        conn.execute(
            """
            UPDATE conversations
            SET deleted_at = clock_timestamp()
            WHERE id = %s;
            """,
            (conversation_id,),
        )

        # Messages belonging to soft-deleted conversations are unavailable.
        assert get_message_by_id(
            conn,
            conversation_id,
            message_id,
        ) is None

        # Remove both test conversations.
        conn.execute(
            """
            DELETE FROM conversations
            WHERE id IN (%s, %s);
            """,
            (conversation_id, other_conversation_id),
        )


# Test 3: Verify that conversation history is returned chronologically,
# supports cursor-based pagination, and includes all message statuses.
def test_get_conversation_messages(database_pool):
    with database_pool.connection() as conn:

        # Create a conversation for the test message history.
        conversation = create_conversation(conn)
        conversation_id = conversation["id"]

        # Insert messages with different roles and processing statuses.
        # Their generated IDs establish the expected chronological order.
        message_ids = [
            create_message(conn, conversation_id, "user", "Message 1"),
            create_message(
                conn, conversation_id, "assistant", "", status="streaming"
            ),
            create_message(
                conn, conversation_id, "assistant",
                "Partial response", status="failed"
            ),
            create_message(conn, conversation_id, "user", "Message 4"),
            create_message(conn, conversation_id, "assistant", "Message 5"),
        ]

        # Retrieve the latest three messages.
        # They must still be returned in ascending ID order.
        latest_page = get_conversation_messages(
            conn,
            conversation_id,
            limit=3,
        )

        assert [message["id"] for message in latest_page] == message_ids[2:]

        # History retrieval must include failed and streaming messages.
        assert [message["status"] for message in latest_page] == [
            "failed",
            "completed",
            "completed",
        ]

        # Use the first ID from the latest page as the cursor.
        # The next request must return older messages only.
        older_page = get_conversation_messages(
            conn,
            conversation_id,
            limit=3,
            before_message_id=latest_page[0]["id"],
        )

        assert [message["id"] for message in older_page] == message_ids[:2]

        # Streaming messages must also remain available in conversation history.
        assert older_page[1]["status"] == "streaming"

        # Verify that every returned message belongs to the requested conversation.
        for message in latest_page + older_page:
            assert message["conversation_id"] == conversation_id

        # Remove the test conversation and its messages.
        conn.execute(
            "DELETE FROM conversations WHERE id = %s;",
            (conversation_id,),
        )


# Test 4: Verify that recent context retrieval returns only completed
# messages, selects the latest eligible records, and preserves their order.
def test_get_recent_context_messages(database_pool):
    with database_pool.connection() as conn:

        # Create a conversation for the context messages.
        conversation = create_conversation(conn)
        conversation_id = conversation["id"]

        # Insert messages with mixed processing statuses.
        first = create_message(
            conn, conversation_id, "user", "Completed message 1"
        )
        create_message(
            conn, conversation_id, "assistant",
            "Failed response", status="failed"
        )
        third = create_message(
            conn, conversation_id, "user", "Completed message 3"
        )
        create_message(
            conn, conversation_id, "assistant",
            "Incomplete response", status="streaming"
        )
        fifth = create_message(
            conn, conversation_id, "assistant", "Completed message 5"
        )

        # Request the two most recent completed messages.
        recent_messages = get_recent_context_messages(
            conn,
            conversation_id,
            limit=2,
        )

        # Failed and streaming messages must not enter LLM context.
        assert [message["id"] for message in recent_messages] == [
            third,
            fifth,
        ]

        # Every returned message must have completed status.
        assert all(
            message["status"] == "completed"
            for message in recent_messages
        )

        # Results must be returned in chronological order.
        assert recent_messages[0]["id"] < recent_messages[1]["id"]

        # The older completed message must not appear in this limited result.
        assert first not in [
            message["id"] for message in recent_messages
        ]

        # Soft-delete the conversation.
        conn.execute(
            """
            UPDATE conversations
            SET deleted_at = clock_timestamp()
            WHERE id = %s;
            """,
            (conversation_id,),
        )

        # A deleted conversation must not contribute messages to LLM context.
        assert get_recent_context_messages(
            conn,
            conversation_id,
            limit=5,
        ) == []

        # Remove the test conversation and its messages.
        conn.execute(
            "DELETE FROM conversations WHERE id = %s;",
            (conversation_id,),
        )


# Test 5: Verify that messages after a summary checkpoint are retrieved
# exclusively, in chronological order, while incomplete messages are excluded.
def test_get_messages_after_id(database_pool):
    with database_pool.connection() as conn:

        # Create a conversation for testing summary checkpoint retrieval.
        conversation = create_conversation(conn)
        conversation_id = conversation["id"]

        # Insert messages before, at, and after the intended cutoff.
        create_message(conn, conversation_id, "user", "Before cutoff")

        cutoff_message_id = create_message(
            conn,
            conversation_id,
            "assistant",
            "Included in existing summary",
        )

        # These messages are after the cutoff but are not completed.
        create_message(
            conn, conversation_id, "assistant",
            "Failed response", status="failed"
        )
        create_message(
            conn, conversation_id, "assistant",
            "Streaming response", status="streaming"
        )

        # These completed messages are eligible for context retrieval.
        expected_ids = [
            create_message(
                conn, conversation_id, "user", "After cutoff 1"
            ),
            create_message(
                conn, conversation_id, "assistant", "After cutoff 2"
            ),
        ]

        # Add a failed message after the eligible messages.
        create_message(
            conn, conversation_id, "assistant",
            "Another failed response", status="failed"
        )

        # Retrieve completed messages strictly after the summary checkpoint.
        messages = get_messages_after_id(
            conn,
            conversation_id,
            cutoff_message_id,
        )

        # Only completed messages after the exclusive cutoff are returned.
        assert [message["id"] for message in messages] == expected_ids

        assert all(
            message["status"] == "completed"
            for message in messages
        )

        # There are no eligible completed messages after the final failed message.
        final_message_id = conn.execute(
            """
            SELECT MAX(id)
            FROM messages
            WHERE conversation_id = %s;
            """,
            (conversation_id,),
        ).fetchone()[0]

        assert get_messages_after_id(
            conn,
            conversation_id,
            final_message_id - 1,
        ) == []

        # Remove the test conversation and its messages.
        conn.execute(
            "DELETE FROM conversations WHERE id = %s;",
            (conversation_id,),
        )


# Test 6: Verify that streaming content can be replaced with accumulated
# content, but only for an active assistant message in streaming status.
def test_update_streaming_message_content(database_pool):
    with database_pool.connection() as conn:

        # Create two conversations to test conversation-level scoping.
        conversation = create_conversation(conn)
        other_conversation = create_conversation(conn)

        conversation_id = conversation["id"]
        other_conversation_id = other_conversation["id"]

        # Create messages in different states.
        streaming_message_id = create_message(
            conn,
            conversation_id,
            "assistant",
            "",
            status="streaming",
        )

        user_message_id = create_message(
            conn,
            conversation_id,
            "user",
            "User message",
        )

        completed_message_id = create_message(
            conn,
            conversation_id,
            "assistant",
            "Completed response",
            status="completed",
        )

        failed_message_id = create_message(
            conn,
            conversation_id,
            "assistant",
            "Failed response",
            status="failed",
        )

        # Record the original conversation activity timestamp.
        original_activity = conn.execute(
            """
            SELECT updated_at
            FROM conversations
            WHERE id = %s;
            """,
            (conversation_id,),
        ).fetchone()[0]

        # Persist the first accumulated response.
        assert update_streaming_message_content(
            conn,
            conversation_id,
            streaming_message_id,
            "First partial response",
        ) is True

        # Persist the complete accumulated response.
        # This must replace the previous content, not append to it.
        assert update_streaming_message_content(
            conn,
            conversation_id,
            streaming_message_id,
            "Complete accumulated response",
        ) is True

        # Retrieve the updated message to verify the final persisted content.
        updated_message = get_message_by_id(
            conn,
            conversation_id,
            streaming_message_id,
        )

        assert updated_message["content"] == "Complete accumulated response"

        # User messages cannot be updated through the streaming update function.
        assert update_streaming_message_content(
            conn,
            conversation_id,
            user_message_id,
            "Attempted user message update",
        ) is False

        # Completed and failed assistant messages cannot be modified.
        assert update_streaming_message_content(
            conn,
            conversation_id,
            completed_message_id,
            "Attempted completed message update",
        ) is False

        assert update_streaming_message_content(
            conn,
            conversation_id,
            failed_message_id,
            "Attempted failed message update",
        ) is False

        # A message cannot be updated through the wrong conversation ID.
        assert update_streaming_message_content(
            conn,
            other_conversation_id,
            streaming_message_id,
            "Attempted update through another conversation",
        ) is False

        # Streaming progress must not refresh conversation activity.
        updated_activity = conn.execute(
            """
            SELECT updated_at
            FROM conversations
            WHERE id = %s;
            """,
            (conversation_id,),
        ).fetchone()[0]

        assert updated_activity == original_activity

        # Soft-delete the conversation and retry the streaming update.
        conn.execute(
            """
            UPDATE conversations
            SET deleted_at = clock_timestamp()
            WHERE id = %s;
            """,
            (conversation_id,),
        )

        assert update_streaming_message_content(
            conn,
            conversation_id,
            streaming_message_id,
            "Update after deletion",
        ) is False

        # Confirm that the previously persisted content was not modified.
        persisted_content = conn.execute(
            """
            SELECT content
            FROM messages
            WHERE id = %s;
            """,
            (streaming_message_id,),
        ).fetchone()[0]

        assert persisted_content == "Complete accumulated response"

        # Remove both test conversations and their messages.
        conn.execute(
            """
            DELETE FROM conversations
            WHERE id IN (%s, %s);
            """,
            (conversation_id, other_conversation_id),
        )


# Test 7: Verify valid streaming-to-completed and streaming-to-failed
# transitions, while rejecting invalid and repeated status updates.
def test_update_message_status(database_pool):
    with database_pool.connection() as conn:

        # Create conversations for active and soft-deleted message cases.
        conversation = create_conversation(conn)
        other_conversation = create_conversation(conn)
        deleted_conversation = create_conversation(conn)

        conversation_id = conversation["id"]
        other_conversation_id = other_conversation["id"]
        deleted_conversation_id = deleted_conversation["id"]

        # Create two assistant messages that are currently streaming.
        completed_message_id = create_message(
            conn,
            conversation_id,
            "assistant",
            "Successful response",
            status="streaming",
        )

        failed_message_id = create_message(
            conn,
            conversation_id,
            "assistant",
            "Partial response",
            status="streaming",
        )

        # Create a user message and an already completed assistant message.
        user_message_id = create_message(
            conn,
            conversation_id,
            "user",
            "User message",
        )

        already_completed_id = create_message(
            conn,
            conversation_id,
            "assistant",
            "Already completed",
            status="completed",
        )

        # Create a streaming message under the conversation that will be deleted.
        deleted_message_id = create_message(
            conn,
            deleted_conversation_id,
            "assistant",
            "Streaming response",
            status="streaming",
        )

        # Record conversation activity before status transitions.
        original_activity = conn.execute(
            """
            SELECT updated_at
            FROM conversations
            WHERE id = %s;
            """,
            (conversation_id,),
        ).fetchone()[0]

        # A streaming assistant message can transition to completed.
        assert update_message_status(
            conn,
            conversation_id,
            completed_message_id,
            "completed",
        ) is True

        # Another streaming assistant message can transition to failed.
        assert update_message_status(
            conn,
            conversation_id,
            failed_message_id,
            "failed",
        ) is True

        # Verify that both status changes were persisted.
        updated_messages = conn.execute(
            """
            SELECT id, content, status
            FROM messages
            WHERE id IN (%s, %s)
            ORDER BY id;
            """,
            (completed_message_id, failed_message_id),
        ).fetchall()

        assert updated_messages == [
            (completed_message_id, "Successful response", "completed"),
            (failed_message_id, "Partial response", "failed"),
        ]

        # Content must remain unchanged because this function updates
        # message status only.
        # Neither terminal status can be changed again.
        assert update_message_status(
            conn,
            conversation_id,
            completed_message_id,
            "failed",
        ) is False

        assert update_message_status(
            conn,
            conversation_id,
            failed_message_id,
            "completed",
        ) is False

        # A message cannot transition back to streaming.
        assert update_message_status(
            conn,
            conversation_id,
            completed_message_id,
            "streaming",
        ) is False

        # User messages cannot be updated through this function.
        assert update_message_status(
            conn,
            conversation_id,
            user_message_id,
            "failed",
        ) is False

        # An already completed message cannot transition again.
        assert update_message_status(
            conn,
            conversation_id,
            already_completed_id,
            "failed",
        ) is False

        # A message cannot be updated using another conversation's ID.
        assert update_message_status(
            conn,
            other_conversation_id,
            deleted_message_id,
            "completed",
        ) is False

        # Soft-delete the third conversation.
        conn.execute(
            """
            UPDATE conversations
            SET deleted_at = clock_timestamp()
            WHERE id = %s;
            """,
            (deleted_conversation_id,),
        )

        # A streaming message under a deleted conversation cannot transition.
        assert update_message_status(
            conn,
            deleted_conversation_id,
            deleted_message_id,
            "completed",
        ) is False

        # Updating message status must not refresh conversation activity.
        updated_activity = conn.execute(
            """
            SELECT updated_at
            FROM conversations
            WHERE id = %s;
            """,
            (conversation_id,),
        ).fetchone()[0]

        assert updated_activity == original_activity

        # Remove all test conversations and their dependent messages.
        conn.execute(
            """
            DELETE FROM conversations
            WHERE id IN (%s, %s, %s);
            """,
            (
                conversation_id,
                other_conversation_id,
                deleted_conversation_id,
            ),
        )
        
# Test 8: Verify that messages retrieved after a summary checkpoint
# include their persisted token counts, including NULL values.
def test_get_messages_after_id_includes_token_count(database_pool):
    with database_pool.connection() as conn:

        # Create a conversation for testing message token counts.
        conversation = create_conversation(conn)
        conversation_id = conversation["id"]

        # Create a message that acts as the summary checkpoint.
        cutoff_message_id = create_message(
            conn,
            conversation_id,
            "assistant",
            "Included in existing summary",
        )

        # Create a completed user message with a known token count.
        message_with_count_id = create_message(
            conn,
            conversation_id,
            "user",
            "Message with token count",
            token_count=6,
        )

        # Create a completed assistant message without a token count.
        message_without_count_id = create_message(
            conn,
            conversation_id,
            "assistant",
            "Message without token count",
            token_count=None,
        )

        # Retrieve completed messages after the summary checkpoint.
        messages = get_messages_after_id(
            conn,
            conversation_id,
            cutoff_message_id,
        )

        # Verify that both messages are returned in chronological order.
        assert [message["id"] for message in messages] == [
            message_with_count_id,
            message_without_count_id,
        ]

        # Verify that persisted token counts are returned correctly.
        assert [message["token_count"] for message in messages] == [
            6,
            None,
        ]

        # Remove the test conversation and its dependent messages.
        conn.execute(
            "DELETE FROM conversations WHERE id = %s;",
            (conversation_id,),
        )