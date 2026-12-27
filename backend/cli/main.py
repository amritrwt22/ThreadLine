"""
backend/cli/main.py — Entry point for the ThreadLine terminal UI.

PURPOSE
    The thinnest file in the CLI: it creates the Textual application
    defined in app.py and runs it. Everything else — screens, input
    routing, data — lives in app.py / commands.py / widgets.py.

RUN IT (from the repository root)
    python -m backend.cli.main
    python -m backend.cli          (same thing, via __main__.py)

RESPONSIBILITIES
    - Configure logging so log output can never corrupt the TUI:
      records go to a temp file, never to the terminal.
    - Boot the backend: load settings, open the PostgreSQL pool,
      ping the database, and recover interrupted generations
      (assistant rows left streaming by a crashed run are marked
      failed, so their conversations are not blocked forever).
    - Pick the store: RealConversationStore when boot succeeds,
      UnavailableStore with warnings when it does not.
    - Instantiate ThreadLineApp and start its event loop.
    - Exit cleanly on Ctrl+C at the process level; close the pool.

RELATION TO OTHER FILES
    - app.py: ThreadLineApp, the whole UI.
    - Boot (2026-12-24): Settings + PostgreSQL pool are created
      here and injected as RealConversationStore. If the database
      is unreachable, Claude-style fallback: app still opens in
      unavailable mode with amber warnings, nothing is saved.

IMPORTANT
    - Keep this file thin. If logic is growing here, it belongs in
      app.py (UI behaviour) or commands.py (data operations).
"""

import logging
import sys
import tempfile
from pathlib import Path

from backend.cli.app import ThreadLineApp
from backend.cli.commands import RealConversationStore, UnavailableStore

# Logs must never print into the full-screen TUI, so they are written
# to a file in the system temp directory instead of stderr.
logging.basicConfig(
    level=logging.WARNING,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    filename=str(Path(tempfile.gettempdir()) / "threadline-cli.log"),
)
logger = logging.getLogger(__name__)


def main() -> None:
    """
    Bootstrap and run the ThreadLine TUI.

    FLOW
        1. Try real boot: settings -> pool -> open + ping ->
           recover interrupted turns -> real store.
        2. On any failure, unavailable store + boot warnings (app opens).
        3. app.run() blocks until /quit; pool closes after.
    """
    # Defaults used if real boot fails: unavailable store, no pool/client.
    pool = None
    gemini_client = None
    store: object = UnavailableStore()
    warnings: list[str] = []
    model_id = "gemini-3.1-flash-lite"
    try:
        from backend.core.config import get_settings
        from backend.db.database import close_pool, create_pool, open_pool

        # Load .env settings (database URL, model, API key).
        settings = get_settings()
        model_id = settings.GEMINI_MODEL
        # Create and open the PostgreSQL connection pool.
        pool = create_pool(settings)
        open_pool(pool)
        # Ping the database so a dead DB fails here, not mid-chat.
        with pool.connection() as conn:
            conn.execute("SELECT 1")
        # Startup recovery: a previous run may have died mid-reply,
        # leaving assistant rows stuck in 'streaming'. Mark them
        # failed now, before the UI opens, or the busy check would
        # block those conversations forever.
        from backend.services.chat_service import (
            recover_interrupted_chat_turns,
        )

        recover_interrupted_chat_turns(pool)

        # Build the Gemini client with the saved /model choice so
        # the answering model matches the footer. No API key is
        # degraded mode, not unavailable mode: real conversations still
        # work, sending is blocked with a warning when
        # gemini_client is None.
        from backend.cli.app import _load_saved_model
        from backend.llm.gemini_langchain_client import (
            GeminiLangChainClient,
        )

        try:
            gemini_client = GeminiLangChainClient(
                settings, model=_load_saved_model()
            )
        except ValueError:
            logger.warning("GEMINI_API_KEY not set; degraded mode.")
            warnings = [
                "GEMINI_API_KEY not set — add it to .env",
            ]
        # Boot succeeded: real store backed by pool + Gemini client.
        store = RealConversationStore(pool, gemini_client, settings)
    except Exception:
        # Any boot failure: log it, close half-open pool, unavailable mode.
        logger.exception("Database boot failed; unavailable mode.")
        if pool is not None:
            try:
                close_pool(pool)
            except Exception:
                pass
            pool = None
        warnings = [
            "Database unavailable — check DATABASE_URL in .env",
            "Conversations unavailable until the database is back",
        ]
    # Build and run the TUI; blocks until /quit or Ctrl+C twice.
    try:
        app = ThreadLineApp(
            store=store, model_id=model_id, boot_warnings=warnings
        )
        app.run()
    except KeyboardInterrupt:
        sys.exit(0)
    except Exception:
        # Unexpected crash: log full traceback, exit non-zero.
        logger.exception("Unhandled error while running ThreadLine CLI.")
        sys.exit(1)
    finally:
        # Always release the Gemini client and database pool on exit.
        if gemini_client is not None:
            import asyncio

            try:
                asyncio.run(gemini_client.aclose())
            except Exception:
                pass
        if pool is not None:
            from backend.db.database import close_pool
            close_pool(pool)


if __name__ == "__main__":
    main()
