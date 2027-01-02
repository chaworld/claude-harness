# Claude Code Harness(可分享版)

讓 Claude Code 做完會自己驗收、不亂改受保護的檔案、注意不外洩金鑰的一套規則、hooks、子代理和 skills。

A personal Claude Code harness: rules, hooks, subagents and skills that make the agent verify its own work, stay out of protected files and guard secrets.

個人 Claude Code 工作契約、流程規則,以及把規則落地成 loop 的 hooks 與腳本快照。
不含 `settings.json` 全文、憑證、對話紀錄、踩坑紀錄的原文(另有重寫過的精選),以及取自真實對話的測試夾具。
`hooks/agentlog/README.md` 提到的 `tests/fixtures/` 就是這類夾具,沒有收錄,用到它們的端對端測試在本 repo 無法直接執行;`hooks/bgtask/tests/`、`hooks/tests/test_pitfall_guard.py`、`scripts/health/tests/` 也有少數測試因為缺夾具、踩坑條目或排程內容而失敗。

| 路徑 | 內容 |
|---|---|
| `CLAUDE.md` | 全域工作契約(常駐規則) |
| `harness/` | 派工、判斷、模板、演進、交接等流程細則;`hook-map.md` 是 hooks 掛載總表。`41-lessons*.md` 只保留格式說明,條目不公開(內容涉及個人、合作專案與第三方資訊),其他檔案引用的 L 編號在這裡查不到原文。通用的教訓重寫在 `docs/lessons-highlights.md` |
| `agents/` | 子代理定義(implementer、verifier、scout、code-test、codex、agy),以及把小型實作交給自己架的模型的 `local-model` |
| `hooks/` | 所有已掛載的 hooks 與對應測試。`lessons_inject_hook.py` 已停止掛載,檔案留作參考 |
| `settings.hooks.json` | 從 `settings.json` 抽出的 hooks 掛載設定 |
| `scripts/` | hook-map 產生器、品質閘門、踩坑紀錄檢查與蒸餾、每週健檢與 loop 遙測、守衛規則稽核、規則文字檢查、每月檢查、沙盒驗過才套用的 `apply_staged.py` |
| `scripts/health/` | 健檢用的統計:跨對話重犯的指令錯誤、從對話紀錄找違反規則的地方、`retro.py` 判定一次改動有沒有效(卡片格式見 `docs/retro/範本-改動卡.md`) |
| `scripts/layout/` | 網頁、簡報、Word、PDF 的版面檢查:先量破版、重疊、字級與對比,再請另一個模型看截圖。簡報轉檔要用的 `paper-slides` skill 沒有收錄 |
| `scripts/harness/`、`AGENTS.md` | hx 確定性驗證工具(純標準庫):靜態與契約檢查、測試輸出壓縮成 `path:line`、符號索引、`prove.py` 確認新測試在舊程式上真的會失敗;`AGENTS.md` 是排查協定 |
| `scripts/local-model/` | `local-model` 子代理用的腳本與 opencode 設定。端點、模型名稱與金鑰由環境變數 `LOCAL_LLM_BASE_URL`、`LOCAL_LLM_MODEL`、`LOCAL_LLM_API_KEY` 提供 |
| `docs/lessons-highlights.md` | 踩坑精選:換個專案也適用的教訓 |
| `docs/designs/` | 設計文件(目前收錄守衛規則循環) |
| `skills/` | harness 直接引用的自製 skills:design-review、web-research、obsidian-memory、obsidian-curator,一次派出大量子代理的 swarm,把看不懂的回覆改寫成白話的 wtf。另外收錄幾個可以單獨使用的:llm-eval(評測自己部署的模型)、doc-distiller(把文件做成 skill)、gpu-host-debug(GPU 主機部署與除錯)、four-dims(開工前從四個面向檢視需求)、codex-draw(用 Codex 畫圖) |
| `output-styles/` | 回覆風格 table-first:優先用表格與標題呈現 |
| `mods/choice-ui/` | 需要使用者做決定時改跳原生選單的 mod,安裝方式見裡面的 README |
| `statusline.py`、`statusline.sh` | 狀態列,含 5 小時與 7 天額度 |

## Loop 關鍵節點

| 節點 | 檔案 |
|---|---|
| 動工前先出計畫卡 | `hooks/plan_card_hook.py` |
| 做完才停(Stop 閘門) | `hooks/done_gate.py`、`hooks/stop_judge.py` |
| 版面沒檢查不能交件 | `hooks/layout_gate.py` |
| 紅區保護 | `hooks/harness_guard.py` |
| 子代理模型限制 | `hooks/agent_model_guard.py` |
| 驗收者唯讀 | `hooks/verifier_write_guard.py`、`hooks/code_test_write_guard.py` |
| 踩坑回饋迴路 | `hooks/pitfall_guard.py`、`hooks/repeat_mistake_hook.py`、`hooks/lessons-id-hook.ps1` |
| 記憶召回與進度檔 | `hooks/memory/` |
| 決策紀錄 | `hooks/agentlog/` |
| 推播 | `hooks/notify-phone.ps1`(憑證走環境變數 `DISCORD_WEBHOOK_URL`) |
| agent-logs 不進公開 repo | `hooks/agentlog_repo_guard.py` |
| 機密防護、字元完整性 | `hooks/secret_guard.py`、`hooks/char_integrity_hook.py` |
| 守衛觸發統計與規則依據重測 | `scripts/health/rule_audit.py`、`scripts/health/rules.json` |
| 沙盒驗過才套用到主機 | `scripts/apply_staged.py` |

內網 IP、密碼與主機指紋已替換成佔位字,測試資料裡的真實專案名稱換成假名。本 repo 由 `C:\Users\USER\.claude` 白名單匯出,不是原始工作 repo,路徑寫死成原機器的位置。
