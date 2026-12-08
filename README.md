# Gemini Notebook 每日 YT 財經影片匯入工具（方案 B）

本專案會於每日指定時間（預設午夜 `00:05`）自動從設定好的 YouTube 財經頻道與播放清單抓取**前一日完整一天（00:00–23:59）發布的影片連結**（透過 YouTube 官方 RSS，不需 YouTube API Key），並透過 **Gemini Notebook API (`notebook.googleapis.com/v1`)** 自動建立該日筆記本、匯入影片連結，完成後輸出該筆記本的網頁連結。

> **提醒**：目前 Gemini Notebook API（Public Preview）負責自動建立筆記本與匯入來源，總結問答仍需打開 NotebookLM 網頁貼上 Prompt 執行（文末附有可直接複製使用的總結 Prompt 範本）。

---

## 目錄結構

- `config.example.yaml`：頻道/播放清單與執行設定範本（請複製為 `config.yaml` 後填入你的 YouTube 頻道清單；`config.yaml` 已加入 `.gitignore` 不會上傳）
- `.env.example`：GCP 專案與 OAuth 設定範本（請複製為 `.env` 後填入）
- `src/yt_notebook/`：主程式、YouTube RSS 抓取、OAuth 驗證、Gemini Notebook API 客戶端
- `scripts/run_daily.ps1`：每日執行腳本（輸出紀錄至 `logs/daily_YYYY-MM-DD.log`）
- `scripts/register_task.ps1`：一鍵註冊 Windows 工作排程器（每日 `00:05` 執行）
- `tests/`：單元測試

---

## 1. 建立 Python 虛擬環境並安裝套件

在專案根目錄開啟 PowerShell：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

---

## 2. 先用 `--dry-run` 測試抓片（不需 GCP 憑證）

建議先測試是否能正確抓到目標日期或最近幾小時的 YouTube 影片（預設 `config.yaml` 中 `target_date_offset_days: -1` 會抓取**昨天**完整一天，若要手動測**今天**可加上 `--offset-days 0` 或 `--date YYYY-MM-DD`）：

```powershell
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe -m yt_notebook.main --dry-run
.\.venv\Scripts\python.exe -m yt_notebook.main --dry-run --offset-days 0
```

若想測試最近 48 小時內的影片（例如當日尚未發片時）：

```powershell
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe -m yt_notebook.main --dry-run --hours 48
```

---

## 3. Google Cloud 設定（OAuth 桌面版憑證）

> **重要帳號限制**：Gemini Notebook API（Public Preview）目前僅支援**個人 Google 帳號（`@gmail.com`）**，不支援 Google Workspace 企業/學校帳號（否則會回傳 `WORKSPACE_ACCOUNT_NOT_SUPPORTED`）。另外請先用該個人帳號在瀏覽器登入過一次 [NotebookLM / Gemini Notebook](https://notebooklm.google.com)。

1. 前往 [Google Cloud Console](https://console.cloud.google.com/) 建立或選擇一個專案（記下你的 **Project ID**）。
2. 前往 **APIs & Services > Library**，搜尋並啟用 **`Gemini Notebook API`**（服務名稱為 `notebook.googleapis.com`）。
3. 設定 **OAuth consent screen（OAuth 同意畫面）**：
   - User Type 選擇 **External（外部）**。
   - 若 App 處於 **Testing（測試中）** 狀態，請務必在 **Test users（測試使用者）** 加入你自己的個人 Gmail 帳號。
   - **7 天過期提醒**：在 Testing 狀態下，Refresh Token 通常每 7 天會失效一次，需重新執行一次 `--auth-only`；若不想每週重新登入，可依 Google Cloud 文件考量發佈狀態或改用測試流程。
   - Scopes 加入：`https://www.googleapis.com/auth/notebook`。
4. 建立憑證：前往 **APIs & Services > Credentials > Create Credentials > OAuth client ID**：
   - Application type 選擇 **Desktop app（桌面應用程式）**。
   - 下載 JSON 檔案，重新命名並放到：`credentials/client_secret.json`。
5. 複製 `.env.example` 為 `.env`，填入你的專案 ID：

```env
GCP_PROJECT_ID=你的-gcp-project-id
AUTH_MODE=oauth
OAUTH_CLIENT_SECRETS_FILE=credentials/client_secret.json
OAUTH_TOKEN_FILE=credentials/token.json
```

### 替代驗證方式：使用 `gcloud.cmd` ADC（可選）

若本機已安裝 Google Cloud CLI 且習慣用 ADC，可將 `.env` 中的 `AUTH_MODE` 設為 `adc`，並在 CMD 或 PowerShell 呼叫 `gcloud.cmd`（注意在 PowerShell 中建議明確呼叫 `gcloud.cmd` 以避開 `.ps1` 執行原則限制）：

```powershell
gcloud.cmd services enable notebook.googleapis.com --project="你的-gcp-project-id"
gcloud.cmd auth application-default login --client-id-file=credentials/client_secret.json --scopes="https://www.googleapis.com/auth/cloud-platform,https://www.googleapis.com/auth/notebook"
```

---

## 4. 完成初次授權（`--auth-only`）

使用 `AUTH_MODE=oauth` 時，先執行一次互動登入，將授權憑證存成 `credentials/token.json`（之後每日排程會自動更新 Access Token）：

```powershell
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe -m yt_notebook.main --auth-only
```

瀏覽器會跳出 Google 登入畫面，請使用你的**個人 Google 帳號**授權。

---

## 5. 實際測試執行與設定每日 00:05 Windows 排程

手動執行一次完整流程（抓片 + 建筆記本 + 匯入連結 + 等待處理完成）：

```powershell
.\scripts\run_daily.ps1
```

確認執行成功後，註冊每日午夜 `00:05` 的 Windows 工作排程：

```powershell
.\scripts\register_task.ps1
```

若想自訂排程名稱或時間（例如 `00:15`）：

```powershell
.\scripts\register_task.ps1 -TaskName "GeminiNotebookYTDaily" -TriggerTime "00:15"
```

> **提示**：
> - **為何預設 `target_date_offset_days: -1` 與 `00:05` 排程**：在午夜 `00:05` 執行時日期已跨日，`-1` 會自動抓取「昨天 `00:00–23:59`」完整一天的所有影片（包含 23:00 後才上傳完成的節目）並建立成昨天日期的筆記本。若你想在睡前手動補跑「今天」，可執行 `.venv\Scripts\python.exe -m yt_notebook.main --offset-days 0` 或指定 `--date 2026-12-07`。
> - `StartWhenAvailable` 已開啟：若電腦在 `00:05` 時處於休眠或關機，下次開機後會自動補跑。
> - YouTube 官方 RSS 每個頻道/播放清單最多只會回傳最近 15 支影片，若單日發片超過 15 支會顯示警告訊息。

---

## 6. 每日財經與選股重點總結 Prompt 範本

打開當天新建好的 NotebookLM 筆記本後，可直接複製以下 Prompt 貼進對話框：

```text
請綜合今天所有匯入的財經影片來源，幫我整理一份「今日財經與選股重點總結」，請用繁體中文並依下列結構輸出，每項重點務必附上對應的來源影片名稱：

1. **今日總體盤勢與關鍵事件**：台股/美股大盤觀察、總經數據、法人動向與資金輪動。
2. **熱門產業與族群焦點**：今日討論度最高的產業趨勢、利多/利空催化劑。
3. **提及個股與多空觀點彙整（表格）**：列出個股名稱/代號、提及頻道、看多/中性/偏空立場、核心理由、關注價位或條件（若有提及）。
4. **明日操作觀察與風險提示**：需留意的風險事件、指標或追高/停損提醒。
5. **各頻道核心摘要**：用 3～5 句話分別總結每支影片的重點。
```
