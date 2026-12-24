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
    - Future wiring phase: this is where Settings, the PostgreSQL
      pool and the Gemini client will be created and injected into
      the app/commands layer, and closed after run() returns. In
      the current stub phase none of that is needed to start.

IMPORTANT
    - Keep this file thin. If logic is growing here, it belongs in
      app.py (UI behaviour) or commands.py (data operations).
"""

import logging
import sys
import tempfile
from pathlib import Path

from backend.cli.app import ThreadLineApp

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
        1. Create the app (stub store is created inside it).
        2. app.run() starts the Textual event loop and blocks until
           the user quits with /quit.
        3. Unexpected errors are logged and exit with code 1;
           KeyboardInterrupt exits quietly with code 0.
    """
    try:
        app = ThreadLineApp()
        app.run()
    except KeyboardInterrupt:
        sys.exit(0)
    except Exception:
        logger.exception("Unhandled error while running ThreadLine CLI.")
        sys.exit(1)


if __name__ == "__main__":
    main()
