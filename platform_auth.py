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
    expires = datetime.now(timezone.utc) + timedelta(hours=1)
    with neon_storage.connection() as db:
        db.execute("INSERT INTO platform_tokens (token_hash, user_key, expires_at) VALUES (%s, %s, %s)",
                   (_hash(token), neon_storage.user_key(user_id), expires))
    return token


def consume(token):
    if not token:
        return None
    with neon_storage.connection() as db:
        # Keep the link usable until expiry.  A first load can fail while
        # Render is waking up, so consuming it on the first request would
        # make a valid one-hour link appear prematurely expired.
        row = db.execute("SELECT user_key FROM platform_tokens WHERE token_hash=%s AND expires_at > now() FOR UPDATE", (_hash(token),)).fetchone()
        if not row:
            return None
        return row[0]


def link_for(user_id):
    link = link_for_key(neon_storage.user_key(user_id))
    # The Streamlit service only receives the hashed owner key. Register the
    # sealed LINE recipient while the Flask webhook still has the real user id,
    # so reminders created in Streamlit can also be pushed to LINE.
    if link and os.getenv("CALENDAR_KEY"):
        try:
            import calendar_store
            with neon_storage.connection() as db:
                db.execute("""INSERT INTO cal_accounts(owner, recipient)
                    VALUES (%s,%s)
                    ON CONFLICT(owner) DO UPDATE SET recipient=excluded.recipient""",
                           (neon_storage.user_key(user_id), calendar_store.seal(user_id)))
        except Exception as error:
            print("學習平台連結未能登記 LINE 提醒收件者：", error, flush=True)
    return link


def link_for_key(key):
    streamlit_base = os.getenv("STREAMLIT_URL", "").strip().rstrip("/")
    if not streamlit_base:
        return None
    token = secrets.token_urlsafe(32)
    expires = datetime.now(timezone.utc) + timedelta(hours=1)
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
