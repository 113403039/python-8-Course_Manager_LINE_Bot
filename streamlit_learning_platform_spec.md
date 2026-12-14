# 開發規格：課程管家學習平台（Streamlit 擴充）

> 版本：v1.0｜基於 `sese` 分支｜維持免費方案優先  
> 目的：讓學生用 LINE 進入個人 Streamlit 學習平台，上傳 PDF、整理筆記、查看成績圖表，並與既有 LINE Bot、Neon、Cloudflare 提醒共用資料。

## 1. 專案目標

將 LINE Bot 與網頁平台分工：

- LINE：快速輸入指令、查詢資料、接收考試提醒。
- Streamlit：上傳 PDF、編輯筆記、查看個人學習圖表。
- Flask：處理 LINE Webhook、產生安全登入網址、提供共用 API。
- Gemini：擷取 PDF 文字、整理課程資訊、摘要學習筆記。
- Neon PostgreSQL：保存每位 LINE 使用者自己的課程、成績、考試與筆記。
- Cloudflare Worker：定時讀取 Neon，發送 LINE 考試提醒。

## 2. 使用者流程

### 2.1 從 LINE 開啟學習平台

1. 使用者在 LINE 傳送 `學習平台`。
2. Flask 建立一次性登入憑證，寫入 Neon。
3. Bot 回傳限時網址。
4. 使用者開啟 Streamlit 網頁。
5. Streamlit 驗證憑證並取得對應的 LINE 使用者，不直接把 LINE user ID 放在網址上。

### 2.2 上傳 PDF 課綱

1. 使用者在 Streamlit 選擇 PDF。
2. 平台擷取可選取的文字。
3. Gemini 將文字整理成固定 JSON：課程名稱、配分、考試日期。
4. Python 驗證欄位、日期與配分總和。
5. 顯示預覽，使用者按「確認匯入」後才寫入 Neon。
6. LINE 仍可使用 `查配分`、`查日期`、`總成績` 查詢匯入結果。

### 2.3 學習資料與圖表

Streamlit 只顯示目前登入者資料：

- 課程配分圓餅圖或長條圖
- 各科目前加權累計與目標差距
- 已輸入／尚未輸入的成績項目
- 考試日期與倒數天數
- 學習筆記與 PDF 摘要

## 3. 系統架構

```text
LINE 使用者
   │ 指令、提醒
   ▼
Flask / Render ───────────────► LINE Messaging API
   │ 產生一次性登入憑證
   │ 讀寫課程與筆記
   ▼
Neon PostgreSQL ◄──────────── Streamlit Cloud/Render
   ▲                              │
   │                              ├─ PDF 文字擷取
   │                              └─ Gemini API
   │
Cloudflare Worker Cron ───────► Flask/LINE Push API
```

Neon 是唯一的正式資料來源。Streamlit 的暫存檔案不可視為永久資料，也不可把學生資料只存在 Streamlit session。

## 4. 功能需求

### F1：一次性平台登入

- `學習平台` 指令產生隨機高熵 token。
- token 只保存雜湊值、使用者 key、建立時間、到期時間與使用狀態。
- 預設 10 分鐘到期，成功使用後立即失效。
- 不在 URL 放置 LINE user ID、資料庫密碼或 API Key。
- 過期或已使用的連結顯示重新從 LINE 取得連結的提示。

### F2：PDF 上傳與 Gemini 擷取

- 第一版只支援有文字層的 PDF；掃描圖片 PDF 顯示清楚錯誤訊息。
- 上傳檔案大小由平台設定控制，不能只依賴瀏覽器限制。
- Gemini 只接收必要的文字內容，不直接保存原始 PDF 到 GitHub。
- Gemini 回傳內容必須符合固定 JSON schema。
- Python 重新驗證課名、項目、比例、日期，不直接信任模型輸出。
- 寫入資料前必須顯示預覽並要求確認。

### F3：個人課程儀表板

- 每個頁面查詢都依已驗證的使用者 key 加上資料庫條件。
- 不允許使用者以 URL 參數讀取其他人的課程。
- 顯示課程、配分、成績、考試、目標與提醒狀態。
- 成績計算沿用既有 Python 公式，不由 Gemini 計算正式成績。

### F4：個人筆記

- 使用者可新增、編輯、刪除課程筆記。
- 筆記可標記課程、章節、日期與標籤。
- 可選擇請 Gemini 摘要筆記，但摘要需標示為 AI 產生內容。
- 原始筆記與 AI 摘要分開保存。

### F5：LINE 與網頁資料同步

- Streamlit 確認匯入或修改後寫入 Neon。
- LINE 查詢即時讀取 Neon，不使用 Streamlit 的快取資料作為唯一來源。
- LINE 新增、修改或取消考試後，Streamlit 重新整理即可看到更新。
- Cloudflare 排程只讀取 Neon 中仍有效的考試與提醒設定。

## 5. 建議資料表

沿用既有 `line_users`，新增下列表格：

```sql
CREATE TABLE platform_tokens (
    token_hash TEXT PRIMARY KEY,
    user_key TEXT NOT NULL REFERENCES line_users(user_key),
    expires_at TIMESTAMPTZ NOT NULL,
    used_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE learning_notes (
    id BIGSERIAL PRIMARY KEY,
    user_key TEXT NOT NULL REFERENCES line_users(user_key),
    course_name TEXT,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    ai_summary TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE pdf_imports (
    id BIGSERIAL PRIMARY KEY,
    user_key TEXT NOT NULL REFERENCES line_users(user_key),
    file_name TEXT NOT NULL,
    extracted_text_hash TEXT,
    status TEXT NOT NULL,
    imported_course TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
```

`status` 建議使用 `uploaded`、`previewed`、`confirmed`、`failed`，方便除錯與避免重複匯入。

## 6. 安全要求

- Gemini、LINE、Neon、Cloudflare 密鑰只能放部署平台環境變數或 Secret，不得提交 GitHub。
- Streamlit 頁面必須先驗證一次性 token，不能用固定公開網址直接顯示個人成績。
- 所有資料庫查詢都必須帶入目前使用者的 `user_key`。
- PDF 與筆記需限制檔案大小、文字長度及請求頻率。
- Gemini 回應必須經 Python schema 驗證及內容長度限制。
- 錯誤訊息不可洩漏資料庫連線字串、API Key 或其他使用者資料。
- Demo 使用假資料；不可把真實成績、PDF 或 token 放入 GitHub、簡報或截圖。

## 7. 免費方案取捨

- Streamlit、Render、Neon、Cloudflare 免費方案可能休眠，首次開啟或提醒可能延遲。
- Streamlit 的檔案上傳大小與執行時間需依部署平台設定；8 MB 不再是 LINE 檔案事件的限制，但仍應設定合理上限。
- 免費資料庫有容量與連線數限制，必須刪除過期 token、限制 PDF 暫存並建立索引。
- LINE 推播仍需要 LINE Channel Access Token；改用 Streamlit 不會取消 LINE 回覆與提醒所需的 Token。

## 8. 開發階段

### P0：可用 MVP

- `學習平台` 產生一次性網址。
- Streamlit 驗證使用者並顯示 Neon 課程資料。
- 上傳文字型 PDF、Gemini 擷取、預覽、確認匯入。
- 顯示課程與成績表格。

### P1：學習視覺化

- 成績加權圖、目標差距圖、考試倒數。
- 筆記新增、編輯與刪除。
- PDF 摘要與課程重點。

### P2：品質與擴充

- 掃描 PDF OCR。
- 更完整的錯誤重試與背景工作佇列。
- 匯出個人學習報告 PDF。
- 管理者檢視統計時，必須另做權限與匿名化設計。

## 9. 驗收標準

- [ ] LINE 輸入 `學習平台` 可取得限時網址。
- [ ] 未登入或過期 token 無法看到任何課程資料。
- [ ] A 使用者看不到 B 使用者的課程、成績或筆記。
- [ ] 上傳文字型 PDF 可得到 Gemini 預覽。
- [ ] 輸入確認後，LINE 與 Streamlit 都能看到同一筆課程資料。
- [ ] 無效配分或日期不會寫入 Neon。
- [ ] 新增筆記後重新整理仍存在。
- [ ] 既有 LINE 成績計算、考試提醒與 Cloudflare 排程測試仍通過。
- [ ] API Key、資料庫連線字串與 token 未出現在 Git 追蹤檔案中。

## 10. 暫不包含

- Google Calendar 同步
- 讓其他學生互相查看資料
- 以 Gemini 取代 Python 正式成績計算
- 自動判讀所有掃描圖片與手寫 PDF
- 未經授權的教師端全班成績管理
