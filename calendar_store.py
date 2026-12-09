"""Neon projection of confirmed exams; credentials stay outside course backups."""

import os
import uuid
from datetime import datetime, timezone

from cryptography.fernet import Fernet
from psycopg.types.json import Json

import calc_and_storage
import exam_calendar
import neon_storage

DDL = """
CREATE TABLE IF NOT EXISTS cal_accounts (
    owner text PRIMARY KEY, recipient text, push_retry timestamptz, refresh text, subject text, auth_error boolean DEFAULT false
);
CREATE TABLE IF NOT EXISTS cal_grants (
    owner text PRIMARY KEY, state text UNIQUE, verifier text, expires timestamptz NOT NULL,
    code text, refresh text, subject text
);
CREATE TABLE IF NOT EXISTS cal_exams (
    owner text NOT NULL, id text PRIMARY KEY, course text NOT NULL, title text NOT NULL,
    day date NOT NULL, reminder jsonb, removed boolean DEFAULT false,
    dirty boolean DEFAULT true, next_try timestamptz DEFAULT now()
);
CREATE TABLE IF NOT EXISTS cal_due (
    owner text NOT NULL, exam text REFERENCES cal_exams(id) ON DELETE CASCADE,
    due timestamptz NOT NULL, PRIMARY KEY(exam,due)
);
CREATE INDEX IF NOT EXISTS cal_due_time ON cal_due(due);
CREATE TABLE IF NOT EXISTS cal_sent (
    owner text NOT NULL, due timestamptz NOT NULL, PRIMARY KEY(owner,due)
);
"""


def cipher():
    return Fernet(os.environ["CALENDAR_KEY"].encode())


def seal(value):
    return cipher().encrypt(value.encode()).decode()


def unseal(value):
    return cipher().decrypt(value.encode()).decode()


def expire_user(owner, data, cutoff):
    # Called under the owner's transaction lock, including the scheduled sweep.
    if exam_calendar.prune_expired(data, cutoff):
        with neon_storage.connection() as db:
            db.execute("DELETE FROM cal_exams WHERE owner=%s AND day<%s AND NOT removed",
                       (owner, cutoff))
            # cal_due references cal_exams with ON DELETE CASCADE.
            neon_storage.save(owner, data)


def expire_past_exams():
    cutoff = exam_calendar.today()
    # Older course records may have no cal_exams projection yet.
    with neon_storage.connect() as db:
        owners = db.execute(
            """SELECT user_key FROM line_users WHERE jsonb_path_exists(
                user_data::jsonb, '$.courses.*.events[*].date ? (@ < $day)',
                jsonb_build_object('day', %s::text))""", (cutoff.isoformat(),)
        ).fetchall()
    for (owner,) in owners:
        with neon_storage.user_transaction(owner):
            expire_user(owner, neon_storage.load(owner) or {}, cutoff)


def reconcile(db, owner, data, user_id=None):
    now = datetime.now(timezone.utc)
    old = {
        r[0]: r[1:]
        for r in db.execute(
            "SELECT id,course,title,day,reminder FROM cal_exams WHERE owner=%s AND NOT removed",
            (owner,),
        )
    }
    seen = set()
    changed_data = False
    wants_push = False
    for course, record in data.get("courses", {}).items():
        for exam in record.get("events", []):
            if (
                not isinstance(exam, dict)
                or not exam.get("name")
                or not exam.get("date")
            ):
                continue
            if not calc_and_storage.valid_date(exam["date"])[0]:
                continue
            ident = exam.get("calendar_id")
            if ident not in old:
                ident = exam["calendar_id"] = uuid.uuid4().hex
                changed_data = True
            seen.add(ident)
            reminder = exam.get("reminder")
            wants_push |= bool(reminder)
            values = (
                course,
                exam["name"],
                datetime.fromisoformat(exam["date"]).date(),
                reminder,
            )
            if old.get(ident) == values:
                continue
            db.execute(
                """INSERT INTO cal_exams(id,owner,course,title,day,reminder)
                VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT(id) DO UPDATE SET
                course=excluded.course,title=excluded.title,day=excluded.day,reminder=excluded.reminder,
                dirty=cal_exams.dirty OR cal_exams.day<>excluded.day,next_try=now()""",
                (ident, owner, *values[:3], Json(reminder) if reminder else None),
            )
            db.execute("DELETE FROM cal_due WHERE exam=%s", (ident,))
            for due in exam_calendar.due_times(exam, now):
                db.execute("INSERT INTO cal_due VALUES (%s,%s,%s)", (owner, ident, due))
    for ident in old.keys() - seen:
        db.execute(
            "UPDATE cal_exams SET removed=true,dirty=true,next_try=now() WHERE id=%s",
            (ident,),
        )
        db.execute("DELETE FROM cal_due WHERE exam=%s", (ident,))
    if changed_data:
        neon_storage.save(owner, data)
    if wants_push and user_id:
        db.execute(
            """INSERT INTO cal_accounts(owner,recipient) VALUES (%s,%s)
            ON CONFLICT(owner) DO UPDATE SET recipient=excluded.recipient WHERE cal_accounts.recipient IS NULL""",
            (owner, seal(user_id)),
        )
    elif not wants_push:
        db.execute("UPDATE cal_accounts SET recipient=NULL WHERE owner=%s", (owner,))
