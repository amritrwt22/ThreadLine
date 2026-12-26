
"""
Gemini LLM client using LangChain's ChatGoogleGenerativeAI integration.

Responsibilities:
    - Initialize and configure a reusable Gemini model instance using
      application settings.
    - Provide an asynchronous interface for model interaction:
        - ainvoke(): Generate and return a complete response.
        - astream(): Stream response chunks as they are generated.
        - count_tokens(): Count tokens in text using Gemini's token-counting API.
    - Accept LangChain-compatible messages as input.
    - Return LangChain response objects, preserving response content and
      available usage metadata.
    - Configure request timeouts and expose asynchronous client cleanup.

Design decisions:
    - Use LangChain's ChatGoogleGenerativeAI as the model integration.
    - Use asynchronous invocation (ainvoke/astream) to support non-blocking
      I/O in the FastAPI application.
    - Reuse the same configured model instance for chat and summarization.
    - Use ainvoke() for complete responses, including summarization.
    - Reserve astream() for user-facing chat responses where progressive
      delivery improves the experience.
    - Rely on response usage metadata for generated token counts rather
      than independently estimating them.
    - Use count_tokens() when an exact token count is required, such as
      counting user messages or when assistant usage metadata is unavailable.
    - Run the synchronous token-counting method in a worker thread so
      it does not block the asynchronous event loop.
    - Rely on the integration's default retry behaviour; no custom retry
      policy is implemented.

Boundaries:
    - Does not construct or load prompts.
    - Does not manage conversation context or decide when summarization
      should occur.
    - Does not decide when token counts are required or store token counts.
    - Does not perform database operations or persist LLM call records.
    - Does not manage chat or summarization workflows.

This module isolates Gemini-specific configuration and interaction behind
a reusable interface, keeping provider details out of the service layer.
"""

import asyncio

from collections.abc import AsyncIterator, Sequence

from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage
from langchain_google_genai import ChatGoogleGenerativeAI

from backend.core.config import Settings


class GeminiLangChainClient:
    """Reusable asynchronous client for interacting with Google Gemini."""

    def __init__(self, settings: Settings, model: str | None = None) -> None:
        """
        Initialize the Gemini model using application settings.

        Args:
            settings: Application configuration containing Gemini credentials,
                model identifier, and request timeout.

        Raises:
            ValueError: If the Gemini API key is not configured.
        """

        if settings.GEMINI_API_KEY is None:
            raise ValueError(
                "GEMINI_API_KEY must be configured to initialize "
                "GeminiLangChainClient."
            )
        
        # Public model identifier used when recording LLM calls.
        self.model_name: str = model or settings.GEMINI_MODEL

        # Internal LangChain model instance.
        # Used by this class's methods for model interaction.
        # Callers should use the public ainvoke(), astream(), and
        # count_tokens() methods.
        self._model = ChatGoogleGenerativeAI(
            model=self.model_name,
            api_key=settings.GEMINI_API_KEY.get_secret_value(),
            timeout=settings.GEMINI_TIMEOUT_SECONDS,
        )

    async def ainvoke(self, messages: Sequence[BaseMessage],) -> AIMessage:
        """
        Generate a complete model response asynchronously.

        Args:
            messages: LangChain-compatible conversation messages.

        Returns:
            AIMessage containing the generated response and available
            usage metadata.

        Model invocation errors are allowed to propagate to the caller.
        """

        return await self._model.ainvoke(messages)

    async def astream(self, messages: Sequence[BaseMessage],) -> AsyncIterator[AIMessageChunk]:
        """
        Stream model response chunks asynchronously.

        Args:
            messages: LangChain-compatible conversation messages.

        Yields:
            AIMessageChunk objects containing generated response content
            and any metadata provided with the chunks.

        Streaming errors are allowed to propagate to the caller.
        """

        async for chunk in self._model.astream(messages):
            yield chunk

    async def count_tokens(self, text: str,) -> int:
        """
        Count the tokens present in the supplied text using Gemini.

        Args:
            text: String whose token count is required.

        Returns:
            int representing the number of tokens reported by Gemini.

        The underlying LangChain get_num_tokens() method is synchronous
        and uses Google's token-counting API.

        asyncio.to_thread() runs that synchronous operation in a worker
        thread so the FastAPI event loop is not blocked while waiting
        for the API response.

        Token-counting errors are allowed to propagate to the caller.
        """

        return await asyncio.to_thread(
            self._model.get_num_tokens,
            text,
        )

    async def aclose(self) -> None:
        """
        Close the underlying model clients.

        Should be called during application shutdown.
        """

        await self._model.aclose()


# ---------------------------------------------------------------------------
# Architecture and Abstraction
# ---------------------------------------------------------------------------
#
# Threadline uses three layers for LLM interaction:
#
#   Google GenAI SDK
#       |
#       | Provider-specific communication with Google's Gemini API.
#       v
#   LangChain (ChatGoogleGenerativeAI)
#       |
#       | Provides a standardized model interface, message abstractions,
#       | asynchronous invocation, streaming, token counting, and
#       | response objects.
#       v
#   GeminiLangChainClient (Threadline)
#       |
#       | Centralizes application-specific model configuration and exposes
#       | a controlled interface to the rest of the application.
#       v
#   Threadline Services
#       |
#       | Use ainvoke(), astream(), and count_tokens() without depending
#       | directly on the provider integration or its initialization details.
#
# Why introduce GeminiLangChainClient instead of using LangChain directly?
#
# LangChain already provides the LLM abstraction, so another wrapper is not
# strictly necessary for model invocation.
#
# However, this application-level wrapper provides:
#
#   1. Encapsulation:
#      Services interact with our public client methods instead of accessing
#      the underlying LangChain model instance directly.
#
#   2. Centralized configuration:
#      Gemini initialization, credentials, model selection, and timeout
#      configuration are managed in one place.
#
#   3. Controlled integration:
#      Future application-specific behaviour can be introduced here without
#      spreading provider integration details across services.
#
#   4. Consistent token counting:
#      Services use the same configured Gemini model for token counting
#      instead of implementing provider-specific API calls themselves.
#
# This wrapper complements LangChain; it does not replace or duplicate
# LangChain's model abstraction.
# ---------------------------------------------------------------------------
