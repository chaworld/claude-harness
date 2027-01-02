# AGENTS.md — 排查協定(Deterministic Verification Harness)

> 適用:所有在本機工作的 agent(主對話、subagent、Codex)。全域規則見 `CLAUDE.md` 第 4 條;本檔是細則。
> 工具:`C:\Users\USER\.claude\scripts\harness\hx.py`(純標準庫,單一行程,有快取)。Windows 捷徑 `scripts\harness\hx.cmd`。

## 1. 唯一合法的初始排查入口

排查任何 Build / Type / Runtime / Test 錯誤時,**第一個動作必須是 hx**:

| 情境 | 指令 | 預算 |
|---|---|---|
| 改完檔、要確認沒壞 | `hx fast` | < 500ms,成功 1 行 |
| 跑測試 | `hx test [-k 名稱]` | 失敗 ≤15 行 |
| 任意指令(建置、執行、別的測試框架) | `hx run -- <指令 ...>` | 失敗 ≤15 行 |
| 新增或改了測試,要證明它測得到這次修改(commit 前跑) | `hx prove -- <測試指令>` | ≤15 行 |
| 宣告完成前 | `hx full`(不讀快取,含執行期環境檢查) | 失敗 ≤15 行 |
| 別的專案 | 任一指令前加 `--root <專案路徑>` | 同上 |

〔硬〕**執行 hx 之前,不准對 codebase 做 Grep / Glob / find / 整檔 Read。** 先跑 hx,再依它給的 `path:line` 讀切片。

## 2. 讀輸出的方式(零盲搜)

失敗輸出格式固定:

```
FAIL fast 312ms 2E 1W
E hooks/x.py:42 PY-UNDEF undefined name 'lenght'
  42| return lenght(items)
W .claude/quality.json:9 QUALITY-WHEN 'x': when 'a/*' matches nothing
+3 more -> .harness/last.json
```

- 每筆都有 `path:line`;前 3 筆附一行程式碼切片。
- 需要更多上下文:`hx slice hooks/x.py:42 -n 3`(最多 ±7 行),不要整檔 Read。
- 找符號定義:`hx where <名稱>`(Python def/class、PowerShell function、Markdown 標題),不要 Grep。
- 還有更多筆:`hx show 6`(從第 6 筆起,每次 ≤15 行)。
- `test`/`run` 的完整原始 log 在 `.harness/runs/NN.log`;只有壓縮行不足以判斷時才用 offset/limit 讀那個 log 的對應段落。

只有 hx 輸出確實無法定位(沒有 `path:line`、或錯誤不在 hx 的檢查範圍)時,才退回 Grep 定位、offset/limit 讀段落,並在回覆說明 hx 為何不夠用(這是 hx 的缺口,要回報)。

## 3. fast 攔截的錯誤類別(左移的執行期錯誤)

| 代號 | 攔截什麼 |
|---|---|
| PY-SYNTAX / PS1-STRUCT / JSON-SYNTAX | 語法錯(PowerShell 為結構檢查;pwsh 完整解析在 `full` 與 test tier) |
| PY-UNDEF | 未定義名稱(執行期 NameError) |
| PY-IMPORT / PY-IMPORT-NAME / PY-DEP | 匯入不到的模組、模組裡不存在的名稱、未安裝的第三方套件 |
| PY-CYCLE | 循環匯入 |
| PY-ARITY | 呼叫專案內函式的參數個數/關鍵字錯誤(執行期 TypeError) |
| HOOK-SCHEMA / HOOK-SCRIPT / HOOK-INTERP | settings.json hook 掛載格式、腳本或直譯器不存在 |
| HOOK-CONTRACT | hook 輸出的 hookEventName / permissionDecision 與掛載事件不符 |
| QUALITY-REF / QUALITY-WHEN | 品質契約引用不存在的腳本、when 樣式失效 |
| ENV-UNDECLARED / ENV-MISSING | 讀了未登錄的環境變數(契約 `scripts/harness/contracts/env.json`)、必填變數未設定(`full`) |
| PORT-UNDECLARED / PORT-CONFLICT | 未登錄的埠(`contracts/ports.json`)、同一 launch.json 兩個服務搶同一埠 |
| EOL-MIXED | 同一檔混用 CRLF 與 LF |
| HOOKMAP-DRIFT / RESIDUE-* | hook 對照表過期、殘留檔、失效引用、未掛載的 hook、未納入品質契約的測試 |

## 4. 維護規則

- 新增環境變數或埠 → 先登錄到 `scripts/harness/contracts/*.json`(或跑 `hx init-contracts` 再人工檢查 source/owner)。
- 既有問題暫時不修 → `hx baseline` 記為基線(只回報新增),不要關掉檢查。
- hx 本身壞掉會印 `HXERR <檔:行> ...`(結束碼 2),詳情在 `.harness/hx.log`。
- 改 `scripts/harness/` 後跑 `hx test -k hx`(自我測試會植入每一類缺陷確認都攔得到)。
