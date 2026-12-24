"""
backend/cli/__main__.py — Allow `python -m backend.cli`.

PURPOSE
    Python runs this module when the package itself is executed.
    It simply delegates to main.main(), so both of these work:

        python -m backend.cli
        python -m backend.cli.main
"""

from backend.cli.main import main

if __name__ == "__main__":
    main()
