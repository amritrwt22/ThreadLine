"""
Persist a successfully generated conversation summary.

Responsibilities:
    - Save the generated summary and advance its checkpoint using CAS.
    - Record the successful summarization LLM call.
    - Decrement the cached unsummarized token count.
    - Ensure every required database operation succeeds before returning.

Workflow:
    1. Save the summary using the expected checkpoint.
    2. Record the successful LLM call and its token usage.
    3. Decrement the cached counter by the exact token count of the
       messages included in the summary.
    4. Return the saved summary record.

All database operations use the connection supplied by the calling service.

TRANSACTION OWNERSHIP:
    - The calling service opens and commits the transaction.
    - This module does not acquire connections or manage transactions.
    - Any unsuccessful repository operation raises an exception so the
      caller's transaction can roll back all changes.

The LLM invocation and token counting must happen before this module is called.
"""

from typing import Any

from psycopg import Connection

from backend.db.repositories.conversation_summary_repository import (
    upsert_conversation_summary,
)
from backend.db.repositories.conversation_repository import (
    decrement_unsummarized_token_count,
)
from backend.db.repositories.llm_call_repository import create_llm_call


def persist_summary(
    conn: Connection,
    conversation_id: int,
    summary: str,
    through_message_id: int,
    expected_checkpoint: int,
    selected_token_count: int,
    summary_token_count: int,
    model: str,
    input_token_count: int | None = None,
    output_token_count: int | None = None,
) -> dict[str, Any]:
    """Persist the generated summary and its associated database records.

    IN
        conn
            Connection, active Psycopg connection supplied by the service.

        conversation_id
            int, ID of the conversation being summarized.

        summary
            str, newly generated and validated summary content.

        through_message_id
            int, ID of the last message included in the new summary.
            Becomes the new summary checkpoint.

        expected_checkpoint
            int, checkpoint originally read before summary generation.
            Used for CAS validation to reject stale summarization results.
            Zero represents a conversation without an existing summary.

        selected_token_count
            int, exact combined token count of the selected messages.
            Used to decrement the cached unsummarized token counter.

        summary_token_count
            int, token count of the newly generated summary.
            Stored in conversation_summaries.token_count.

        model
            str, identifier of the Gemini model used for summarization.

        input_token_count
            int | None, input token usage reported by Gemini.

        output_token_count
            int | None, output token usage reported by Gemini.

    OUT
        dict[str, Any] containing the successfully saved summary record:
            conversation_id
            summary
            through_message_id
            token_count
            updated_at

    IMPORTANT
        - Uses CAS to prevent stale summarization results from overwriting
          a newer conversation summary.
        - Records only successful summarization calls.
        - Decrements by selected_token_count, not summary_token_count.
        - Raises an exception if any required repository operation fails.
        - Does not acquire connections or manage transactions.
        - The caller must execute this function inside conn.transaction().
    """

    # Save the generated summary and advance its checkpoint.
    # None means the conversation is unavailable, the checkpoint is invalid,
    # or CAS rejected this result because the existing checkpoint changed.
    summary_record = upsert_conversation_summary(
        conn=conn,
        conversation_id=conversation_id,
        summary=summary,
        through_message_id=through_message_id,
        expected_checkpoint=expected_checkpoint,
        token_count=summary_token_count,
    )

    if summary_record is None:
        raise RuntimeError(
            "Failed to persist conversation summary: "
            "checkpoint validation failed or conversation is unavailable."
        )

    # Record the successful summarization invocation.
    # No message_id is associated with summarization because it summarizes
    # multiple messages rather than generating one individual response.
    llm_call_id = create_llm_call(
        conn=conn,
        conversation_id=conversation_id,
        call_type="summarization",
        model=model,
        status="success",
        input_tokens=input_token_count,
        output_tokens=output_token_count,
    )

    if llm_call_id is None:
        raise RuntimeError(
            "Failed to record the successful summarization LLM call."
        )

    # Remove the tokens now represented by the saved summary from the
    # cached counter. This uses the selected messages' token total, not
    # the token count of the newly generated summary.
    counter_updated = decrement_unsummarized_token_count(
        conn=conn,
        conversation_id=conversation_id,
        token_count=selected_token_count,
    )

    if not counter_updated:
        raise RuntimeError(
            "Failed to decrement the unsummarized token counter."
        )

    return summary_record