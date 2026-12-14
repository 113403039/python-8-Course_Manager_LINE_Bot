"""Short-lived links that connect LINE users to the Streamlit dashboard."""
import hashlib
import os
import secrets
from datetime import datetime, timedelta, timezone

import neon_storage


def _hash(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_link(user_id):
    token = secrets.token_urlsafe(32)
    expires = datetime.now(timezone.utc) + timedelta(minutes=30)
    with neon_storage.connection() as db:
        db.execute("INSERT INTO platform_tokens (token_hash, user_key, expires_at) VALUES (%s, %s, %s)",
                   (_hash(token), neon_storage.user_key(user_id), expires))
    return token


def consume(token):
    if not token:
        return None
    with neon_storage.connection() as db:
        row = db.execute("SELECT user_key FROM platform_tokens WHERE token_hash=%s AND used_at IS NULL AND expires_at > now() FOR UPDATE", (_hash(token),)).fetchone()
        if not row:
            return None
        db.execute("UPDATE platform_tokens SET used_at=now() WHERE token_hash=%s", (_hash(token),))
        return row[0]


def link_for(user_id):
    return link_for_key(neon_storage.user_key(user_id))


def link_for_key(key):
    streamlit_base = os.getenv("STREAMLIT_URL", "").strip().rstrip("/")
    if not streamlit_base:
        return None
    token = secrets.token_urlsafe(32)
    expires = datetime.now(timezone.utc) + timedelta(minutes=30)
    with neon_storage.connection() as db:
        db.execute("INSERT INTO platform_tokens (token_hash, user_key, expires_at) VALUES (%s, %s, %s)",
                   (_hash(token), key, expires))
    # Use a path-only URL in LINE.  Some LINE clients can drop query strings
    # while opening an external link; Flask will redirect this short URL to
    # Streamlit with the token intact.
    redirect_base = os.getenv(
        "PLATFORM_REDIRECT_URL",
        "https://python-8-course-manager-line-bot.onrender.com/platform",
    ).strip().rstrip("/")
    return f"{redirect_base}/{token}"
