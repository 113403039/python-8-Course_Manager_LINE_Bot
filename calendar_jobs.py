"""Process one durable, user-locked job at a time, shared by webhook wakeups and cron."""

import hmac
import os
import uuid
from datetime import timezone

import requests
from flask import Blueprint, request

import calendar_store as store
import google_link
import neon_storage

routes = Blueprint("calendar_jobs", __name__)
PUSH = "https://api.line.me/v2/bot/message/push"
CANDIDATES = """
SELECT owner, when_due, kind FROM (
    SELECT d.owner,min(greatest(d.due,coalesce(a.push_retry,d.due))) AS when_due,'push' AS kind FROM cal_due d
    JOIN cal_accounts a ON a.owner=d.owner WHERE a.recipient IS NOT NULL GROUP BY d.owner
    UNION ALL
    SELECT e.owner,min(e.next_try),'sync' FROM cal_exams e JOIN cal_accounts a ON a.owner=e.owner
    WHERE e.dirty AND a.refresh IS NOT NULL AND NOT a.auth_error GROUP BY e.owner
) jobs ORDER BY when_due LIMIT 1"""


def push(db, owner, due):
    exams = db.execute(
        """SELECT e.course,e.title,e.day,a.recipient FROM cal_due d
        JOIN cal_exams e ON e.id=d.exam JOIN cal_accounts a ON a.owner=d.owner
        WHERE d.owner=%s AND d.due=%s AND NOT e.removed ORDER BY e.course,e.title""",
        (owner, due),
    ).fetchall()
    if not exams:
        return
    fresh = db.execute(
        "SELECT %s::timestamptz > now()-interval '6 hours'", (due,)
    ).fetchone()[0]
    sent = db.execute(
        "SELECT 1 FROM cal_sent WHERE owner=%s AND due=%s", (owner, due)
    ).fetchone()
    if fresh and not sent and exams[0][3]:
        lines = [f"{day}｜{course}｜{name}" for course, name, day, _ in exams]
        text = "你的考試提醒（台灣時間）\n" + "\n".join(lines)
        if len(text) > 2400:
            text = text[:2350] + "…\n完整清單請輸入「全部考試」。"
        retry_id = uuid.uuid5(
            uuid.NAMESPACE_URL, owner + due.astimezone(timezone.utc).isoformat()
        )
        res = requests.post(
            PUSH,
            headers={
                "Authorization": "Bearer " + os.environ["LINE_CHANNEL_ACCESS_TOKEN"],
                "X-Line-Retry-Key": str(retry_id),
            },
            json={
                "to": store.unseal(exams[0][3]),
                "messages": [{"type": "text", "text": text}],
            },
            timeout=5,
        )
        if res.status_code != 409 or not res.headers.get("x-line-accepted-request-id"):
            res.raise_for_status()
        db.execute(
            "INSERT INTO cal_sent VALUES (%s,%s) ON CONFLICT DO NOTHING", (owner, due)
        )
    db.execute("DELETE FROM cal_due WHERE owner=%s AND due=%s", (owner, due))


def run_one():
    with neon_storage.connect() as db:
        candidate = db.execute(CANDIDATES).fetchone()
        if (
            not candidate
            or not db.execute(
                "SELECT %s::timestamptz<=now()", (candidate[1],)
            ).fetchone()[0]
        ):
            return
    owner, due, kind = candidate
    with neon_storage.user_transaction(owner) as db:
        if kind == "push":
            try:
                pending = db.execute(
                    "SELECT min(due) FROM cal_due WHERE owner=%s AND due<=now()",
                    (owner,),
                ).fetchone()[0]
                if pending:
                    push(db, owner, pending)
                    db.execute(
                        "UPDATE cal_accounts SET push_retry=NULL WHERE owner=%s",
                        (owner,),
                    )
            except requests.RequestException:
                # Keep original due time for the LINE retry key; retry this owner later.
                db.execute(
                    "UPDATE cal_accounts SET push_retry=now()+interval '5 minutes' WHERE owner=%s",
                    (owner,),
                )
                print("LINE 考試提醒延後重試", flush=True)
            return
        row = db.execute(
            """SELECT a.refresh,e.id,e.course,e.title,e.day,e.removed FROM cal_exams e
             JOIN cal_accounts a ON a.owner=e.owner WHERE e.owner=%s AND e.dirty AND e.next_try<=now()
             AND a.refresh IS NOT NULL AND NOT a.auth_error ORDER BY e.next_try LIMIT 1""",
            (owner,),
        ).fetchone()
        if row:
            try:
                if google_link.sync(*row):
                    db.execute(
                        "UPDATE cal_exams SET dirty=false WHERE id=%s", (row[1],)
                    )
                else:
                    db.execute(
                        "UPDATE cal_accounts SET auth_error=true WHERE owner=%s",
                        (owner,),
                    )
            except requests.RequestException as exc:
                status = (
                    exc.response.status_code if exc.response is not None else "network"
                )
                print("Google 日曆同步延後重試", status, flush=True)
                db.execute(
                    "UPDATE cal_exams SET next_try=now()+interval '5 minutes' WHERE id=%s",
                    (row[1],),
                )


def next_time():
    with neon_storage.connect() as db:
        row = db.execute(CANDIDATES).fetchone()
        return int(row[1].timestamp()) if row else None


def wake():
    if not google_link.ready() and not os.getenv("CALENDAR_CRON_SECRET"):
        return
    run_one()
    when = next_time()
    url = os.getenv("CLOCK_WORKER_URL")
    if when and url and os.getenv("CALENDAR_CRON_SECRET"):
        requests.post(
            url,
            headers={"Authorization": "Bearer " + os.environ["CALENDAR_CRON_SECRET"]},
            json={"at": when},
            timeout=5,
        ).raise_for_status()


@routes.post("/internal/calendar/tick")
def tick():
    secret = os.getenv("CALENDAR_CRON_SECRET")
    authorized = bool(secret) and hmac.compare_digest(
        request.headers.get("Authorization", ""), "Bearer " + secret
    )
    if not authorized:
        print("CALENDAR TICK rejected: secret verification failed", flush=True)
        return "", 403
    store.expire_past_exams()
    # Streamlit can add or edit exams without going through the LINE webhook.
    # Rebuild the durable reminder projection before selecting the next job.
    with neon_storage.connect() as db:
        owners = [row[0] for row in db.execute("SELECT user_key FROM line_users").fetchall()]
        state = db.execute(
            "SELECT count(*), count(*) FILTER (WHERE recipient IS NOT NULL) FROM cal_accounts"
        ).fetchone()
        due_state = db.execute(
            "SELECT count(*), min(due) FROM cal_due"
        ).fetchone()
    print(f"CALENDAR TICK accepted: owners={len(owners)}", flush=True)
    print(
        f"CALENDAR TICK state: accounts={state[0]} recipients={state[1]} due={due_state[0]} next_due={due_state[1]}",
        flush=True,
    )
    for owner in owners:
        with neon_storage.user_transaction(owner) as db:
            store.reconcile(db, owner, neon_storage.load(owner) or {})
    run_one()
    upcoming = next_time()
    print(f"CALENDAR TICK next={upcoming}", flush=True)
    return {"next": upcoming}
