# TokenGoblin

TokenGoblin 是一個 Windows-first 的本機開發者工具，用來管理 Claude Code 與 OpenAI Codex CLI 的輕量排程、會話暖機、context hygiene 建議與使用紀錄。

它的目標不是繞過、破解或濫用任何服務商限制，而是把日常 AI coding 工作前的準備動作變得可控、可記錄、可觀察：你可以在工作前安排一個極輕量的 quota primer、手動做 warm-up、檢查目前 session 是否該延續或重開，並在本機 SQLite 裡保留所有執行紀錄。

## 目前狀態

這是第一版 MVP，包含：

- Python 標準函式庫實作的 CLI
- 本機瀏覽器 UI
- localhost HTTP API
- SQLite 執行紀錄
- JSON 設定檔
- Windows Task Scheduler 用的 `schedule-check`
- Claude Code / Codex CLI 的安全預設執行 adapter

MVP 不包含：

- Electron / Tauri
- 雲端同步
- 使用者登入
- npm / React / build step
- 外部 CDN
- 任意 shell command 執行

## 系統需求

- Windows 11 建議
- Python 3.11 或更新版本
- Claude Code CLI，可選
- OpenAI Codex CLI，可選
- Git，可選，但要上傳 GitHub 會需要

在這台 Windows 環境裡，`python` 可能會指到 Microsoft Store alias。若 `python --version` 沒有正常輸出，請改用：

```powershell
py -3 --version
```

後續範例會使用 `py -3`。如果你的 `python` 指令正常，也可以把 `py -3` 換成 `python`。

## 安裝

先取得專案：

```powershell
git clone https://github.com/YOUR_NAME/TokenGoblin.git
cd TokenGoblin
```

如果你是直接拿到本機資料夾，進入專案根目錄即可：

```powershell
cd C:\Users\memor\OneDrive\桌面\TokenGoblin
```

初始化 TokenGoblin：

```powershell
py -3 tokengoblin.py init
```

這會建立：

```text
tokengoblin/
  config.json
  prompts/
    quota_primer_claude.txt
    quota_primer_codex.txt
    warmup_light.txt
    context_hygiene.txt
  data/
    tokengoblin.sqlite
  logs/
  web/
    index.html
    app.js
    style.css
```

如果檔案已存在，`init` 不會覆蓋它們。需要重建預設檔案時才使用：

```powershell
py -3 tokengoblin.py init --force
```

## 第一次設定

打開：

```text
tokengoblin/config.json
```

最重要的是修改 `projects.orbit.path`：

```json
{
  "projects": {
    "orbit": {
      "path": "C:/Users/YOUR_NAME/dev/Orbit"
    }
  }
}
```

把它改成你實際要讓 Claude Code 或 Codex CLI 讀取的專案路徑。

如果你的 CLI 指令不是 `claude` 或 `codex`，也可以改：

```json
{
  "tools": {
    "claude": {
      "command": "claude"
    },
    "codex": {
      "command": "codex"
    }
  }
}
```

## 啟動本機 UI

啟動伺服器：

```powershell
py -3 tokengoblin.py ui
```

預設網址：

```text
http://127.0.0.1:8765
```

指定 port 並自動開啟瀏覽器：

```powershell
py -3 tokengoblin.py ui --port 8765 --open
```

UI 只會綁定 `127.0.0.1`，不會預設對外開放。

## UI 可以做什麼

### Dashboard

顯示：

- 目前本機時間
- 今天總執行次數
- 成功 / 失敗 / skipped 次數
- 下一個排程
- 最近一次執行結果
- Claude / Codex 是否可用
- config 與 database 狀態

### Manual Run

可以手動執行：

- Claude quota primer
- Codex quota primer
- Claude warmup light
- Codex warmup light
- Claude context hygiene
- Codex context hygiene

預設可以先 dry-run，看清楚實際會執行的指令再跑。

### Schedules

可以檢視與修改 `config.json` 裡的排程：

- enabled
- time
- days
- tool
- strategy
- cooldown minutes
- max runs per day
- notes

儲存設定時會建立備份：

```text
tokengoblin/config.backup.YYYYMMDD_HHMMSS.json
```

### Projects

可以修改：

- project path
- project enabled
- Claude / Codex enabled
- Claude / Codex command

### Runs / Logs

可以查看最近執行紀錄，並點開單筆記錄看：

- 完整 command
- prompt file
- stdout log
- stderr log
- skip reason
- notes

### Doctor

檢查：

- Claude CLI 是否找得到
- Codex CLI 是否找得到
- config 是否存在
- database 是否存在
- prompt files 是否存在
- project paths 是否有效
- logs folder 是否可寫入
- web folder 是否存在

### Windows Task Scheduler

UI 會產生可複製的 `schtasks` 指令，用來每 5 分鐘呼叫一次：

```powershell
py -3 tokengoblin.py schedule-check
```

MVP 只產生命令，不會自動建立 Windows scheduled task。

## CLI 用法

初始化：

```powershell
py -3 tokengoblin.py init
```

檢查環境：

```powershell
py -3 tokengoblin.py doctor
```

dry-run，不真的呼叫 Codex：

```powershell
py -3 tokengoblin.py dry-run --project orbit --tool codex --strategy quota_primer
```

立即執行 quota primer：

```powershell
py -3 tokengoblin.py run --project orbit --tool codex --strategy quota_primer
```

立即執行 warmup：

```powershell
py -3 tokengoblin.py run --project orbit --tool claude --strategy warmup_light
```

立即執行 context hygiene：

```powershell
py -3 tokengoblin.py run --project orbit --tool codex --strategy context_hygiene
```

檢查目前是否有排程該執行：

```powershell
py -3 tokengoblin.py schedule-check
```

顯示 skipped reason：

```powershell
py -3 tokengoblin.py schedule-check --verbose
```

查看今天報表：

```powershell
py -3 tokengoblin.py report --today
```

查看最近 7 天：

```powershell
py -3 tokengoblin.py report --last 7
```

依 project 過濾：

```powershell
py -3 tokengoblin.py report --project orbit
```

## Windows Task Scheduler 範例

請先確認路徑符合你的實際安裝位置。下面是格式範例：

```powershell
schtasks /Create /TN "TokenGoblin Schedule Check" /SC MINUTE /MO 5 /TR "\"C:\Path\To\Python\python.exe\" \"C:\Path\To\TokenGoblin\tokengoblin.py\" schedule-check" /F
```

也可以從 UI 的 Doctor / Task Scheduler 區塊複製目前環境產生的版本。

## 安全設計

TokenGoblin 的 MVP 預設非常保守：

- scheduled runs 不允許編輯檔案
- scheduled runs 不允許安裝 packages
- scheduled runs 不使用 dangerous sandbox bypass
- Codex scheduled runs 使用 `--sandbox read-only`
- UI 只允許執行預先定義的 strategy
- UI 不提供任意 shell command 欄位
- backend 預設只綁定 `127.0.0.1`
- 不儲存 API keys
- 不讀取或顯示 secrets
- 每次執行都會記錄 command、exit code、duration、stdout/stderr log path

## 資料與紀錄位置

設定檔：

```text
tokengoblin/config.json
```

SQLite database：

```text
tokengoblin/data/tokengoblin.sqlite
```

執行 log：

```text
tokengoblin/logs/
```

prompt templates：

```text
tokengoblin/prompts/
```

## 疑難排解

### `python` 沒反應或沒有版本

改用：

```powershell
py -3 --version
py -3 tokengoblin.py doctor
```

### Doctor 顯示 project path missing

修改：

```text
tokengoblin/config.json
```

把 `projects.orbit.path` 改成真實專案路徑。

### Doctor 顯示 Claude 或 Codex not found

確認 CLI 已安裝，並且可以在 PowerShell 裡執行：

```powershell
claude --version
codex --version
```

如果指令名稱不同，修改 `config.json` 裡對應 tool 的 `command`。

### schedule-check 沒有執行任何任務

可能原因：

- 現在不是排程設定的日期
- 現在不在設定時間後 10 分鐘內
- cooldown 還沒結束
- 今天已達 max runs
- global max runs 已達上限
- project path 不存在

使用 verbose 看原因：

```powershell
py -3 tokengoblin.py schedule-check --verbose
```

## 開發驗證

語法檢查：

```powershell
py -3 -m py_compile tokengoblin.py tokengoblin\tokengoblin.py
```

基本 smoke test：

```powershell
py -3 tokengoblin.py init
py -3 tokengoblin.py doctor
py -3 tokengoblin.py dry-run --project orbit --tool codex --strategy quota_primer
py -3 tokengoblin.py report --today
py -3 tokengoblin.py schedule-check --verbose
py -3 tokengoblin.py ui --port 8765 --open
```

## 專案結構

```text
.
├─ tokengoblin.py
├─ AGENTS.md
├─ README.md
├─ tasks.md
└─ tokengoblin/
   ├─ tokengoblin.py
   ├─ config.json
   ├─ prompts/
   └─ web/
      ├─ index.html
      ├─ app.js
      └─ style.css
```

## 授權

目前尚未指定 license。
