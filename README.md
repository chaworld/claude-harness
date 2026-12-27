# Claude Code Harness(可分享版)

讓 Claude Code 做完會自己驗收、不亂改受保護的檔案、注意不外洩金鑰的一套規則、hooks、子代理和 skills。

A personal Claude Code harness: rules, hooks, subagents and skills that make the agent verify its own work, stay out of protected files and guard secrets.

個人 Claude Code 工作契約、流程規則,以及把規則落地成 loop 的 hooks 與腳本快照。
不含 `settings.json` 全文、憑證、對話紀錄、踩坑紀錄的條目,以及取自真實對話的測試夾具。
`hooks/agentlog/README.md` 提到的 `tests/fixtures/` 就是這類夾具,沒有收錄,用到它們的端對端測試在本 repo 無法直接執行。

| 路徑 | 內容 |
|---|---|
| `CLAUDE.md` | 全域工作契約(常駐規則) |
| `harness/` | 派工、判斷、模板、演進、交接等流程細則;`hook-map.md` 是 hooks 掛載總表。`41-lessons*.md` 只保留格式說明,條目不公開(內容涉及個人、合作專案與第三方資訊),其他檔案引用的 L 編號在這裡查不到原文 |
| `agents/` | 子代理定義(implementer、verifier、scout、code-test、codex) |
| `agent-templates/` | codex 派工模板 |
| `hooks/` | 所有已掛載的 hooks 與對應測試 |
| `settings.hooks.json` | 從 `settings.json` 抽出的 hooks 掛載設定 |
| `scripts/` | hook-map 產生器、品質閘門、踩坑紀錄檢查與蒸餾、每週健檢與 loop 遙測、守衛規則稽核、沙盒驗過才套用的 `apply_staged.py` |
| `scripts/harness/`、`AGENTS.md` | hx 確定性驗證工具(純標準庫):靜態與契約檢查、測試輸出壓縮成 `path:line`、符號索引;`AGENTS.md` 是排查協定 |
| `docs/designs/` | 設計文件(目前收錄守衛規則循環) |
| `skills/` | harness 直接引用的自製 skills:design-review、web-research、obsidian-memory、obsidian-curator |

## Loop 關鍵節點

| 節點 | 檔案 |
|---|---|
| 做完才停(Stop 閘門) | `hooks/done_gate.py` |
| 紅區保護 | `hooks/harness_guard.py` |
| 子代理模型限制 | `hooks/agent_model_guard.py` |
| 驗收者唯讀 | `hooks/verifier-write-guard.ps1`、`hooks/code-test-write-guard.ps1` |
| 踩坑回饋迴路 | `hooks/pitfall_guard.py`、`hooks/repeat_mistake_hook.py`、`hooks/lessons_inject_hook.py`、`hooks/lessons-id-hook.ps1` |
| 記憶召回與進度檔 | `hooks/memory/` |
| 決策紀錄 | `hooks/agentlog/` |
| 推播 | `hooks/notify-phone.ps1`(憑證走環境變數 `DISCORD_WEBHOOK_URL`) |
| 機密防護、字元完整性 | `hooks/secret_guard.py`、`hooks/char_integrity_hook.py` |
| 守衛觸發統計與規則依據重測 | `scripts/health/rule_audit.py`、`scripts/health/rules.json` |
| 沙盒驗過才套用到主機 | `scripts/apply_staged.py` |

內網 IP、密碼與主機指紋已替換成佔位字,測試資料裡的真實專案名稱換成假名。本 repo 由 `C:\Users\USER\.claude` 白名單匯出,不是原始工作 repo,路徑寫死成原機器的位置。
