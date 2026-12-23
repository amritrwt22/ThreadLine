"""
backend/cli/main.py — Application entry point for the Threadline TUI.

This module serves as the primary launcher for the Threadline command-line
interface. It boots up the Textual-based full-screen application.

RESPONSIBILITIES
    - Import the root ThreadLineApp class.
    - Expose a clean, standard entry point script execution.
    - Handle top-level exceptions or graceful exits (e.g., Ctrl+C).

COORDINATION WITH OTHER FILES
    - backend/cli/app.py:
        Imports and runs the ThreadLineApp class defined there, which manages
        the layout, widgets, and event loop.

IMPORTANT
    - This file is kept intentionally thin (less than 30 lines). All UI layout, 
      styling, and event handling belong in app.py and widgets.py.
    - All business/database logic belongs in commands.py and the repositories.
"""

import sys
import logging
from backend.cli.app import ThreadLineApp

# Configure basic logging to prevent terminal background noise from breaking the TUI
logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(message)s")
logger = logging.getLogger(__name__)


def main() -> None:
    """
    Bootstrap and run the ThreadLine TUI application.

    IMPORTANT
        - Instantiates the ThreadLineApp class.
        - Calls .run() to start the Textual reactive event loop.
    
    FLOW
        1. Create app instance.
        2. Start event loop and render full-screen TUI.
        3. Clean up resources on exit.
    """
    try:
        app = ThreadLineApp()
        app.run()
    except Exception as e:
        logger.exception("An unhandled error occurred while running ThreadLine CLI.")
        sys.exit(1)


if __name__ == "__main__":
    # Standard Python entry point check
    try:
        main()
    except KeyboardInterrupt:
        # Graceful handling of Ctrl+C at the process level
        sys.exit(0)
