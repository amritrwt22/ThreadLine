import math
"""
Generate an updated conversation summary using Gemini.

Responsibilities:
    - Load the reusable summarization prompt template.
    - Insert the existing summary and selected messages into the prompt.
    - Invoke Gemini asynchronously to generate the updated summary.
    - Extract token usage from the LLM response metadata.
    - Count the generated summary tokens using the Gemini client.

Workflow:
    1. Receive the existing summary and selected messages.
    2. Format them using the summarization prompt's placeholders.
    3. Invoke Gemini using ainvoke().
    4. Extract the generated summary and available usage metadata.
    5. Count the generated summary tokens.
    6. Return the summary and usage details to the calling service.

The LLM client handles Gemini interaction and token counting.
The prompt loader handles prompt construction.
This module does not access the database or persist LLM call records.
"""

from langchain_core.messages import BaseMessage

from backend.llm.gemini_langchain_client import GeminiLangChainClient
from backend.llm.prompt_loader import get_summarization_prompt


async def generate_summary(
    llm: GeminiLangChainClient,
    existing_summary: str,
    messages_to_summarize: list[BaseMessage],
) -> dict:
    """Generate an updated summary from the existing summary and new messages.

    IN
        llm
            GeminiLangChainClient, configured client used for model
            invocation and token counting.

        existing_summary
            str, previously generated conversation summary.
            Empty string when generating the initial summary.

        messages_to_summarize
            list[BaseMessage], selected conversation messages in
            chronological order.

    OUT
        dict containing:

            summary
                str, newly generated summary incorporating the existing
                summary and selected messages.

            input_token_count
                int | None, input token count reported in the LLM response
                usage metadata.

            output_token_count
                int | None, output token count reported in the LLM response
                usage metadata.

            summary_token_count
                int, token count of the generated summary, calculated
                separately using Gemini's token-counting API.

    IMPORTANT
        - Uses the existing summarization prompt and its two placeholders:
          existing_summary and messages_to_summarize.
        - Invokes Gemini asynchronously without holding a database connection.
        - Uses response usage metadata when available; missing usage values
          remain None rather than being treated as zero.
        - Counts the generated summary separately because its exact token
          count is needed for future context and summarization decisions.
        - Raises invocation and token-counting errors to the calling service.
        - Does not persist the generated summary or usage information.
    """

    # Reusable prompt template containing the existing-summary and
    # selected-messages placeholders.
    summarization_prompt = get_summarization_prompt()

    # LangChain messages with both runtime placeholders populated.
    prompt_messages = summarization_prompt.format_messages(
        existing_summary=existing_summary,
        messages_to_summarize=messages_to_summarize,
    )

    # Complete Gemini response, including generated content and available
    # usage metadata.
    response = await llm.ainvoke(prompt_messages)

    # Extract the generated content from LangChain's AIMessage response.
    # Gemini normally returns a string, but LangChain can also represent
    # the response as a list of content blocks.
    summary = response.content

    if not isinstance(summary, str):
        # Extract only text blocks and combine them into one summary string.
        # Non-text blocks, such as image content, are ignored.
        summary = "".join(
            block["text"]
            for block in summary
            if isinstance(block, dict) and isinstance(block.get("text"), str)
        )

    # Remove leading and trailing whitespace or newlines from the summary.
    summary = summary.strip()

    # Stop processing if Gemini returned no usable text.
    # An empty summary must not be persisted or counted as a successful
    # summarization. Return zero summary tokens and no usage details.
    if not summary:
        return {
            "summary": "",
            "input_token_count": None,
            "output_token_count": None,
            "summary_token_count": 0,
        }
    
    
    # Token usage reported by LangChain/Gemini, when available.
    usage_metadata = response.usage_metadata or {}

    input_token_count = usage_metadata.get("input_tokens")
    output_token_count = usage_metadata.get("output_tokens")

    # Exact token count of the generated summary, used independently of
    # the full LLM response's output-token usage.
    try:
        summary_token_count = await llm.count_tokens(summary)
    except Exception:
        # Counting failure must not kill a good summary; use the agreed
        # character estimate (ceil(chars / 4)), same as chat_service.
        summary_token_count = math.ceil(len(summary) / 4)

    return {
        "summary": summary,
        "input_token_count": input_token_count,
        "output_token_count": output_token_count,
        "summary_token_count": summary_token_count,
    }