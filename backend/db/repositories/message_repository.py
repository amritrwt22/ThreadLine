
"""
backend/db/repositories/message_repository.py

The only module responsible for reading and writing message records
in the messages table.

Takes message data from the application and persists it in PostgreSQL.

It does not:
    - Handle HTTP requests or responses.
    - Call Gemini or any other LLM.
    - Receive or process streamed tokens.
    - Decide how frequently streaming content should be persisted.
    - Construct prompts or manage conversation context.
    - Summarize conversation history.
    - Create or manage database connections.
    - Manage transaction boundaries.
    - Update conversation activity timestamps.

A Psycopg connection is always passed to it by the caller.

TRANSACTION OWNERSHIP

    Repository functions execute SQL statements but never explicitly commit
    or roll back transactions.

    The caller owns the transaction boundary.

    When multiple repository operations must succeed or fail together,
    the service wraps them in conn.transaction().

    Examples:

        # T1: Store a user message and refresh conversation activity.

        with conn.transaction():
            message = create_message(
                conn,
                conversation_id,
                "user",
                content,
            )
            update_conversation_activity(conn, conversation_id)


        # T2: Create an assistant message before generation starts.

        with conn.transaction():
            message = create_message(
                conn,
                conversation_id,
                "assistant",
                "",
                "streaming",
            )


        # T3: Persist accumulated streaming content.

        with conn.transaction():
            update_streaming_message_content(
                conn,
                conversation_id,
                message_id,
                accumulated_content,
            )


        # T4: Persist the final response and mark it completed.

        with conn.transaction():
            update_streaming_message_content(
                conn,
                conversation_id,
                message_id,
                final_content,
            )
            update_message_status(
                conn,
                conversation_id,
                message_id,
                "completed",
            )


        # T5: Preserve a partial response when generation fails.

        with conn.transaction():
            update_streaming_message_content(
                conn,
                conversation_id,
                message_id,
                partial_content,
            )
            update_message_status(
                conn,
                conversation_id,
                message_id,
                "failed",
            )


    This ensures that related database changes are committed together.

    For example, the final assistant content and its completed status
    must not be saved independently.

    If an operation fails, the caller can roll back the entire transaction.

    Conversation activity is deliberately not refreshed during assistant
    generation, streaming updates, or failure handling. The service refreshes
    it only when saving a new user message. Title changes are handled by
    the conversation repository.

FUNCTIONS

    create_message
        Insert a new user or assistant message.

    get_message_by_id
        Fetch one message using its conversation ID and message ID.

    get_conversation_messages
        Retrieve paginated conversation history in chronological order.

    get_recent_context_messages
        Retrieve the latest completed messages for LLM context construction.

    get_messages_after_id
        Retrieve completed messages after a conversation summary cutoff.

    update_streaming_message_content
        Persist accumulated content for an assistant message being generated.

    update_message_status
        Mark a streaming assistant message as completed or failed.
        
    get_all_completed_messages
        Retrieve all completed messages for initial LLM context construction
        when no conversation summary exists.

TRANSACTION GROUPING

    T1  store a user message
        create_message                  insert the user message
        update_conversation_activity    refresh parent conversation activity

    T2  start assistant generation
        create_message                  insert an empty streaming message

    T3  persist streaming progress
        update_streaming_message_content
                                        update accumulated response content

    T4  finish assistant generation
        update_streaming_message_content
                                        save the final response content
        update_message_status           mark the response completed

    T5  handle generation failure
        update_streaming_message_content
                                        preserve the partial response
        update_message_status           mark the response failed

    The service layer decides when these transactions begin and commit.

DATABASE DESIGN

    - Message IDs are generated by PostgreSQL using SERIAL.
    - Every message belongs to a conversation through conversation_id.
    - Messages have either the user or assistant role.
    - Message status can be streaming, completed or failed.
    - User messages are stored as completed messages.
    - Assistant messages start as streaming and become completed or failed.
    - token_count stores the token count for an individual message.
    - token_count is nullable when the count is unavailable.
    - created_at is generated by PostgreSQL on insertion.
    - Messages are ordered using their generated integer IDs.
    - The (conversation_id, id) index supports chronological retrieval
      and summary cutoff queries.
    - Messages are preserved when a conversation is soft-deleted.
    - Normal message operations exclude soft-deleted conversations.
    - Failed assistant messages remain available in chat history.
    - Failed and incomplete streaming messages are excluded from LLM context.
    - Original messages are retained even after they are summarized.

RETURN FORMAT

    Database records are returned as Python dictionaries using Psycopg's
    dict_row row factory.

    Missing individual records return None.
    Collection queries return a list, which may be empty.
    Update operations return bool indicating whether a row was updated.
"""

from typing import Any

from psycopg import Connection
from psycopg.rows import dict_row


# ---------------------------------------------------------------------------
# CREATE MESSAGE
# ---------------------------------------------------------------------------


def create_message(conn: Connection, conversation_id: int, role: str, content: str, status: str = "completed", token_count: int | None = None,
) -> int | None:
    """Insert a new message into an active conversation.

    IN
        conn
            An open Psycopg connection. The caller owns the transaction.

        conversation_id
            int, identifier of the conversation receiving the message.

        role
            str, message sender.
            Allowed values: "user" or "assistant".

        content
            str, message text.
            An empty string is allowed when creating a streaming
            assistant message.

        status
            str, initial message status.
            Allowed values: "streaming", "completed" or "failed".
            Defaults to "completed".

        token_count
            int | None, number of tokens in this message's content.
            Defaults to None when the count is unavailable.

    OUT
        int
            The generated ID of the newly created message.

        None
            If the conversation does not exist or is soft-deleted.

    STEPS
        1. Insert a message associated with the supplied conversation.
        2. Only insert if the parent conversation is active.
        3. RETURNING retrieves the generated message ID.

    The message ID is generated by PostgreSQL through the SERIAL sequence.
    The INSERT uses SELECT from conversations to ensure that messages
    cannot be created through this function for soft-deleted conversations.

    If no active conversation matches, the SELECT produces no rows,
    so fetchone() returns None.

    Every call creates a new message. It does not update or reuse
    an existing message.

    The caller decides whether this operation belongs in a larger
    transaction.
    """

    with conn.cursor() as cur:

        # INSERT ... SELECT ensures that the parent conversation exists
        # and is active before inserting the message.
        #
        # RETURNING retrieves the generated ID without requiring
        # a separate SELECT query.
        cur.execute(
            """
            INSERT INTO messages (
                conversation_id,
                role,
                content,
                status,
                token_count
            )
            SELECT id, %s, %s, %s, %s
            FROM conversations
            WHERE id = %s
              AND deleted_at IS NULL
            RETURNING id;
            """,
            (role, content, status, token_count, conversation_id),
        )

        # Return the generated message ID, or None if no row was inserted.
        row = cur.fetchone()
        return row[0] if row else None


# ---------------------------------------------------------------------------
# GET MESSAGE BY ID
# ---------------------------------------------------------------------------

def get_message_by_id(conn: Connection, conversation_id: int, message_id: int,) -> dict[str, Any] | None:
    """Fetch one message using its conversation ID and message ID.

    IN
        conn
            An open Psycopg connection.

        conversation_id
            int, identifier of the conversation containing the message.

        message_id
            int, unique identifier of the message to retrieve.

    OUT
        dict[str, Any] containing:
            id               int
            conversation_id  int
            role             str
            content          str
            status           str
            token_count      int | None
            created_at       datetime

        None if the message does not exist, does not belong to the supplied
        conversation, or its parent conversation is soft-deleted.

    STEPS
        1. SELECT the message matching both supplied IDs.
        2. JOIN conversations to ensure the parent conversation is active.
        3. Return the message as a dictionary, or None if no row matched.

    Both IDs are required.

    Checking conversation_id alongside message_id prevents accidentally
    retrieving a message through the wrong conversation.

    Although message_id is globally unique, the conversation condition
    ensures that the operation is scoped to the intended conversation.

    Failed messages can be retrieved through this function because they
    remain part of the conversation history.

    Soft-deleted conversations are treated as unavailable during normal
    message retrieval.
    """

    with conn.cursor(row_factory=dict_row) as cur:

        # JOIN ensures that messages belonging to soft-deleted conversations
        # are not returned.
        #
        # Both IDs must match. A valid message ID alone is not sufficient
        # because the caller must also identify its parent conversation.
        cur.execute(
            """
            SELECT
                m.id,
                m.conversation_id,
                m.role,
                m.content,
                m.status,
                m.token_count,
                m.created_at
            FROM messages AS m
            JOIN conversations AS c
              ON c.id = m.conversation_id
            WHERE m.id = %s
              AND m.conversation_id = %s
              AND c.deleted_at IS NULL
            """,
            (message_id, conversation_id),
        )

        return cur.fetchone()


# ---------------------------------------------------------------------------
# GET CONVERSATION MESSAGES
# ---------------------------------------------------------------------------

def get_conversation_messages(conn: Connection, conversation_id: int, limit: int = 50, before_message_id: int | None = None,) -> list[dict[str, Any]]:
    """Retrieve paginated messages belonging to an active conversation.

    IN
        conn
            An open Psycopg connection.

        conversation_id
            int, identifier of the conversation whose history is requested.

        limit
            int, maximum number of messages to retrieve.
            Defaults to 50.
            Must be greater than zero.

        before_message_id
            int | None, optional pagination cursor.
            When supplied, retrieve messages with IDs smaller than this ID.
            Defaults to None.

    OUT
        list[dict[str, Any]]

        Each dictionary contains:
            id               int
            conversation_id  int
            role             str
            content          str
            status           str
            token_count      int | None
            created_at       datetime

        An empty list if no messages match the query.

    STEPS
        1. Select messages belonging to the supplied active conversation.
        2. Apply the optional cursor condition.
        3. Retrieve the latest matching messages up to the requested limit.
        4. Return the selected messages in chronological order.

    This function is intended for loading conversation history in the
    chat interface.

    It includes completed, streaming and failed messages because the UI
    should display persisted message records regardless of their status.

    PAGINATION

    Message IDs provide a stable cursor because PostgreSQL generates them
    in increasing sequence order.

    When before_message_id is supplied, only messages with smaller IDs
    are considered.

    Example:

        Message IDs: 1, 2, 3, 4, 5, 6, 7, 8, 9, 10

        limit = 3
        before_message_id = None

        Result: 8, 9, 10

        Next request:

        limit = 3
        before_message_id = 8

        Result: 5, 6, 7

    The query selects messages in descending order first so LIMIT retrieves
    the latest matching records.

    An outer query then reverses the selected records into ascending ID
    order, so the application always receives messages chronologically.

    The service can use the smallest returned message ID as the cursor
    for requesting the preceding page.

    Failed messages are intentionally included here. They are part of
    the user's visible conversation history even though they are not
    included in future LLM context.

    This function retrieves messages only. It does not retrieve summaries
    or construct an LLM prompt.
    """

    with conn.cursor(row_factory=dict_row) as cur:

        # The inner query retrieves the latest matching messages in descending
        # ID order. This ensures LIMIT selects the newest page rather than
        # the oldest messages.
        #
        # The optional cursor condition is scoped to this conversation.
        # Casting the nullable parameter makes its SQL type explicit.
        #
        # The outer query reverses the selected page into chronological order.
        # This means every page is returned oldest-to-newest, even though
        # PostgreSQL selected its rows newest-to-oldest.
        cur.execute(
            """
            SELECT *
            FROM (
                SELECT
                    m.id,
                    m.conversation_id,
                    m.role,
                    m.content,
                    m.status,
                    m.token_count,
                    m.created_at
                FROM messages AS m
                JOIN conversations AS c
                  ON c.id = m.conversation_id
                WHERE m.conversation_id = %s
                  AND c.deleted_at IS NULL
                  AND (
                      %s::INTEGER IS NULL
                      OR m.id < %s
                  )
                ORDER BY m.id DESC
                LIMIT %s
            ) AS message_page
            ORDER BY id ASC
            """,
            (
                conversation_id,
                before_message_id,
                before_message_id,
                limit,
            ),
        )

        return cur.fetchall()


# ---------------------------------------------------------------------------
# GET RECENT CONTEXT MESSAGES
# ---------------------------------------------------------------------------

def get_recent_context_messages(conn: Connection, conversation_id: int, limit: int = 20,) -> list[dict[str, Any]]:
    """Retrieve the latest completed messages for LLM context construction.

    IN
        conn
            An open Psycopg connection.

        conversation_id
            int, identifier of the conversation whose context is required.

        limit
            int, maximum number of completed messages to retrieve.
            Defaults to 20.
            Must be greater than zero.

    OUT
        list[dict[str, Any]]

        Each dictionary contains:
            id               int
            conversation_id  int
            role             str
            content          str
            status           str
            token_count      int | None
            created_at       datetime

        An empty list if no completed messages match the query.

    STEPS
        1. Select completed messages belonging to the active conversation.
        2. Retrieve the latest messages up to the requested limit.
        3. Return them in chronological order.

    This function is intended for constructing the recent-message portion
    of the LLM context.

    Unlike get_conversation_messages(), this function excludes failed
    and incomplete streaming messages.

    Only completed messages are suitable for normal context construction.
    An interrupted assistant response may contain incomplete text, so it
    should not be treated as a finished assistant turn.

    The query selects the latest messages in descending ID order before
    applying LIMIT.

    The outer query restores chronological order for prompt construction.

    This function does not decide the token budget or how many messages
    should be retained. Those decisions belong to the chat service.

    It also does not retrieve the conversation summary.
    The service combines the summary and these recent messages when
    constructing the final prompt.
    """

    with conn.cursor(row_factory=dict_row) as cur:

        # Only completed messages are included in LLM context.
        #
        # This excludes failed responses and assistant messages that were
        # left in streaming status after an interrupted generation.
        #
        # Select newest messages first to apply LIMIT correctly, then
        # return the selected messages in chronological order.
        cur.execute(
            """
            SELECT *
            FROM (
                SELECT
                    m.id,
                    m.conversation_id,
                    m.role,
                    m.content,
                    m.status,
                    m.token_count,
                    m.created_at
                FROM messages AS m
                JOIN conversations AS c
                  ON c.id = m.conversation_id
                WHERE m.conversation_id = %s
                  AND c.deleted_at IS NULL
                  AND m.status = 'completed'
                ORDER BY m.id DESC
                LIMIT %s
            ) AS recent_messages
            ORDER BY id ASC
            """,
            (conversation_id, limit),
        )

        return cur.fetchall()


# ---------------------------------------------------------------------------
# GET MESSAGES AFTER SUMMARY CUTOFF
# ---------------------------------------------------------------------------


def get_messages_after_id(
    conn: Connection,
    conversation_id: int,
    through_message_id: int,
) -> list[dict[str, Any]]:
    """Retrieve completed messages after a conversation summary cutoff.

    IN
        conn
            An open Psycopg connection.

        conversation_id
            int, identifier of the conversation whose messages are required.

        through_message_id
            int, ID of the last message included in the existing summary.

    OUT
        list[dict[str, Any]]

        Each dictionary contains:
            id               int
            conversation_id  int
            role             str
            content          str
            status           str
            token_count      int | None
            created_at       datetime

        An empty list if no completed messages exist after the cutoff.

    STEPS
        1. Select messages belonging to the supplied active conversation.
        2. Exclude messages whose IDs are at or before the summary cutoff.
        3. Exclude failed and incomplete streaming messages.
        4. Return the remaining messages in chronological order.

    This function supports the summary-based context management strategy.

    Example:

        Existing summary covers messages 1 through 70.

        through_message_id = 70

        This function retrieves completed messages with IDs greater than 70.

    The summary stores through_message_id so the service knows exactly
    which original messages are already represented in the summary.

    The comparison uses message IDs rather than timestamps because IDs
    provide an unambiguous ordering within a conversation.

    The cutoff is exclusive:

        id <= through_message_id
            Already represented in the summary. Excluded.

        id > through_message_id
            Created after the summary cutoff. Eligible for retrieval.

    Original messages are never deleted after summarization.

    Failed and incomplete streaming messages are excluded because they
    should not be included in future LLM context.

    This function does not generate or update summaries. That responsibility
    belongs to the chat service and summary repository.
    """

    with conn.cursor(row_factory=dict_row) as cur:

        # The composite index on (conversation_id, id) supports filtering
        # by conversation and retrieving messages after a particular ID.
        #
        # The strict greater-than condition prevents messages already
        # represented in the summary from being included again.
        #
        # Only completed messages are eligible for LLM context.
        cur.execute(
            """
            SELECT
                m.id,
                m.conversation_id,
                m.role,
                m.content,
                m.status,
                m.token_count,
                m.created_at
            FROM messages AS m
            JOIN conversations AS c
              ON c.id = m.conversation_id
            WHERE m.conversation_id = %s
              AND c.deleted_at IS NULL
              AND m.id > %s
              AND m.status = 'completed'
            ORDER BY m.id ASC
            """,
            (conversation_id, through_message_id),
        )

        return cur.fetchall()


# ---------------------------------------------------------------------------
# UPDATE STREAMING MESSAGE CONTENT
# ---------------------------------------------------------------------------

def update_streaming_message_content(
    conn: Connection,
    conversation_id: int,
    message_id: int,
    content: str,
) -> bool:
    """Persist accumulated content for an assistant message being generated.

    IN
        conn
            An open Psycopg connection. The caller owns the transaction.

        conversation_id
            int, identifier of the conversation containing the message.

        message_id
            int, identifier of the assistant message being updated.

        content
            str, complete accumulated response content at this point
            in generation.

    OUT
        bool

        True  - The streaming assistant message was updated.
        False - No matching active streaming assistant message existed.

    STEPS
        1. UPDATE content for the matching assistant message.
        2. Require the message to belong to the supplied active conversation.
        3. Require the current message status to be streaming.
        4. Use rowcount to determine whether a message was updated.

    Gemini sends response chunks progressively.

    The chat service accumulates those chunks in memory and periodically
    calls this function with the complete accumulated content.

    Example:

        First update:
            "PostgreSQL indexes"

        Second update:
            "PostgreSQL indexes are data structures"

        Third update:
            "PostgreSQL indexes are data structures that speed up queries."

    Each call replaces content with the latest accumulated response.
    It does not append the new text to the existing database content.

    This is intentional because the service sends the complete accumulated
    content, not just the latest chunk.

    Only assistant messages with streaming status can be updated.

    This prevents:
        - Updating user messages.
        - Modifying already completed responses.
        - Modifying failed responses.
        - Updating a message through the wrong conversation.

    This function does not decide how frequently updates should occur.
    The chat service controls persistence frequency.

    Updating streaming content does not refresh conversation activity.
    The caller owns the transaction. Periodic updates can be committed
    independently, preserving progress if a later generation step fails.
    """

    with conn.cursor() as cur:

        # The JOIN ensures that the parent conversation is still active.
        #
        # Requiring role = 'assistant' and status = 'streaming' prevents
        # this function from modifying user messages or terminal responses.
        #
        # content is replaced with the complete accumulated response.
        cur.execute(
            """
            UPDATE messages AS m
            SET content = %s
            FROM conversations AS c
            WHERE m.conversation_id = c.id
              AND c.deleted_at IS NULL
              AND m.id = %s
              AND m.conversation_id = %s
              AND m.role = 'assistant'
              AND m.status = 'streaming'
            """,
            (content, message_id, conversation_id),
        )

        # rowcount is 1 when the streaming message was updated,
        # and 0 when no matching message existed.
        return cur.rowcount > 0


# ---------------------------------------------------------------------------
# UPDATE MESSAGE STATUS
# ---------------------------------------------------------------------------

def update_message_status(
    conn: Connection,
    conversation_id: int,
    message_id: int,
    status: str,
) -> bool:
    """Mark a streaming assistant message as completed or failed.

    IN
        conn
            An open Psycopg connection. The caller owns the transaction.

        conversation_id
            int, identifier of the conversation containing the message.

        message_id
            int, identifier of the assistant message whose status changes.

        status
            str, final message status.
            Allowed values: "completed" or "failed".

    OUT
        bool

        True  - The streaming assistant message was updated.
        False - No matching active streaming assistant message existed,
                or the supplied status was not a valid final status.

    STEPS
        1. UPDATE the status of the matching assistant message.
        2. Only allow transitions from streaming to completed or failed.
        3. Use rowcount to determine whether a message was updated.

    An assistant message is initially created with streaming status.

    When generation succeeds:
        streaming -> completed

    When generation fails:
        streaming -> failed

    Both completed and failed are terminal states in the current MVP.

    This function only updates the status. It does not modify message content.

    The service should persist the latest accumulated content separately
    using update_streaming_message_content() before changing the status.

    This allows the final content update and status transition to happen
    in the same transaction.

    Failed messages retain their partial content and remain available
    in conversation history.

    They are excluded from future LLM context by the context retrieval
    functions.

    Repeated status updates are not treated as successful. Once a message
    leaves streaming status, it cannot be changed through this function.

    Changing message status does not refresh conversation activity.
    """

    with conn.cursor() as cur:

        # Only assistant messages currently being generated can transition
        # to a terminal status.
        #
        # The additional status condition prevents callers from changing
        # a message back to streaming or supplying another invalid status.
        #
        # The database CHECK constraint provides a second layer of
        # protection for the allowed message status values.
        cur.execute(
            """
            UPDATE messages AS m
            SET status = %s
            FROM conversations AS c
            WHERE m.conversation_id = c.id
              AND c.deleted_at IS NULL
              AND m.id = %s
              AND m.conversation_id = %s
              AND m.role = 'assistant'
              AND m.status = 'streaming'
              AND %s IN ('completed', 'failed')
            """,
            (status, message_id, conversation_id, status),
        )

        # rowcount is 1 when the status transition succeeded,
        # and 0 when no eligible streaming message matched.
        return cur.rowcount > 0


# ---------------------------------------------------------------------------
# GET ALL COMPLETED MESSAGES
# ---------------------------------------------------------------------------

def get_all_completed_messages(
    conn: Connection,
    conversation_id: int,
) -> list[dict[str, Any]]:
    """Retrieve all completed messages belonging to an active conversation.

    IN
        conn
            An open Psycopg connection.

        conversation_id
            int, identifier of the conversation whose messages are required.

    OUT
        list[dict[str, Any]]

        Each dictionary contains:
            id               int
            conversation_id  int
            role             str
            content          str
            status           str
            token_count      int | None
            created_at       datetime

        An empty list if no completed messages match the query.

    STEPS
        1. Select completed messages belonging to the supplied conversation.
        2. Exclude messages belonging to soft-deleted conversations.
        3. Return all matching messages in chronological order.

    This function is intended for constructing LLM context when no
    conversation summary exists.

    Unlike get_recent_context_messages(), this function does not apply
    a LIMIT. It retrieves the entire completed message history.

    Failed and incomplete streaming messages are excluded because they
    should not be included in LLM context.

    Messages are returned in ascending ID order to preserve chronological
    conversation history.

    This function retrieves messages only. It does not retrieve summaries
    or construct an LLM prompt.
    """

    with conn.cursor(row_factory=dict_row) as cur:

        # Only completed messages are included in LLM context.
        #
        # The JOIN ensures that messages belonging to soft-deleted
        # conversations are excluded.
        #
        # No LIMIT is applied because the entire completed history
        # is required when a conversation has no existing summary.
        #
        # Ascending ID order preserves chronological message order.
        cur.execute(
            """
            SELECT
                m.id,
                m.conversation_id,
                m.role,
                m.content,
                m.status,
                m.token_count,
                m.created_at
            FROM messages AS m
            JOIN conversations AS c
              ON c.id = m.conversation_id
            WHERE m.conversation_id = %s
              AND c.deleted_at IS NULL
              AND m.status = 'completed'
            ORDER BY m.id ASC
            """,
            (conversation_id,),
        )

        return cur.fetchall()