"""
tests/integration/conftest.py

Shared configuration and fixtures for Threadline's integration tests.

Responsibilities:
1. Load environment variables from .env.test.
2. Ensure integration tests use the separate threadline_test database.
3. Create a dedicated database connection pool for integration tests.
4. Open the pool before tests and close it afterwards.

Pytest automatically discovers this file. Fixtures defined here are
available to all integration tests in this directory and its subdirectories.
"""

import os
from pathlib import Path

import pytest
from dotenv import load_dotenv


# ----------------------------------------------------------
# Test Environment Configuration
# ----------------------------------------------------------

# Locate .env.test in the project root directory.
TEST_ENV_FILE = Path(__file__).resolve().parents[2] / ".env.test"

# Load test-specific environment variables.
# override=True ensures .env.test values take priority over existing
# environment variables.
load_dotenv(TEST_ENV_FILE, override=True)


# ----------------------------------------------------------
# Test Database Safety Check
# ----------------------------------------------------------

# Read the database URL loaded from .env.test.
database_url = os.getenv("DATABASE_URL", "")

# Prevent integration tests from accidentally using the development database.
if not database_url.endswith("/threadline_test"):
    raise RuntimeError(
        "Tests must use the threadline_test database. "
        "Check your .env.test configuration."
    )


# ----------------------------------------------------------
# Test Settings
# ----------------------------------------------------------

# Create a separate Settings object using the test database configuration.
# _env_file=None prevents Pydantic from loading the regular .env file again.
from backend.core.config import Settings

test_settings = Settings(_env_file=None)


# ----------------------------------------------------------
# Database Connection Pool Fixture
# ----------------------------------------------------------

# Session scope means this fixture runs once for the entire pytest session.
# All integration tests requesting this fixture share the same test pool.
@pytest.fixture(scope="session")
def database_pool():

    from backend.db.database import create_pool, open_pool, close_pool

    # Create a dedicated pool connected to threadline_test.
    test_pool = create_pool(test_settings)

    # Open the pool before integration tests begin.
    open_pool(test_pool)

    try:
        # Provide the test pool to integration tests.
        yield test_pool

    finally:
        # Close all pooled connections after the test session finishes.
        close_pool(test_pool)