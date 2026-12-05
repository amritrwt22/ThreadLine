"""
tests/integration/repositories/test_conversation_repository.py

Integration tests for Threadline's conversation repository.

PURPOSE

Verify that the conversation repository correctly performs database
operations against a real PostgreSQL database. These tests validate
the behaviour of repository functions, including the data they persist,
retrieve, update, and soft-delete.

TESTING APPROACH

1. Use the shared `database_pool` fixture to obtain connections to the
   dedicated `threadline_test` database.
2. Execute the actual repository functions without mocking PostgreSQL
   or database operations.
3. Inspect persisted database records where necessary to verify that
   repository operations produce the expected results.
4. Create and clean up test records so tests remain isolated and do not
   interfere with one another.

TEST COVERAGE

1. Conversation Creation
   Verify default and custom titles, generated IDs, and timestamps.

2. Conversation Retrieval
   Verify retrieval of active conversations and exclusion of
   nonexistent or soft-deleted conversations.

3. Conversation Listing
   Verify ordering by recent activity, exclusion of deleted
   conversations, and LIMIT/OFFSET pagination.

4. Conversation Title Updates
   Verify title changes and timestamp behaviour.

5. Conversation Activity Updates
   Verify that activity timestamps are refreshed only for active
   conversations.

6. Conversation Deletion
   Verify soft deletion, repeated deletion behaviour, and preservation
   of associated messages, summaries, and LLM-call records.

SCOPE

These tests focus on the conversation repository's interaction with
PostgreSQL. They do not test HTTP endpoints, service-layer workflows,
LLM operations, or database connection-pool management.
"""

from datetime import datetime

from backend.db.repositories.conversation_repository import (
    create_conversation,
    delete_conversation,
    get_conversation,
    list_conversations,
    update_conversation_activity,
    update_conversation_title,
)


# Test 1: Verify that conversations are created with the default or
# custom title, unique database-generated IDs, and generated timestamps.
def test_create_conversation(database_pool):
    with database_pool.connection() as conn:

        # Create one conversation without a title to test the default.
        default_conversation = create_conversation(conn)

        # Create another conversation with a custom title.
        custom_conversation = create_conversation(
            conn,
            title="Threadline Integration Test",
        )

        # Both calls must create separate conversations.
        assert default_conversation["id"] != custom_conversation["id"]

        # PostgreSQL SERIAL must generate integer IDs.
        assert isinstance(default_conversation["id"], int)
        assert isinstance(custom_conversation["id"], int)

        # The default title must be applied when no title is supplied.
        assert default_conversation["title"] == "New Conversation"

        # The explicitly supplied title must be persisted.
        assert custom_conversation["title"] == "Threadline Integration Test"

        # PostgreSQL must generate both timestamps on insertion.
        for conversation in (default_conversation, custom_conversation):
            assert isinstance(conversation["created_at"], datetime)
            assert isinstance(conversation["updated_at"], datetime)

        # Both timestamp columns use the transaction timestamp by default.
        assert default_conversation["created_at"] == default_conversation["updated_at"]
        assert custom_conversation["created_at"] == custom_conversation["updated_at"]

        # Remove test records so they do not affect other integration tests.
        conn.execute(
            """
            DELETE FROM conversations
            WHERE id IN (%s, %s);
            """,
            (
                default_conversation["id"],
                custom_conversation["id"],
            ),
        )



# Test 2: Verify that get_conversation retrieves an active conversation
# and returns None for nonexistent or soft-deleted conversations.
def test_get_conversation(database_pool):
    with database_pool.connection() as conn:

        # Create a conversation that we can retrieve.
        conversation = create_conversation(
            conn,
            title="Conversation Retrieval Test",
        )
        conversation_id = conversation["id"]

        # Retrieve the active conversation using its generated ID.
        retrieved = get_conversation(conn, conversation_id)

        # The returned record must match the created conversation.
        assert retrieved == conversation

        # A nonexistent ID must return None.
        assert get_conversation(conn, -1) is None

        # Soft-delete the conversation directly in the database.
        # This prepares the state needed to test retrieval behaviour.
        conn.execute(
            """
            UPDATE conversations
            SET deleted_at = clock_timestamp()
            WHERE id = %s;
            """,
            (conversation_id,),
        )

        # Soft-deleted conversations must not be returned.
        assert get_conversation(conn, conversation_id) is None

        # Physically remove the test record during cleanup.
        conn.execute(
            "DELETE FROM conversations WHERE id = %s;",
            (conversation_id,),
        )


# Test 3: Verify that conversations are listed by latest activity,
# soft-deleted conversations are excluded, and pagination works.
def test_list_conversations(database_pool):
    with database_pool.connection() as conn:

        # Create three active conversations and one to be soft-deleted.
        oldest = create_conversation(conn, "Oldest Activity")
        newest = create_conversation(conn, "Newest Activity")
        middle = create_conversation(conn, "Middle Activity")
        deleted = create_conversation(conn, "Deleted Conversation")

        # Assign controlled timestamps so the expected ordering is deterministic.
        # Far-future timestamps keep these test records ahead of ordinary
        # existing records in the test database.
        test_conversations = [
            (oldest["id"], 30000),
            (middle["id"], 30001),
            (newest["id"], 30002),
            (deleted["id"], 30003),
        ]

        for conversation_id, days_ahead in test_conversations:
            conn.execute(
                """
                UPDATE conversations
                SET updated_at = clock_timestamp() + (%s * INTERVAL '1 day')
                WHERE id = %s;
                """,
                (days_ahead, conversation_id),
            )

        # Soft-delete the fourth conversation.
        conn.execute(
            """
            UPDATE conversations
            SET deleted_at = clock_timestamp()
            WHERE id = %s;
            """,
            (deleted["id"],),
        )

        # Fetch the first page: the two most recently active conversations.
        first_page = list_conversations(conn, limit=2, offset=0)

        assert [row["id"] for row in first_page] == [
            newest["id"],
            middle["id"],
        ]

        # Fetch the next page. The middle conversation should appear again
        # because offset=1 skips only the first result from the full listing.
        second_page = list_conversations(conn, limit=2, offset=1)

        assert [row["id"] for row in second_page] == [
            middle["id"],
            oldest["id"],
        ]

        # The soft-deleted conversation must not appear in either page.
        listed_ids = [
            row["id"]
            for row in first_page + second_page
        ]
        assert deleted["id"] not in listed_ids

        # Remove all records created by this test.
        conn.execute(
            """
            DELETE FROM conversations
            WHERE id = ANY(%s);
            """,
            ([conversation["id"] for conversation in
              [oldest, newest, middle, deleted]],),
        )


# Test 4: Verify that updating a conversation title changes its title
# and activity timestamp without changing its creation timestamp.
def test_update_conversation_title(database_pool):
    with database_pool.connection() as conn:

        # Create a conversation whose title and timestamps we can inspect.
        conversation = create_conversation(
            conn,
            title="Original Title",
        )

        conversation_id = conversation["id"]
        original_created_at = conversation["created_at"]
        original_updated_at = conversation["updated_at"]

        # Update the conversation title.
        updated = update_conversation_title(
            conn,
            conversation_id,
            "Updated Title",
        )

        # The updated record must be returned.
        assert updated is not None
        assert updated["id"] == conversation_id
        assert updated["title"] == "Updated Title"

        # Renaming must refresh the activity timestamp.
        assert updated["updated_at"] > original_updated_at

        # Renaming must not change when the conversation was created.
        assert updated["created_at"] == original_created_at

        # A nonexistent conversation must return None.
        assert update_conversation_title(
            conn,
            -1,
            "Nonexistent Conversation",
        ) is None

        # Remove the test record.
        conn.execute(
            "DELETE FROM conversations WHERE id = %s;",
            (conversation_id,),
        )



# Test 5: Verify that activity updates the timestamp of an active
# conversation and returns False when the conversation is unavailable.
def test_update_conversation_activity(database_pool):
    with database_pool.connection() as conn:

        # Create two conversations: one active and one to be soft-deleted.
        active = create_conversation(conn, "Active Conversation")
        deleted = create_conversation(conn, "Deleted Conversation")

        # Keep the original creation and activity timestamps for comparison.
        original_created_at = active["created_at"]
        original_updated_at = active["updated_at"]

        # Update activity for the active conversation.
        result = update_conversation_activity(conn, active["id"])

        # The operation must report that an active conversation was updated.
        assert result is True

        # Read the record to verify the persisted timestamp.
        updated = get_conversation(conn, active["id"])

        assert updated["updated_at"] > original_updated_at
        assert updated["created_at"] == original_created_at

        # A nonexistent conversation must not be updated.
        assert update_conversation_activity(conn, -1) is False

        # Soft-delete the second conversation directly in the database.
        conn.execute(
            """
            UPDATE conversations
            SET deleted_at = clock_timestamp()
            WHERE id = %s;
            """,
            (deleted["id"],),
        )

        # A soft-deleted conversation is not considered active.
        assert update_conversation_activity(conn, deleted["id"]) is False

        # Remove both test records.
        conn.execute(
            """
            DELETE FROM conversations
            WHERE id IN (%s, %s);
            """,
            (active["id"], deleted["id"]),
        )


# Test 6: Verify that deleting a conversation soft-deletes it,
# preserves its dependent records, and prevents repeated deletion.
def test_delete_conversation(database_pool):
    with database_pool.connection() as conn:

        # Create a conversation to test deletion.
        conversation = create_conversation(
            conn,
            title="Conversation Deletion Test",
        )
        conversation_id = conversation["id"]

        original_created_at = conversation["created_at"]
        original_updated_at = conversation["updated_at"]

        # Create a message associated with this conversation.
        message = conn.execute(
            """
            INSERT INTO messages (conversation_id, role, content)
            VALUES (%s, 'user', %s)
            RETURNING id;
            """,
            (conversation_id, "Test message"),
        ).fetchone()

        message_id = message[0]

        # Create a summary associated with the conversation and message.
        conn.execute(
            """
            INSERT INTO conversation_summaries (
                conversation_id,
                summary,
                through_message_id
            )
            VALUES (%s, %s, %s);
            """,
            (conversation_id, "Test summary", message_id),
        )

        # Create an LLM call associated with the conversation and message.
        conn.execute(
            """
            INSERT INTO llm_calls (
                conversation_id,
                message_id,
                call_type,
                model,
                status
            )
            VALUES (%s, %s, %s, %s, %s);
            """,
            (
                conversation_id,
                message_id,
                "chat",
                "test-model",
                "success",
            ),
        )

        # Soft-delete the conversation.
        assert delete_conversation(conn, conversation_id) is True

        # Read the conversation directly because normal retrieval
        # intentionally hides soft-deleted records.
        deleted = conn.execute(
            """
            SELECT created_at, updated_at, deleted_at
            FROM conversations
            WHERE id = %s;
            """,
            (conversation_id,),
        ).fetchone()

        # The conversation row must still exist.
        assert deleted is not None

        # Deletion must populate deleted_at and refresh updated_at.
        assert deleted[2] is not None
        assert deleted[1] > original_updated_at

        # The original creation timestamp must remain unchanged.
        assert deleted[0] == original_created_at

        # Normal retrieval must no longer return this conversation.
        assert get_conversation(conn, conversation_id) is None

        # Verify that all dependent records still exist.
        dependent_counts = conn.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM messages
                 WHERE conversation_id = %s),
                (SELECT COUNT(*) FROM conversation_summaries
                 WHERE conversation_id = %s),
                (SELECT COUNT(*) FROM llm_calls
                 WHERE conversation_id = %s);
            """,
            (conversation_id, conversation_id, conversation_id),
        ).fetchone()

        assert dependent_counts == (1, 1, 1)

        # A second deletion must not delete or modify the record again.
        assert delete_conversation(conn, conversation_id) is False

        # Physically remove the test conversation.
        # ON DELETE CASCADE cleans up its dependent records.
        conn.execute(
            "DELETE FROM conversations WHERE id = %s;",
            (conversation_id,),
        )
