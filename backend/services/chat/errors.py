"""
backend/services/chat/errors.py — chat turn exception types.

PURPOSE
    Lightweight exception classes shared by chat_service (raises
    them) and the CLI (routes send errors by type). Separate
    module so importing the types does not pull LangChain,
    psycopg, or Gemini client code into the CLI.
"""


class ConversationNotFoundError(RuntimeError):
    """Raised when the requested active conversation does not exist."""


class StaleConversationError(RuntimeError):
    """Raised when the submitting tab has outdated conversation history."""


class ConversationBusyError(RuntimeError):
    """
    Raised when the conversation already has an active generation.

    retry_after_seconds: worst-case wait until the streaming
    row expires (None when unknown). Live generation usually
    finishes far sooner.
    """

    def __init__(
        self,
        message: str,
        retry_after_seconds: int | None = None,
    ) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds
