
"""
backend/services/summary_service.py

Orchestrates incremental conversation summarization.

This module exposes two public functions:

    trigger_summarization()
        Checks the supplied cached token count and triggers
        summarization when the threshold is exceeded.

    summarize_conversation()
        Coordinates context loading, message selection,
        summary generation, and persistence.

Implementation is delegated to backend/services/summarization/:

    context_loader.py
        Loads the existing summary and its checkpoint.

    message_selector.py
        Selects complete exchanges while retaining recent messages.

    summary_generator.py
        Converts prompt inputs, invokes the LLM, extracts usage
        metadata, and counts the generated summary tokens.

    summary_persistence.py
        Atomically persists the summary, advances the checkpoint,
        records the successful LLM call, and decrements the
        cached unsummarized token counter.

Important design decisions:

    - The supplied unsummarized token count comes from chat_service
      after successful assistant finalization. No counter SELECT
      is performed by the trigger.

    - Only complete user-assistant exchanges are summarized.

    - Unknown message token counts cause summarization to be
      deferred. The summary service does not repair missing counts.

    - Database connections are released before LLM generation.

    - Successful persistence happens in one transaction:
          1. Verify the expected checkpoint using compare-and-swap.
          2. Update the summary and checkpoint.
          3. Record the successful summarization LLM call.
          4. Decrement the cached counter by the exact selected
             token count.

    - Failed generation, empty responses, or stale checkpoints
      must not modify the summary or cached counter.

    - Repositories execute SQL but do not manage transactions.

    - Summarization runs after the chat transaction commits.
      Its failure must not invalidate the completed chat response.

    - Summarization does not update conversations.updated_at.
"""

import logging

from langchain_core.messages import AIMessage, HumanMessage
from psycopg_pool import ConnectionPool

from backend.llm.gemini_langchain_client import GeminiLangChainClient

from backend.db.repositories.llm_call_repository import create_llm_call
from backend.services.summarization.context_loader import load_summarization_context
from backend.services.summarization.message_selector import select_messages_for_summarization
from backend.services.summarization.summary_generator import generate_summary
from backend.services.summarization.summary_persistence import persist_summary


logger = logging.getLogger(__name__)


# Trigger summarization when the cached unsummarized token count
# exceeds 4,000 tokens.
SUMMARIZATION_TRIGGER_TOKENS = 4_000


async def trigger_summarization(
    pool: ConnectionPool,
    conversation_id: int,
    unsummarized_token_count: int,
    llm: GeminiLangChainClient,
) -> bool:
    """Check the cached token count and trigger summarization if needed.

    IN
        pool
            ConnectionPool, application's PostgreSQL connection pool.

        conversation_id
            int, ID of the conversation to summarize.

        unsummarized_token_count
            int, updated cached token count returned by chat_service
            after successful assistant finalization.

        llm
            GeminiLangChainClient, shared LLM client instance.

    OUT
        bool, True only if a summary was persisted.

    IMPORTANT
        - Does not query PostgreSQL to check the token threshold.
        - Triggers summarization only when the count exceeds 4,000.
        - Allows exceptions to propagate to chat_service, which
          handles summarization failures separately from chat completion.
    """

    # No summarization is needed until the cached count exceeds the threshold.
    if unsummarized_token_count <= SUMMARIZATION_TRIGGER_TOKENS:
        return False

    return await summarize_conversation(
        pool=pool,
        conversation_id=conversation_id,
        unsummarized_token_count=unsummarized_token_count,
        llm=llm,
    )


def _record_failed_summarization_call(
    pool: ConnectionPool,
    conversation_id: int,
    llm: GeminiLangChainClient,
    error_message: str,
) -> None:
    """Record a failed summarization attempt in a separate transaction.

    IN
        pool
            ConnectionPool, application's PostgreSQL connection pool.

        conversation_id
            int, ID of the conversation being summarized.

        llm
            GeminiLangChainClient, shared LLM client instance.

        error_message
            str, reason the summarization attempt failed.

    OUT
        None.

    IMPORTANT
        - Uses a fresh database connection and transaction.
        - Does not modify the conversation summary or token counter.
        - Does not allow failure-recording errors to mask the
          original summarization error.
    """

    try:
        with pool.connection() as conn:
            with conn.transaction():

                # ID returned when the failed LLM call record is inserted.
                call_id = create_llm_call(
                    conn=conn,
                    conversation_id=conversation_id,
                    call_type="summarization",
                    model=llm.model_name,
                    status="failed",
                    error_message=error_message,
                )

                if call_id is None:
                    logger.error(
                        "Could not record failed summarization call "
                        "for conversation %s.",
                        conversation_id,
                    )

    except Exception:
        logger.exception(
            "Failed to record summarization failure for conversation %s.",
            conversation_id,
        )


async def summarize_conversation(
    pool: ConnectionPool,
    conversation_id: int,
    unsummarized_token_count: int,
    llm: GeminiLangChainClient,
) -> bool:
    """Coordinate the complete incremental summarization workflow.

    IN
        pool
            ConnectionPool, application's PostgreSQL connection pool.

        conversation_id
            int, ID of the conversation being summarized.

        unsummarized_token_count
            int, cached token count of completed exchanges not yet
            represented in the stored summary.

        llm
            GeminiLangChainClient, shared LLM client instance.

    OUT
        bool, True only if a summary was persisted; False when deferred/skipped.

    IMPORTANT
        - Loads the existing summary and selects messages using one
          short-lived database connection.
        - Converts repository message records into LangChain messages.
        - Does not hold a database connection during LLM generation.
        - Defers summarization when message token counts are unknown.
        - Owns T4: the transaction that persists the generated summary,
          successful LLM-call record, and updated unsummarized token counter.
        - Persists the generated summary and related records atomically.
        - Allows persistence errors to propagate to chat_service.
    """

    # ------------------------------------------------------------------
    # 1. LOAD CONTEXT AND SELECT MESSAGES
    # ------------------------------------------------------------------

    with pool.connection() as conn:

        # Existing summary text and the ID of the last message
        # already represented in that summary.
        existing_summary, checkpoint = load_summarization_context(
            conn=conn,
            conversation_id=conversation_id,
        )

        # An existing summary without a checkpoint has no reliable
        # boundary from which the next selection can begin.
        if checkpoint is None:
            logger.warning(
                "Summarization deferred: conversation %s has a summary "
                "without a valid checkpoint.",
                conversation_id,
            )
            return False

        # Selection result containing status, selected message records,
        # exact selected token total, and proposed new checkpoint.
        selection_record = select_messages_for_summarization(
            conn=conn,
            conversation_id=conversation_id,
            checkpoint=checkpoint,
            unsummarized_token_count=unsummarized_token_count,
        )

    # The database connection has been returned to the pool here.

    selection_status = selection_record["status"]

    # Unknown token counts must not be treated as zero or skipped.
    if selection_status == "missing_token_count":
        logger.warning(
            "Summarization deferred: message %s in conversation %s "
            "has an unknown token count.",
            selection_record["missing_message_id"],
            conversation_id,
        )
        return False

    # There are not enough complete exchanges available to meet the
    # selection target. Do not advance the summary checkpoint.
    if selection_status == "insufficient_tokens":
        logger.debug(
            "Summarization deferred: insufficient complete messages "
            "for conversation %s.",
            conversation_id,
        )
        return False

    # Protect the workflow against an unexpected selector status.
    if selection_status != "selected":
        logger.warning(
            "Summarization deferred: unexpected selection status %r "
            "for conversation %s.",
            selection_status,
            conversation_id,
        )
        return False

    # Chronological repository records selected for summarization.
    selected_messages = selection_record["messages"]

    # Exact sum of token counts for the selected messages.
    selected_token_count = selection_record["total_token_count"]

    # ID of the last selected message; this becomes the new checkpoint.
    new_checkpoint = selection_record["last_message_id"]

    # A successful selection must contain messages and valid metadata.
    if (
        not selected_messages
        or selected_token_count is None
        or new_checkpoint is None
        or new_checkpoint <= checkpoint
    ):
        logger.warning(
            "Summarization deferred: invalid selection result "
            "for conversation %s.",
            conversation_id,
        )
        return False

    # ------------------------------------------------------------------
    # 2. CONVERT MESSAGE RECORDS
    # ------------------------------------------------------------------

    # LangChain messages required by generate_summary().
    messages_to_summarize = []

    for message_record in selected_messages:

        # Convert a stored user message into a HumanMessage.
        if message_record["role"] == "user":
            messages_to_summarize.append(
                HumanMessage(content=message_record["content"])
            )

        # Convert a stored assistant message into an AIMessage.
        elif message_record["role"] == "assistant":
            messages_to_summarize.append(
                AIMessage(content=message_record["content"])
            )

        else:
            raise ValueError(
                f"Unsupported message role: {message_record['role']!r}"
            )

    # ------------------------------------------------------------------
    # 3. GENERATE SUMMARY
    # ------------------------------------------------------------------

    try:
        # Generate the updated summary without holding a database connection.
        generation_record = await generate_summary(
            llm=llm,
            existing_summary=existing_summary,
            messages_to_summarize=messages_to_summarize,
        )

    except Exception as exc:
        # Record the failed attempt separately without changing summary state.
        _record_failed_summarization_call(
            pool=pool,
            conversation_id=conversation_id,
            llm=llm,
            error_message=str(exc),
        )
        # Re-raise the original exception so chat_service can handle
        # the summarization failure without affecting the chat response.
        raise

    # Generated summary text.
    generated_summary = generation_record["summary"]

    # Token count of the generated summary.
    summary_token_count = generation_record["summary_token_count"]

    # Input tokens reported by the LLM response.
    input_token_count = generation_record["input_token_count"]

    # Output tokens reported by the LLM response.
    output_token_count = generation_record["output_token_count"]

    # Never persist an empty or whitespace-only summary.
    if not generated_summary or not generated_summary.strip():
        error_message = "LLM returned an empty summary."

        _record_failed_summarization_call(
            pool=pool,
            conversation_id=conversation_id,
            llm=llm,
            error_message=error_message,
        )

        logger.warning(
            "Summarization skipped: %s Conversation %s.",
            error_message,
            conversation_id,
        )
        return False

    # A generated summary must have a known token count.
    if summary_token_count is None:
        logger.warning(
            "Summarization skipped: generated summary has no token "
            "count for conversation %s.",
            conversation_id,
        )
        return False

    # ------------------------------------------------------------------
    # 4. PERSIST SUMMARY
    # ------------------------------------------------------------------

    try:
        with pool.connection() as conn:
            # T4 atomically saves the summary, records the successful
            # summarization call, and decrements the unsummarized counter.
            with conn.transaction():

                # persist_summary performs T4's database writes on this
                # connection; this service owns the transaction boundary.
                summary_record = persist_summary(
                    conn=conn,
                    conversation_id=conversation_id,
                    summary=generated_summary,
                    through_message_id=new_checkpoint,
                    expected_checkpoint=checkpoint,
                    selected_token_count=selected_token_count,
                    summary_token_count=summary_token_count,
                    model=llm.model_name,
                    input_token_count=input_token_count,
                    output_token_count=output_token_count,
                )

    except Exception:
        # Generation succeeded, so this is a persistence failure,
        # not a failed Gemini invocation. Do not record it as one.
        logger.exception(
            "Failed to persist generated summary for conversation %s.",
            conversation_id,
        )
        raise

    logger.info(
        "Conversation %s summarized successfully through message %s. "
        "Selected %s tokens; summary contains %s tokens.",
        summary_record["conversation_id"],
        summary_record["through_message_id"],
        selected_token_count,
        summary_record["token_count"],
    )

    return True
