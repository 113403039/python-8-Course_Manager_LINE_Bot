# 個人 Google 日曆與考試提醒（sese）

課程管家是考試日期的來源。學生在與 Bot 的一對一聊天室確認考試，系統會以全天行程同步至該學生授權帳號的 Google 主要日曆。學生可以單獨開啟 LINE 提醒。Render 執行 Bot、Neon 保存資料、Cloudflare Workers Free 和 D1 Free 負責排程。

## 1. 建立 Google OAuth 憑證

1. 用你的管理帳號開啟 [Google Cloud Console](https://console.cloud.google.com/)，建立或選擇專案。到「API 和服務 → 程式庫」搜尋 **Google Calendar API** 並啟用。選用標準免費額度。
2. 到 **Google Auth Platform**。在 **Branding** 填應用程式名稱、支援電子郵件與開發者聯絡信箱。在 **Audience** 選 **External**；測試期間將自己的 Google 信箱及班上測試者逐一加入 **Test users**。
3. 在 **Data Access** 加入 `openid` 與 `https://www.googleapis.com/auth/calendar.events.owned`。程式用前者辨認重新授權者，用後者管理自己建立在主要日曆上的考試。
4. **Clients → Create Client → Web application**。在 **Authorized redirect URIs** 新增以下完整 HTTPS 網址（最後沒有斜線）：

   `https://python-8-course-manager-line-bot.onrender.com/google/callback`

5. 把 Client ID 和 Client secret 保存在自己的密碼管理器。Google 的 redirect URI 和 LINE 的 `/callback` 各有用途。
6. External + Testing 模式下，這類授權的 refresh token 通常 7 天到期。測試後若要給全班長期使用，依 Google Auth Platform 的 Audience / Verification Center 指示發布，按要求提供隱私政策、網域及敏感權限審查資料。授權失效時學生可傳「日曆狀態」並重新連結。

[Google OAuth 網頁應用說明](https://developers.google.com/identity/protocols/oauth2/web-server) · [Google Calendar 權限](https://developers.google.com/workspace/calendar/api/auth) · [授權期限](https://developers.google.com/identity/protocols/oauth2#expiration)

## 2. 建立兩組自己的秘密值

在自己的 PowerShell 執行以下指令一次，將輸出的兩行分別存好。第一行作為 CALENDAR_KEY，第二行作為 CALENDAR_CRON_SECRET：

```powershell
python -c "import base64,secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()); print(secrets.token_urlsafe(40))"
```

第一行只放 Render，用來加密 Google refresh token 和已開啟提醒者的 LINE 收件 ID。更換這把金鑰前需要遷移加密資料。第二行由 Render 和 Cloudflare 共同使用。請保存在自己的密碼管理器，勿提交 Git 或貼進聊天。

## 3. 用 Cloudflare Free 建立時鐘

1. 申請 [Cloudflare 免費帳號](https://dash.cloudflare.com/sign-up)，在 **Workers & Pages** 啟用免費 Workers；如有提示，先設定 workers.dev 子網域。使用專案的 sese 工作目錄和當前受 Wrangler 支援的 Node.js，在 VS Code 終端機執行：

   ```powershell
   cd scheduler
   npx wrangler@4 login
   npx wrangler@4 d1 create course-manager-clock
   ```

2. 如果 CLI 詢問是否自動新增 binding，選「否」，因為專案已經附好設定。複製輸出的 **database_id**，在 `scheduler/wrangler.jsonc` 替換 `REPLACE_WITH_YOUR_D1_DATABASE_ID`。保留 binding 名稱 **CLOCK**。確認 TICK_URL 指向你自己的 Render 網址加上 `/internal/calendar/tick`。
3. 在同一個 scheduler 目錄執行。最後一行會互動要求輸入密鑰，貼上第 2 節產生的**第二行**：

   ```powershell
   npx wrangler@4 d1 execute course-manager-clock --remote --file=schema.sql
   npx wrangler@4 deploy
   npx wrangler@4 secret put CALENDAR_CRON_SECRET
   ```

4. 複製 deploy 輸出的 Worker HTTPS 網址，例如 `https://course-manager-clock.你的子網域.workers.dev`。在 Cloudflare 該 Worker 的 **Settings → Trigger Events** 核對有 `* * * * *`。Cron 設定同步可能需要幾分鐘。
5. Worker 每分鐘只索引 D1 的喚醒時間；有到期工作時才呼叫 Render，另每小時整點檢查是否有遺漏。D1 不含學生帳號、考試或成績。私訊依台灣時間排程，可能受首次喚醒、重試與當時待處理量影響。每次喚醒最多處理四項工作，剩餘工作留待下一輪。超過六小時的過期通知予以略過。

[Cloudflare D1 入門](https://developers.cloudflare.com/d1/get-started/) · [Cron Trigger](https://developers.cloudflare.com/workers/configuration/cron-triggers/)

## 4. 在 Render 套用設定

到既有課程管家 Web Service → Environment → Edit，一次新增：

| KEY | VALUE |
| --- | --- |
| GOOGLE_CLIENT_ID | 第 1 節的 Web OAuth Client ID |
| GOOGLE_CLIENT_SECRET | 同一憑證的 Client secret |
| GOOGLE_REDIRECT_URI | https://python-8-course-manager-line-bot.onrender.com/google/callback |
| CALENDAR_KEY | 第 2 節產生的第一行 |
| CALENDAR_CRON_SECRET | 第 2 節第二行，與 Worker Secret 相同 |
| CLOCK_WORKER_URL | 第 3 節最終的 Worker HTTPS 網址 |

保留現有 DATABASE_URL、LINE_CHANNEL_SECRET 和 LINE_CHANNEL_ACCESS_TOKEN，點 **Save, rebuild, and deploy**，等狀態變成 **Live**。現有 LINE Webhook URL 維持 `/callback`。排程使用免費 Worker；Render 只需原有的 Free Web Service。

## 5. 用一個測試帳號走完流程

1. 手機加課程管家為好友，在一對一聊天傳 `連結日曆`。10 分鐘內用外部瀏覽器開連結，選自己的 Google 帳號並允許授權；若 LINE 內建瀏覽器被 Google 擋下，用選單選「以外部瀏覽器開啟」。
2. 授權頁會顯示 `確認日曆 確認碼`，整行複製回**發起授權的同一個聊天室**。傳 `日曆狀態` 看是否完成同步。首次連結也會同步該學生在 Bot 裡已有的考試。
3. 在已建立的課程傳 `考試 資料結構 期末 2027-01-20`，再獨立傳 `確認`。在 Google 主要日曆找「資料結構｜期末」。示範日期請換成未來日期。
4. 在回覆點「前1天」至「前7天」的任一按鈕，或「考前每天」，輸入或點選時間，再傳 `確認`。也可輸入 `提醒 資料結構 2027-01-20 1,2,5 19:30`，或 `提醒 資料結構 2027-01-20 每天 19:30`。每天指考前第 7 天到第 1 天。即日起效，只排尚未到點的提醒。相同學生、相同到期時刻的考試合併推播。
5. 改期：`考試改期 資料結構 2027-01-20 2027-01-22` → `確認`。請核對 Google 上原事件移到新日期，提醒將依新日程重排。取消：`取消考試 資料結構 2027-01-22` → `確認`，再檢查 Google 行程移除。固定同一課程一天一場；以原日期定位事件。
6. 快速驗收私訊：另建一場**明天**的考試，設定「前 1 天」並選台灣今天比現在晚 5–10 分鐘的時間，確認後等待。可用兩支帳號測試只有登記者收到。已過的時間不補排。
7. 單場停用提醒：`關閉提醒 課名 日期` → `確認`。停止日曆同步：`解除日曆`，會清除 Bot 保存的 Google 授權，既有 Google 行程保留。學生亦可至 Google 帳號安全性撤銷此應用程式的權限。

## 免費限制與排錯

- 台灣 LINE 官方帳號輕用量方案每月 200 則額度；所有學生共用，其他群發也會占用。LINE 主動推播需收件者符合資格（建議加好友且未封鎖）。排程運行不代表額度充足或學生一定收到。請從官方帳號後台檢查用量。[台灣 LINE 方案](https://tw.linebiz.com/column/LINEOA-2026-Price-Plan/)
- `redirect_uri_mismatch`：核對 Google 與 Render 設定完全一致。`access_denied`：檢查測試者信箱及 Calendar 權限。「授權失效」：從 LINE 重新連結原帳號。
- 無提醒：確認考試日期、台灣時間、已傳「確認」、Clock Worker 的 Secret 與 Render 完全相同；從 Workers 日誌核對 tick 狀態。403 通常是排程 Secret 不符。
- 課程備份工具不會匯出 Google 憑證或 LINE 推播收件人。還原至全新部署時，學生需重新授權及確認提醒設定。
