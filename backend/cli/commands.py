"""
backend/cli/commands.py — Command controllers for the ThreadLine CLI.

PURPOSE
    This module is the data layer behind the TUI. app.py never talks
    to a database, a service or the LLM directly; it calls the cmd_*
    functions here and renders what they return. That keeps the UI a
    thin adapter: when the real services are ready, only this file
    changes and the screens stay exactly as they are.

CURRENT STATE: REAL CONVERSATIONS, STUB CHAT (2026-12-24)
    Conversation CRUD + history read go through the real backend
    (conversation_service + message_repository) via
    RealConversationStore. Sending still returns STUB_REPLY and is
    not saved — chat_service wiring is the next phase. If boot
    cannot reach the database, main.py falls back to
    StubConversationStore with loud warnings (Claude-style).

    Sending a message appends the user message and ONE FIXED stub
    reply (STUB_REPLY). It is deliberately not an echo, so the chat
    screen shows the real You / ThreadLine turn shape.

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
        cmd_send_message        -> chat_service.start_chat_turn
                                   (pool + Gemini client injected there)

RESPONSIBILITIES
    - StubConversationStore: in-memory conversations + messages.
    - cmd_list_conversations(): conversations, most recent first.
    - cmd_create_conversation(): create + return a new conversation.
    - cmd_select_conversation(): look one conversation up by id.
    - cmd_fetch_history(): messages of one conversation, in order.
    - cmd_send_message(): append a user turn + the fixed stub reply.

ARCHITECTURAL BOUNDARY
    - UI-agnostic: no Textual or Rich imports in this file.
    - Every cmd_* returns (status_message, payload), the same
      convention the previous version of this file used, so app.py
      can show the message in the footer when something goes wrong.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

# The one fixed reply every stub turn returns. Replaced by the real
# streamed Gemini response when chat_service is wired in.
STUB_REPLY = (
    "This is a stub reply — the chat service is not wired up yet. "
    "The TUI, commands and conversation flow are working."
)


# -----------------------------------------------------------------------------
# STUB STORE
# -----------------------------------------------------------------------------

class StubConversationStore:
    """
    In-memory stand-in for PostgreSQL + the service layer.

    INTENT
        Hold conversations and their messages for the lifetime of
        the process, shaped exactly like the real database rows, so
        the TUI can be built and judged on its own.

    IMPORTANT
        - Seeded with the sample conversations from the mockup, with
          timestamps relative to "now" so /list shows 2h ago, 1d ago
          and so on, exactly like the photo.
        - State is per-process: restarting the CLI resets it. That is
          expected until the real wiring lands.
        - IDs and turn IDs are simple counters, mirroring the SERIAL
          columns in backend/db/schema.sql.
    """

    def __init__(self, seed: bool = True) -> None:
        """
        IN
            seed: bool — load the mockup's sample conversations.
                  Tests pass False to start from an empty store.
        """
        self._conversations: dict[int, dict[str, Any]] = {}
        self._messages: dict[int, list[dict[str, Any]]] = {}
        self._next_conversation_id = 1
        self._next_message_id = 1
        self._next_turn_id = 1
        if seed:
            self._seed()

    # -- Seeding -----------------------------------------------------------

    def _seed(self) -> None:
        """
        Load sample data matching the mockup's /list screen.

        IMPORTANT
            - Only "Fix database bug" carries a message history (the
              RAG exchange from the mockup's active-chat screen);
              the rest start empty, like freshly created threads.
        """
        now = datetime.now(timezone.utc)
        samples = [
            ("Fix database bug", timedelta(hours=2)),
            ("ThreadLine Features", timedelta(days=1)),
            ("LLM Evaluation Plan", timedelta(days=2)),
            ("Project Ideas", timedelta(days=3)),
            ("Learning LangChain", timedelta(days=5)),
            ("Random Thoughts", timedelta(weeks=1)),
        ]
        for title, age in samples:
            conversation = self._insert_conversation(
                title=title, created_at=now - age, updated_at=now - age
            )
            if title == "Fix database bug":
                self._append_turn(
                    conversation,
                    user_content="what's the best approach for RAG?",
                    assistant_content=(
                        "A solid RAG approach typically involves:\n"
                        "1.  Good chunking strategy\n"
                        "2.  High-quality embeddings\n"
                        "3.  Efficient retrieval (e.g. vector DB)\n"
                        "4.  Augmented generation with relevant context\n"
                        "\n"
                        "Let me know if you want a deeper dive into any of these!"
                    ),
                    at=now - age,
                )

    # -- Internal row builders ---------------------------------------------
    # These two helpers are the only places rows are created, so the
    # dict shapes stay consistent everywhere (and match the schema).

    def _insert_conversation(
        self,
        title: str,
        created_at: datetime,
        updated_at: datetime,
    ) -> dict[str, Any]:
        """Create one conversation row and return it."""
        conversation = {
            "id": self._next_conversation_id,
            "title": title,
            "created_at": created_at,
            "updated_at": updated_at,
            "latest_turn_id": None,
        }
        self._next_conversation_id += 1
        self._conversations[conversation["id"]] = conversation
        self._messages[conversation["id"]] = []
        return conversation

    def _append_turn(
        self,
        conversation: dict[str, Any],
        user_content: str,
        assistant_content: str,
        at: datetime,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """
        Append one user+assistant turn to a conversation.

        IMPORTANT
            - Both messages share one turn_id, mirroring the real
              schema where a logical turn is two rows, one per role.
            - updated_at moves to the turn time so /list ordering
              (most recent first) behaves like the real sidebar.
        """
        turn_id = self._next_turn_id
        self._next_turn_id += 1
        messages = []
        for role, content in (
            ("user", user_content),
            ("assistant", assistant_content),
        ):
            message = {
                "id": self._next_message_id,
                "conversation_id": conversation["id"],
                "turn_id": turn_id,
                "role": role,
                "content": content,
                "status": "completed",
                "created_at": at,
            }
            self._next_message_id += 1
            self._messages[conversation["id"]].append(message)
            messages.append(message)
        conversation["latest_turn_id"] = turn_id
        conversation["updated_at"] = at
        return messages[0], messages[1]

    # -- Store operations used by the cmd_* controllers ---------------------

    def list_conversations(self, limit: int = 50) -> list[dict[str, Any]]:
        """All conversations, most recently active first."""
        ordered = sorted(
            self._conversations.values(),
            key=lambda c: (c["updated_at"], c["created_at"], c["id"]),
            reverse=True,
        )
        # Return copies so the UI can never mutate store state.
        return [dict(c) for c in ordered[:limit]]

    def create_conversation(self, title: str) -> dict[str, Any]:
        """Create an empty conversation with the given title."""
        now = datetime.now(timezone.utc)
        conversation = self._insert_conversation(title, now, now)
        return dict(conversation)

    def get_conversation(
        self, conversation_id: int
    ) -> dict[str, Any] | None:
        """One conversation by id, or None if it does not exist."""
        conversation = self._conversations.get(conversation_id)
        return dict(conversation) if conversation else None

    def fetch_history(
        self, conversation_id: int, limit: int = 50
    ) -> list[dict[str, Any]]:
        """Latest `limit` messages of a conversation, oldest first."""
        messages = self._messages.get(conversation_id, [])
        return [dict(m) for m in messages[-limit:]]

    def rename_conversation(
        self, conversation_id: int, title: str
    ) -> dict[str, Any] | None:
        """Rename one conversation; None if missing."""
        conversation = self._conversations.get(conversation_id)
        if conversation is None:
            return None
        conversation["title"] = title
        return dict(conversation)

    def delete_conversation(self, conversation_id: int) -> bool:
        """Delete one conversation; False if missing."""
        if conversation_id not in self._conversations:
            return False
        del self._conversations[conversation_id]
        self._messages.pop(conversation_id, None)
        return True

    def send_message(
        self, conversation_id: int, user_content: str
    ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        """
        Append a user message plus the fixed stub reply.

        OUT
            (user_message, assistant_message), or None when the
            conversation does not exist.
        """
        conversation = self._conversations.get(conversation_id)
        if conversation is None:
            return None
        return self._append_turn(
            conversation,
            user_content=user_content,
            assistant_content=STUB_REPLY,
            at=datetime.now(timezone.utc),
        )



# -----------------------------------------------------------------------------
# REAL STORE (PostgreSQL via conversation_service)
# -----------------------------------------------------------------------------

class NoGeminiClientError(RuntimeError):
    """Sending attempted with no Gemini client (no API key)."""


class RealConversationStore:
    """
    Real conversation data through the backend service layer.

    INTENT
        Same interface as StubConversationStore, so app.py and the
        cmd_* controllers do not care which store they hold. All
        five conversation_service functions are used; history comes
        from message_repository.get_conversation_messages (no
        service wrapper exists for it).

    IMPORTANT
        - Backend is sync (psycopg). app.py runs these calls in ONE
          worker thread (asyncio.to_thread) so the UI thread never
          freezes; the app handles one request at a time, so one
          worker is enough (locked decision, 2026-12-24).
        - send_message is still stub: reply is STUB_REPLY, nothing
          is written to the database yet.
    """

    def __init__(self, pool: Any, gemini_client: Any = None) -> None:
        """
        IN
            pool: open psycopg ConnectionPool (owned by main.py,
                  which also closes it on exit).
            gemini_client: GeminiLangChainClient built at boot with
                  the saved /model choice, or None when no API key
                  is configured (degraded mode: sending blocked,
                  conversations still readable). Owned by main.py.
        """
        self._pool = pool
        self.gemini_client = gemini_client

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

    def send_message(
        self, conversation_id: int, user_content: str
    ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        """
        Stub turn: fixed reply, NOT saved (chat wiring is next).

        OUT
            (user, assistant) dicts shaped like message rows, or
            None if the conversation no longer exists.
        """
        if self.get_conversation(conversation_id) is None:
            return None
        if self.gemini_client is None:
            # Degraded mode: no API key, so no reply can be
            # generated. Block here instead of faking a stub reply;
            # nothing is saved.
            raise NoGeminiClientError(
                "GEMINI_API_KEY not set — add it to .env to send messages"
            )
        now = datetime.now(timezone.utc)
        user = {"id": 0, "conversation_id": conversation_id,
                "turn_id": None, "role": "user",
                "content": user_content, "status": "completed",
                "created_at": now}
        assistant = dict(user, role="assistant", content=STUB_REPLY)
        return user, assistant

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
        store: the stub store (later: the connection pool).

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
        store: the stub store (later: the connection pool).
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
        store: the stub store (later: the connection pool).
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
        store: the stub store (later: the connection pool).
        conversation_id: the conversation being opened.
        limit: maximum messages to return, latest first window.

    OUT
        Message dicts in chronological order (oldest first), ready
        to render top to bottom.
    """
    return store.fetch_history(conversation_id, limit=limit)


def cmd_send_message(
    store: Any,
    conversation_id: int,
    user_content: str,
) -> tuple[str, tuple[dict[str, Any], dict[str, Any]] | None]:
    """
    Send one user message and return the turn that was recorded.

    IN
        store: the stub store (later: pool + Gemini client).
        conversation_id: the active conversation.
        user_content: the message text, already stripped/non-empty.

    OUT
        (message, (user_message, assistant_message)) on success;
        (message, None) if the conversation no longer exists.

    IMPORTANT
        - Stub phase: the assistant side is always STUB_REPLY.
        - Wiring phase: this becomes chat_service.start_chat_turn,
          which streams chunks; app.py will then render incrementally
          instead of receiving the finished assistant message here.
    """
    try:
        turn = store.send_message(conversation_id, user_content)
    except NoGeminiClientError as exc:
        return str(exc), None
    if turn is None:
        return f"Conversation {conversation_id} not found.", None
    return "Message sent.", turn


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
