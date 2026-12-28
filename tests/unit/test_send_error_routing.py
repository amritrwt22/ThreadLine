"""
tests/unit/test_send_error_routing.py — send-error routing tests.

PURPOSE
    Verify _generate routes each send failure by exception type:
    stale reloads conversation from DB, busy/db-down/no-key do
    nothing, own generation failure resyncs head only.

    Fake store, no database, no Gemini. Textual pilot drives
    the real TUI; asyncio.run avoids pytest-asyncio dependency.
"""

import asyncio
import os
from datetime import datetime, timezone

os.environ.setdefault("HOME", "/tmp")

from textual.widgets import Input

from backend.cli.app import ThreadLineApp
from backend.cli.commands import (
    ConversationBusyError,
    DatabaseUnavailableError,
    NoGeminiClientError,
    StaleConversationError,
)
from backend.cli.widgets import ErrorLine, MessageBlock


class FakeStore:
    """In-memory store; mode selects the send outcome."""

    def __init__(self):
        self.mode = "ok"
        self.head = 5
        self.history = []
        self.fail_fetch = False

    def list_conversations(self, limit=50):
        return [{
            "id": 1, "title": "Alpha",
            "updated_at": datetime.now(timezone.utc),
            "latest_turn_id": self.head,
        }]

    def get_conversation(self, conversation_id):
        if self.fail_fetch:
            raise RuntimeError("fetch failed")
        return self.list_conversations()[0]

    def fetch_history(self, conversation_id, limit=10):
        if self.fail_fetch:
            raise RuntimeError("fetch failed")
        return list(self.history)

    async def switch_model(self, model_id):
        pass

    async def send_turn(self, cid, expected, text, on_chunk):
        if self.mode == "stale":
            # Other tab saved a turn; this send saved nothing.
            self.head = 6
            self.history = [
                {"role": "user", "content": "from other tab",
                 "status": "completed"},
                {"role": "assistant", "content": "other reply",
                 "status": "completed"},
            ]
            raise StaleConversationError("stale")
        if self.mode == "busy":
            raise ConversationBusyError("busy", retry_after_seconds=45)
        if self.mode == "dbdown":
            raise DatabaseUnavailableError("db down")
        if self.mode == "nokey":
            raise NoGeminiClientError("no key")
        if self.mode == "genfail":
            self.head = 7
            on_chunk("partial answer")
            raise RuntimeError("gemini boom")
        on_chunk("ok reply")
        return {"turn_id": 8, "summarized": False}


def transcript_texts(app):
    """Raw text of every message block currently mounted."""
    return [block._raw for block in app.query(MessageBlock)]


async def run_scenario(mode, text="hello"):
    """Open conversation, send once in mode, return app+store."""
    store = FakeStore()
    app = ThreadLineApp(store=store)
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.pause()
        await app.open_conversation(1)
        await pilot.pause()
        store.mode = mode
        user_input = app.query_one("#user-input", Input)
        user_input.value = text
        await pilot.press("enter")
        await pilot.pause(0.6)
        state = {
            "errors": [e._raw for e in app.query(ErrorLine)],
            "texts": transcript_texts(app),
            "head": app._expected_previous_turn_id,
            "disabled": user_input.disabled,
            "mode": app.mode,
        }
        return state, store, user_input


def test_stale_reloads_conversation_from_db():
    """Stale: unsaved band gone, other tab turn visible, head new."""
    state, store, user_input = asyncio.run(
        run_scenario("stale", "hllo unsaved")
    )
    texts = state["texts"]
    assert "from other tab" in texts
    # Unsent band kept session-only under refreshed history,
    # ErrorLine explains; neither is in DB.
    assert "hllo unsaved" in texts
    assert any("Not sent" in e and "another tab" in e
               for e in state["errors"])
    assert state["head"] == 6
    assert not state["disabled"]


def test_stale_then_next_send_succeeds():
    """After stale reload, next send passes head check."""
    async def scenario():
        store = FakeStore()
        app = ThreadLineApp(store=store)
        async with app.run_test(size=(140, 45)) as pilot:
            await pilot.pause()
            await app.open_conversation(1)
            await pilot.pause()
            user_input = app.query_one("#user-input", Input)
            store.mode = "stale"
            user_input.value = "first"
            await pilot.press("enter")
            await pilot.pause(0.6)
            store.mode = "ok"
            user_input.value = "second"
            await pilot.press("enter")
            await pilot.pause(0.6)
            return {"head": app._expected_previous_turn_id,
                    "texts": transcript_texts(app)}
    state = asyncio.run(scenario())
    assert state["head"] == 8
    assert "ok reply" in state["texts"]


def test_busy_does_not_reload_or_resync():
    """Busy: error only; band stays, head unchanged."""
    state, store, user_input = asyncio.run(
        run_scenario("busy", "busy msg")
    )
    assert "busy msg" in state["texts"]
    assert any("another tab is generating" in e
               and "~45s" in e for e in state["errors"])
    assert state["head"] == 5
    assert not state["disabled"]


def test_db_down_and_no_key_do_nothing():
    """Blocked before T1: no reload, no resync, band stays."""
    for mode in ("dbdown", "nokey"):
        state, store, user_input = asyncio.run(
            run_scenario(mode, f"{mode} msg")
        )
        assert f"{mode} msg" in state["texts"]
        assert any("Not sent" in e for e in state["errors"])
        assert state["head"] == 5
        assert not state["disabled"]


def test_generation_failure_resyncs_head_only():
    """Own failure: partial stays, head copied, no reload."""
    state, store, user_input = asyncio.run(
        run_scenario("genfail", "fail msg")
    )
    texts = state["texts"]
    assert "fail msg" in texts
    assert "partial answer" in texts
    assert any("gemini boom" in e for e in state["errors"])
    assert state["head"] == 7
    assert not state["disabled"]


def test_open_conversation_still_works():
    """Helper extraction regression: normal open loads history."""
    async def scenario():
        store = FakeStore()
        store.history = [
            {"role": "user", "content": "old q",
             "status": "completed"},
        ]
        app = ThreadLineApp(store=store)
        async with app.run_test(size=(140, 45)) as pilot:
            await pilot.pause()
            await app.open_conversation(1)
            await pilot.pause()
            return {"mode": app.mode,
                    "texts": transcript_texts(app),
                    "head": app._expected_previous_turn_id}
    state = asyncio.run(scenario())
    assert state["mode"] == "chat"
    assert "old q" in state["texts"]
    assert state["head"] == 5


def test_stale_unsent_band_gone_on_reopen():
    """Session-only: reopening shows DB truth, no unsent band."""
    async def scenario():
        store = FakeStore()
        app = ThreadLineApp(store=store)
        async with app.run_test(size=(140, 45)) as pilot:
            await pilot.pause()
            await app.open_conversation(1)
            await pilot.pause()
            user_input = app.query_one("#user-input", Input)
            store.mode = "stale"
            user_input.value = "hllo unsaved"
            await pilot.press("enter")
            await pilot.pause(0.6)
            assert "hllo unsaved" in transcript_texts(app)
            await app.open_conversation(1)
            await pilot.pause()
            return {
                "texts": transcript_texts(app),
                "errors": [e._raw for e in app.query(ErrorLine)],
            }
    state = asyncio.run(scenario())
    assert "hllo unsaved" not in state["texts"]
    assert "from other tab" in state["texts"]
    assert state["errors"] == []


def test_failed_history_marker():
    """Failed assistant rows show marker; completed do not."""
    async def scenario():
        store = FakeStore()
        store.history = [
            {"role": "assistant", "content": "partial text",
             "status": "failed"},
            {"role": "assistant", "content": "",
             "status": "failed"},
            {"role": "assistant", "content": "full reply",
             "status": "completed"},
        ]
        app = ThreadLineApp(store=store)
        async with app.run_test(size=(140, 45)) as pilot:
            await pilot.pause()
            await app.open_conversation(1)
            await pilot.pause()
            from backend.cli.widgets import SubLine
            return {
                "texts": transcript_texts(app),
                "sublines": [
                    str(w.render()) for w in app.query(SubLine)
                ],
            }
    state = asyncio.run(scenario())
    assert "partial text" in state["texts"]
    assert "full reply" in state["texts"]
    markers = [t for t in state["sublines"]
               if "generation failed" in t]
    assert len(markers) == 2
