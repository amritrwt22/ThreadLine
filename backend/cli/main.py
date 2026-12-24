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
    - Instantiate ThreadLineApp and start its event loop.
    - Exit cleanly on Ctrl+C at the process level.

RELATION TO OTHER FILES
    - app.py: ThreadLineApp, the whole UI.
    - Boot (2026-12-24): Settings + PostgreSQL pool are created
      here and injected as RealConversationStore. If the database
      is unreachable, Claude-style fallback: app still opens in
      stub mode with amber warnings, nothing is saved.

IMPORTANT
    - Keep this file thin. If logic is growing here, it belongs in
      app.py (UI behaviour) or commands.py (data operations).
"""

import logging
import sys
import tempfile
from pathlib import Path

from backend.cli.app import ThreadLineApp
from backend.cli.commands import RealConversationStore, StubConversationStore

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
        1. Try real boot: settings -> pool -> open + ping.
        2. On any failure, stub store + boot warnings (app opens).
        3. app.run() blocks until /quit; pool closes after.
    """
    pool = None
    store: object = StubConversationStore()
    warnings: list[str] = []
    model_id = "gemini-3.1-flash-lite"
    try:
        from backend.core.config import get_settings
        from backend.db.database import close_pool, create_pool, open_pool

        settings = get_settings()
        model_id = settings.GEMINI_MODEL
        pool = create_pool(settings)
        open_pool(pool)
        with pool.connection() as conn:
            conn.execute("SELECT 1")
        store = RealConversationStore(pool)
    except Exception:
        logger.exception("Database boot failed; stub mode.")
        if pool is not None:
            try:
                close_pool(pool)
            except Exception:
                pass
            pool = None
        warnings = [
            "Database unavailable — check DATABASE_URL in .env",
            "Stub mode: conversations will not be saved",
        ]
    try:
        app = ThreadLineApp(
            store=store, model_id=model_id, boot_warnings=warnings
        )
        app.run()
    except KeyboardInterrupt:
        sys.exit(0)
    except Exception:
        logger.exception("Unhandled error while running ThreadLine CLI.")
        sys.exit(1)
    finally:
        if pool is not None:
            from backend.db.database import close_pool
            close_pool(pool)


if __name__ == "__main__":
    main()
