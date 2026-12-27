
"""
backend/db/database.py

Manages PostgreSQL connection pools for Threadline.

Responsibilities:
1. Create connection pools using a supplied Settings object.
2. Open connection pools during application startup.
3. Close connection pools during application shutdown.
4. Provide database connections to API endpoints and services.

This module does not create a global connection pool on import.
The application or test setup is responsible for creating and managing
its own pool.
"""

from psycopg_pool import ConnectionPool

from backend.core.config import Settings


# ----------------------------------------------------------
# Connection Pool Creation
# ----------------------------------------------------------

# OLD APPROACH (NO LONGER USED):
#
# from backend.core.config import settings
#
# pool = ConnectionPool(
#     conninfo=settings.DATABASE_URL,
#     min_size=1,
#     max_size=5,
#     open=False,
# )
#
# Why we don't use this approach:
#
# 1. The pool was created immediately when database.py was imported.
# 2. It always used the globally created settings object from config.py.
# 3. This made it difficult to create separate pools with different
#    database configurations.
#
# For example, during testing, we need a pool connected to threadline_test,
# while the normal application uses threadline.
#
# If the global settings object was already created with the development
# database URL, changing environment variables afterwards would not change
# that existing object.
#
# CURRENT APPROACH:
# create_pool() explicitly creates and returns a pool using the supplied
# Settings object.
#
# Benefits:
# 1. Importing this module does not create a database pool.
# 2. The application and tests can create independent pools using
#    their respective database settings.
# 3. Each pool can be managed independently.


def create_pool(settings: Settings) -> ConnectionPool:
    """
    Create a PostgreSQL connection pool using the supplied settings.

    The pool is created but not opened immediately.
    It must be opened separately during application or test startup.
    """

    return ConnectionPool(
        conninfo=settings.DATABASE_URL,
        min_size=1,
        max_size=5,
        open=False,
        # Fail fast at boot when the database is down, so the CLI
        # falls back to stub mode in seconds instead of hanging
        # on the pool's long default timeout.
        timeout=3.0,
    )


# ----------------------------------------------------------
# Connection Pool Lifecycle
# ----------------------------------------------------------

def open_pool(pool: ConnectionPool) -> None:
    """Open the supplied connection pool."""

    pool.open(wait=True)


def close_pool(pool: ConnectionPool) -> None:
    """Close the supplied connection pool and its connections."""

    pool.close()


# ----------------------------------------------------------
# Database Connection
# ----------------------------------------------------------

def get_connection(pool: ConnectionPool):
    """
    Provide a database connection from the supplied pool.

    The connection is automatically returned to the pool
    when the with block finishes.
    """

    with pool.connection() as conn:
        yield conn
