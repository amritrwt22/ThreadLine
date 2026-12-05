"""
tests/integration/conftest.py

Shared configuration and fixtures for Threadline's integration tests.

Responsibilities:
1. Read test-specific configuration from .env.test.
2. Ensure integration tests use the separate threadline_test database.
3. Create a dedicated database connection pool for integration tests.
4. Open the pool before tests and close it afterwards.

Pytest automatically discovers this file. Fixtures defined here are
available to all integration tests in this directory and its subdirectories.

Test configuration is read directly into a dictionary rather than loaded
into the process-wide environment. This prevents integration test
configuration from unintentionally affecting unit tests or other modules.
"""

from pathlib import Path

import pytest
from dotenv import dotenv_values

from backend.core.config import Settings


# ----------------------------------------------------------
# Test Environment Configuration
# ----------------------------------------------------------

# Locate .env.test in the project root directory.
TEST_ENV_FILE = Path(__file__).resolve().parents[2] / ".env.test"

# Read test-specific environment variables into a dictionary.
#
# We use dotenv_values() instead of load_dotenv().
#
# load_dotenv() would add these variables to os.environ, which is
# shared across the entire Python process. Since pytest runs unit
# and integration tests in the same process, this could cause
# integration test configuration to unintentionally affect unit tests.
#
# dotenv_values() only reads the file and returns its values as a
# dictionary. It does not modify the process-wide environment.
test_env = {
    key: value
    for key, value in dotenv_values(TEST_ENV_FILE).items()
    if value is not None
}


# ----------------------------------------------------------
# Test Database Safety Check
# ----------------------------------------------------------

# Get the database URL directly from the dictionary.
database_url = test_env.get("DATABASE_URL", "")

# Prevent integration tests from accidentally using the development database.
if not database_url.endswith("/threadline_test"):
    raise RuntimeError(
        "Tests must use the threadline_test database. "
        "Check your .env.test configuration."
    )


# ----------------------------------------------------------
# Test Settings
# ----------------------------------------------------------

# Create a separate Settings object using values read from .env.test.
#
# _env_file=None prevents Pydantic from loading the regular .env file.
# The test configuration is passed explicitly through test_env instead.
test_settings = Settings(
    _env_file=None,
    **test_env,
)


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