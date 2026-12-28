"""
tests/integration/repositories/test_streaming_expiry.py

Streaming expiry: age query + mark expired failed.
Real PostgreSQL via database_pool fixture (threadline_test).
Each test runs in a transaction rolled back at the end.
"""

from backend.db.repositories.message_repository import (
    get_streaming_generation_age_seconds,
    mark_expired_streaming_messages_failed,
)

MAX_AGE = 240


def make_conversation(conn, title="expiry-test"):
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO conversations (title) VALUES (%s) "
            "RETURNING id",
            (title,),
        )
        return cur.fetchone()[0]


def make_streaming(conn, conversation_id, age_seconds):
    """Streaming assistant row backdated by age_seconds."""
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO messages
                (conversation_id, role, content, status,
                 created_at)
            VALUES (%s, 'assistant', 'partial', 'streaming',
                    NOW() - make_interval(secs => %s))
            RETURNING id
            """,
            (conversation_id, age_seconds),
        )
        return cur.fetchone()[0]


def status_of(conn, message_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT status FROM messages WHERE id = %s",
            (message_id,),
        )
        return cur.fetchone()[0]


def test_age_none_when_not_streaming(database_pool):
    with database_pool.connection() as conn:
        with conn.transaction(force_rollback=True):
            conv = make_conversation(conn)
            assert get_streaming_generation_age_seconds(
                conn, conv) is None


def test_age_reports_streaming_age(database_pool):
    with database_pool.connection() as conn:
        with conn.transaction(force_rollback=True):
            conv = make_conversation(conn)
            make_streaming(conn, conv, age_seconds=300)
            age = get_streaming_generation_age_seconds(conn, conv)
            assert 295 < age < 310


def test_expired_marked_failed_young_untouched(database_pool):
    with database_pool.connection() as conn:
        with conn.transaction(force_rollback=True):
            conv = make_conversation(conn)
            old = make_streaming(conn, conv, age_seconds=300)
            marked = mark_expired_streaming_messages_failed(
                conn, MAX_AGE, conversation_id=conv)
            assert marked == 1
            assert status_of(conn, old) == "failed"

            young_conv = make_conversation(conn, "young")
            young = make_streaming(conn, young_conv, 30)
            marked = mark_expired_streaming_messages_failed(
                conn, MAX_AGE, conversation_id=young_conv)
            assert marked == 0
            assert status_of(conn, young) == "streaming"


def test_scope_one_conversation_vs_all(database_pool):
    with database_pool.connection() as conn:
        with conn.transaction(force_rollback=True):
            conv_a = make_conversation(conn, "a")
            conv_b = make_conversation(conn, "b")
            msg_a = make_streaming(conn, conv_a, 300)
            msg_b = make_streaming(conn, conv_b, 300)

            # Scoped: only conv_a expires.
            mark_expired_streaming_messages_failed(
                conn, MAX_AGE, conversation_id=conv_a)
            assert status_of(conn, msg_a) == "failed"
            assert status_of(conn, msg_b) == "streaming"

            # Unscoped (boot): remaining corpse expires,
            # young live row anywhere untouched.
            conv_c = make_conversation(conn, "c")
            young = make_streaming(conn, conv_c, 30)
            mark_expired_streaming_messages_failed(conn, MAX_AGE)
            assert status_of(conn, msg_b) == "failed"
            assert status_of(conn, young) == "streaming"
