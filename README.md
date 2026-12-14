# Course Manager LINE Bot

課程管家 Lite 以固定文字指令管理課程配分、成績、學期目標與考試日期。專案也提供逐步新增成績／配分的操作入口。

## 本機執行

需要 Python 3.11 或更新版本，以及 `Flask`、`requests`、`python-dotenv`。

```powershell
python -m pip install Flask requests python-dotenv
python local_demo.py
```

離線 Demo 不需要 LINE 帳號或 HTTPS tunnel。輸入 `說明` 可列出可用指令；輸入 `exit` 離開。

## LINE Bot 設定

在專案根目錄建立 `.env`，填入 LINE Developers 提供的 Channel Secret 與 Channel Access Token：

```text
LINE_CHANNEL_SECRET=填入你的ChannelSecret
LINE_CHANNEL_ACCESS_TOKEN=填入你的ChannelAccessToken
GEMINI_API_KEY=填入Google AI Studio建立的Gemini API key
# 可省略，預設使用 gemini-2.5-flash
GEMINI_MODEL=gemini-2.5-flash
STREAMLIT_URL=https://你的-streamlit-網址
```

不要把 `.env`、金鑰或真實使用者資料提交到 Git。

啟動本機 Webhook：

```powershell
python app.py
```

LINE 無法直接連線到一般本機網址。若要讓手機 LINE 收到回覆，還需要啟動 HTTPS tunnel，將 LINE Developers 的 Webhook URL 設為 tunnel 提供的公開 HTTPS `/callback` 網址，並啟用 Webhook。電腦、Flask 和 tunnel 都必須保持運作；關閉 VS Code 不等於關機後仍能使用。

## LINE 六格 Rich Menu

Rich Menu 需在 LINE Official Account Manager 建立及發布；本專案只處理按鈕送來的文字訊息，**不會自動建立或發布選單**。建立六個「傳送文字」動作並對應如下：

| 按鈕 | 傳送文字 |
|---|---|
| 新增配分 | `開始配分` |
| 新增成績 | `新增成績` |
| 考試資訊 | `考試資訊` |
| 學習目標 | `學習目標` |
| 成績查詢 | `成績查詢` |
| 操作說明 | `說明` |

發布後請用手機 LINE 測試選單；LINE 電腦版可能不顯示 Rich Menu。按鈕要能收到回覆，仍需 Webhook、Flask 和 tunnel 正常運作。

## 主要指令

- `開始配分`：逐步輸入課程與評分項目，完成預覽後以 `確認` 儲存。
- `新增成績`：依序輸入分數、課程與評分項目，預覽後確認。
- `成績查詢`：列出課程及 `查成績 課程名稱`、`總成績 課程名稱` 的查詢格式。
- `考試資訊`：列出從台灣今天開始最近三場考試，可點「看全部」翻頁。
- `設目標 課程名稱 分數`、`查目標 課程名稱`：設定或查詢學期目標。
- `取消`：放棄目前操作；原有固定文字指令仍可使用，輸入 `說明` 查看格式。

新增及修改資料會先預覽；只有確認後才改正式資料。成績大於 100 會警告但保留原值，配分總和大於 100% 也會警告但不縮放。未知成績不會當作 0；只有全部成績輸入後才會顯示封頂後的學期成績。

## 測試

```powershell
python -m unittest discover -s tests -p "test_*.py" -v
```

`tests/test_app.py` 使用 Flask 測試客戶端與本機測試簽章驗證 Webhook 路由；這不等於真實 LINE 帳號、Webhook URL 或 tunnel 的實機驗收。實機測試需另以手機 LINE 完成，且不可在截圖中曝光金鑰或真實成績。

## 個人 Google 日曆與 LINE 考前提醒

學生可在一對一聊天輸入 `日曆說明`。管理者依序完成 [Google 授權、免費排程和手機驗收](CALENDAR_SETUP.md)。

## 免費雲端部署（sese）

1. 在 [Neon](https://console.neon.tech/signup) 建立免費帳號及專案，從 Connect 複製 PostgreSQL pooled connection string（保留 SSL 參數）。
2. Render 建立 Free Python Web Service，來源分支選 sese。Build Command 填 `pip install -r requirements.txt`，Start Command 填 `gunicorn --workers 1 --bind 0.0.0.0:$PORT app:app`。
3. 在 Render Environment Variables 加入 DATABASE_URL、LINE_CHANNEL_SECRET、LINE_CHANNEL_ACCESS_TOKEN 和 GEMINI_API_KEY，部署後程式會建立 line_users 資料表。每個帳號各有一筆資料，保留課程及對話進度。

### Streamlit 個人學習平台（P0）

平台是獨立的 Streamlit 服務，與 LINE Bot 共用同一個 `DATABASE_URL`。先在 Streamlit 服務設定 `DATABASE_URL`、`GEMINI_API_KEY`，啟動命令使用：

```text
streamlit run streamlit_app.py --server.port $PORT --server.address 0.0.0.0
```

再在 Render LINE Bot 服務設定 `STREAMLIT_URL` 為 Streamlit 公開網址。使用者在 LINE 輸入 `學習平台` 後，Bot 會產生 10 分鐘內有效且只能使用一次的個人連結。PDF 上傳、課程圖表與筆記在 Streamlit 完成，資料仍保存於 Neon；Cloudflare 排程與 LINE 指令會讀取同一份資料。
   學生可在 LINE 直接上傳文字型 PDF 課程大綱。Bot 會用 PyMuPDF 擷取文字、用 Gemini 整理課名和配分，先顯示預覽；學生輸入「確認」後才寫入 Neon。掃描圖片型 PDF 目前會提示不支援。
4. 有舊資料時，先停止舊 Bot，在本機安裝 requirements.txt 套件，將 DATABASE_URL 設在本機 .env。執行 `python import_neon.py "來源路徑"`，來源可為個別使用者檔案目錄或包含 users 物件的舊 JSON。先確認正確來源並備份。重複匯入會核對資料；遇到衝突時整批回復。
5. 在原 LINE Messaging API channel 設定 https://服務名稱.onrender.com/callback，按 Verify 並啟用 Use webhook。以不同 LINE 帳號核對資料隔離，重新部署後查詢同一門課。免費服務閒置後會休眠，第一次請求可能逾時。

### 雲端收訊、查詢與備份

- 在 LINE Developers 的 Messaging API 開啟「Webhook 重發」。雲端會以 webhookEventId 保存處理紀錄，將課程修改與待傳回覆一起提交，再確認收件。重送相同事件時沿用已算好的回覆。回覆憑證有時效，服務喚醒和網路狀況仍可能影響送達。服務啟動時清除超過七天的事件紀錄。
- 點「學習目標」後可點課名。只缺一項時直接顯示所需分數；缺多項時點「逐步試算」。若項目名稱含「期末」且只有一個符合，優先反推該項；其他情況可自行選擇。假設分數不寫入正式成績。
- 「考試資訊」或「近期考試」顯示最近三場。「全部考試」包含過去紀錄，可翻頁。
- 在本機 sese 目錄安裝 requirements.txt 並在 .env 設定 DATABASE_URL，執行 `python export_neon.py data/neon_backup.json`。每次請指定新檔名，工具會保留已有備份。檔案含所有使用者的課程與操作進度，請私人保存。
- 還原到 Neon：`python import_neon.py data/neon_backup.json`。有衝突會整批取消。切回本機：先停止本機 Bot、備份既有 data/users.json，再將匯出檔複製為 data/users.json，移除本機 DATABASE_URL，啟動本版程式。匯出檔使用雜湊識別碼，同一 LINE 帳號可繼續使用原紀錄。
