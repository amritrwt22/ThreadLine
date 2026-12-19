"""
backend/db/repositories/llm_call_repository.py

The only module responsible for reading and writing records in the
llm_calls table.

Each record represents one LLM invocation made by Threadline, including
normal chat requests and conversation summarization requests.

The repository stores the metadata associated with each call, such as
the model used, token usage, execution status, and failure reason.

Functions:
    1. create_llm_call()
       Persist the metadata of a successful or failed LLM call.

    2. get_conversation_llm_calls()
       Fetch paginated LLM call history for an active conversation.

    3. get_conversation_token_usage()
       Fetch aggregated call counts and token usage for an active
       conversation.

REPOSITORY RESPONSIBILITIES
    - Insert LLM call records.
    - Retrieve LLM call history for a conversation.
    - Aggregate token usage and call statistics.
    - Prevent new LLM call records from being associated with
      soft-deleted conversations.
    - Validate that an optional message reference belongs to the
      conversation being recorded.

SERVICE LAYER RESPONSIBILITIES
    - Execute LLM calls.
    - Extract token usage from the LLM response.
    - Determine whether an LLM call succeeded or failed.
    - Select the model and load the appropriate Git-tracked prompt file.
    - Handle LLM failures and retries.
    - Coordinate database operations and transactions.

TRANSACTION OWNERSHIP
    Repository functions execute SQL statements but never explicitly commit
    or roll back transactions.

    The caller owns the transaction boundary.

    When multiple repository operations must succeed or fail together,
    the service wraps them in conn.transaction().

    LLM API calls must happen outside database transactions. Once the
    LLM call finishes, the service opens a short transaction to persist
    the resulting message state and call metadata.

TRANSACTION GROUPING

    T1 - Initial chat-turn persistence
        create_message                  create completed user message
        create_message                  create streaming assistant placeholder
        update_latest_turn_id           advance conversation head
        update_conversation_activity    update conversation activity

    T2 - Successful chat completion
        finalize_assistant_message     save completed assistant response
        create_llm_call                record successful chat invocation
        increment_unsummarized_token_count
                                        update summarization counter

    T3 - Failed or cancelled chat completion
        finalize_assistant_message     preserve partial response and mark failed
        create_llm_call                record failed invocation where applicable

    T4 - Successful summarization
        persist summary                save updated summary and checkpoint
        create_llm_call                record successful summarization invocation
        decrement unsummarized counter update cached token counter

    Failed summarization
        create_llm_call                record failed summarization invocation
                                        without modifying summary state

    The service layer owns all transaction boundaries.
    Repository functions execute SQL and return results.
    Required repository failures must raise exceptions in the
    calling service so the complete transaction rolls back.
"""

from typing import Any

from psycopg import Connection
from psycopg.rows import dict_row


def create_llm_call(
    conn: Connection,
    conversation_id: int,
    call_type: str,
    model: str,
    status: str,
    message_id: int | None = None,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    error_message: str | None = None,
    total_tokens: int | None = None,
) -> int | None:
    """Insert a record for a successful or failed LLM call.

    The conversation must exist and must not be soft-deleted.
    If a message ID is provided, that message must belong to the
    specified conversation.

    IN:
        conn: Open Psycopg database connection. The caller owns the
              transaction.

        conversation_id: ID of the conversation that triggered the
                         LLM call.

        call_type: Type of LLM invocation. Must be 'chat' or
                   'summarization'.

        model: Name or identifier of the LLM model used.

        status: Execution result. Must be 'success' or 'failed'.

        message_id: Optional ID of the message associated with the
                    LLM call. Must belong to the specified conversation
                    when provided. NULL is valid for calls that are
                    not associated with a particular message.

        input_tokens: Number of input tokens reported by the provider.
                      NULL when usage information is unavailable.

        output_tokens: Number of output tokens reported by the provider.
                       NULL when usage information is unavailable.

        error_message: Optional description of the failure. Normally
                       provided for failed calls.

        total_tokens: Total number of tokens reported by the provider.
                      NULL when usage information is unavailable.
                      This value is stored as reported and is not
                      calculated from input_tokens and output_tokens.

    OUT:
        int | None:
            ID of the newly created LLM call record.

            Returns None when the conversation does not exist, has
            been soft-deleted, or the provided message does not belong
            to that conversation.

    STEPS:
        1. Lock the active conversation to coordinate insertion with
           concurrent conversation soft deletion.

        2. Check whether the optional message belongs to the same
           conversation.

        3. Insert the LLM call metadata and return its generated ID.

        Database constraints additionally validate foreign keys,
        call type, status, and non-negative token counts.
    """

    with conn.cursor() as cur:
        cur.execute(
            """
            WITH active_conversation AS (
                SELECT id
                FROM conversations
                WHERE id = %s
                  AND deleted_at IS NULL
                FOR UPDATE
            )

            INSERT INTO llm_calls (
                conversation_id,
                message_id,
                call_type,
                model,
                input_tokens,
                output_tokens,
                total_tokens,
                status,
                error_message
            )
            SELECT
                ac.id,
                m.id,
                %s,
                %s,
                %s,
                %s,
                %s,
                %s,
                %s
            FROM active_conversation AS ac
            LEFT JOIN messages AS m
                ON m.id = %s
               AND m.conversation_id = ac.id
            WHERE %s::integer IS NULL
               OR m.id IS NOT NULL

            RETURNING id
            """,
            (
                conversation_id,
                call_type,
                model,
                input_tokens,
                output_tokens,
                total_tokens,
                status,
                error_message,
                message_id,
                message_id,
            ),
        )

        result = cur.fetchone()

        return result[0] if result is not None else None


def get_conversation_llm_calls(
    conn: Connection,
    conversation_id: int,
    limit: int = 50,
    offset: int = 0,
) -> list[dict[str, Any]]:
    """Fetch paginated LLM call history for an active conversation.

    Both successful and failed calls are included, regardless of
    whether they were chat or summarization calls.

    IN:
        conn: Open Psycopg database connection.

        conversation_id: ID of the conversation whose LLM call
                         history should be retrieved.

        limit: Maximum number of records to return. Defaults to 50.

        offset: Number of records to skip before returning results.
                Defaults to 0.

    OUT:
        list[dict[str, Any]]:
            LLM call records ordered from newest to oldest.

            Each record contains:
                id
                conversation_id
                message_id
                call_type
                model
                input_tokens
                output_tokens
                total_tokens
                status
                error_message
                created_at

            Returns an empty list when the conversation does not
            exist, has been soft-deleted, or has no matching records.

    STEPS:
        1. Fetch LLM call records belonging to the specified
           conversation.

        2. Join with conversations to exclude soft-deleted records.

        3. Order records by creation time, using the record ID
           as a tie-breaker.

        4. Apply pagination and return the matching records.
    """

    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT
                lc.id,
                lc.conversation_id,
                lc.message_id,
                lc.call_type,
                lc.model,
                lc.input_tokens,
                lc.output_tokens,
                lc.total_tokens,
                lc.status,
                lc.error_message,
                lc.created_at
            FROM llm_calls AS lc
            JOIN conversations AS c
                ON c.id = lc.conversation_id
            WHERE lc.conversation_id = %s
              AND c.deleted_at IS NULL
            ORDER BY lc.created_at DESC, lc.id DESC
            LIMIT %s
            OFFSET %s
            """,
            (conversation_id, limit, offset),
        )

        return cur.fetchall()


def get_conversation_token_usage(
    conn: Connection,
    conversation_id: int,
) -> dict[str, Any] | None:
    """Fetch aggregated LLM call statistics and token usage for a
    conversation.

    Token totals include successful calls only. A total is returned
    only when every successful call has reported that particular
    token count. This avoids presenting an incomplete sum as the
    conversation's actual usage.

    IN:
        conn: Open Psycopg database connection.

        conversation_id: ID of the conversation whose token usage
                         should be retrieved.

    OUT:
        dict[str, Any] | None:
            A dictionary containing:

                total_calls: Total number of LLM calls.

                successful_calls: Number of successful calls.

                failed_calls: Number of failed calls.

                chat_calls: Number of chat calls, including failures.

                summarization_calls: Number of summarization calls,
                                     including failures.

                total_input_tokens: Sum of input tokens from successful
                                    calls, or None when the complete
                                    total cannot be determined.

                total_output_tokens: Sum of output tokens from
                                     successful calls, or None when
                                     the complete total cannot be
                                     determined.

                total_tokens: Sum of provider-reported total tokens
                              from successful calls, or None when
                              the complete total cannot be determined.

            Returns None when the conversation does not exist or
            has been soft-deleted.

            An active conversation with no LLM calls returns zero
            call counts and NULL token totals.

    STEPS:
        1. Identify the specified active conversation.
        2. Retrieve its associated LLM call records.
        3. Calculate call counts and token usage.
        4. Calculate token totals using successful calls only.
        5. Return NULL for a token total if any successful call
           is missing that particular usage value.
    """

    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            WITH active_conversation AS (
                SELECT id
                FROM conversations
                WHERE id = %s
                  AND deleted_at IS NULL
            )

            SELECT
                COUNT(lc.id) AS total_calls,

                COUNT(lc.id) FILTER (
                    WHERE lc.status = 'success'
                ) AS successful_calls,

                COUNT(lc.id) FILTER (
                    WHERE lc.status = 'failed'
                ) AS failed_calls,

                COUNT(lc.id) FILTER (
                    WHERE lc.call_type = 'chat'
                ) AS chat_calls,

                COUNT(lc.id) FILTER (
                    WHERE lc.call_type = 'summarization'
                ) AS summarization_calls,

                CASE
                    WHEN COUNT(lc.id) FILTER (
                        WHERE lc.status = 'success'
                    ) = 0
                    THEN NULL

                    WHEN COUNT(lc.input_tokens) FILTER (
                        WHERE lc.status = 'success'
                    ) = COUNT(lc.id) FILTER (
                        WHERE lc.status = 'success'
                    )
                    THEN SUM(lc.input_tokens) FILTER (
                        WHERE lc.status = 'success'
                    )

                    ELSE NULL
                END AS total_input_tokens,

                CASE
                    WHEN COUNT(lc.id) FILTER (
                        WHERE lc.status = 'success'
                    ) = 0
                    THEN NULL

                    WHEN COUNT(lc.output_tokens) FILTER (
                        WHERE lc.status = 'success'
                    ) = COUNT(lc.id) FILTER (
                        WHERE lc.status = 'success'
                    )
                    THEN SUM(lc.output_tokens) FILTER (
                        WHERE lc.status = 'success'
                    )

                    ELSE NULL
                END AS total_output_tokens,

                CASE
                    WHEN COUNT(lc.id) FILTER (
                        WHERE lc.status = 'success'
                    ) = 0
                    THEN NULL

                    WHEN COUNT(lc.total_tokens) FILTER (
                        WHERE lc.status = 'success'
                    ) = COUNT(lc.id) FILTER (
                        WHERE lc.status = 'success'
                    )
                    THEN SUM(lc.total_tokens) FILTER (
                        WHERE lc.status = 'success'
                    )

                    ELSE NULL
                END AS total_tokens

            FROM active_conversation AS ac
            LEFT JOIN llm_calls AS lc
                ON lc.conversation_id = ac.id
            GROUP BY ac.id
            """,
            (conversation_id,),
        )

        return cur.fetchone()
