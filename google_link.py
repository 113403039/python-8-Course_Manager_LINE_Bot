"""Personal Google authorization; finish account binding in the original LINE chat."""

import base64
import hashlib
import os
import secrets
from datetime import date, timedelta
from urllib.parse import urlencode

import requests
from flask import Blueprint, request

import calendar_store as store
import neon_storage

routes = Blueprint("google_calendar", __name__)
SCOPE = "openid https://www.googleapis.com/auth/calendar.events.owned"
TOKEN_URL = "https://oauth2.googleapis.com/token"
EVENTS = "https://www.googleapis.com/calendar/v3/calendars/primary/events"


def ready():
    return all(
        os.getenv(k)
        for k in (
            "CALENDAR_KEY",
            "GOOGLE_CLIENT_ID",
            "GOOGLE_CLIENT_SECRET",
            "GOOGLE_REDIRECT_URI",
        )
    )


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def start(db, owner):
    if not ready():
        return "管理員尚未完成 Google 日曆設定。"
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    proof = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .decode()
        .rstrip("=")
    )
    db.execute(
        """INSERT INTO cal_grants(owner,state,verifier,expires) VALUES (%s,%s,%s,now()+interval '10 minutes')
        ON CONFLICT(owner) DO UPDATE SET state=excluded.state,verifier=excluded.verifier,expires=excluded.expires,
        code=NULL,refresh=NULL,subject=NULL""",
        (owner, digest(state), verifier),
    )
    params = {
        "client_id": os.environ["GOOGLE_CLIENT_ID"],
        "redirect_uri": os.environ["GOOGLE_REDIRECT_URI"],
        "response_type": "code",
        "scope": SCOPE,
        "access_type": "offline",
        "prompt": "consent select_account",
        "state": state,
        "code_challenge": proof,
        "code_challenge_method": "S256",
    }
    return (
        "請在外部瀏覽器開啟以下私人連結（10 分鐘內有效）。授權後把確認碼傳回這個聊天。\n"
        "僅同步課程管家的考試至主要日曆。\nhttps://accounts.google.com/o/oauth2/v2/auth?"
        + urlencode(params)
    )


@routes.get("/google/callback")
def callback():
    if not ready() or not request.args.get("code"):
        return "未完成授權，請回 LINE 重新傳「連結日曆」。", 400
    with neon_storage.connect() as db:
        row = db.execute(
            "SELECT owner,verifier FROM cal_grants WHERE state=%s AND expires>now() FOR UPDATE",
            (digest(request.args.get("state", "")),),
        ).fetchone()
        if not row:
            return "連結已失效，請從 LINE 重新開始。", 400
        res = requests.post(
            TOKEN_URL,
            data={
                "grant_type": "authorization_code",
                "client_id": os.environ["GOOGLE_CLIENT_ID"],
                "client_secret": os.environ["GOOGLE_CLIENT_SECRET"],
                "redirect_uri": os.environ["GOOGLE_REDIRECT_URI"],
                "code": request.args["code"],
                "code_verifier": row[1],
            },
            timeout=8,
        )
        if not res.ok or not res.json().get("refresh_token"):
            return "Google 未授予離線權限，請回 LINE 重新連結。", 400
        tokens = res.json()
        account = requests.get(
            "https://openidconnect.googleapis.com/v1/userinfo",
            headers={"Authorization": "Bearer " + tokens["access_token"]},
            timeout=8,
        )
        account.raise_for_status()
        code = secrets.token_hex(6)
        db.execute(
            """UPDATE cal_grants SET state=NULL,verifier=NULL,code=%s,refresh=%s,subject=%s,
                   expires=now()+interval '10 minutes' WHERE owner=%s""",
            (
                digest(code),
                store.seal(tokens["refresh_token"]),
                account.json()["sub"],
                row[0],
            ),
        )
    return (
        "請回到原本的一對一 LINE 聊天傳送：確認日曆 " + code,
        200,
        {
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            "Content-Type": "text/plain; charset=utf-8",
        },
    )


def finish(db, owner, code):
    row = db.execute(
        "SELECT refresh,subject FROM cal_grants WHERE owner=%s AND code=%s AND expires>now()",
        (owner, digest(code)),
    ).fetchone()
    if not row:
        return "確認碼錯誤或過期。"
    existing = db.execute(
        "SELECT subject FROM cal_accounts WHERE owner=%s", (owner,)
    ).fetchone()
    if existing and existing[0] and existing[0] != row[1]:
        return "請選原 Google 帳號，或先解除日曆後再換帳號。"
    db.execute(
        """INSERT INTO cal_accounts(owner,refresh,subject) VALUES (%s,%s,%s)
        ON CONFLICT(owner) DO UPDATE SET refresh=excluded.refresh,subject=excluded.subject,auth_error=false""",
        (owner, *row),
    )
    db.execute("DELETE FROM cal_grants WHERE owner=%s", (owner,))
    store.reconcile(db, owner, neon_storage.load(owner) or {})
    db.execute(
        "UPDATE cal_exams SET dirty=true,next_try=now() WHERE owner=%s", (owner,)
    )
    return "個人日曆已連結，既有考試與後續變更會排入同步。"


def sync(refresh, ident, course, title, day, removed):
    token = requests.post(
        TOKEN_URL,
        data={
            "client_id": os.environ["GOOGLE_CLIENT_ID"],
            "client_secret": os.environ["GOOGLE_CLIENT_SECRET"],
            "refresh_token": store.unseal(refresh),
            "grant_type": "refresh_token",
        },
        timeout=5,
    )
    if token.status_code == 400 and token.json().get("error") == "invalid_grant":
        return False
    token.raise_for_status()
    headers = {"Authorization": "Bearer " + token.json()["access_token"]}
    url = EVENTS + "/" + ident
    if removed:
        res = requests.delete(url, headers=headers, timeout=5)
        if res.status_code not in (404, 410):
            res.raise_for_status()
    else:
        body = {
            "summary": course + "｜" + title,
            "start": {"date": day.isoformat()},
            "end": {"date": (day + timedelta(days=1)).isoformat()},
        }
        res = requests.patch(url, headers=headers, json=body, timeout=5)
        if res.status_code == 404:
            res = requests.post(
                EVENTS, headers=headers, json={"id": ident, **body}, timeout=5
            )
            if res.status_code == 409:
                res = requests.patch(url, headers=headers, json=body, timeout=5)
        res.raise_for_status()
    return True
