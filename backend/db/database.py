from psycopg_pool import ConnectionPool

from backend.core.config import settings


# Create a pool of reusable PostgreSQL connections.
# Connections are opened when the FastAPI application starts.
pool = ConnectionPool(
    conninfo=settings.DATABASE_URL,
    min_size=1,
    max_size=5,
    open=False,
)


# Open the connection pool during application startup.
def open_pool():
    pool.open(wait=True)


# Close all pooled connections during application shutdown.
def close_pool():
    pool.close()


# Provide a database connection to the API endpoint.
# The connection is automatically returned to the pool
# after the request finishes.
def get_connection():
    with pool.connection() as conn:
        yield conn