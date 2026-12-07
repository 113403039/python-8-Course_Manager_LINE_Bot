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
```

不要把 `.env`、金鑰或真實使用者資料提交到 Git。

啟動本機 Webhook：

```powershell
python app.py
```

LINE 無法直接連線到一般本機網址。若要讓手機 LINE 收到回覆，還需要啟動 HTTPS tunnel，將 LINE Developers 的 Webhook URL 設為 tunnel 提供的公開 HTTPS `/callback` 網址，並啟用 Webhook。電腦、Flask 和 tunnel 都必須保持運作；關閉 VS Code 不等於關機後仍能使用。

使用者資料預設儲存在 Windows 的 `%LOCALAPPDATA%\CourseManagerLineBot\users.json`（其他平台使用 XDG 使用者資料目錄），不依賴專案工作區。舊版的 `data/users.json` 會在首次啟動時遷移到新位置；啟動日誌會列出實際資料檔路徑。請勿刪除該資料檔，且需自行備份。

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
- `考試資訊`：列出所有有效考試日期。
- `設目標 課程名稱 分數`、`查目標 課程名稱`：設定或查詢學期目標。
- `取消`：放棄目前操作；原有固定文字指令仍可使用，輸入 `說明` 查看格式。

新增及修改資料會先預覽；只有確認後才改正式資料。成績大於 100 會警告但保留原值，配分總和大於 100% 也會警告但不縮放。未知成績不會當作 0；只有全部成績輸入後才會顯示封頂後的學期成績。

## 測試

```powershell
python -m unittest discover -s tests -p "test_*.py" -v
```

`tests/test_app.py` 使用 Flask 測試客戶端與本機測試簽章驗證 Webhook 路由；這不等於真實 LINE 帳號、Webhook URL 或 tunnel 的實機驗收。實機測試需另以手機 LINE 完成，且不可在截圖中曝光金鑰或真實成績。
