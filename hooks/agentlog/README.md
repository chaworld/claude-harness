# agentlog — Claude Code session 決策紀錄產生器

由 Stop、SessionEnd、SessionStart 三個 hook（或手動 CLI）呼叫的單檔 Python 3.12 腳本。
把每個 Claude Code session 的使用者原話、Agent 做了什麼、用了哪些工具、model 版本，
渲染成 Markdown：正本寫進所在 git repo 的 `agent-logs\<author>\`，副本覆蓋一份到
Obsidian vault 的 `Claude Memory\agent-logs\<project>\`。純腳本、不呼叫 LLM、預設不碰
git（`git_stage` 開了才會 `git add`，永遠不會 commit/push）。

狀態：**已通過 verifier 驗收，並於 2026-09-27 安裝進 `settings.json`（Stop、SessionEnd、
SessionStart 各一條 hook，見「1. 安裝」），正式運作中。**

## 1. 安裝（紅區，需使用者授權後才寫入 `C:\Users\USER\.claude\settings.json`）

2026-09-27 已依此安裝進 settings.json。

本目錄本身不會修改 `settings.json`。要啟用，把下列三個條目分別加進
`Stop`、`SessionEnd`、`SessionStart` 陣列（保留原本已有的其他條目，只是新增一筆）：

```json
"Stop": [
  { "（既有）claim-guard 條目保留": "" },
  { "（既有）notify-phone 條目保留": "" },
  {
    "hooks": [
      {
        "type": "command",
        "command": "C:\\Users\\USER\\AppData\\Local\\Programs\\Python\\Python312\\python.exe",
        "args": [
          "-X",
          "utf8",
          "C:\\Users\\USER\\.claude\\hooks\\agentlog\\agentlog.py",
          "--event",
          "stop"
        ],
        "timeout": 20,
        "statusMessage": "agent-logs 決策紀錄"
      }
    ]
  }
],
"SessionEnd": [
  {
    "hooks": [
      {
        "type": "command",
        "command": "C:\\Users\\USER\\AppData\\Local\\Programs\\Python\\Python312\\python.exe",
        "args": [
          "-X",
          "utf8",
          "C:\\Users\\USER\\.claude\\hooks\\agentlog\\agentlog.py",
          "--event",
          "session_end"
        ],
        "timeout": 20
      }
    ]
  }
],
"SessionStart": [
  { "（既有）橫幅條目保留": "" },
  {
    "matcher": "startup|resume|clear",
    "hooks": [
      {
        "type": "command",
        "command": "C:\\Users\\USER\\AppData\\Local\\Programs\\Python\\Python312\\python.exe",
        "args": [
          "-X",
          "utf8",
          "C:\\Users\\USER\\.claude\\hooks\\agentlog\\agentlog.py",
          "--event",
          "session_start"
        ],
        "timeout": 15,
        "statusMessage": "agent-logs 補掃"
      }
    ]
  }
]
```

command 與 args 分開寫（與既有 hook 相同的 exec 形式），不經 shell 解析，所以路徑直接用 JSON 跳脫的反斜線，Git Bash 與 PowerShell 都不受影響。標「既有」的物件只是示意既有
條目仍要保留原文，不要照抄那兩行本身。三條 hook 都是 `Stop`/`SessionEnd`/
`SessionStart`，**不掛在其他事件上**，且腳本本身永遠 `exit 0`，不會擋掉或拖慢原本的
hook 鏈。安裝前務必確認沒有其他 Claude Code session 正在跑（避免熱編輯期間半成品被
別的 session 讀到）。

裝上後第一次任一事件真正執行時，會在 `state_dir`（預設
`C:\Users\USER\AppData\Local\agentlog\state`）底下寫一個 `.installed` 標記（sweep 用它
判斷「補掃要不要回補這麼久以前的 transcript」）。這個目錄在安裝前不存在是正常的。

## 2. 設定鍵（`agentlog.json`，與腳本同目錄；可用 `--config` 或環境變數
`AGENTLOG_CONFIG` 換成別的檔案）

| 鍵 | 預設 | 說明 |
|---|---|---|
| `author` | `onedream` | 正本路徑 `agent-logs\<author>\` 的資料夾名 |
| `vault_copy_dir` | `D:\onedream\30-39 Resources\Claude Memory\agent-logs` | 副本根目錄，非空時必須是絕對路徑；設成空字串就完全不寫副本（任何路由情境都不寫，也不會改寫到別的目錄） |
| `vault_root` | `D:\onedream` | cwd 落在這底下時只記副本、project 固定為 `onedream-vault`；必須是絕對路徑 |
| `exclude_cwd_prefixes` | `[]` | cwd 命中任一前綴就整個事件不記（正本副本都不寫） |
| `assistant_max_chars` | `500` | Agent 回覆截斷字數（超過補「…（略 N 字）」，N 前後各一個半形空格，與工具彙總行「…另 N 次」同一格式） |
| `tool_arg_max_chars` | `120` | 工具參數摘要截斷字數 |
| `title_max_chars` | `40` | 主軸事項（標題）截斷字數；標題不論取自 ai-title 或第一句真人輸入，一律先遮罩、再清洗與截斷（檔名、frontmatter `title:`、H1 三處都用這個結果） |
| `mask_emails` | `true` | 是否把 email 遮成 `<email>` |
| `mask_private_ips` | `false` | 是否把私有網段 IP 遮成 `<redacted>` |
| `extra_redact_patterns` | `[]` | 額外的自訂正則（取代成 `<redacted>`） |
| `git_stage` | `false` | 開啟後每次寫完正本會 `git add` 該檔（不 commit） |
| `git_reminder` | `true` | SessionStart 是否印「有 N 個紀錄檔尚未 commit」提醒 |
| `sweep_days` | `7` | 補掃只看最近幾天內動過的 transcript |
| `stale_minutes` | `10` | sweep 判定「多久沒動算未收尾」的門檻 |
| `skip_env` | `AGENTLOG_SKIP` | 設成 `1` 時任何事件直接 exit 0 的環境變數名 |
| `utc_offset_hours` | `8` | 顯示時間用的固定 UTC 位移（不依賴 zoneinfo） |
| `state_dir` | `C:\Users\USER\AppData\Local\agentlog\state` | 狀態檔、`.lock`、`.installed`、`agentlog.log` 都放這裡；必須是絕對路徑，而且刻意放在任何 git repo 之外（理由見下方「state 與 log 的隱私規則」） |
| `projects_dir` | `C:\Users\USER\.claude\projects` | sweep 掃描的根目錄（只掃一層 `*\*.jsonl`）；必須是絕對路徑 |
| `max_tools_per_turn` | `15` | 每輪最多列幾筆工具，超過彙總成一行 |
| `max_trail_items` | `10` | 每輪「過程」最多列幾條 |
| `trail_item_max_chars` | `80` | 「過程」每條截斷字數 |
| `lock_timeout_seconds` | `5` | 全域鎖最多等幾秒 |
| `stale_lock_seconds` | `60` | 超過幾秒的鎖視為殘留並清除 |
| `skip_entrypoint_prefixes` | `["sdk"]` | assistant 行 `entrypoint` 命中任一前綴 → 整個 session 視為 headless、完全不記 |
| `public_repo_guard` | `true` | 公開 repo 防護（見 §3.5）：錨點在 git repo 內時，只有 origin「確認為私有」才寫正本；`false` 完全沿用舊行為、不做任何查詢 |
| `private_remote_allowlist` | `[]` | 字串清單；正規化後的 remote（`host/owner/repo`）以清單任一項為前綴（不分大小寫）就直接視為私有、不查網路。給公司自架 GitLab 這類主機用；空字串項目會被忽略 |
| `visibility_cache_hours` | `24` | API 明確回答（公開／私有）的結果快取多久；判定不了的結果不快取 |
| `visibility_timeout_seconds` | `3` | 查詢 GitHub／GitLab API 的逾時秒數 |

路徑型設定的安全規則（2026-09-26 第 3 輪修正 F3）：

- `vault_root`、`state_dir`、`projects_dir`，以及非空的 `vault_copy_dir`，任一是相對路徑
  （含空字串；只有 `vault_copy_dir` 可以是空字串）時，**整個事件放棄**：exit 0、一行
  `ERROR` 只輸出到 stderr（連 `state_dir` 都不可信，所以不寫 `agentlog.log`）、不建立或
  修改任何檔案，也不派生任何子行程。相對路徑一旦流進寫檔流程，會被解析到行程目前工作
  目錄，那可能是任何真實 repo。
- 寫入層（`guard_write_path()`）在正式環境也一律拒絕相對路徑，是上一條之外的第二道防線。
- 明確指定的設定檔（`--config` 或 `AGENTLOG_CONFIG`）不存在或內容壞掉時同樣整個事件
  放棄，絕不退回內建的正式路徑預設值；只有腳本旁的預設 `agentlog.json` 損毀時才改用
  內建預設值。

state 與 log 的隱私規則（2026-09-26 第 3 輪追加 G1–G4；目標是就算整個 `hooks` 被收進
git，也不會洩漏原文）：

- **state 不放在 `hooks\agentlog` 底下**：`C:\Users\USER\.claude` 是 git repo，它的
  `.gitignore` 先用 `/*` 全擋、再白名單放行 `!/hooks`，所以 `hooks\agentlog\state\` 會在
  使用者 `git add hooks` 時一起被收進版控。正式預設因此改成
  `C:\Users\USER\AppData\Local\agentlog\state`（`agentlog.log`、`.installed`、`.lock` 都
  跟著 `state_dir` 走）；這個位置往上找不到任何有效的 `.git`（用 R7 同一套判定，
  `C:\Users\USER` 本身不是 repo）。
- **state 只存遮罩後的內容**：使用者文字、Agent 文字、暫代結論、工具參數摘要、自動回顧、
  事件與指令文字、ai-title 在寫進 state 之前就先經過遮罩（需要截斷的欄位一律先遮罩再截），
  state 檔裡永遠沒有未遮罩的原值；渲染時會再遮一次，兩層各自獨立。
- **`agentlog.log` 不含內容**：log 只記 session_id、路徑、計數（例如壞行是這批的第幾行）與
  錯誤類型；連例外訊息都不記（訊息可能夾帶內容），頂層例外只記類型與出錯的檔名行號。
- **不產生 `__pycache__`**：`tests\run_all.py` 本身設 `sys.dont_write_bytecode`、子行程設
  `PYTHONDONTWRITEBYTECODE=1`，`tests\e2e_chcp950.ps1` 也對子行程設同一個環境變數；
  品質測試的 py_compile 把 bytecode 寫到暫存目錄。

## 3. 路由規則（2026-09-26 送驗前規格修正 R4/R5/R6）

### 3.1 路由錨點（R6）

路由（要不要寫正本、project 名稱、repo_root）一律用 **transcript 裡第一筆帶 `cwd`
欄位的行**當錨點；一旦這個 session 的狀態檔建立，錨點就固定下來，之後同一個
session 不論 hook 再收到什麼 `cwd`（例如使用者在 session 中途 `cd` 到別的專案），
都不會改變正本/副本要落在哪裡。只有 transcript 完全沒有任何 `cwd` 欄位時，才退回
這次事件呼叫端 stdin 提供的 `cwd`；stdin 也沒有的話，錨點就是「無」。

補掃（sweep）沒有 stdin，錨點只看 transcript 本身的第一筆 `cwd`；transcript 完全沒有
`cwd` 時錨點就是「無」，依 R9 只寫副本、project 為 `_no-repo`，**絕不拿 `projects_dir`
或任何其他目錄代替**（2026-09-26 第 3 輪修正 F5：正式設定下 `projects_dir` 位在
`C:\Users\USER\.claude` 這個 git repo 之內，退回它就會把正本寫進那個 repo）。

表頭「cwd：」這一行仍然顯示**最新**看到的 cwd（純資訊性欄位，會隨 session 進行更新），
與路由錨點是兩回事。

### 3.2 依錨點決定正本／副本／project（R5）

| 錨點情境 | 正本 | 副本 | project | repo_root |
|---|---|---|---|---|
| 錨點命中 `exclude_cwd_prefixes` | 不寫 | 不寫 | — | — |
| 錨點在 `vault_root` 底下 | 不寫 | 寫 | `onedream-vault` | `none` |
| 錨點在某個 git repo 內（`.git` 是目錄或檔案都算，含 worktree） | 只在確認私有時寫（見 §3.5；公開或判定不了就不寫） | 寫 | git root 的資料夾名 | git root 的完整路徑 |
| 錨點不在任何 git repo，且錨點本身等於使用者家目錄（`Path.home()`）或磁碟根目錄 | 不寫 | 寫 | `_no-repo` | `none` |
| 錨點不在任何 git repo，且不是家目錄/磁碟根目錄 | 不寫 | 寫 | 錨點的最末層資料夾名（例如 `D:\sample-app` → `sample-app`、`C:\Users\USER\Desktop` → `Desktop`） | `none` |
| 沒有錨點（transcript 與 stdin 都沒有 `cwd`），或錨點是相對路徑（R9） | 不寫 | 寫 | `_no-repo` | `none` |

`vault_copy_dir` 設成空字串時，上表所有「副本：寫」一律變成不寫（正本規則不變）。

R5 的理由：使用者要求副本一律標記專案來源；`D:\sample-app` 這類目錄實測不是 git
repo，若沿用舊規則會整批落成 `_no-repo`，看不出是哪個專案。

### 3.3 branch 顯示規則（R4）

Claude Code 在非 git 目錄一樣會把 `gitBranch` 寫成字面值 `"HEAD"`（實測 `C:\Users\USER`
與沒有 `.git` 的目錄皆如此），不能照字面顯示成分支名：

| 路由結果 | `gitBranch` 原始值 | 表頭顯示 |
|---|---|---|
| 不是 repo（含 vault/`_no-repo`/命名 project） | 任意值 | `無` |
| 是 repo | `HEAD` | `HEAD（detached）` |
| 是 repo | 其他（例如 `main`） | 照原值顯示 |
| 是 repo | 空字串 | `無` |

### 3.4 指令與獨立事件不是一輪（R1/R2/R3/B4）

- slash 指令（`/model`、`/effort`……，含配對到的 stdout）與其他不屬於任何真人輸入的
  獨立事件（`api_error`、自動續行、context 壓縮、informational）都不算一輪：各自渲染成
  獨立的 `#### HH:MM 指令` 或 `#### HH:MM 事件` 區塊，依處理順序插在前後兩輪之間，
  不計入表頭的「輪數」；區塊後面要不要接「Agent」區塊，依下面的 B4 規則。
- 事件區塊可帶 Agent 回覆（B4，2026-09-27）：assistant 文字與工具呼叫一律歸到時間軸上
  最近的那個區塊。所以任何獨立區塊（終端指令、終端輸出、slash 指令、API 錯誤等）之後、
  下一則真人輸入之前的 assistant 輸出，會渲染成緊接在該區塊之後的 `#### HH:MM Agent`
  區塊，結論、過程、工具的規則與一般輪相同；區塊之後沒有任何 assistant 輸出就不接
  （slash 指令多半是這種）。真人輸入之後到第一個獨立區塊之前的輸出仍歸該真人輪，完全
  沒有的話該輪顯示「（無回應）」。整份紀錄的區塊順序因此與 transcript 的時間順序一致；
  表頭「結局」取最後一個 Agent 區塊的結論（尾端沒有回覆的獨立區塊略過不算）。
- 表頭「輪數」只算真人輸入到下一則真人輸入之間的輪次（R3）。
- 一輪如果完全沒有 assistant 文字（不論有沒有工具呼叫），Agent 區塊一律顯示
  「（無回應）」；有中斷標記的話，「⏹ 使用者中斷」bullet 照樣附加在後面（R2）。
- 使用者在 Claude Code 用 `!` 前綴執行的終端指令（transcript 裡的 `<bash-input>` 行）也
  不是一輪（B1，2026-09-27）：渲染成獨立的 `#### HH:MM 終端指令` 區塊，第一行是
  `> $ 指令`；若緊接著的下一則 user 行是對應的 `<bash-stdout>`／`<bash-stderr>`，就把
  兩者合併、取前 200 字寫成第二行 `> → 輸出`（空輸出，包括 Claude Code 的
  `(Bash completed with no output)`，寫「（無輸出）」）。指令與輸出都先遮罩；不計入
  輪數；Claude 對這個指令或輸出的回覆依 B4 接在它後面。沒有前導 `<bash-input>` 的孤立
  輸出，記成一個 `終端輸出 → …` 事件區塊。
- 真人判定（B2，2026-09-27）：帶 `origin` 欄位的 user 行照 `origin.kind` 判定（只有
  `human` 是真人）。同一個 session 只要出現過任何帶 `origin` 的 user 行，之後所有沒有
  `origin` 的 user 行一律不是真人（它們是系統產生的指令、終端、中斷、caveat 等）；這個
  旗標記在 state 的 `seen_origin`，跨增量執行保留。在第一個帶 `origin` 的行出現之前
  （舊格式），啟發式判定也會排除去掉開頭空白後以 `<bash-input>`、`<bash-stdout>`、
  `<bash-stderr>`、`<command-name>`、`<local-command-stdout>`、`<local-command-caveat>`、
  `<task-notification>`、`<system-reminder>`、`[Request interrupted by user`、
  `Another Claude session sent a message` 開頭的內容。

### 3.5 公開 repo 防護

目的：`agent-logs\` 永遠不要出現在公開 repo 的工作目錄裡，避免被 `git add .` 推上公開 repo。
錨點在 git repo 內、原本會寫正本時，先判定這個 repo 的 origin 是不是「確認為私有」；只有私有才寫
正本，公開或判定不了一律只寫副本（`resolve_routing()` 仍是不碰網路的純函式，判定在
`_apply_routing()` 裡做）。判定順序（`judge_repo_visibility()`）：

1. `public_repo_guard` 為 `false` → 私有（原因 `guard-off`），完全不查詢。
2. remote 是空字串 → 判定不了（`no-remote`），不查網路。
3. 命中 `private_remote_allowlist` → 私有（`allowlist`），不查網路。
4. 主機是 `github.com` → `GET https://api.github.com/repos/<owner>/<repo>`；主機是 `gitlab.com` →
   `GET https://gitlab.com/api/v4/projects/<完整路徑，斜線編成 %2F>`（支援多層 group）；結尾 `.git` 去掉。
   其他主機 → 判定不了（`unsupported-host`），不查網路。
5. 先查快取，沒有有效條目才發請求（只用 `urllib.request`，未登入、帶 `User-Agent: agentlog`、逾時
   `visibility_timeout_seconds`）。HTTP 200 → 公開；404 → 私有；其他任何結果（403 限流、5xx、
   逾時、連線錯誤、例外）→ 判定不了（`lookup-failed`）。

不是「私有」時正本改成不寫，表頭多一行 `- 正本：略過（公開 repo｜沒有 remote｜不支援的主機｜查詢失敗）`；
正本有寫時不加任何新行，輸出格式與舊版完全相同。`state.is_repo` 仍代表「錨點在 git repo 內」，所以
branch 照常顯示真實分支名（§3.3）。`--dry-run` 若遇到這種情況，會在 stderr 印「乾跑路由」一行，
而且當正本被略過、`vault_copy_dir` 又是空字串（什麼都不寫）時，stdout 的訊息會說明是防護造成的。

快取：`<state_dir>\visibility_cache.json`，以小寫的正規化 remote 為鍵，只存 API 明確回答的結果
（`verdict` 與 `checked_at`），有效期 `visibility_cache_hours`；讀不到或損毀一律當成沒有快取。寫入
經過 `guard_write_path()` 並以暫存檔＋`os.replace` 原子化；`--dry-run` 可以讀快取、查網路，但絕不寫快取。

每個 session 只判定一次：結果（`visibility_verdict`／`visibility_reason`）存進 state，同一個
session 之後的事件直接沿用，不再查快取或網路；升級前建立、state 裡沒有判定的 session 在下一個事件補算。
環境變數 `AGENTLOG_NO_NETWORK` 有值時網路函式 `_http_status()` 不建立任何連線、一律當成查詢失敗
（`tests\run_all.py` 與 `tests\e2e_chcp950.ps1` 都會設定，整套測試不連網）。

## 4. CLI 用法

```
python -X utf8 agentlog.py --event stop|session_end|session_start|sweep [選項]

選項：
  --dry-run              只把渲染結果印到 stdout。四種事件都零寫入：不建立也不修改任何
                          檔案或目錄（state、agentlog.log、.lock、.installed 都不會出現），
                          不派生任何子行程；診斷訊息只輸出到 stderr
  --stdin-file <path>     用檔案代替 stdin（測試用；省略時讀真正的 stdin）
  --config <path>         換一份設定檔（也可用環境變數 AGENTLOG_CONFIG）；指定的檔案
                          不存在或壞掉時整個事件放棄，不會退回內建預設值
  --transcript <path>     手動渲染模式：不經 hook stdin，需搭配下面兩個參數
  --cwd <path>            手動渲染模式的 cwd（必須是絕對路徑；相對路徑依 R9 視同沒有 cwd）
  --session-id <id>       手動渲染模式的 session id
  --no-detach             session_start 事件時，sweep 在前景跑（測試用）；
                          直接呼叫 --event sweep 時這個旗標不影響行為（本來就是前景跑）
  --since YYYY-MM-DD      手動回補：sweep 忽略 .installed 門檻，改用這個日期當下限
```

`--dry-run` 搭配 `session_start` 時：不寫 `.installed`、略過 git 提醒（`git status`
本身就是子行程）、也不派生分離的 sweep 子行程，而是在前景以乾跑模式跑一次 sweep，
把每個會被補掃的 session 預覽印到 stdout（不論有沒有 `--no-detach`）。還沒有
`.installed` 標記又沒給 `--since` 時，乾跑只在 stderr 說明「正式執行時只會建立標記」。

範例：

```bash
# 乾跑預覽（不寫任何檔案、不建任何目錄、不派生子行程）
python -X utf8 agentlog.py --transcript "C:\...\<session>.jsonl" --cwd "D:\some-repo" \
    --session-id <session-id> --dry-run

# 手動回補 7 天前到現在都沒建過紀錄的 session
python -X utf8 agentlog.py --event sweep --no-detach --since 2026-09-01
```

## 5. 還原步驟

1. 從 `settings.json` 移除上面三條 hook（保留同陣列裡其他既有條目）。
2. 刪除 `C:\Users\USER\.claude\hooks\agentlog\` 整個目錄，以及 state 所在的
   `C:\Users\USER\AppData\Local\agentlog\` 整個目錄（`state\*.json`、`.installed`、
   `agentlog.log` 都在裡面）。
3. **副本目錄保留**：`D:\onedream\30-39 Resources\Claude Memory\agent-logs\` 底下已經
   產生的紀錄檔不受影響（那是既有的知識/紀錄，不隨程式移除而消失）；各 repo 裡的
   `agent-logs\<author>\` 正本同理保留，需要的話自行決定要不要留在版本控制裡。
4. 若之前有把 `.installed`／`state\*.json` 之類的狀態檔納入備份，一併清除即可，不影響
   已產生的 Markdown 紀錄。（2026-09-26 第 3 輪之前的版本把 state 放在
   `C:\Users\USER\.claude\hooks\agentlog\state\`；那個版本從未安裝過，正常情況下不會有殘留。）

## 6. 已知限制

- **transcript 是 Claude Code 內部格式，官方明言可能跨版本變動**；升版後請重跑
  `tests\run_all.py`，若欄位改名或行為改變，`tests\fixtures\` 底下的真實夾具與
  `tests\fixtures\golden\` 的預期輸出都需要一併更新。
- 「同日同題合併」純粹以「日期＋清洗後標題字串完全相同」判定，不做任何語意相似度
  比對；兩個實際上同主題但標題算出來不同的 session 不會自動合併成同一份文件。
- `remote:` 欄位的 origin URL 解析：任何 scheme 的 URL 帳密（`scheme://帳號:權杖@`）都會
  拿掉，但只有 `https://`／`http://` 會去掉協定前綴、`git@host:` 會轉成 `host/`，其他
  scheme（例如 `ssh://`）保留原樣；只嘗試一層 worktree gitdir 轉址，非典型設定可能讀不到，
  會落成空字串。
- `--dry-run` 一律把目標文件當成全新文件預覽（不會讀取、合併既有檔案內容），純粹
  是「這個 session 自己會被渲染成什麼樣子」的預覽，不代表同日同題合併後的最終樣貌；
  `session_start` 乾跑也不會顯示 git 提醒（那需要派生 `git` 子行程）。
- 標題遮罩後的佔位字（`<redacted>`、`<email>` 等）進標題時，`<`、`>` 會被檔名清洗拿掉，
  所以含密鑰的首句會得到像 `redacted 幫我看一下…` 這樣的標題；這是刻意的（寧可標題難看，
  也不讓密鑰進檔名）。
- 筆記或 state 檔被別的程式（Obsidian、搜尋索引、防毒軟體）短暫占用時，會重試 4 次、共等
  0.75 秒。仍失敗就放棄這個檔並刪掉暫存檔（暫存檔本身也被占用時才會留下）；正本先寫、
  副本後寫，所以副本失敗時正本可能已經是新的，下次會再寫一次。
  - 補掃：記一行 `WARNING` 後略過那個 session，繼續處理其他 session，下次補掃再補。
  - Stop／SessionEnd：放棄這次事件，log 會有一筆 `ERROR`「未預期例外：PermissionError」，
    對話內容由之後的事件或補掃補上；但 SessionEnd 才知道的結束原因補不回來。最後回覆有推播
    標記時，結局照標記顯示；沒有的話，超過 `stale_minutes` 後補掃會標成「未收尾」。
  - 標題改名時舊標題的檔刪不掉，或重試前標題剛好又變了：舊標題的檔會留著，同一個 session
    可能出現在兩份筆記，需要手動刪除舊的那份。
  - 正本存在但讀不到時一樣放棄，不會改用副本或當成新文件重建（副本可能比較舊，那會蓋掉
    同一份文件裡別的 session）。
- 全域鎖的殘留清除不是原子操作：行程當掉留下超過 `stale_lock_seconds` 的舊鎖，又剛好有兩個
  行程在同一瞬間清除它時，兩個都可能拿到鎖。
- 補掃（sweep）只掃 `projects_dir` 底下一層的 `*\*.jsonl`，不進子目錄（子 agent
  transcript、`tool-results\` 都刻意不掃）。
- 私有 IP、通用金鑰等遮罩規則只涵蓋計畫書 §3.5 列出的已知樣式；沒列進去的祕密格式
  不會被自動遮罩，推 git 前使用者仍需自行掃一眼（`mask_private_ips` 預設關閉）。
- headless（`entrypoint` 以 `sdk` 開頭）偵測是在**第一次**看到該 session 時才生效；
  一個 session 若一開始不是 headless、事後才變成 headless（理論上不會發生於目前的
  Claude Code 行為），不會回頭刪掉已經寫好的紀錄。
- R5 的 `_no-repo` 判定會呼叫 `Path.home()`；在不同機器／不同帳號執行，同一份
  transcript 的路由結果可能不同（例如取樣時的 `C:\Users\USER` 換一台機器就不再是
  家目錄，會改成用資料夾名 `USER` 當 project）。這是刻意的設計（照使用者的家目錄
  判定，不是寫死字串），但代表跨機器重跑測試前，`tests\fixtures\golden\` 的預期輸出
  可能要重新產生。
- 真實夾具（`tests\fixtures\f1~f5_*.jsonl`）裡每一行都還留著取樣機器當時的真實
  `cwd`，其中 `D:\onedream` 在這台機器上就是 git repo（`.git\HEAD` 存在）。R6 上路後，
  任何要動用這些夾具跑非 `--dry-run` 事件的測試，都必須先用 `tests\_helpers.py` 的
  `copy_fixture_with_cwd_override()` 把 `cwd` 覆寫成測試沙盒路徑，絕不能直接用
  `copy_fixture()`（那支只複製檔案、不會覆寫 `cwd`），否則會把正本寫進夾具原本機器
  上的真實目錄。跑測試時另外還有 R8 的 `AGENTLOG_SANDBOX` 寫入層兜底（見「7. 測試」）。
- **`C:\Users\USER\.claude` 本身就是 git repo**（有 `.git\HEAD`，是使用者自己的
  harness 版本控制）。這代表任何在 `.claude` 底下（含 `.claude\hooks\agentlog\` 自己）
  啟動、cwd 落在 `.claude` 或其子目錄的 Claude Code session，正本會寫在
  `C:\Users\USER\.claude\agent-logs\onedream\`——這是設計行為（cwd 在 git repo 內
  本來就該寫正本），不是 bug；但有公開 repo 防護（§3.5）之後，沒有 origin 的 repo（`.claude`
  目前就是）判定不了，一樣只寫副本。開發/測試本工具時要特別小心：手動下指令或補測試時，
  絕對不能讓 `cwd`／stdin 意外留空、也不能讓相對路徑（例如 `Path(".")`）流進
  `resolve_routing`，否則行程若剛好在 `.claude` 底下執行，就會把測試產物寫進這個
  真實 repo（2026-09-26 的第 2 次隔離事故就是這樣發生的；根因與修法見 R7–R9）。
- `find_git_root()` 只認「有效」的 `.git` 標記（R7）：`.git` 是資料夾時要有 `HEAD`
  檔，是檔案時內容要以 `gitdir:` 開頭。實測 `D:\sample-app\.git` 只有一個空的
  `info` 子資料夾、沒有 `HEAD`，git 本身也不認得它，agentlog 因此把它判成非 repo
  （依 R5 落成 `project: sample-app`、只寫副本）。
- 公開 repo 防護（§3.5）的判定在一個 session 內固定不變：中途把 repo 改公開或私有，要下一個
  session 才會反映。升級前（或判定改變前）已經寫進 repo 的正本**不會被刪除**，只記一行 `WARNING`
  （含檔案路徑與 session id），要不要處理由使用者決定。
- 「判定不了」的結果不快取，所以斷線時每個新 session 最多多等一次逾時（預設 3 秒，發生在
  持鎖期間）；那個 session 的正本會被略過，只寫副本。
- GitLab 的 `internal` 可見度，未登入查詢會回 404，所以被當成私有、會寫正本；內部 repo 若不希望
  出現在工作目錄，需自行留意。其他私有判定同理：404 也可能是 repo 已改名、被刪除或網址打錯。
- session_id 只接受 `^[0-9A-Za-z][0-9A-Za-z_-]{7,63}$`（涵蓋 UUID；H2）。stdin、
  `--session-id` 與 sweep 看到的 transcript 檔名都會檢查；不合格式的整個事件略過（sweep
  只略過那一份 transcript），記一行 `ERROR`（只記長度，不記原值），exit 0，除了
  `agentlog.log` 之外不產生任何檔案。
- transcript、state 檔、stdin 裡的非物件 JSON 值（例如 `[1]`、`"x"`、`123`）比照壞行
  處理（H1）：記一行 `WARNING`（只記行號與錯誤類型）、略過那一行，其餘照常處理。

### 長日誌自動包成程式碼區塊（2026-12-24）

使用者貼上的文字裡，連續 80 行以上沒有空行、而且六成以上不是清單或表格的段落，輸出時會在
前後各加一行程式碼區塊標記（`_fence_long_logs()`），原有的行不改。原因：上千行連成一段會讓
Obsidian 解析一篇就卡住好幾分鐘，後面的筆記全部排隊。已經在程式碼區塊裡的內容不會重複包。
訊息裡有縮排、清單或引言裡的程式碼區塊、單獨的 `\r`（進度列輸出）、沒關閉的程式碼區塊、
HTML 標籤與程式碼區塊之間沒有空行、或有 `<pre>`、`<script>` 這類標籤時，整則不包，避免插錯位置弄亂後面的內容。

## 7. 測試

```
python -X utf8 C:\Users\USER\.claude\hooks\agentlog\tests\run_all.py
```

跑 `unittest discover`，把完整輸出（含每個測試名稱與結果）寫進
`tests\logs\YYYYMMDD-HHMMSS.log`，exit code 與測試結果一致；另外 log 尾端有一行「清理
檢查」，列出沙箱根目錄是否已刪除、tearDown 後仍殘留的 `agentlog-test-*` 沙盒數、本次
在真實 `%TEMP%` 新增的 `agentlog-test-*` 數、本次在專案目錄新增的 `__pycache__` 數，
四項任一不合格時 exit code 也會是非 0（2026-09-26 第 3 輪修正 F6、G4）。夾具（`tests\fixtures\`）
取樣自本機真實 transcript，`tool_result` 內容已一律換成 `"<trimmed>"`；golden 檔
（`tests\fixtures\golden\`）是取樣後人工逐段核對過、確認沒有 peer 回報或 tool_result
混進使用者段落的預期輸出。中文編碼（chcp 950）端到端測試另見 `tests\e2e_chcp950.ps1`
（`pwsh -NoProfile -File`；沙箱清理與主控台字碼頁還原都在 `finally` 裡，中途丟例外也會
執行；結果寫進 `tests\logs\chcp950-*.log`）。

log handler 的生命週期（F6）：`main()` 每次結束（含例外路徑）都會關閉並移除自己掛上的
handler（名稱以 `agentlog-` 開頭，別人掛在同一個 logger 上的 handler 不動）；測試的
`cleanup_sandbox()` 另外會先收掉還指向該沙盒的 handler 再刪目錄，刪不乾淨就讓測試報錯，
不再默默留下殘留目錄。

### 7.1 AGENTLOG_SANDBOX（R8，2026-09-26 第 2 次隔離修正）

`run_all.py` 每次執行都會在 `%TEMP%` 底下建一個這次測試專用的沙箱根目錄，設定
環境變數 `AGENTLOG_SANDBOX` 指向它，並把 `TEMP`／`TMP` 也改指到同一個目錄（讓
`tests\_helpers.py` 的 `make_sandbox()`——底層用 `tempfile.mkdtemp()`——自動把每個
測試自己的沙盒建在裡面）；測試結束（不論成功失敗）一律清掉整個沙箱根目錄。
`tests\e2e_chcp950.ps1` 對它自己起的 Python 子行程做一樣的事。

`AGENTLOG_SANDBOX` 是 agentlog.py 寫入層最後一道防線（`guard_write_path()`，
agentlog.py 裡「寫入層沙箱」那一段）：只要這個環境變數存在，任何寫檔、建目錄、
`os.replace`、改名、刪除，動手前都會先確認目標路徑（`.resolve()` 之後）落在這個
目錄之內，不是就記一行 `ERROR` 然後安靜放棄（流程照樣 `exit 0`）。這一層與「每個
測試自己記得覆寫 cwd」（例如 `copy_fixture_with_cwd_override()`）是兩道獨立的防線：
就算某個路由判斷再出現我們沒想到的錯誤，這一層還是會擋下實際寫檔，不會重演
2026-09-26 那兩次把測試產物寫進真實 repo 的事故。正式環境（真正的 hook 呼叫）不會
設定這個環境變數，沙箱比對在生產環境是 no-op；但同一個 `guard_write_path()` 對「相對
路徑」的拒絕（F3）不看這個環境變數，正式環境一樣生效。
