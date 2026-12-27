"""
backend/db/repositories/message_repository.py

The only module responsible for reading and writing records in the
messages table.

Takes message data from the application and persists it in PostgreSQL.

RESPONSIBILITIES

    - Insert and retrieve conversation messages.
    - Retrieve completed messages for LLM context construction.
    - Persist the final assistant response, token count and terminal status.
    - Store token counts supplied by the service layer.

BOUNDARIES

This module does not:
    - Handle HTTP requests or responses.
    - Call Gemini or any other LLM.
    - Receive or process streamed tokens.
    - Persist intermediate response chunks.
    - Construct prompts or manage conversation context.
    - Summarize conversation history.
    - Create database connections or manage transactions.
    - Update conversation activity timestamps.

A Psycopg connection is always passed to repository functions by the caller.

TRANSACTION OWNERSHIP

    Repository functions execute SQL statements but never explicitly commit
    or roll back transactions.

    The caller owns the transaction boundary and uses conn.transaction()
    when multiple database operations must succeed or fail together.

    The final assistant response content, token count and terminal status
    are persisted together. On successful completion, the service also
    increments the conversation's unsummarized token counter in the same
    transaction.

MESSAGE CREATION AND TOKEN COUNTING

    User message:

        1. The service obtains the token count using Gemini's count_tokens()
           API before persisting the message.
        2. create_message() inserts the user message with completed status
           and its token_count.

    Assistant response lifecycle:

        1. create_message() inserts an empty assistant message with
           streaming status and a NULL token_count.
        2. The service streams generated chunks to the frontend and
           accumulates the complete response in memory. No database updates
           occur while generation is in progress.
        3. On success, the service obtains the output token count from
           Gemini's usage metadata, falling back to count_tokens() when
           needed, then finalizes the message as completed.
        4. On failure, the service finalizes the message with any partial
           content, a NULL token_count and failed status.

    finalize_assistant_message() persists the content, token_count and
    terminal status together in one UPDATE. Failed messages remain visible
    in conversation history but are excluded from normal LLM context.

    Token counts are calculated by the service and stored by the repository.
    A NULL token_count means the count is unavailable; it does not mean zero.

FUNCTIONS

    create_message
        Insert one message into an active conversation.
        Generate a new turn_id when none is supplied, or reuse a supplied
        turn_id to associate the message with an existing turn.
        Return both the generated message ID and turn ID.

    get_message_by_id
        Fetch one message using its conversation ID and message ID.

    get_conversation_messages
        Retrieve paginated conversation history, including failed and
        streaming messages for display in the chat interface.

    get_recent_context_messages
        Retrieve the latest completed messages for LLM context construction.

    get_messages_after_id
        Retrieve completed messages after a conversation summary checkpoint.

    finalize_assistant_message
        Persist the final assistant content, token count and terminal status
        in a single guarded UPDATE.

    get_all_completed_messages
        Retrieve all completed messages for initial LLM context construction
        when no conversation summary exists.

    get_messages_for_summarization
        Select the oldest complete user-assistant exchanges after the
        existing summary checkpoint until the target token count is reached.
        Handle unknown token counts without treating them as zero.

    has_active_assistant_generation
        Check whether an active assistant generation exists in a conversation
    
TRANSACTION GROUPING

    T1  accept and persist a chat turn
        lock_active_conversation       lock the active conversation row
        validate expected turn ID     reject stale tabs
        check active generation       reject if another response is streaming
        create_message                 insert completed user message
        create_message                 insert streaming assistant placeholder
                                       using the same turn_id
        update_latest_turn_id          update conversation's latest turn
        update_conversation_activity   refresh conversation activity

        All operations above happen in one transaction.
        Commit before starting Gemini generation.

    T2  finish assistant generation
        finalize_assistant_message     save final content, token count
                                        and completed status
        increment_unsummarized_token_count
                                        update conversation token counter

    T3  handle generation failure
        finalize_assistant_message     save partial content and failed status

    The service layer owns all transaction boundaries.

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
      and summary checkpoint queries.
    - Messages are preserved when a conversation is soft-deleted.
    - Normal message operations exclude soft-deleted conversations.
    - Failed assistant messages remain available in chat history but are
      excluded from LLM context.
    - Original messages are retained even after summarization.
    - Each chat turn has a unique turn_id within its conversation.
    - The user message receives a turn_id generated by PostgreSQL.
    - Its assistant message reuses the same turn_id.
    - A unique constraint on (conversation_id, turn_id, role)
      prevents duplicate messages of the same role within a turn.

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


def create_message(
    conn: Connection,
    conversation_id: int,
    role: str,
    content: str,
    status: str = "completed",
    token_count: int | None = None,
    turn_id: int | None = None,
) -> dict[str, int] | None:
    """Insert a message into an active conversation.

    If turn_id is None, PostgreSQL generates a new turn ID.
    Otherwise, the supplied turn ID is used to associate this message
    with an existing turn.

    Returns the generated message ID and turn ID, or None if the
    conversation does not exist or has been soft-deleted.
    """

    with conn.cursor(row_factory=dict_row) as cur:

        if turn_id is None:
            # Omit turn_id so PostgreSQL generates it using the SERIAL default.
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
                RETURNING id, turn_id;
                """,
                (role, content, status, token_count, conversation_id),
            )

        else:
            # Reuse the user message's turn ID for its assistant message.
            cur.execute(
                """
                INSERT INTO messages (
                    conversation_id,
                    role,
                    content,
                    status,
                    token_count,
                    turn_id
                )
                SELECT id, %s, %s, %s, %s, %s
                FROM conversations
                WHERE id = %s
                  AND deleted_at IS NULL
                RETURNING id, turn_id;
                """,
                (role, content, status, token_count, turn_id, conversation_id),
            )

        row = cur.fetchone()

        if row is None:
            return None

        return {
            "id": row["id"],
            "turn_id": row["turn_id"],
        }


# ---------------------------------------------------------------------------
# GET MESSAGE BY ID
# ---------------------------------------------------------------------------


def get_message_by_id(
    conn: Connection,
    conversation_id: int,
    message_id: int,
) -> dict[str, Any] | None:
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


def get_conversation_messages(
    conn: Connection,
    conversation_id: int,
    limit: int = 50,
    before_message_id: int | None = None,
) -> list[dict[str, Any]]:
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


def get_recent_context_messages(
    conn: Connection,
    conversation_id: int,
    limit: int = 20,
) -> list[dict[str, Any]]:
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
    before_message_id: int | None = None,
) -> list[dict[str, Any]]:
    """Retrieve completed turn pairs between two message-ID boundaries.

    IN
        conn
            An open Psycopg connection.

        conversation_id
            int, identifier of the conversation whose messages are required.

        through_message_id
            int, ID of the last message included in the existing summary.

        before_message_id
            int | None, optional exclusive upper boundary. When supplied,
            only messages with IDs less than this value are returned.
            For chat context, pass the current user message ID so that
            message is not duplicated in history; the prompt supplies it
            separately as the current input.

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

        An empty list if no complete user-assistant turns exist in range.

    STEPS
        1. Select messages belonging to the supplied active conversation.
        2. Exclude messages whose IDs are at or before the summary cutoff.
        3. If before_message_id is supplied, exclude that message and all
           later messages.
        4. Include messages only when the matching opposite-role message
           with the same turn_id is also completed and within both bounds.
        5. Return the complete turns in chronological message order.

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

        id >= before_message_id
            The current input or a later message. Excluded when an upper
            boundary is supplied.

    Original messages are never deleted after summarization.

    A turn is eligible only when exactly one completed user message and one
    completed assistant message share its turn_id. This excludes the user
    message of a failed or still-streaming turn from future LLM context.

    This function does not generate or update summaries. That responsibility
    belongs to the chat service and summary repository.
    """

    with conn.cursor(row_factory=dict_row) as cur:

        # The composite index on (conversation_id, id) supports filtering
        # by conversation and the summary checkpoint.
        #
        # The strict greater-than condition prevents messages already
        # represented in the summary from being included again.
        #
        # A message is eligible only when its matching opposite-role
        # message in the same turn is also completed and inside the summary
        # and current-input boundaries. This prevents a cutoff from
        # returning only one side of a turn.
        query = """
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
              AND EXISTS (
                  SELECT 1
                  FROM messages AS paired
                  WHERE paired.conversation_id = m.conversation_id
                    AND paired.turn_id = m.turn_id
                    AND paired.role <> m.role
                    AND paired.status = 'completed'
                    AND paired.id > %s
        """
        parameters = (
            conversation_id,
            through_message_id,
            through_message_id,
        )

        if before_message_id is not None:
            query += """
                    AND m.id < %s
                    AND paired.id < %s
            """
            parameters += (before_message_id, before_message_id)

        query += """
              )
        """

        query += "\n            ORDER BY m.id ASC"
        cur.execute(query, parameters)

        return cur.fetchall()


# ---------------------------------------------------------------------------
# FINALIZE ASSISTANT MESSAGE
# ---------------------------------------------------------------------------


def finalize_assistant_message(
    conn: Connection,
    conversation_id: int,
    message_id: int,
    content: str,
    status: str,
    token_count: int | None = None,
) -> bool:
    """Persist the final assistant response and its terminal status.

    IN
        conn
            An open Psycopg connection. The caller owns the transaction.

        conversation_id
            int, identifier of the conversation containing the message.

        message_id
            int, identifier of the assistant message being finalized.

        content
            str, final accumulated response content.
            May contain partial content when generation fails.

        status
            str, final message status.
            Allowed values: "completed" or "failed".

        token_count
            int | None, final response token count.
            Supplied for successful generation.
            Remains None when generation fails.

    OUT
        bool

        True  - The assistant message was successfully finalized.
        False - No matching active streaming assistant message existed,
                or the supplied status was invalid.

    STEPS
        1. Update the final response content and token count.
        2. Change the message status to completed or failed.
        3. Only update messages that are currently streaming.
        4. Use rowcount to determine whether the update succeeded.

    The service accumulates generated response chunks in memory and calls
    this function once after generation terminates. No intermediate response
    chunks are persisted.

    All final message fields are persisted through a single UPDATE, ensuring
    content, token count and status cannot become inconsistent.

    The streaming status condition prevents an already finalized message
    from being updated again.

    The caller owns the transaction.
    """

    with conn.cursor() as cur:

        # Only finalize assistant messages that are still streaming
        # and belong to an active conversation.
        #
        # Update content, token count and status together.
        # The status condition prevents repeated finalization.
        cur.execute(
            """
            UPDATE messages AS m
            SET content = %s,
                token_count = %s,
                status = %s
            FROM conversations AS c
            WHERE m.conversation_id = c.id
              AND c.deleted_at IS NULL
              AND m.id = %s
              AND m.conversation_id = %s
              AND m.role = 'assistant'
              AND m.status = 'streaming'
              AND %s IN ('completed', 'failed')
            """,
            (content, token_count, status, message_id, conversation_id, status),
        )

        return cur.rowcount > 0


# ---------------------------------------------------------------------------
# GET ALL COMPLETED MESSAGES
# ---------------------------------------------------------------------------


def get_all_completed_messages(
    conn: Connection,
    conversation_id: int,
    before_message_id: int | None = None,
) -> list[dict[str, Any]]:
    """Retrieve complete completed-turn pairs before an optional boundary.

    IN
        conn
            An open Psycopg connection.

        conversation_id
            int, identifier of the conversation whose messages are required.

        before_message_id
            int | None, optional exclusive upper boundary. When supplied,
            only messages with IDs less than this value are returned.
            For chat context, pass the current user message ID so that
            message is not duplicated in history; the prompt supplies it
            separately as the current input.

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

        An empty list if no complete user-assistant turns match the query.

    STEPS
        1. Select completed messages belonging to the supplied conversation.
        2. Exclude messages belonging to soft-deleted conversations.
        3. Include messages only when the matching opposite-role message
           with the same turn_id is also completed and before the boundary.
        4. Return complete turns in chronological message order.

    This function is intended for constructing LLM context when no
    conversation summary exists.

    A turn is eligible only when exactly one completed user message and one
    completed assistant message share its turn_id. Failed and incomplete
    turns remain in full history but are excluded from LLM context.

    Unlike get_recent_context_messages(), this function does not apply
    a LIMIT. Without before_message_id, it retrieves all eligible turns.
    With the boundary, it retrieves only turns before that message ID.

    Failed and incomplete streaming messages are excluded because they
    should not be included in LLM context.

    Messages are returned in ascending ID order to preserve chronological
    conversation history.

    This function retrieves messages only. It does not retrieve summaries
    or construct an LLM prompt.
    """

    with conn.cursor(row_factory=dict_row) as cur:

        # The JOIN ensures that messages belonging to soft-deleted
        # conversations are excluded.
        #
        # Requiring a completed counterpart with the same turn_id prevents
        # unmatched user messages from failed turns entering model context.
        #
        # No LIMIT is applied because all eligible completed history is
        # required when a conversation has no summary.
        #
        # The optional boundary applies to both messages in the pair, so the
        # history never contains only one side of a turn.
        # Ascending ID order preserves chronological message order.
        query = """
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
              AND EXISTS (
                  SELECT 1
                  FROM messages AS paired
                  WHERE paired.conversation_id = m.conversation_id
                    AND paired.turn_id = m.turn_id
                    AND paired.role <> m.role
                    AND paired.status = 'completed'
        """
        parameters = (conversation_id,)

        if before_message_id is not None:
            query += """
                    AND m.id < %s
                    AND paired.id < %s
            """
            parameters += (before_message_id, before_message_id)

        query += """
              )
        """

        query += "\n            ORDER BY m.id ASC"
        cur.execute(query, parameters)

        return cur.fetchall()


# ---------------------------------------------------------------------------
# GET MESSAGES FOR SUMMARIZATION
# ---------------------------------------------------------------------------


def get_messages_for_summarization(
    conn: Connection,
    conversation_id: int,
    through_message_id: int,
    target_token_count: int,
) -> dict[str, Any]:
    """Select the oldest complete exchanges for the next summary.

    IN
        conn
            An open Psycopg connection.

        conversation_id
            int, identifier of the conversation to summarize.

        through_message_id
            int, ID of the last message already covered by the existing
            conversation summary.

        target_token_count
            int, minimum number of unsummarized tokens to select.
            The actual selected total may exceed this value because
            complete user-assistant exchanges must be preserved.

    OUT
        dict[str, Any] containing:

            status
                str, one of:
                    "selected"
                        Messages were successfully selected.

                    "missing_token_count"
                        A message with an unknown token count was
                        encountered before reaching the target.

                    "insufficient_tokens"
                        Not enough complete exchanges are available
                        to reach the target.

            messages
                list[dict[str, Any]], selected messages in chronological
                order. Empty for missing_token_count and insufficient_tokens.

            total_token_count
                int | None, combined token count of the selected messages.

            last_message_id
                int | None, ID of the last selected message.
                This becomes the new summary checkpoint.

            missing_message_id
                int | None, ID of the message whose token count is NULL.

    STEPS
        1. Fetch messages strictly after the existing summary checkpoint.

        2. Identify complete user-assistant turns by matching their shared
           turn_id. Both messages must be completed.

        3. Calculate the combined token count of each exchange.

        4. Use a cumulative SQL window function to identify the oldest
           exchanges whose combined token count reaches the target.

        5. Include the entire exchange that crosses the target rather than
           splitting a user-assistant pair.

        6. Retrieve only the selected messages, not the entire message
           history. Return their total token count and the last message ID.

    NULL TOKEN COUNT HANDLING

        A NULL token_count means the token count is unknown, not zero.

        If a NULL is encountered before the target is reached:

            1. Stop message selection.
            2. Return status = "missing_token_count".
            3. Return the affected missing_message_id.
            4. Return no messages.

        The service then:

            1. Calculates the missing token count using Gemini's
               count_tokens() API.
            2. Persists the calculated count in the messages table.
            3. Retries this function to perform message selection again.

        A NULL occurring after the target has already been reached does
        not prevent the older selected exchanges from being returned.

    INSUFFICIENT MESSAGES

        If the available complete exchanges do not reach the target,
        return status = "insufficient_tokens" and an empty message list.

    TURN ORDERING

        Turns are ordered by their user message ID. Pairing uses turn_id,
        not adjacency, so unrelated or failed rows cannot shift a pair.

    This function only selects messages. It does not calculate missing
    token counts, call Gemini or generate summaries.
    """

    with conn.cursor(row_factory=dict_row) as cur:

        # Group completed messages by their explicit turn_id and retain only
        # groups containing one user and one assistant message. This keeps
        # failed, streaming, and unmatched user rows out of summaries.
        #
        # The running sum calculates the cumulative token count across
        # complete turns in chronological order.
        #
        # A NULL exchange token count is ignored by SUM, but detected
        # separately so it cannot silently produce an incorrect boundary.
        #
        # The boundary is the first exchange that reaches the target.
        # If an unknown token count occurs before that boundary, selection
        # is blocked until the service calculates and persists the count.
        #
        # Once the boundary is known, only the selected messages' content
        # is retrieved. The remaining message history is not returned.
        cur.execute(
            """
            WITH completed_turns AS (
                SELECT
                    m.conversation_id,
                    m.turn_id,
                    MAX(m.id) FILTER (
                        WHERE m.role = 'user'
                    ) AS user_message_id,
                    MAX(m.id) FILTER (
                        WHERE m.role = 'assistant'
                    ) AS assistant_message_id,

                    CASE
                        WHEN COUNT(*) FILTER (
                            WHERE m.token_count IS NULL
                        ) > 0
                        THEN NULL
                        ELSE SUM(m.token_count::BIGINT)
                    END AS exchange_token_count,

                    CASE
                        WHEN COUNT(*) FILTER (
                            WHERE m.role = 'user'
                              AND m.token_count IS NULL
                        ) > 0
                        THEN MAX(m.id) FILTER (WHERE m.role = 'user')

                        WHEN COUNT(*) FILTER (
                            WHERE m.role = 'assistant'
                              AND m.token_count IS NULL
                        ) > 0
                        THEN MAX(m.id) FILTER (WHERE m.role = 'assistant')
                    END AS missing_message_id

                FROM messages AS m
                JOIN conversations AS c
                  ON c.id = m.conversation_id

                WHERE m.conversation_id = %s
                  AND m.id > %s
                  AND c.deleted_at IS NULL
                  AND m.status = 'completed'

                GROUP BY m.conversation_id, m.turn_id

                HAVING COUNT(*) FILTER (WHERE m.role = 'user') = 1
                   AND COUNT(*) FILTER (WHERE m.role = 'assistant') = 1
            ),

            exchanges AS (
                SELECT
                    ROW_NUMBER() OVER (
                        ORDER BY user_message_id
                    ) AS exchange_no,
                    user_message_id,
                    assistant_message_id,
                    exchange_token_count,
                    missing_message_id

                FROM completed_turns
            ),

            running_exchanges AS (
                SELECT
                    *,

                    (
                        SUM(exchange_token_count) OVER (
                            ORDER BY exchange_no
                        )
                    )::BIGINT AS running_token_count

                FROM exchanges
            ),

            selection_boundary AS (
                SELECT
                    CASE
                        WHEN missing.exchange_no IS NOT NULL
                         AND (
                             boundary.exchange_no IS NULL
                             OR missing.exchange_no <= boundary.exchange_no
                         )
                        THEN 'missing_token_count'

                        WHEN boundary.exchange_no IS NOT NULL
                        THEN 'selected'

                        ELSE 'insufficient_tokens'
                    END AS selection_status,

                    CASE
                        WHEN missing.exchange_no IS NOT NULL
                         AND (
                             boundary.exchange_no IS NULL
                             OR missing.exchange_no <= boundary.exchange_no
                         )
                        THEN missing.missing_message_id
                    END AS missing_message_id,

                    boundary.exchange_no AS boundary_exchange_no

                FROM (
                    SELECT
                        MIN(exchange_no) AS exchange_no

                    FROM running_exchanges

                    WHERE running_token_count >= %s
                ) AS boundary

                LEFT JOIN LATERAL (
                    SELECT
                        exchange_no,
                        missing_message_id

                    FROM running_exchanges

                    WHERE missing_message_id IS NOT NULL

                    ORDER BY exchange_no
                    LIMIT 1
                ) AS missing ON TRUE
            ),

            selected_pairs AS (
                SELECT
                    e.*,

                    (SUM(e.exchange_token_count) OVER ())::BIGINT
                        AS total_token_count,

                    MAX(e.assistant_message_id) OVER ()
                        AS last_message_id

                FROM running_exchanges AS e
                CROSS JOIN selection_boundary AS b

                WHERE b.selection_status = 'selected'
                  AND e.exchange_no <= b.boundary_exchange_no
            ),

            selected_messages AS (
                SELECT
                    m.id,
                    m.conversation_id,
                    m.role,
                    m.content,
                    m.status,
                    m.token_count,
                    m.created_at,
                    p.total_token_count,
                    p.last_message_id

                FROM selected_pairs AS p
                JOIN messages AS m
                  ON m.id = p.user_message_id

                UNION ALL

                SELECT
                    m.id,
                    m.conversation_id,
                    m.role,
                    m.content,
                    m.status,
                    m.token_count,
                    m.created_at,
                    p.total_token_count,
                    p.last_message_id

                FROM selected_pairs AS p
                JOIN messages AS m
                  ON m.id = p.assistant_message_id
            )

            SELECT
                b.selection_status,

                m.id,
                m.conversation_id,
                m.role,
                m.content,
                m.status,
                m.token_count,
                m.created_at,

                m.total_token_count,
                m.last_message_id,

                b.missing_message_id

            FROM selection_boundary AS b

            LEFT JOIN selected_messages AS m
              ON b.selection_status = 'selected'

            ORDER BY m.id ASC NULLS LAST
            """,
            (
                conversation_id,
                through_message_id,
                target_token_count,
            ),
        )

        rows = cur.fetchall()
        first_row = rows[0]

        # A metadata-only row is returned when no messages were selected.
        messages = [
            {
                "id": row["id"],
                "conversation_id": row["conversation_id"],
                "role": row["role"],
                "content": row["content"],
                "status": row["status"],
                "token_count": row["token_count"],
                "created_at": row["created_at"],
            }
            for row in rows
            if row["id"] is not None
        ]

        return {
            "status": first_row["selection_status"],
            "messages": messages,
            "total_token_count": first_row["total_token_count"],
            "last_message_id": first_row["last_message_id"],
            "missing_message_id": first_row["missing_message_id"],
        }
        
        
# ---------------------------------------------------------------------------
# CHECK ACTIVE ASSISTANT GENERATION
# ---------------------------------------------------------------------------


def has_active_assistant_generation(
    conn: Connection,
    conversation_id: int,
) -> bool:
    """Check whether an active assistant generation exists in a conversation.

    IN
        conn
            An open Psycopg connection.

        conversation_id
            int, identifier of the conversation to check.

    OUT
        bool

        True  - An assistant message with streaming status exists.
        False - No active assistant generation exists.

    STEPS
        1. Check for an assistant message with streaming status.
        2. Ensure its parent conversation is active.
        3. Return the result using PostgreSQL EXISTS.

    This function is used during T1 to prevent multiple active assistant
    generations within the same conversation.

    It should be called after lock_active_conversation() has acquired
    the conversation row lock.

    The row lock serializes concurrent T1 requests so they cannot both
    pass this check simultaneously.

    This function only checks the database. It does not acquire locks,
    modify records or manage transactions.
    """

    with conn.cursor() as cur:

        # EXISTS returns True as soon as a matching streaming assistant
        # message is found, without retrieving the actual message record.
        #
        # The JOIN excludes messages belonging to soft-deleted conversations.
        cur.execute(
            """
            SELECT EXISTS (
                SELECT 1
                FROM messages AS m
                JOIN conversations AS c
                  ON c.id = m.conversation_id
                WHERE m.conversation_id = %s
                  AND m.role = 'assistant'
                  AND m.status = 'streaming'
                  AND c.deleted_at IS NULL
            )
            """,
            (conversation_id,),
        )

        row = cur.fetchone()

        return row[0]

# -----------------------------------------------------------------------------
# RECOVER INTERRUPTED GENERATIONS
# -----------------------------------------------------------------------------

def mark_streaming_assistant_messages_failed(conn: Connection) -> int:
    """
    Mark every assistant message still in the streaming state as failed.

    INTENT
        Startup recovery after a crash: a streaming row with no live
        process generating it would block its conversation forever via
        the busy check, so it is closed out as failed.

    IN
        conn
            Connection, caller-owned connection and transaction.

    OUT
        int, number of assistant messages marked failed.
    """

    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE messages
            SET status = 'failed'
            WHERE role = 'assistant'
              AND status = 'streaming'
            """
        )
        return cur.rowcount
