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


        from calendar_store import DDL
        db.execute(DDL)
        db.execute("DELETE FROM cal_sent WHERE due < now()-interval '30 days'")
        db.execute("DELETE FROM cal_grants WHERE expires < now()")
        db.execute("""CREATE TABLE IF NOT EXISTS line_events (
            event_id text PRIMARY KEY, user_key text NOT NULL, reply json,
            token text, received_at timestamptz NOT NULL DEFAULT now(),
            status text NOT NULL DEFAULT 'pending'
        )""")
        db.execute("DELETE FROM line_events WHERE received_at < now() - interval '7 days'")
        db.execute("""CREATE TABLE IF NOT EXISTS platform_tokens (
            token_hash text PRIMARY KEY, user_key text NOT NULL,
            expires_at timestamptz NOT NULL, used_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now()
        )""")
        db.execute("""CREATE TABLE IF NOT EXISTS learning_notes (
            id bigserial PRIMARY KEY, user_key text NOT NULL,
            course_name text, title text NOT NULL, content text NOT NULL,
            note_date date, chapter text, image_bytes bytea, image_mime text,
            reviewed boolean NOT NULL DEFAULT false,
            ai_summary text, created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )""")
        # Add fields for installations created before the richer note model.
        for statement in (
            "ALTER TABLE learning_notes ADD COLUMN IF NOT EXISTS note_date date",
            "ALTER TABLE learning_notes ADD COLUMN IF NOT EXISTS chapter text",
            "ALTER TABLE learning_notes ADD COLUMN IF NOT EXISTS image_bytes bytea",
            "ALTER TABLE learning_notes ADD COLUMN IF NOT EXISTS image_mime text",
            "ALTER TABLE learning_notes ADD COLUMN IF NOT EXISTS reviewed boolean NOT NULL DEFAULT false",
        ):
            db.execute(statement)
        db.execute("""CREATE TABLE IF NOT EXISTS learning_note_images (
            id bigserial PRIMARY KEY,
            note_id bigint NOT NULL REFERENCES learning_notes(id) ON DELETE CASCADE,
            image_bytes bytea NOT NULL,
            image_mime text NOT NULL,
            reviewed boolean NOT NULL DEFAULT false,
            created_at timestamptz NOT NULL DEFAULT now()
        )""")
        db.execute("DELETE FROM platform_tokens WHERE expires_at < now() - interval '1 day'")


@contextmanager
def user_transaction(key):
    with connect() as db:
        # Serialize read-modify-write even for a user's very first command.
        lock_id = int.from_bytes(bytes.fromhex(key[:16]), "big", signed=True)
        db.execute("SELECT pg_advisory_xact_lock(%s)", (lock_id,))
        token = _active_connection.set(db)
        try:
            yield db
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
