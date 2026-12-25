
"""
backend/services/chat_service.py

Coordinates a direct, streaming chat turn for the terminal-first MVP:
persists the accepted turn, builds its prompt, streams Gemini text to the
caller, and persists the completed or failed assistant response.

PUBLIC FUNCTIONS

    start_chat_turn()
        Runs the complete chat turn. The caller supplies on_text_chunk
        to receive text as it is generated. Returns the persisted turn IDs
        after successful completion.

    stream_chat_turn(), stop_chat_turn(), recover_interrupted_chat_turns()
        Reserved for later HTTP/SSE and process-recovery work; they are
        not part of the current direct terminal flow.

INTERNAL FUNCTIONS

    _build_chat_prompt_messages()
        Loads the saved summary and completed history, then formats the
        current user input with the chat prompt.

    _run_chat_turn()
        Streams model output, preserves partial content on failure, and
        delegates successful or failed persistence to the T2/T3 helpers.

    _persist_completed_chat_turn(), _persist_failed_chat_turn()
        Own the T2/T3 transactions and delegate SQL operations to
        turn_persistence.py.

TRANSACTION AND GENERATION LIFECYCLE

    1. Count the user input, falling back to
       ceil(character_count / 4) when the provider count is unavailable.
    2. T1 atomically creates the user message and streaming assistant row.
    3. After T1 releases its connection and conversation lock, load context
       and stream Gemini output without holding a database connection.
    4. Invoke on_text_chunk for each text chunk while accumulating the full
       response. Use reported provider usage when available.
    5. T2 atomically completes the assistant row and updates token counts.
       On generation failure or cancellation, T3 preserves partial content
       and marks the assistant row failed instead.

    Token counts for message accounting use provider counts when available;
    otherwise they use the agreed character-count estimate. Provider usage
    fields in the LLM-call record remain NULL when Gemini does not report them.
    A T2 persistence failure is allowed to propagate separately from a
    generation failure. Automatic summarization and HTTP/SSE delivery are
    handled in later implementation slices.

DESIGN BOUNDARIES

    - Does not implement SQL queries or repository operations.
    - Uses GeminiLangChainClient rather than accessing LangChain's model
      instance directly.
    - Delegates context retrieval and prompt formatting to existing helpers.
    - Does not yet implement HTTP/SSE subscriber management or automatic
      summarization.
"""

import asyncio
import logging

from collections.abc import AsyncIterator, Callable, Mapping
from typing import TYPE_CHECKING, Any

from langchain_core.messages import BaseMessage
from psycopg_pool import ConnectionPool

from backend.llm.gemini_langchain_client import GeminiLangChainClient
from backend.llm.prompt_loader import get_chat_prompt
from backend.services.chat_context_builder import build_chat_context
from backend.services.summary_service import trigger_summarization

from backend.db.repositories.conversation_repository import (
    create_conversation,
    lock_active_conversation,
)
from backend.db.repositories.message_repository import (
    has_active_assistant_generation,
)
from backend.services.chat.turn_persistence import (
    create_chat_turn_messages, 
    persist_failed_chat_turn,
    persist_completed_chat_turn)



if TYPE_CHECKING:
    from backend.services.chat.stream_manager import ChatGenerationManager


logger = logging.getLogger(__name__)


class ConversationNotFoundError(RuntimeError):
    """Raised when the requested active conversation does not exist."""


class StaleConversationError(RuntimeError):
    """Raised when the submitting tab has outdated conversation history."""


class ConversationBusyError(RuntimeError):
    """Raised when the conversation already has an active generation."""


def _build_chat_prompt_messages(
    pool: ConnectionPool,
    conversation_id: int,
    user_message_id: int,
    user_content: str,
) -> list[BaseMessage]:
    """Build model messages from saved context and the current user input."""

    with pool.connection() as conn:
        context = build_chat_context(
            conn=conn,
            conversation_id=conversation_id,
            before_message_id=user_message_id,
        )

    chat_prompt = get_chat_prompt()

    return chat_prompt.format_messages(
        summary=context["summary"],
        history=context["history"],
        input=user_content,
    )


def _estimate_token_count_from_characters(text: str) -> int:
    """Estimate tokens using the agreed ceil(character_count / 4) fallback."""

    return (len(text) + 3) // 4


def _reported_token_count(
    usage_metadata: Mapping[str, Any] | None,
    field: str,
) -> int | None:
    """Return a valid non-negative token count from provider metadata."""

    if usage_metadata is None:
        return None

    token_count = usage_metadata.get(field)
    if isinstance(token_count, int) and not isinstance(token_count, bool):
        if token_count >= 0:
            return token_count

    if token_count is not None:
        logger.warning(
            "Ignoring invalid Gemini token usage metadata for field %s.",
            field,
        )

    return None


# ---------------------------------------------------------------------------
# Public Service Functions
# ---------------------------------------------------------------------------


async def start_chat_turn(
    pool: ConnectionPool,
    conversation_id: int | None,
    expected_previous_turn_id: int | None,
    user_content: str,
    llm: GeminiLangChainClient,
    on_text_chunk: Callable[[str], None],
) -> dict[str, Any]:
    """Run a complete chat turn and stream generated text to the caller.

    IN
        pool
            ConnectionPool, application's PostgreSQL connection pool.

        conversation_id
            int | None, ID of the existing conversation.
            None indicates that a new conversation must be created.

        expected_previous_turn_id
            int | None, latest turn ID represented in the submitting tab.
            None indicates that the tab has an empty conversation.

        user_content
            str, content of the user's message.

        llm
            GeminiLangChainClient, shared client used to count user tokens.

        on_text_chunk
            Callable receiving each non-empty text chunk as Gemini
            generates it.

    OUT
        dict[str, int] containing:
            conversation_id       int
            user_message_id       int
            assistant_message_id  int
            turn_id               int
        Returned only after T2 successfully persists the assistant response.

    STEPS
        1. Count or estimate user-message tokens before opening a database
           connection.
        2. Begin T1.
        3. Create a new conversation or lock the existing conversation.
        4. Validate expected_previous_turn_id against the current head.
        5. Reject the request if an assistant generation is already active.
        6. Persist the user message and assistant placeholder.
        7. Advance latest_turn_id and update conversation activity.
        8. Commit T1 and release the connection and conversation lock.
        9. Stream Gemini output, then persist success through T2 or failure
           through T3.

    IMPORTANT
        - Owns T1: the connection and transaction that atomically validate
          the conversation head and persist the user message and assistant
          placeholder.
        - Existing conversations are locked before stale-head validation.
        - A new conversation is already protected by its insertion transaction.
        - Stale and busy requests insert neither message.
        - The user and assistant messages share the same turn_id.
        - Both messages, the conversation head and activity timestamp
          are persisted in the same transaction.
        - The connection and row lock are released when T1 commits.
        - Gemini generation starts only after T1 releases its connection.
        - If provider token counting is unavailable, the agreed character
          estimate allows T1 to proceed and is recorded for the user message.
        - Generation and callback errors are persisted through T3 and
          re-raised to the caller.
        - T2 errors are not treated as generation failures.
    """

    # Keep T1 usable when Gemini's exact count endpoint is unavailable.
    # The warning makes the estimate visible rather than silently treating
    # it as an exact provider count.
    try:
        user_token_count = await llm.count_tokens(user_content)
    except Exception:
        logger.warning(
            "Could not count user-message tokens with Gemini; "
            "using the character-based estimate.",
            exc_info=True,
        )
        user_token_count = _estimate_token_count_from_characters(user_content)

    # Acquire a pooled connection only for the short T1 transaction.
    with pool.connection() as conn:

        # T1 atomically validates the turn and persists both message rows.
        with conn.transaction():

            if conversation_id is None:

                # A newly created conversation has no previous turn.
                if expected_previous_turn_id is not None:
                    raise ValueError(
                        "A new conversation must have "
                        "expected_previous_turn_id=None."
                    )

                # The inserted conversation row stays locked until this
                # transaction ends, so no additional SELECT FOR UPDATE is needed.
                conversation = create_conversation(conn)

                # Retrieve the ID generated by PostgreSQL.
                conversation_id = conversation["id"]

            else:

                # Lock the active conversation before checking its head.
                # Concurrent T1 requests for this conversation must wait here.
                locked_conversation = lock_active_conversation(
                    conn=conn,
                    conversation_id=conversation_id,
                )

                # Reject requests for missing or soft-deleted conversations.
                if locked_conversation is None:
                    raise ConversationNotFoundError(
                        f"Conversation {conversation_id} does not exist."
                    )

                # Compare the submitting tab's history with the current
                # conversation head while holding the row lock.
                latest_turn_id = locked_conversation["latest_turn_id"]

                if latest_turn_id != expected_previous_turn_id:
                    raise StaleConversationError(
                        f"Conversation {conversation_id} has changed. "
                        f"Expected turn: {expected_previous_turn_id}; "
                        f"current turn: {latest_turn_id}."
                    )

                # Reject another submission if an assistant response
                # is already streaming in this conversation.
                if has_active_assistant_generation(
                    conn=conn,
                    conversation_id=conversation_id,
                ):
                    raise ConversationBusyError(
                        f"Conversation {conversation_id} already has "
                        f"an active assistant generation."
                    )

            # Create both messages, advance the conversation head,
            # and update activity within this same T1 transaction.
            turn_record = create_chat_turn_messages(
                conn=conn,
                conversation_id=conversation_id,
                user_content=user_content,
                user_token_count=user_token_count,
            )

    # T1 is committed now, so prompt loading and network generation happen
    # without holding a database connection or the conversation row lock.
    turn_ids = {
        "conversation_id": conversation_id,
        "user_message_id": turn_record["user_message_id"],
        "assistant_message_id": turn_record["assistant_message_id"],
        "turn_id": turn_record["turn_id"],
    }

    # T1 has committed; _run_chat_turn now performs T2 on success or T3
    # on generation failure without holding the T1 connection or row lock.
    summarized = await _run_chat_turn(
        pool=pool,
        conversation_id=conversation_id,
        user_message_id=turn_ids["user_message_id"],
        assistant_message_id=turn_ids["assistant_message_id"],
        user_content=user_content,
        user_token_count=user_token_count,
        llm=llm,
        on_text_chunk=on_text_chunk,
    )

    return {**turn_ids, "summarized": summarized}


async def _run_chat_turn(
    pool: ConnectionPool,
    conversation_id: int,
    user_message_id: int,
    assistant_message_id: int,
    user_content: str,
    user_token_count: int,
    llm: GeminiLangChainClient,
    on_text_chunk: Callable[[str], None],
) -> bool:
    """Generate, stream, and persist the assistant response for one turn.

    IN
        pool
            ConnectionPool used to load prompt context and persist T2 or T3.

        conversation_id
            int, ID of the conversation containing this chat turn.

        user_message_id
            int, ID of the persisted user message. The context builder uses
            this as an exclusive boundary so the current input is not
            duplicated in history.

        assistant_message_id
            int, ID of the streaming assistant placeholder created in T1.

        user_content
            str, current user input, supplied separately to the chat prompt.

        user_token_count
            int, exact provider count or the agreed character-based estimate
            already persisted for the user message in T1.

        llm
            GeminiLangChainClient used to stream the response.

        on_text_chunk
            Callable[[str], None] invoked synchronously for each non-empty
            text chunk, allowing the caller to display output immediately.

    OUT
        None. On success, T2 persists the complete assistant response.
        On generation failure or cancellation, T3 persists the partial
        response and marks the assistant message failed.

    GOAL
        Load the saved summary and completed prior history, construct the
        model prompt, stream and accumulate the response, capture available
        provider usage, then persist the final outcome.

    IMPORTANT
        - Context loading releases its database connection before Gemini
          generation begins; no database connection is held while streaming.
        - This function does not own a transaction. The T2 and T3 persistence
          helpers each open and commit their respective transaction.
        - Provider usage is recorded only when valid counts are supplied.
          Otherwise, assistant message accounting uses the agreed
          ceil(character_count / 4) estimate.
        - Empty or non-text model output is treated as a generation failure.
        - Cancellation and other generation/callback failures attempt T3,
          then propagate to the caller.
        - T2 is outside the generation exception handler so a database
          persistence error is not recorded as a Gemini failure.
        - Failed-turn error details are kept in application logs; a
          non-sensitive message is stored with T3.
        - Automatic summarization is triggered by a later service slice.

    FLOW
        1. Load context and build prompt messages.
        2. Stream Gemini chunks, preserving partial text and forwarding
           each chunk to on_text_chunk.
        3. On failure or cancellation, persist T3 and re-raise.
        4. On success, resolve token counts and persist T2.
    """

    assistant_content = ""
    llm_was_invoked = False
    usage_metadata: Mapping[str, Any] | None = None

    try:
        prompt_messages = _build_chat_prompt_messages(
            pool=pool,
            conversation_id=conversation_id,
            user_message_id=user_message_id,
            user_content=user_content,
        )

        # Set this immediately before the provider call so T3 records a
        # failed LLM invocation only if Gemini was actually requested.
        llm_was_invoked = True

        async for chunk in llm.astream(prompt_messages):
            if chunk.usage_metadata is not None:
                # Keep the latest provider-reported totals; chunk metadata
                # is not assumed to be additive.
                usage_metadata = chunk.usage_metadata

            if isinstance(chunk.content, str):
                chunk_text = chunk.content
            else:
                text_parts: list[str] = []
                for content_part in chunk.content:
                    if isinstance(content_part, str):
                        text_parts.append(content_part)
                    elif (
                        isinstance(content_part, dict)
                        and content_part.get("type") == "text"
                        and isinstance(content_part.get("text"), str)
                    ):
                        text_parts.append(content_part["text"])
                    else:
                        raise TypeError(
                            "Gemini returned non-text content for a text chat turn."
                        )
                chunk_text = "".join(text_parts)

            if chunk_text:
                assistant_content += chunk_text
                on_text_chunk(chunk_text)

        if not assistant_content.strip():
            raise RuntimeError("Gemini returned an empty chat response.")

    except asyncio.CancelledError:
        # T3 persists cancellation before it propagates, so the assistant
        # placeholder does not remain in the streaming state.
        _persist_failed_chat_turn(
            pool=pool,
            conversation_id=conversation_id,
            assistant_message_id=assistant_message_id,
            partial_content=assistant_content,
            error_message="Chat generation was cancelled.",
            llm=llm,
            llm_was_invoked=llm_was_invoked,
        )
        raise

    except Exception:
        # Keep provider details in application logs; store a bounded,
        # non-sensitive failure description with the message and LLM record.
        logger.exception(
            "Chat turn generation failed for conversation %s.",
            conversation_id,
        )
        # T3 atomically marks the assistant response failed and preserves
        # any partial output before the original generation error propagates.
        _persist_failed_chat_turn(
            pool=pool,
            conversation_id=conversation_id,
            assistant_message_id=assistant_message_id,
            partial_content=assistant_content,
            error_message="Chat generation failed. See application logs.",
            llm=llm,
            llm_was_invoked=llm_was_invoked,
        )
        raise

    output_token_count = _reported_token_count(
        usage_metadata,
        "output_tokens",
    )
    assistant_token_count = (
        output_token_count
        if output_token_count is not None
        else _estimate_token_count_from_characters(assistant_content)
    )

    # T2 runs outside the generation try/except: persistence failures must
    # remain database errors, not be recorded as failed Gemini calls.
    # T2's helper atomically completes the response and updates accounting.
    updated_token_count = _persist_completed_chat_turn(
        pool=pool,
        conversation_id=conversation_id,
        assistant_message_id=assistant_message_id,
        assistant_content=assistant_content,
        user_token_count=user_token_count,
        assistant_token_count=assistant_token_count,
        llm=llm,
        input_token_count=_reported_token_count(
            usage_metadata,
            "input_tokens",
        ),
        output_token_count=output_token_count,
        total_token_count=_reported_token_count(
            usage_metadata,
            "total_tokens",
        ),
    )

    # Summarization runs after T2 commits, outside its transaction: it makes
    # a Gemini call, so no DB connection/lock is held, and its failure must
    # never invalidate the already-saved chat answer.
    try:
        return await trigger_summarization(
            pool=pool,
            conversation_id=conversation_id,
            unsummarized_token_count=updated_token_count,
            llm=llm,
        )
    except Exception:
        logger.exception(
            "Summarization failed for conversation %s; "
            "chat answer remains saved.",
            conversation_id,
        )
        return False


def stream_chat_turn(
    generation_manager: "ChatGenerationManager",
    assistant_message_id: int,
    after_event_id: int = 0,
) -> AsyncIterator[dict[str, Any]]:
    """
    Subscribe to the events generated for a chat turn.

    IN
        generation_manager
            ChatGenerationManager, manager holding generation state
            and buffered response events.

        assistant_message_id
            int, ID identifying the assistant generation.

        after_event_id
            int, ID of the last event already received by the subscriber.
            Defaults to zero for a new subscription.

    OUT
        AsyncIterator[dict], an asynchronous iterator of generation events.

        Events may represent:
            - Generated response chunks.
            - Successful generation completion.
            - Generation failure.
            - Explicit generation cancellation.

    IMPORTANT
        - Delegates event subscription to stream_manager.py.
        - Allows a subscriber to receive buffered events after reconnecting.
        - Does not start a new generation.
        - Does not access PostgreSQL or Gemini.
        - Does not own the background task.
        - Subscriber disconnection must not cancel generation.

    FLOW
        1. Subscribe using assistant_message_id.
        2. Resume from after_event_id.
        3. Yield available buffered and newly generated events.
        4. Stop when a terminal generation event is received.
    """

    ...


async def stop_chat_turn(
    generation_manager: "ChatGenerationManager",
    assistant_message_id: int,
) -> bool:
    """
    Explicitly cancel an active chat response generation.

    IN
        generation_manager
            ChatGenerationManager, manager tracking active generation tasks.

        assistant_message_id
            int, ID identifying the assistant generation to cancel.

    OUT
        bool indicating whether an active generation was found
        and cancellation was requested.

    IMPORTANT
        - Delegates cancellation to stream_manager.py.
        - Does not directly manipulate the asyncio task.
        - Does not directly update PostgreSQL.
        - The cancellation handler inside _run_chat_turn() is responsible
          for preserving partial content and executing T3.
        - Disconnecting an SSE subscriber must never call this function.
    """

    ...


def recover_interrupted_chat_turns(
    pool: ConnectionPool,
) -> int:
    """
    Recover assistant messages left in the streaming state after
    an unexpected application shutdown.

    IN
        pool
            ConnectionPool, application's PostgreSQL connection pool.

    OUT
        int, number of assistant messages successfully recovered.

    IMPORTANT
        - Called during application startup.
        - Uses a fresh database connection and transaction.
        - Delegates the SQL operation to turn_persistence.py or
          the appropriate message repository function.
        - Marks stale assistant messages with status="failed".
        - Does not increment the unsummarized token counter.
        - Does not record a successful LLM invocation.
        - Generated chunks are not available after an unexpected restart
          because individual chunks are not persisted to PostgreSQL.
        - The MVP recovery approach assumes a single application worker.

    FLOW
        1. Begin a database transaction.
        2. Find assistant messages still marked as streaming.
        3. Mark the interrupted messages as failed.
        4. Commit the transaction.
        5. Return the number of recovered messages.
    """

    ...


# ---------------------------------------------------------------------------
# Internal Persistence Functions
# ---------------------------------------------------------------------------


def _persist_completed_chat_turn(
    pool: ConnectionPool,
    conversation_id: int,
    assistant_message_id: int,
    assistant_content: str,
    user_token_count: int,
    assistant_token_count: int,
    llm: GeminiLangChainClient,
    input_token_count: int | None,
    output_token_count: int | None,
    total_token_count: int | None,
) -> int:
    """
    T2 - Persist a successful assistant response and update token accounting.

    Owns the transaction that finalizes the assistant message, records the
    successful LLM invocation, and increments the unsummarized token counter.

    IN
        pool
            ConnectionPool, application's PostgreSQL connection pool.

        conversation_id
            int, ID of the conversation being updated.

        assistant_message_id
            int, ID of the assistant placeholder being finalized.

        assistant_content
            str, complete generated assistant response.

        user_token_count
            int, token count of the user message.

        assistant_token_count
            int, resolved token count of the assistant response.

        llm
            GeminiLangChainClient, shared client providing the model name.

        input_token_count
            int | None, input token count reported by Gemini usage metadata.

        output_token_count
            int | None, output token count reported by Gemini usage metadata.

        total_token_count
            int | None, total token count reported by Gemini usage metadata.

    OUT
        int, updated unsummarized token count.

    IMPORTANT
        - Owns T2's database connection and transaction.
        - Delegates SQL operations and return-value validation
          to turn_persistence.py.
        - Commits all T2 operations atomically.
        - Any failure rolls back the entire transaction.
        - Provider usage values are not estimated.
        - Does not update conversations.updated_at.
    """

    # Acquire a database connection only after generation has completed.
    with pool.connection() as conn:

        # T2 keeps assistant finalization, LLM-call recording, and the
        # token-counter increment in one atomic transaction.
        with conn.transaction():

            updated_token_count = persist_completed_chat_turn(
                conn=conn,
                conversation_id=conversation_id,
                assistant_message_id=assistant_message_id,
                assistant_content=assistant_content,
                user_token_count=user_token_count,
                assistant_token_count=assistant_token_count,
                input_token_count=input_token_count,
                output_token_count=output_token_count,
                total_token_count=total_token_count,
                model=llm.model_name,
            )

    # Return the updated counter after the transaction commits.
    return updated_token_count


def _persist_failed_chat_turn(
    pool: ConnectionPool,
    conversation_id: int,
    assistant_message_id: int,
    partial_content: str,
    error_message: str,
    llm: GeminiLangChainClient,
    llm_was_invoked: bool,
) -> None:
    """
    T3 - Persist a failed or cancelled assistant response.

    Owns the transaction that marks the assistant message failed and records
    the failed LLM invocation when Gemini was called.

    IN
        pool
            ConnectionPool, application's PostgreSQL connection pool.

        conversation_id
            int, ID of the conversation being updated.

        assistant_message_id
            int, ID of the assistant placeholder being finalized.

        partial_content
            str, response content generated before the failure
            or explicit cancellation.

        error_message
            str, sanitized and bounded description of the failure
            or cancellation.

        llm
            GeminiLangChainClient, shared client providing the model name
            used when recording the failed invocation.

        llm_was_invoked
            bool, indicates whether a Gemini invocation was attempted.
            False when failure occurred before model invocation.

    OUT
        None.

    IMPORTANT
        - Owns T3's database connection and transaction.
        - Delegates SQL operations to turn_persistence.py.
        - Finalizes the assistant message as failed.
        - Preserves any generated partial response.
        - Records a failed LLM call only when Gemini was invoked.
        - Does not increment unsummarized_token_count.
        - Does not modify conversation summary state.
        - Any persistence failure rolls back the entire T3 transaction.
    """

    # Acquire a database connection only when the generation has terminated.
    with pool.connection() as conn:

        # T3 keeps assistant finalization and failed LLM-call recording atomic.
        with conn.transaction():

            persist_failed_chat_turn(
                conn=conn,
                conversation_id=conversation_id,
                assistant_message_id=assistant_message_id,
                partial_content=partial_content,
                error_message=error_message,
                model=llm.model_name,
                llm_was_invoked=llm_was_invoked,
            )
