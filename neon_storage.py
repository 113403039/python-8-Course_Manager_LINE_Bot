"""PostgreSQL storage for one LINE command per transaction."""
import hashlib
import os
from contextlib import contextmanager
from contextvars import ContextVar

_active_connection = ContextVar("line_db_connection", default=None)


def user_key(user_id):
    if not isinstance(user_id, str) or not user_id.strip():
        raise ValueError('Invalid user ID')
    return hashlib.sha256(user_id.encode('utf-8')).hexdigest()


def connect():
    import psycopg
    return psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=10)


def initialize():
    with connect() as db:
        db.execute("CREATE TABLE IF NOT EXISTS line_users "
                   "(user_key text PRIMARY KEY, user_data json NOT NULL)")


@contextmanager
def user_transaction(key):
    with connect() as db:
        # Serialize read-modify-write even for a user's very first command.
        lock_id = int.from_bytes(bytes.fromhex(key[:16]), "big", signed=True)
        db.execute("SELECT pg_advisory_xact_lock(%s)", (lock_id,))
        token = _active_connection.set(db)
        try:
            yield
        finally:
            _active_connection.reset(token)


@contextmanager
def connection():
    db = _active_connection.get()
    if db is None:
        with connect() as db:
            yield db
    else:
        yield db


def load(key):
    with connection() as db:
        row = db.execute("SELECT user_data FROM line_users WHERE user_key = %s",
                         (key,)).fetchone()
        return row[0] if row else None


def save(key, user_data):
    from psycopg.types.json import Json
    with connection() as db:
        db.execute("INSERT INTO line_users (user_key, user_data) VALUES (%s, %s) "
                   "ON CONFLICT (user_key) DO UPDATE SET user_data = EXCLUDED.user_data",
                   (key, Json(user_data)))
