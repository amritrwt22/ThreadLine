"""
backend/cli/commands.py — Command controllers for the ThreadLine CLI.

PURPOSE
    This module is the data layer behind the TUI. app.py never talks
    to a database, a service or the LLM directly; it calls the cmd_*
    functions here and renders what they return. That keeps the UI a
    thin adapter: when the real services are ready, only this file
    changes and the screens stay exactly as they are.

CURRENT STATE: REAL CONVERSATIONS, REAL CHAT (2026-12-27)
    Conversation CRUD + history read go through the real backend
    (conversation_service + message_repository) via
    RealConversationStore. Sending runs a real turn through
    chat_service.start_chat_turn with streamed chunks. No stub
    data or stub replies anywhere: database down means
    UnavailableStore (empty lists, error on create/send); missing
    API key means degraded mode (error on send, nothing saved).

DATA SHAPES (mirroring the real backend on purpose)
    Conversation dicts use the same keys the repositories return:
        id, title, created_at, updated_at, latest_turn_id
    Message dicts use the same keys as message_repository rows:
        id, conversation_id, turn_id, role, content, status,
        created_at
    Because the shapes already match, the future wiring is a swap of
    function bodies, not a rewrite of app.py:

        cmd_list_conversations  -> conversation_service.list_conversations
        cmd_create_conversation -> conversation_service.create_conversation
        cmd_select_conversation -> conversation_service.get_conversation
        cmd_fetch_history       -> message_repository.get_conversation_messages
        store.send_turn         -> chat_service.start_chat_turn
                                   (async, streamed via callback)

RESPONSIBILITIES
    - UnavailableStore: database-down placeholder, errors only.
    - cmd_list_conversations(): conversations, most recent first.
    - cmd_create_conversation(): create + return a new conversation.
    - cmd_select_conversation(): look one conversation up by id.
    - cmd_fetch_history(): messages of one conversation, in order.

ARCHITECTURAL BOUNDARY
    - UI-agnostic: no Textual or Rich imports in this file.
    - Every cmd_* returns (status_message, payload), the same
      convention the previous version of this file used, so app.py
      can show the message in the footer when something goes wrong.
"""

from __future__ import annotations

from typing import Any

# Send-error types re-exported for app.py routing. Lightweight
# module: no LangChain/psycopg pulled into the CLI.
from backend.services.chat.errors import (
    ConversationBusyError,
    ConversationNotFoundError,
    StaleConversationError,
)

# ----------------------------------------------------------------------------
# UNAVAILABLE STORE (database down at boot)
# ----------------------------------------------------------------------------

class DatabaseUnavailableError(RuntimeError):
    """Operation attempted while the database is unreachable."""


class UnavailableStore:
    """
    Placeholder store when boot cannot reach PostgreSQL.

    Same interface as RealConversationStore so app.py needs no
    special cases: lists are empty, everything else raises
    DatabaseUnavailableError. No fake conversations or replies.
    """

    _ERROR = "Database unavailable — check DATABASE_URL in .env"

    def list_conversations(self, limit: int = 50) -> list[dict[str, Any]]:
        """No database, so no conversations to list."""
        return []

    def create_conversation(self, title: str) -> dict[str, Any]:
        """Cannot create without a database."""
        raise DatabaseUnavailableError(self._ERROR)

    def get_conversation(
        self, conversation_id: int
    ) -> dict[str, Any] | None:
        """Cannot look up without a database."""
        raise DatabaseUnavailableError(self._ERROR)

    def rename_conversation(
        self, conversation_id: int, title: str
    ) -> dict[str, Any] | None:
        """Cannot rename without a database."""
        raise DatabaseUnavailableError(self._ERROR)

    def delete_conversation(self, conversation_id: int) -> bool:
        """Cannot delete without a database."""
        raise DatabaseUnavailableError(self._ERROR)

    def fetch_history(
        self, conversation_id: int, limit: int = 10
    ) -> list[dict[str, Any]]:
        """Cannot read history without a database."""
        raise DatabaseUnavailableError(self._ERROR)

    async def send_turn(
        self,
        conversation_id: int,
        expected_previous_turn_id: int | None,
        user_content: str,
        on_text_chunk,
    ) -> dict[str, Any]:
        """Cannot send without a database; error only, no fake reply."""
        raise DatabaseUnavailableError(self._ERROR)

    async def switch_model(self, model_id: str) -> None:
        """No client to rebuild without a database; footer-only."""
        return None


# -----------------------------------------------------------------------------
# REAL STORE (PostgreSQL via conversation_service)
# -----------------------------------------------------------------------------

class NoGeminiClientError(RuntimeError):
    """Sending attempted with no Gemini client (no API key)."""


class RealConversationStore:
    """
    Real conversation data through the backend service layer.

    INTENT
        Same interface as UnavailableStore, so app.py and the
        cmd_* controllers do not care which store they hold. All
        five conversation_service functions are used; history comes
        from message_repository.get_conversation_messages (no
        service wrapper exists for it).

    IMPORTANT
        - Backend is sync (psycopg). app.py runs these calls in ONE
          worker thread (asyncio.to_thread) so the UI thread never
          freezes; the app handles one request at a time, so one
          worker is enough (locked decision, 2026-12-24).
        - send_turn runs a real streamed turn via chat_service.
    """

    def __init__(
        self, pool: Any, gemini_client: Any = None, settings: Any = None
    ) -> None:
        """
        IN
            pool: open psycopg ConnectionPool (owned by main.py,
                  which also closes it on exit).
            gemini_client: GeminiLangChainClient built at boot with
                  the saved /model choice, or None when no API key
                  is configured (degraded mode: sending blocked,
                  conversations still readable). Owned by main.py.
            settings: Settings loaded from .env at boot, kept so
                  switch_model can rebuild the client for a new
                  model without restarting the app.
        """
        self._pool = pool
        self.gemini_client = gemini_client
        self._settings = settings

    def list_conversations(self, limit: int = 50) -> list[dict[str, Any]]:
        """Active conversations, last activity (updated_at) first."""
        from backend.services import conversation_service
        return conversation_service.list_conversations(
            self._pool, limit=limit
        )

    def create_conversation(self, title: str) -> dict[str, Any]:
        """Create an empty conversation (kept even if never used)."""
        from backend.services import conversation_service
        return conversation_service.create_conversation(
            self._pool, title
        )

    def get_conversation(
        self, conversation_id: int
    ) -> dict[str, Any] | None:
        """One active conversation by id, or None."""
        from backend.services import conversation_service
        return conversation_service.get_conversation(
            self._pool, conversation_id
        )

    def rename_conversation(
        self, conversation_id: int, title: str
    ) -> dict[str, Any] | None:
        """Rename; None if missing/deleted."""
        from backend.services import conversation_service
        return conversation_service.rename_conversation(
            self._pool, conversation_id, title
        )

    def delete_conversation(self, conversation_id: int) -> bool:
        """Soft-delete; False if missing/already deleted."""
        from backend.services import conversation_service
        return conversation_service.delete_conversation(
            self._pool, conversation_id
        )

    def fetch_history(
        self, conversation_id: int, limit: int = 10
    ) -> list[dict[str, Any]]:
        """
        Latest `limit` messages, chronological (display only).

        Locked decision: display latest 10; Gemini context is
        built separately by the backend and is not limited here.
        """
        from backend.db.repositories import message_repository
        with self._pool.connection() as conn:
            return message_repository.get_conversation_messages(
                conn, conversation_id, limit=limit
            )

    async def send_turn(
        self,
        conversation_id: int,
        expected_previous_turn_id: int | None,
        user_content: str,
        on_text_chunk,
    ) -> dict[str, Any]:
        """
        Run one real chat turn through chat_service.start_chat_turn.

        INTENT
            Bridge between UI and service: store owns pool and
            gemini_client, app.py owns rendering. Service streams
            chunks by calling on_text_chunk(chunk_text) as Gemini
            generates; app.py appends and re-renders (throttled).

        IN
            conversation_id: open conversation, already created
                (title-first flow, so never None here).
            expected_previous_turn_id: head tracked by app.py;
                service rejects the turn if DB head moved.
            user_content: message text.
            on_text_chunk: callback receiving each text chunk.

        OUT
            {conversation_id, user_message_id,
             assistant_message_id, turn_id, summarized}

        RAISES
            NoGeminiClientError in degraded mode (nothing saved).
            Chat service errors (stale/busy/not found/generation
            failure) propagate; app.py decides display.
        """
        if self.gemini_client is None:
            raise NoGeminiClientError(
                "GEMINI_API_KEY not set — add it to .env to send messages"
            )
        from backend.services.chat_service import start_chat_turn

        return await start_chat_turn(
            self._pool,
            conversation_id,
            expected_previous_turn_id,
            user_content,
            self.gemini_client,
            on_text_chunk,
        )


    async def switch_model(self, model_id: str) -> None:
        """
        Rebuild the Gemini client for a newly selected model.

        INTENT
            Model name is baked into the LangChain client at
            construction, so switching means building a new client
            from saved settings, swapping it in, then closing the
            old one. Swap before close so there is never a moment
            with a dead client. Input is locked during generation,
            so the old client is never closed mid-request.

        IN
            model_id: catalog id chosen via /model.

        IMPORTANT
            No-op in degraded mode (no settings or no API key):
            footer/config still change, sending keeps erroring
            until a key is added and the app restarts.
        """
        if self._settings is None:
            return
        from backend.llm.gemini_langchain_client import (
            GeminiLangChainClient,
        )

        try:
            new_client = GeminiLangChainClient(
                self._settings, model=model_id
            )
        except ValueError:
            return
        old_client = self.gemini_client
        self.gemini_client = new_client
        if old_client is not None:
            await old_client.aclose()


# -----------------------------------------------------------------------------
# COMMAND CONTROLLERS
# -----------------------------------------------------------------------------
# app.py calls these and only these. Each returns (message, payload):
# the message is shown in the footer on failure and is available for
# logging on success; the payload is what the screen renders.
#
# FUTURE WIRING: keep these signatures, replace the store calls with
# conversation_service / chat_service calls (pool and Gemini client
# will be injected into this module at that point, not into app.py).

def cmd_list_conversations(
    store: Any,
) -> tuple[str, list[dict[str, Any]]]:
    """
    List conversations for the /list selector, most recent first.

    IN
        store: RealConversationStore or UnavailableStore.

    OUT
        (message, conversations) — conversations may be empty.
    """
    conversations = store.list_conversations()
    if not conversations:
        return "No conversations yet. Use /new to start one.", []
    return "Recent conversations retrieved.", conversations


def cmd_create_conversation(
    store: Any,
    title: str,
) -> tuple[str, dict[str, Any]]:
    """
    Create a new conversation from the /new title flow.

    IN
        store: RealConversationStore or UnavailableStore.
        title: title typed by the user; already stripped/non-empty.

    OUT
        (message, conversation) — the created conversation dict.
    """
    conversation = store.create_conversation(title)
    return f"Created '{conversation['title']}'.", conversation


def cmd_select_conversation(
    store: Any,
    conversation_id: int,
) -> tuple[str, dict[str, Any] | None]:
    """
    Validate and fetch the conversation picked in /list.

    IN
        store: RealConversationStore or UnavailableStore.
        conversation_id: id carried by the selected list row.

    OUT
        (message, conversation) — conversation is None if missing.
    """
    conversation = store.get_conversation(conversation_id)
    if conversation is None:
        return f"Conversation {conversation_id} not found.", None
    return f"Switched to '{conversation['title']}'.", conversation


def cmd_fetch_history(
    store: Any,
    conversation_id: int,
    limit: int = 10,
) -> list[dict[str, Any]]:
    """
    Load a conversation's messages for the chat transcript.

    IN
        store: RealConversationStore or UnavailableStore.
        conversation_id: the conversation being opened.
        limit: maximum messages to return, latest first window.

    OUT
        Message dicts in chronological order (oldest first), ready
        to render top to bottom.
    """
    return store.fetch_history(conversation_id, limit=limit)


def cmd_rename_conversation(
    store: Any, conversation_id: int, title: str
) -> tuple[str, dict[str, Any] | None]:
    """
    Rename the active conversation (/rename <title>).

    OUT
        (message, conversation) — None if it no longer exists.
    """
    conversation = store.rename_conversation(conversation_id, title)
    if conversation is None:
        return f"Conversation {conversation_id} not found.", None
    return f"Renamed to '{title}'.", conversation


def cmd_delete_conversation(
    store: Any, conversation_id: int
) -> tuple[str, bool]:
    """
    Delete the active conversation (after y/n confirmation).

    OUT
        (message, deleted) — soft delete in the real store.
    """
    deleted = store.delete_conversation(conversation_id)
    if not deleted:
        return f"Conversation {conversation_id} not found.", False
    return "Conversation deleted.", True
