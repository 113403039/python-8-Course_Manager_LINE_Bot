
import base64
import hashlib
import hmac
import json
import os
from queue import Queue
import threading

import requests
from dotenv import load_dotenv
from flask import Flask, redirect, request

import calendar_jobs
import calendar_store
import google_link
import commands
import neon_storage


# ==========================================
# 1. 載入環境變數
# ==========================================

# 固定從 app.py 所在資料夾尋找 .env，避免工作目錄不同而讀取失敗。
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ENV_PATH = os.path.join(BASE_DIR, ".env")

load_dotenv(dotenv_path=ENV_PATH, override=True)

LINE_CHANNEL_SECRET = (
    os.getenv("LINE_CHANNEL_SECRET") or ""
).strip()

LINE_CHANNEL_ACCESS_TOKEN = (
    os.getenv("LINE_CHANNEL_ACCESS_TOKEN") or ""
).strip()

LINE_REPLY_API_URL = "https://api.line.me/v2/bot/message/reply"
LINE_PUSH_API_URL = "https://api.line.me/v2/bot/message/push"
LINE_CONTENT_API_URL = "https://api-data.line.me/v2/bot/message/{message_id}/content"


# ==========================================
# 2. Flask 初始化
# ==========================================

app = Flask(__name__)
app.register_blueprint(google_link.routes)
app.register_blueprint(calendar_jobs.routes)
MESSAGE_QUEUE = Queue()
_worker = None
_worker_lock = threading.Lock()


@app.route("/platform/<token>", methods=["GET"])
def platform_redirect(token):
    """Redirect a LINE-friendly path URL to the authenticated Streamlit page."""
    streamlit_base = os.getenv("STREAMLIT_URL", "").strip().rstrip("/")
    if not streamlit_base or not token:
        return "學習平台尚未完成設定。", 503
    return redirect(f"{streamlit_base}/?token={token}", code=302)


# 啟動時檢查環境變數，但不印出金鑰。
print("========== LINE Bot 設定檢查 ==========")
print("目前 .env 路徑：", ENV_PATH)
if os.getenv("DATABASE_URL"):
    neon_storage.initialize()
    print("使用者資料庫：PostgreSQL")
elif os.getenv("RENDER"):
    raise RuntimeError("請在 Render 設定 DATABASE_URL。")
print(".env 檔案存在：", os.path.isfile(ENV_PATH))
print("Channel Secret 已載入：", bool(LINE_CHANNEL_SECRET))
print("Channel Access Token 已載入：", bool(LINE_CHANNEL_ACCESS_TOKEN))
print("=======================================")


# ==========================================
# 3. LINE 簽章驗證
# ==========================================

def verify_signature(body, signature):
    """
    使用 Channel Secret 對原始 request body
    計算 HMAC-SHA256，並與 LINE 傳來的簽章比較。
    """

    if not LINE_CHANNEL_SECRET or not signature:
        return False

    digest = hmac.new(
        LINE_CHANNEL_SECRET.encode("utf-8"),
        body,
        hashlib.sha256,
    ).digest()

    expected_signature = base64.b64encode(digest).decode("utf-8")

    return hmac.compare_digest(expected_signature, signature)


# ==========================================
# 4. 回覆 LINE 訊息
# ==========================================

def reply_message(reply_token, message):

    if not LINE_CHANNEL_ACCESS_TOKEN:
        print("錯誤：沒有載入 LINE_CHANNEL_ACCESS_TOKEN")
        return False

    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {LINE_CHANNEL_ACCESS_TOKEN}",
    }

    payload = {
        "replyToken": reply_token,
        "messages": [commands.line_payload(message)],
    }

    try:
        response = requests.post(
            LINE_REPLY_API_URL,
            headers=headers,
            json=payload,
            timeout=10,
        )

        response.raise_for_status()
        print("LINE 訊息回覆成功。", flush=True)
        return True

    except requests.RequestException as error:
        print(f"LINE API 回覆失敗：{error}")

        if error.response is not None:
            print("LINE API 回應：", error.response.status_code, flush=True)
            if 400 <= error.response.status_code < 500 and error.response.status_code != 429:
                return False
        raise


def push_message(user_id, message):
    """Send a follow-up message after a longer PDF/AI operation."""
    if not LINE_CHANNEL_ACCESS_TOKEN:
        return False
    response = requests.post(
        LINE_PUSH_API_URL,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {LINE_CHANNEL_ACCESS_TOKEN}",
        },
        json={"to": user_id, "messages": [commands.line_payload(message)]},
        timeout=10,
    )
    response.raise_for_status()
    return True


def download_line_file(message_id):
    response = requests.get(
        LINE_CONTENT_API_URL.format(message_id=message_id),
        headers={"Authorization": f"Bearer {LINE_CHANNEL_ACCESS_TOKEN}"},
        timeout=20,
    )
    response.raise_for_status()
    return response.content


def process_text_message(user_id, reply_token, message_text):
    """在背景處理文字指令並呼叫 LINE 回覆 API。"""
    try:
        print('開始處理文字指令', flush=True)
        reply_text = commands.handle_text(user_id, message_text)
        print('文字指令處理完成，送出 LINE 回覆', flush=True)
        reply_message(reply_token, reply_text)
    except Exception as error:
        print(f"處理 LINE 訊息時發生錯誤：{error}")
        reply_message(reply_token, "處理訊息時發生錯誤，請稍後再試。")


def process_pdf_message(user_id, reply_token, message_id, file_name):
    """Download a LINE PDF and send the AI preview as a follow-up message."""
    try:
        pdf_bytes = download_line_file(message_id)
        if len(pdf_bytes) > 8 * 1024 * 1024:
            result = "PDF 檔案太大，請上傳 8 MB 以下的課程大綱。"
        else:
            result = commands.handle_pdf(user_id, pdf_bytes, file_name)
        push_message(user_id, result)
    except Exception as error:
        print(f"處理 LINE PDF 時發生錯誤：{error}", flush=True)
        try:
            push_message(user_id, "PDF 處理失敗，請稍後再試或改用文字指令。")
        except requests.RequestException:
            pass


def store_event(event_id, user_id, text, reply_token, private=True):
    """Commit the command and its reply together before acknowledging LINE."""
    from psycopg.types.json import Json
    key = neon_storage.user_key(user_id)
    updated = False
    with neon_storage.user_transaction(key) as db:
        inserted = db.execute(
            "INSERT INTO line_events (event_id,user_key,token) VALUES (%s,%s,%s) "
            "ON CONFLICT DO NOTHING RETURNING event_id", (event_id,key,reply_token)
        ).fetchone()
        if inserted:
            parts = text.split()
            cmd = parts[0] if parts else ""
            updated = False
            if cmd in {"連結日曆","確認日曆","解除日曆","日曆狀態","提醒"} and not private:
                result = "請在與課程管家的一對一聊天室設定個人日曆和提醒。"
            elif cmd == "連結日曆":
                result = google_link.start(db,key)
            elif cmd == "確認日曆" and len(parts)==2:
                result = google_link.finish(db,key,parts[1])
                updated = True
            elif cmd == "解除日曆":
                db.execute("DELETE FROM cal_grants WHERE owner=%s",(key,))
                db.execute("UPDATE cal_accounts SET refresh=NULL,subject=NULL,auth_error=false WHERE owner=%s",(key,))
                result = "已停止同步。Google 日曆上已建立的行程會保留；每場 LINE 提醒可用「關閉提醒 課名 日期」停用。"
            elif cmd == "日曆狀態":
                acct=db.execute("SELECT refresh IS NOT NULL,auth_error FROM cal_accounts WHERE owner=%s",(key,)).fetchone()
                count=db.execute("SELECT count(*) FROM cal_exams WHERE owner=%s AND dirty",(key,)).fetchone()[0]
                result = ("授權失效，請重新連結。" if acct and acct[1] else
                          f"已連結，待同步 {count} 筆。" if acct and acct[0] else "尚未連結。請輸入「連結日曆」。")
            elif cmd == "提醒" and not (os.getenv("CALENDAR_KEY") and os.getenv("CALENDAR_CRON_SECRET") and os.getenv("CLOCK_WORKER_URL")):
                result = "管理員尚未完成 LINE 提醒排程設定。"
            else:
                before=neon_storage.load(key) if text.strip()=="確認" else None
                pending=(before or {}).get("pending") or {}
                result = commands.handle_stored_text(key, text)
                if pending.get("type") in {"event","exam_change","delete_course"} and str(result).startswith("課程「"):
                    calendar_store.reconcile(db,key,neon_storage.load(key),user_id)
                    updated=True
                    if pending["type"]=="event":
                        prefix = f"提醒 {pending['course']} {pending['date']}"
                        actions = []
                        if len(prefix) < 140:
                            actions = [(f"前{day}天", f"{prefix} {day}") for day in range(1, 8)]
                            actions.append(("考前每天", f"{prefix} 每天"))
                        result = commands.Choices(result + f"\n可選提醒天數，再選時間。也可輸入「{prefix} 1,2,5 20:00」。", actions)
            db.execute("UPDATE line_events SET reply=%s WHERE event_id=%s",
                       (Json(commands.line_payload(result)),event_id))
        else:
            # A redelivery provides another opportunity to use an unused reply token.
            db.execute("UPDATE line_events SET token=%s,received_at=now(),status='pending' "
                       "WHERE event_id=%s AND status <> 'sent'", (reply_token,event_id))

    return updated


def claim_file_event(event_id, user_id):
    """Claim a PDF event once so LINE redelivery cannot parse it twice."""
    key = neon_storage.user_key(user_id)
    with neon_storage.connect() as db:
        return bool(db.execute(
            "INSERT INTO line_events (event_id,user_key,status) VALUES (%s,%s,'processing') "
            "ON CONFLICT DO NOTHING RETURNING event_id", (event_id, key)
        ).fetchone())


def deliver_event(event_id):
    with neon_storage.connect() as db:
        row = db.execute("SELECT token,reply,received_at > now() - interval '55 seconds' "
                         "FROM line_events WHERE event_id=%s AND status='pending' FOR UPDATE",
                         (event_id,)).fetchone()
        if row is None:
            return
        token, payload, fresh = row
        delivered = fresh and reply_message(token, payload)
        db.execute("UPDATE line_events SET status=%s,token=NULL WHERE event_id=%s",
                   ("sent" if delivered else "failed",event_id))


def retry_event(event_id, attempt=0):
    try:
        deliver_event(event_id)
    except Exception as error:
        print("回覆暫時失敗：", type(error).__name__, flush=True)
        if attempt < 3:
            timer = threading.Timer(2 ** attempt, MESSAGE_QUEUE.put, args=((event_id, attempt+1),))
            timer.daemon = True
            timer.start()


def message_worker():
    """依序處理收到的訊息，避免確認指令和前一筆操作互相競爭。"""
    while True:
        job = MESSAGE_QUEUE.get()
        try:
            if job == ("calendar",):
                calendar_jobs.wake()
            elif job and job[0] == "pdf":
                process_pdf_message(*job[1:])
            elif len(job) == 2:
                retry_event(*job)
            else:
                process_text_message(*job)
        except Exception as error:
            print("訊息處理失敗：", type(error).__name__, flush=True)
        finally:
            MESSAGE_QUEUE.task_done()


def enqueue_message(*job):
    global _worker
    with _worker_lock:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=message_worker, daemon=True)
            _worker.start()
        MESSAGE_QUEUE.put(job)



# ==========================================
# 5. LINE Webhook
# ==========================================

@app.route("/callback", methods=["POST"])
def callback():

    # 取得原始請求內容，不要先解析或修改 JSON。
    body = request.get_data()

    # 取得 LINE 傳送的簽章。
    signature = request.headers.get("X-Line-Signature", "")

    # 診斷資訊：不印出實際簽章或 Secret。
    print("收到 LINE Webhook POST")
    print("Request Body 長度：", len(body))
    print("收到 LINE Signature：", bool(signature))
    print("Channel Secret 已載入：", bool(LINE_CHANNEL_SECRET))

    # 驗證簽章。
    if not verify_signature(body, signature):
        print("簽章驗證失敗，拒絕請求。")
        return "無效的 LINE 簽章", 401

    print("簽章驗證成功。")

    # 解析 JSON。
    try:
        webhook_data = json.loads(body.decode("utf-8"))

    except (UnicodeDecodeError, json.JSONDecodeError):
        return "請求內容不是有效的 JSON", 400

    events = webhook_data.get("events", [])

    # 逐筆處理 LINE 事件。
    for event in events:

        message_data = event.get("message", {})

        message_type = message_data.get("type")
        # 目前 AI 匯入只接受 PDF 檔案，其他檔案類型略過。
        if message_type not in {"text", "file"}:
            print("略過事件類型：", event.get("type"), message_data.get("type"), flush=True)
            continue

        source = event.get("source", {})
        user_id = source.get("userId")
        reply_token = event.get("replyToken")
        if not user_id:
            print("略過事件：找不到 user_id")
            continue

        if not reply_token:
            print("略過事件：找不到 replyToken")
            continue

        if message_type == "file":
            file_name = message_data.get("fileName", "課程大綱.pdf")
            if not file_name.lower().endswith(".pdf"):
                reply_message(reply_token, "目前只支援 PDF 課程大綱。")
                continue
            event_id = event.get("webhookEventId")
            if not event_id:
                return "Missing webhookEventId", 400
            if os.getenv("DATABASE_URL") and claim_file_event(event_id, user_id):
                reply_message(reply_token, "已收到 PDF，正在擷取課綱文字並請 Gemini 整理，請稍候。")
                enqueue_message(("pdf", user_id, reply_token, message_data.get("id"), file_name))
            elif not os.getenv("DATABASE_URL"):
                reply_message(reply_token, "PDF 匯入需要連接 Neon 資料庫。")
            continue

        message_text = message_data.get("text", "")

        # 先讓 LINE 收到 Webhook 成功回應，再依序於背景處理訊息。
        # LINE 的 Webhook 回應期限較短，避免等待回覆 API 的網路延遲。
        print('收到可回覆的文字事件', flush=True)
        if os.getenv("DATABASE_URL"):
            event_id = event.get("webhookEventId")
            if not event_id:
                return "Missing webhookEventId", 400
            updated = store_event(event_id, user_id, message_text, reply_token, source.get("type") == "user")
            enqueue_message(event_id, 0)
            if updated:
                enqueue_message("calendar")
        else:
            enqueue_message(user_id, reply_token, message_text)

    return "OK", 200


# ==========================================
# 6. 啟動 Flask
# ==========================================

if os.getenv("DATABASE_URL"):
    with neon_storage.connect() as db:
        pending = db.execute("SELECT event_id FROM line_events WHERE status='pending' "
                             "ORDER BY received_at").fetchall()
    for (event_id,) in pending:
        enqueue_message(event_id, 0)


if __name__ == "__main__":

    app.run(
        host="0.0.0.0",
        port=5000,
        debug=False,
    )
