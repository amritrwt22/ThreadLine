
"""
backend/services/summary_service.py

Coordinates incremental conversation summarization for Threadline.

RESPONSIBILITIES

    1. Retrieve the existing conversation summary and checkpoint.
    2. Retrieve completed messages not yet covered by the summary.
    3. Check the summarization token threshold.
    4. Select older complete exchanges while retaining recent exchanges.
    5. Construct and invoke the summarization prompt.
    6. Persist the replacement summary, checkpoint, and LLM call record.
    7. Handle generation failures without modifying the existing summary.

BOUNDARIES

    - Does not execute SQL directly.
    - Does not initialize or configure Gemini.
    - Does not load or define prompt instructions.
    - Does not modify or delete original messages.
    - Does not manage HTTP requests or streaming responses.
    - Does not update conversation activity timestamps.

TRANSACTION OWNERSHIP

    This service coordinates database operations and owns transaction
    boundaries.

    Database connections are acquired from the connection pool only
    when required for reading or persisting data.

    No database connection is held while Gemini generates a summary.

    Synchronous database operations run in worker threads so they do
    not block the asynchronous event loop.
"""

import asyncio
import logging
from typing import Any, Literal

from langchain_core.messages import AIMessage, HumanMessage
from psycopg_pool import ConnectionPool

from backend.core.config import Settings
from backend.db.repositories.conversation_summary_repository import (
    get_conversation_summary,
    upsert_conversation_summary,
)
from backend.db.repositories.llm_call_repository import create_llm_call
from backend.db.repositories.message_repository import (
    get_all_completed_messages,
    get_messages_after_id,
)
from backend.llm.gemini_langchain_client import GeminiLangChainClient
from backend.llm.prompt_loader import get_summarization_prompt


# ---------------------------------------------------------------------------
# Summarization Configuration
# ---------------------------------------------------------------------------

# Start summarization when unsummarized completed messages exceed
# this token count.
SUMMARIZATION_TRIGGER_TOKENS = 4_000

# Retain approximately the latest 2,000 tokens of complete exchanges
# outside the summary.
RECENT_RETENTION_TOKENS = 2_000


logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# LOAD SUMMARIZATION CONTEXT
# ---------------------------------------------------------------------------

def _load_summarization_context(
    pool: ConnectionPool,
    conversation_id: int,
) -> tuple[str, list[dict[str, Any]], int | None]:
    """Retrieve the existing summary and messages not yet summarized.

    IN
        pool
            The application's Psycopg connection pool.

        conversation_id
            int, identifier of the conversation to summarize.

    OUT
        tuple[str, list[dict[str, Any]], int | None] containing:

            existing_summary
                str, currently stored conversation summary.
                Empty string when no summary exists.

            message_records
                list[dict[str, Any]], completed messages after the
                existing summary checkpoint, ordered by ascending ID.

            checkpoint
                int | None, last message ID represented by the existing
                summary. Zero when no summary exists.

                None when an existing summary has no valid checkpoint.
                In that case, summarization must be deferred.

    STEPS
        1. Open a database connection and repeatable-read transaction.
        2. Retrieve the existing conversation summary.
        3. Retrieve completed messages after its checkpoint.
        4. Return the summary, messages, and checkpoint.

    The transaction ensures that the summary checkpoint and retrieved
    messages are read from the same database snapshot.
    """

    with pool.connection() as conn:

        with conn.transaction():

            # Read the summary and its messages from one consistent snapshot.
            with conn.cursor() as cur:
                cur.execute(
                    "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"
                )

            summary_record = get_conversation_summary(
                conn,
                conversation_id,
            )

            if summary_record is None:

                # Initial summarization: no existing summary.
                existing_summary = ""
                checkpoint = 0

                message_records = get_all_completed_messages(
                    conn,
                    conversation_id,
                )

            else:

                existing_summary = summary_record["summary"]
                checkpoint = summary_record["through_message_id"]

                # A stored summary without a checkpoint has no reliable
                # boundary between summarized and unsummarized messages.
                if checkpoint is None:
                    logger.warning(
                        "Deferring summarization for conversation %s: "
                        "existing summary has no checkpoint.",
                        conversation_id,
                    )

                    return existing_summary, [], None

                message_records = get_messages_after_id(
                    conn,
                    conversation_id,
                    checkpoint,
                )

    return existing_summary, message_records, checkpoint


# ---------------------------------------------------------------------------
# SELECT MESSAGES FOR SUMMARIZATION
# ---------------------------------------------------------------------------

def _select_messages_for_summarization(
    message_records: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], int] | None:
    """Select older messages while retaining recent complete exchanges.

    IN
        message_records
            list[dict[str, Any]], completed conversation messages retrieved
            after the existing summary checkpoint, ordered by ascending ID.

            Each dictionary contains:
                id               int
                conversation_id  int
                role             str
                content          str
                status           str
                token_count      int | None
                created_at       datetime

            Every message must have a valid, non-negative token_count.

    OUT
        tuple[list[dict[str, Any]], int] | None

        When selection succeeds, returns:

            selected_messages
                list[dict[str, Any]], older complete conversation exchanges
                selected for summarization.

            through_message_id
                int, ID of the last message included in the selection.
                This becomes the proposed summary checkpoint.

        Returns None when:
            - No messages are available.
            - The summarization threshold has not been exceeded.
            - A message has an unavailable or invalid token count.
            - Messages cannot be grouped into complete exchanges.
            - No older messages can be selected while retaining recent ones.

    STEPS
        1. Validate message token counts.
        2. Check the total unsummarized token count.
        3. Group messages into complete exchanges.
        4. Retain the newest exchanges until the retention target is reached.
        5. Return the older messages selected for summarization.

    A complete exchange consists of one or more user messages followed
    by a completed assistant response. Grouping consecutive user messages
    allows earlier failed assistant turns to remain represented without
    including failed assistant content.

    A trailing user message without a completed assistant response is
    always retained outside the summary.
    """

    if not message_records:
        return None

    # Validate token counts before performing threshold calculations.
    token_counts: list[int] = []

    for record in message_records:

        token_count = record["token_count"]

        if (
            not isinstance(token_count, int)
            or isinstance(token_count, bool)
            or token_count < 0
        ):
            logger.warning(
                "Deferring summarization: message %s has no valid token count.",
                record["id"],
            )
            return None

        token_counts.append(token_count)

    total_tokens = sum(token_counts)

    if total_tokens <= SUMMARIZATION_TRIGGER_TOKENS:
        return None

    # Group messages into complete exchanges.
    turns: list[list[dict[str, Any]]] = []
    pending_messages: list[dict[str, Any]] = []

    for record in message_records:

        if record["role"] == "user":
            pending_messages.append(record)

        elif record["role"] == "assistant":

            # An assistant response must have at least one preceding
            # user message that has not yet been assigned to an exchange.
            if not pending_messages:
                logger.warning(
                    "Deferring summarization: assistant message %s "
                    "has no preceding user message.",
                    record["id"],
                )
                return None

            pending_messages.append(record)
            turns.append(pending_messages)

            # Start collecting the next exchange.
            pending_messages = []

        else:
            logger.warning(
                "Deferring summarization: unsupported role in message %s.",
                record["id"],
            )
            return None

    # Any remaining user messages have no completed assistant response.
    # Keep them outside the summary.
    retained_tokens = sum(
        record["token_count"] for record in pending_messages
    )

    retained_turn_count = 0

    # Retain the newest complete exchanges until the retention target
    # is reached.
    for turn in reversed(turns):

        if retained_tokens >= RECENT_RETENTION_TOKENS:
            break

        retained_tokens += sum(
            record["token_count"] for record in turn
        )

        retained_turn_count += 1

    # Everything before the retained recent exchanges can be summarized.
    split_index = len(turns) - retained_turn_count
    selected_turns = turns[:split_index]

    if not selected_turns:
        return None

    selected_messages = [
        record
        for turn in selected_turns
        for record in turn
    ]

    # Every selected exchange ends with a completed assistant response.
    through_message_id = selected_messages[-1]["id"]

    return selected_messages, through_message_id


# ---------------------------------------------------------------------------
# RECORD AN LLM CALL
# ---------------------------------------------------------------------------

def _record_llm_call(
    pool: ConnectionPool,
    conversation_id: int,
    model: str,
    status: Literal["success", "failed"],
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    error_message: str | None = None,
) -> None:
    """Persist summarization LLM call metadata.

    IN
        pool
            The application's Psycopg connection pool.

        conversation_id
            int, identifier of the conversation associated with the call.

        model
            str, configured Gemini model identifier.

        status
            Literal["success", "failed"], result of the LLM invocation.

        input_tokens
            int | None, input token usage reported by Gemini.

        output_tokens
            int | None, output token usage reported by Gemini.

        error_message
            str | None, failure details when the invocation fails.

    OUT
        None

    Raises:
        RuntimeError:
            If the LLM call record could not be inserted.

    The repository operation is performed in its own transaction.
    """

    with pool.connection() as conn:

        with conn.transaction():

            call_id = create_llm_call(
                conn=conn,
                conversation_id=conversation_id,
                call_type="summarization",
                model=model,
                status=status,
                message_id=None,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                error_message=error_message,
            )

            if call_id is None:
                raise RuntimeError(
                    "Could not record the summarization LLM call. "
                    "The conversation may no longer be active."
                )


# ---------------------------------------------------------------------------
# PERSIST SUMMARIZATION RESULT
# ---------------------------------------------------------------------------

def _persist_summarization_result(
    pool: ConnectionPool,
    conversation_id: int,
    model: str,
    summary: str,
    through_message_id: int,
    summary_token_count: int | None,
    input_tokens: int | None,
    output_tokens: int | None,
) -> bool:
    """Persist the replacement summary and successful LLM call atomically.

    IN
        pool
            The application's Psycopg connection pool.

        conversation_id
            int, identifier of the conversation being summarized.

        model
            str, configured Gemini model identifier.

        summary
            str, complete replacement summary generated by Gemini.

        through_message_id
            int, ID of the last message included in the summary.

        summary_token_count
            int | None, token count of the generated summary.

        input_tokens
            int | None, input tokens reported by Gemini.

        output_tokens
            int | None, output tokens reported by Gemini.

    OUT
        bool

        True:
            The summary was successfully updated.

        False:
            The repository rejected the summary update because an equal
            or newer checkpoint already exists.

    The successful LLM invocation is recorded in the same transaction
    as the summary update.

    If the LLM call record cannot be inserted, the transaction rolls back
    the summary update as well.
    """

    with pool.connection() as conn:

        with conn.transaction():

            saved_summary = upsert_conversation_summary(
                conn=conn,
                conversation_id=conversation_id,
                summary=summary,
                through_message_id=through_message_id,
                token_count=summary_token_count,
            )

            # Record the successful model invocation even when the
            # repository rejects a stale summary checkpoint.
            call_id = create_llm_call(
                conn=conn,
                conversation_id=conversation_id,
                call_type="summarization",
                model=model,
                status="success",
                message_id=None,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                error_message=None,
            )

            if call_id is None:
                raise RuntimeError(
                    "Could not persist the successful summarization "
                    "LLM call."
                )

    return saved_summary is not None


# ---------------------------------------------------------------------------
# MAIN SERVICE FUNCTION
# ---------------------------------------------------------------------------

async def maybe_summarize_conversation(
    pool: ConnectionPool,
    conversation_id: int,
    gemini_client: GeminiLangChainClient,
    settings: Settings,
) -> bool:
    """Summarize older conversation messages when the token threshold is met.

    IN
        pool
            ConnectionPool, application's synchronous Psycopg connection
            pool. Connections are acquired only for database operations.

        conversation_id
            int, identifier of the conversation to summarize.

        gemini_client
            GeminiLangChainClient, initialized Gemini client used for
            summary generation and token counting.

        settings
            Settings, application configuration containing the Gemini
            model identifier and API credentials.

    OUT
        bool

        True:
            A new summary was successfully generated and persisted.

        False:
            Summarization was not required, message selection was unsafe,
            generation failed, or the summary update was not applied.

    STEPS
        1. Retrieve the existing summary, checkpoint, and newer messages.
        2. Check the token threshold and select messages for summarization.
        3. Construct the summarization prompt.
        4. Invoke Gemini.
        5. Extract the generated summary and token usage.
        6. Count the generated summary tokens.
        7. Persist the summary, checkpoint, and successful LLM call.

    FAILURE HANDLING

        - A Gemini failure is recorded as a failed LLM call.
        - An empty response is recorded as a successful LLM invocation,
          but is not persisted as a summary.
        - If summary token counting fails, its token_count remains NULL.
        - If summary persistence fails, the existing summary remains intact.
        - Summarization failures do not invalidate an already completed
          chat response.

    DATABASE ERRORS during context retrieval are allowed to propagate
    to the caller. The chat service should catch summarization errors so
    they do not invalidate an already persisted chat response.
    """

    # ------------------------------------------------------
    # 1. Retrieve existing summary and unsummarized messages
    # ------------------------------------------------------

    (
        existing_summary,
        message_records,
        existing_checkpoint,
    ) = await asyncio.to_thread(
        _load_summarization_context,
        pool,
        conversation_id,
    )

    if existing_checkpoint is None or not message_records:
        return False

    # ------------------------------------------------------
    # 2. Check threshold and select messages
    # ------------------------------------------------------

    selection = _select_messages_for_summarization(message_records)

    if selection is None:
        return False

    selected_records, through_message_id = selection

    # Ensure the proposed checkpoint advances beyond the existing one.
    if through_message_id <= existing_checkpoint:
        return False

    # Convert the selected database records into LangChain messages.
    messages_to_summarize = [
        HumanMessage(content=record["content"])
        if record["role"] == "user"
        else AIMessage(content=record["content"])
        for record in selected_records
    ]

    # ------------------------------------------------------
    # 3. Construct summarization prompt
    # ------------------------------------------------------

    prompt = get_summarization_prompt()

    prompt_messages = prompt.format_messages(
        existing_summary=existing_summary,
        messages_to_summarize=messages_to_summarize,
    )

    # ------------------------------------------------------
    # 4. Invoke Gemini
    # ------------------------------------------------------

    try:
        response = await gemini_client.ainvoke(prompt_messages)

    except Exception as exc:

        logger.exception(
            "Gemini summarization failed for conversation %s.",
            conversation_id,
        )

        error_message = f"{type(exc).__name__}: {exc}"

        # Avoid storing the configured API key in the error message.
        if settings.GEMINI_API_KEY is not None:
            api_key = settings.GEMINI_API_KEY.get_secret_value()

            if api_key:
                error_message = error_message.replace(
                    api_key,
                    "[REDACTED]",
                )

        try:
            await asyncio.to_thread(
                _record_llm_call,
                pool,
                conversation_id,
                settings.GEMINI_MODEL,
                "failed",
                None,
                None,
                error_message[:1000],
            )

        except Exception:
            logger.exception(
                "Could not record failed summarization call "
                "for conversation %s.",
                conversation_id,
            )

        return False

    # ------------------------------------------------------
    # 5. Extract summary and usage metadata
    # ------------------------------------------------------

    # The summarization prompt requests text output.
    generated_summary = (
        response.content.strip()
        if isinstance(response.content, str)
        else ""
    )

    usage = response.usage_metadata or {}

    input_tokens = usage.get("input_tokens")
    output_tokens = usage.get("output_tokens")

    # Treat unavailable or invalid usage values as unknown.
    if (
        not isinstance(input_tokens, int)
        or isinstance(input_tokens, bool)
        or input_tokens < 0
    ):
        input_tokens = None

    if (
        not isinstance(output_tokens, int)
        or isinstance(output_tokens, bool)
        or output_tokens < 0
    ):
        output_tokens = None

    if not generated_summary:

        logger.warning(
            "Gemini returned an empty summary for conversation %s.",
            conversation_id,
        )

        # Generation succeeded, even though the output cannot be used.
        try:
            await asyncio.to_thread(
                _record_llm_call,
                pool,
                conversation_id,
                settings.GEMINI_MODEL,
                "success",
                input_tokens,
                output_tokens,
                None,
            )

        except Exception:
            logger.exception(
                "Could not record empty summarization response "
                "for conversation %s.",
                conversation_id,
            )

        return False

    # ------------------------------------------------------
    # 6. Count generated summary tokens
    # ------------------------------------------------------

    try:
        summary_token_count = await gemini_client.count_tokens(
            generated_summary
        )

    except Exception as exc:

        logger.warning(
            "Could not count summary tokens for conversation %s: %s",
            conversation_id,
            type(exc).__name__,
        )

        # Summary token count is nullable, so generation can still be saved.
        summary_token_count = None

    # ------------------------------------------------------
    # 7. Persist summary and successful LLM call
    # ------------------------------------------------------

    try:
        summary_updated = await asyncio.to_thread(
            _persist_summarization_result,
            pool,
            conversation_id,
            settings.GEMINI_MODEL,
            generated_summary,
            through_message_id,
            summary_token_count,
            input_tokens,
            output_tokens,
        )

    except Exception:
        logger.exception(
            "Could not persist summarization result for conversation %s.",
            conversation_id,
        )
        return False

    if not summary_updated:
        logger.info(
            "Summary update was not applied for conversation %s. "
            "An equal or newer checkpoint may already exist.",
            conversation_id,
        )
        return False

    logger.info(
        "Conversation %s summarized through message %s.",
        conversation_id,
        through_message_id,
    )

    return True
