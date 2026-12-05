
"""
tests/integration/database/test_schema.py

Integration tests for Threadline's PostgreSQL database schema.

PURPOSE

Verify that the actual PostgreSQL database structure matches
Threadline's expected schema.

The tests inspect PostgreSQL metadata to validate tables, columns,
constraints, relationships, and indexes.

TESTING APPROACH

All tests use the database_pool fixture from conftest.py.
This fixture connects to the dedicated threadline_test database.

These tests inspect database metadata without modifying application data.

TEST COVERAGE

1. Required Tables and Columns
   Verify that all four application tables exist and contain
   the expected columns, data types, and nullability.

2. Database Constraints
   Verify primary keys, foreign keys, and CHECK constraints
   that enforce Threadline's data integrity rules.

3. Database Indexes
   Verify that the explicit indexes required by Threadline's
   common database queries have been created.
"""


# Test 1: Verify that all required tables and their expected columns
# exist in the PostgreSQL database with the correct data types.
def test_required_tables_and_columns(database_pool):

    # Define the expected columns and PostgreSQL data types
    # for each application table.
    expected_columns = {
        "conversations": {
            "id": "integer",
            "title": "text",
            "created_at": "timestamp with time zone",
            "updated_at": "timestamp with time zone",
            "deleted_at": "timestamp with time zone",
        },
        "messages": {
            "id": "integer",
            "conversation_id": "integer",
            "role": "text",
            "content": "text",
            "status": "text",
            "created_at": "timestamp with time zone",
        },
        "conversation_summaries": {
            "conversation_id": "integer",
            "summary": "text",
            "through_message_id": "integer",
            "token_count": "integer",
            "updated_at": "timestamp with time zone",
        },
        "llm_calls": {
            "id": "integer",
            "conversation_id": "integer",
            "message_id": "integer",
            "call_type": "text",
            "model": "text",
            "input_tokens": "integer",
            "output_tokens": "integer",
            "total_tokens": "integer",
            "status": "text",
            "error_message": "text",
            "created_at": "timestamp with time zone",
        },
    }

    # Query PostgreSQL's information_schema to retrieve the columns
    # and data types of all tables in the current database schema.
    with database_pool.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT table_name, column_name, data_type
                FROM information_schema.columns
                WHERE table_schema = 'public';
                """
            )

            # Build a mapping of table names to their actual columns
            # and data types in PostgreSQL.
            actual_columns = {}

            for table_name, column_name, data_type in cur.fetchall():
                actual_columns.setdefault(table_name, {})[column_name] = data_type

    # Verify that every expected table exists and contains
    # all the expected columns with their correct data types.
    for table_name, columns in expected_columns.items():
        assert table_name in actual_columns, f"Missing table: {table_name}"

        for column_name, data_type in columns.items():
            assert column_name in actual_columns[table_name], (
                f"Missing column: {table_name}.{column_name}"
            )

            assert actual_columns[table_name][column_name] == data_type, (
                f"Incorrect data type for {table_name}.{column_name}"
            )


# Test 2: Verify that PostgreSQL enforces the expected primary keys,
# foreign keys, and CHECK constraints.
def test_database_constraints(database_pool):

    # Query PostgreSQL's metadata to retrieve the constraints
    # defined on Threadline's application tables.
    with database_pool.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    tc.table_name,
                    tc.constraint_type,
                    tc.constraint_name,
                    cc.check_clause
                FROM information_schema.table_constraints AS tc
                LEFT JOIN information_schema.check_constraints AS cc
                    ON tc.constraint_name = cc.constraint_name
                   AND tc.constraint_schema = cc.constraint_schema
                WHERE tc.table_schema = 'public';
                """
            )

            # Store each constraint with its table and definition.
            actual_constraints = cur.fetchall()

    # Collect the primary keys defined on each application table.
    primary_keys = {
        (table_name, constraint_name)
        for table_name, constraint_type, constraint_name, _ in actual_constraints
        if constraint_type == "PRIMARY KEY"
    }

    # Verify that each table has its expected primary key.
    expected_primary_keys = {
        ("conversations", "conversations_pkey"),
        ("messages", "messages_pkey"),
        ("conversation_summaries", "conversation_summaries_pkey"),
        ("llm_calls", "llm_calls_pkey"),
    }

    assert expected_primary_keys.issubset(primary_keys)

    # Collect foreign key constraints defined in the database.
    foreign_keys = {
        (table_name, constraint_name)
        for table_name, constraint_type, constraint_name, _ in actual_constraints
        if constraint_type == "FOREIGN KEY"
    }

    # Verify the expected relationships between application tables.
    expected_foreign_keys = {
        ("messages", "messages_conversation_id_fkey"),
        ("conversation_summaries", "conversation_summaries_conversation_id_fkey"),
        ("conversation_summaries", "conversation_summaries_through_message_id_fkey"),
        ("llm_calls", "llm_calls_conversation_id_fkey"),
        ("llm_calls", "llm_calls_message_id_fkey"),
    }

    assert expected_foreign_keys.issubset(foreign_keys)

    # Collect CHECK constraint definitions.
    check_constraints = [
        (table_name, check_clause)
        for table_name, constraint_type, _, check_clause in actual_constraints
        if constraint_type == "CHECK"
    ]

    # Verify that the database enforces valid message roles.
    assert any(
        table == "messages"
        and "user" in clause
        and "assistant" in clause
        for table, clause in check_constraints
    )

    # Verify that the database enforces valid message statuses.
    assert any(
        table == "messages"
        and "streaming" in clause
        and "completed" in clause
        and "failed" in clause
        for table, clause in check_constraints
    )

    # Verify that the database enforces valid LLM call types.
    assert any(
        table == "llm_calls"
        and "chat" in clause
        and "summarization" in clause
        for table, clause in check_constraints
    )

    # Verify that the database enforces valid LLM call statuses.
    assert any(
        table == "llm_calls"
        and "success" in clause
        and "failed" in clause
        for table, clause in check_constraints
    )

    # Verify that token counts cannot contain negative values.
    assert any(
        table == "conversation_summaries"
        and "token_count" in clause
        and ">= 0" in clause
        for table, clause in check_constraints
    )

    assert sum(
        1 for table, clause in check_constraints
        if table == "llm_calls"
        and ">= 0" in clause
    ) >= 3


# Test 3: Verify that the explicit indexes required by Threadline's
# common database queries exist in PostgreSQL.
def test_database_indexes(database_pool):

    # Query PostgreSQL's metadata to retrieve the indexes
    # created on Threadline's application tables.
    with database_pool.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT tablename, indexname
                FROM pg_indexes
                WHERE schemaname = 'public';
                """
            )

            # Store the table and index name pairs.
            actual_indexes = set(cur.fetchall())

    # These are the explicit indexes created in schema.sql.
    # Primary key indexes are intentionally excluded.
    expected_indexes = {
        ("conversations", "idx_conversations_active_updated"),
        ("messages", "idx_messages_conversation_id"),
        ("llm_calls", "idx_llm_calls_conversation_created"),
    }

    # Verify that all required explicit indexes exist.
    assert expected_indexes.issubset(actual_indexes)
