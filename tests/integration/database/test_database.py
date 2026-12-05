"""
tests/integration/database/test_database.py

Integration tests for Threadline's PostgreSQL database infrastructure.

PURPOSE

Verify that Threadline can establish a connection to PostgreSQL through
its database connection pool and successfully execute SQL queries.

Unlike unit tests, these tests interact with an actual PostgreSQL
database rather than mocking database connections or query execution.

TESTING APPROACH

The tests use the database_pool fixture defined in
tests/integration/conftest.py.

The fixture creates a dedicated connection pool connected to the
threadline_test database, opens it before the tests run, and closes
it after the test session finishes.

TEST COVERAGE

1. Database Connectivity
   Verify that a connection can be obtained from the pool and used
   to communicate with the PostgreSQL server.

2. SQL Query Execution
   Verify that PostgreSQL successfully executes a query and returns
   the expected result.

Connection pool creation, opening, and closing are managed by the
shared fixture rather than tested separately in this file.
"""


# Test 1: Verify that the test database pool can establish a connection
# and successfully execute a query against PostgreSQL.
def test_database_connection(database_pool):

    # Borrow a connection from the pool.
    # The connection is automatically returned when the with block ends.
    with database_pool.connection() as conn:

        # Create a cursor to execute SQL queries.
        with conn.cursor() as cur:

            # Execute a simple query to verify database connectivity.
            cur.execute("SELECT 1;")

            # Fetch the first row returned by PostgreSQL.
            result = cur.fetchone()

    # Verify that PostgreSQL returned the expected result.
    assert result[0] == 1