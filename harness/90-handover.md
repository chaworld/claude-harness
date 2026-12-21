# 90 — 給未來 Session 的交接信(Fable 5 → Sonnet/Opus/Haiku,2026-07-04)

STATUS: final
這封信有兩個讀者:接手的模型(先讀 §1、§6)與使用者(§2–§5 是寫給你的)。
本 harness 的其餘檔案:規則在 `10/20/30/40`,由來在 `00`,教訓在 `41`。

## 1. 給接手模型:30 秒上手

1. `C:\Users\USER\.claude\CLAUDE.md` 是路由中心,規則 11 條(harness 內稱「鐵律 N」),照做。
2. 多步驟任務 → 先讀 `harness\10-dispatch.md`;派工用 `harness\30-templates.md` 的模板**逐字**貼進 Agent prompt。
3. 完成的定義照 CLAUDE.md 規則 3 分兩種:命中派驗條件的改動,要 verifier 回報 `VERDICT: PASS(n/n)`(20-judgment 表二);其餘改動,要在回覆裡寫出自己跑了什麼、結果如何。
4. 卡住兩次就停(20-judgment 表一),不要當英雄;問人有標準格式(表三)。

## 2. 三件使用者沒問、但最關鍵的事

**建議紀律**:寫程式 → 到 `D:\python_code\<專案>` 或 `D:\deeplearn` 開;弄 vault → 到 `D:\onedream` 開;雜務才在 home。**新專案 SOP**:第一次在新資料夾開 session 後,若希望它共享全域記憶,執行:
```powershell
New-Item -ItemType Junction -Path "C:\Users\USER\.claude\projects\<專案目錄名>\memory" -Target "D:\onedream\30-39 Resources\Claude Memory"
```
(專案目錄名 = 路徑改連字號,如 `D--python-code-photo-sel`。)

§2 的敘事部分(2.1 起因、2.2 配額、2.3 規則漂移)已封存 → `C:\Users\USER\.claude\docs\archive\2026-11-16-90-handover-還原史.md`

## 3. 退化預測(弱模型長期運作下,這套制度最可能怎麼腐化)

| 退化模式 | 偵測信號 | 預防/處置 |
|---|---|---|
| 規則漂移:為過關而放寬門檻 | 41-lessons 連續 14 天無新條目但任務失敗仍常見;規則檔 mtime 變了但你沒批准過 | guard hook;黃區提案必附證據;audit 檢查 mtime |
| 驗收退化:verifier 變橡皮圖章 | VERDICT 永遠 PASS(n/n) 且證據欄越來越短;或 BLOCKED/UNVERIFIABLE 佔比暴增(把「不好驗」當出口) | 抽查:自己跑一次 verifier 的指令,BLOCKED 項的探測指令也親自跑一次;verifier 與 code-test 定義檔屬紅區不可改 |
| 路由斷鏈:檔案搬家後 CLAUDE.md 指向空路徑 | 模型說「找不到 harness 檔」;audit 的 Test-Path 失敗 | 死鏈修正是綠區,任何模型可修;audit 必檢 |
| 技能再膨脹:新 plugin/skill 疊回去 | skills 目錄 >30 個;開場又慢又雜 | 「一進一出」:裝新的先說停哪個舊的;firecrawl CLI 更新會**復活全部 31 個 junction**(偵測:firecrawl* 數量 >6;處置:刪掉多出來的 junction,只留 6 個本機獨有的 deep-research/knowledge-base/knowledge-ingest/research-papers/website-design-clone/workflows,其餘由 plugin `firecrawl` 提供;2026-11-25 起) |
| lessons 變垃圾場 | 41 超過 300 行沒人蒸餾 | 週一 07:03 排程會出蒸餾提案(已裝);你只要批 |
| 雙重指令系統:superpowers 被重新啟用 | 開場出現 `<EXTREMELY_IMPORTANT>` 注入塊 | 它與 harness 的觸發哲學衝突(41-lessons L2);若真要用,先刪 5 個本地副本 skills 再啟用,並在 CLAUDE.md 鐵律 7 加註優先序 |
| settings 被工具悄悄回寫 | model/effort/hooks 與 §6 快照不符 | audit 對照 §6;改 settings 先 .bak |

## 4. 使用者每月 5 分鐘 audit(建議每月 1 號,或叫任何 session 照這清單跑)

```
[ ] Test-Path 檢查:CLAUDE.md 路由表裡 7 個 harness 檔(00/10/20/30/40/41/90)+ 3 個 agents 檔(scout/verifier/code-test)+ hooks\code-test-write-guard.ps1、hooks\verifier-write-guard.ps1 + skills\web-research\SKILL.md 全存在
[ ] Get-ChildItem C:\Users\USER\.claude\skills → 目錄數 ≈22(2026-11-25 實測 22:6 firecrawl junction + harness 搬出的 web-research/design-review/codex-draw/gpu-host-ops + 其餘使用者 skill);>30 = 有東西復活了
[ ] settings.json:無 model 鍵(2026-10-19 起,預設模型不由此檔設定)、effortLevel=xhigh、hooks 掛載與 `harness\hook-map.md` 一致(`python -X utf8 C:\Users\USER\.claude\scripts\hook_map.py --check` exit 0)、superpowers/playwright/github 仍 false
[ ] Playwright CLI:`playwright-cli --version` 印出版本號(全域 npm 套件 `@playwright/cli`,2026-10-19 裝 0.1.22);`C:\Users\USER\.claude\skills\playwright-cli\SKILL.md` 存在
[ ] 41-lessons.md 行數;>300 → 上週一的 _每日體檢.md 有沒有蒸餾提案
[ ] 五個 memory junction 還健在:projects\ 下 C--、C--Users-USER、C--Users-USER-Desktop、D--onedream、--wsl-localhost-Ubuntu-home-user 的 memory LinkType 都是 Junction(C-- 於 2026-12-01 補建)
[ ] 抽最近一個實作型 session:命中 CLAUDE.md 規則 3 派驗條件的改動,完成宣告前有沒有 VERDICT: PASS?其餘改動,回覆裡有沒有寫出自己跑了什麼與結果?該有的那一項沒有 → 提醒模型讀 20-judgment,並記一條 lesson
```

## 5. 還原手冊(本次所有變更的回滾指令;全部可逆)

§5 已封存 → `C:\Users\USER\.claude\docs\archive\2026-11-16-90-handover-還原史.md`(5.1–5.20:2026-07-04 至 2026-11-02 各次變更的還原指令表;本節只留 5.A、5.B、5.C)

### 5.B 2026-11-13 重建(還原)

- 備份:`C:\Users\USER\.claude\backups\2026-11-13-rebuild\`(內含被覆蓋前的下列 11 檔,以相對路徑存放,例如 `C:\Users\USER\.claude\backups\2026-11-13-rebuild\harness\10-dispatch.md`;目錄內另有其他檔案,不只這 11 檔)。
- 還原指令樣式(每個檔一次):`Copy-Item -LiteralPath C:\Users\USER\.claude\backups\2026-11-13-rebuild\<target> -Destination C:\Users\USER\.claude\<target> -Force`(出處 `C:\Users\USER\.claude\backups\2026-12-03-cleanup\docs\designs\2026-11-13-rebuild-drafts\apply.ps1:4-5`;紅區檔須先依 `harness\40-evolution.md` §1 取得授權,`.unlock` 與 guard 規則照舊)。
- 涉及 11 檔(`C:\Users\USER\.claude\backups\2026-12-03-cleanup\docs\designs\2026-11-13-rebuild-drafts\apply-manifest.json` 的 target 欄;其中 hook 程式與測試已於 2026-12-03 搬到 `hooks\`,還原前先對照 `harness\hook-map.md`)。

### 5.C 2026-11-16 第 2 批

- 備份:`C:\Users\USER\.claude\backups\2026-11-16-batch2\`(以相對路徑存放,例如 `C:\Users\USER\.claude\backups\2026-11-16-batch2\harness\10-dispatch.md`;套用的目標見下列清單檔;其中 `90-handover.md` 若經 v2 清單再套用,v2 的備份在 `C:\Users\USER\.claude\backups\2026-11-16-batch2\handover-v2\harness\90-handover.md`)。
- 還原指令樣式同 5.B(`Copy-Item -LiteralPath C:\Users\USER\.claude\backups\2026-11-16-batch2\<target> -Destination C:\Users\USER\.claude\<target> -Force`;紅區檔須先依 `harness\40-evolution.md` §1 取得授權)。清單:`C:\Users\USER\.claude\backups\2026-12-03-cleanup\docs\designs\2026-11-16-batch2-drafts\` 下 `apply-manifest-narrative.json`、`apply-manifest-dispatch35.json`、`apply-manifest-templates.json`、`apply-manifest-schedule-model.json`、`apply-manifest-handover-v2.json`。
- lessons 兩檔備份在 `C:\Users\USER\.claude\backups\2026-11-16-batch2\lessons\`:把 `41-lessons.md`、`41-lessons-archive.md` 複製回 `C:\Users\USER\.claude\harness\`;蒸餾後新追加的條目(L278 起)會被蓋掉,還原前先另存、還原後補回。
- 未受保護、直接改的檔:`scripts\quality-gate.ps1` 用 `git -C C:\Users\USER\.claude checkout HEAD -- scripts/quality-gate.ps1`;`.claude\quality.json`(git 忽略)用 `Copy-Item -LiteralPath C:\Users\USER\.claude\backups\2026-11-16-batch2\quality.json.orig -Destination C:\Users\USER\.claude\.claude\quality.json -Force`;新增的 `scripts\check-ps-pitfalls.ps1`、`scripts\check-ps-pitfalls.allow.txt`、`scripts\check-eol.ps1`、`scripts\distill-lessons.ps1` 與 `scripts\tests\` 下對應 4 支測試(`scripts\tests\test-quality-gate.ps1`、`test-check-ps-pitfalls.ps1`、`test-check-eol.ps1`、`test-distill-lessons.ps1`)直接刪除即還原。順序:先用 `quality.json.orig` 還原 `.claude\quality.json`(否則關卡仍引用已刪腳本而失敗),再刪新增腳本與測試;`quality-gate.ps1` 還原到 HEAD 後即無 `-Changed`,必須同時用備份還原 `harness\30-templates.md`(:181 要求 `-Changed`),否則驗收第一步會因參數不存在而失敗。

### 5.A 通用程序:單一記憶檔或 harness 檔回到過去版本

適用:某則記憶被寫錯或被汙染、某個 harness 檔被改壞,要把「那一個檔」退回過去版本。
- 前提:該檔在 git 版控內。vault(`D:\onedream`)整庫都在;`.claude`(`C:\Users\USER\.claude`)只追蹤 `.gitignore` 白名單(`CLAUDE.md`、`settings.json`、`statusline.*`、`harness\`、`agents\`、`agent-templates\`、`scripts\`、`hooks\`、`skills\`;`skills\` 自 2026-10-10 起納入,`skills\firecrawl*` 與 `skills\synced\` 除外),`projects\` 不在版控內,本程序救不了它。
- 版本粒度:每日 07:03 體檢成功後,`scripts\daily-vault-review.ps1` 會自動 commit 兩個 repo,所以最細只能退回「某天備份時」的版本;當天備份之後、出事之前的改動不在 git 裡。
- 授權:還原 harness 檔等於修改它,先依 `harness\40-evolution.md` §1 分區取得授權(黃區要使用者說好,紅區由使用者親自執行)。`git checkout` 不經過 Edit/Write,harness-guard 擋不到,這行字就是規則。
- 路徑寫法:git 指令裡的檔案路徑一律「相對 repo 根目錄、正斜線、整段加雙引號」。

| 步驟 | vault(記憶檔) | .claude(harness 檔) |
|---|---|---|
| 0. 先備份現況 | `Copy-Item "D:\onedream\30-39 Resources\Claude Memory\<檔名>.md" "$env:TEMP\<檔名>.md.before-restore"` | `Copy-Item "C:\Users\USER\.claude\harness\<檔名>.md" "$env:TEMP\<檔名>.md.before-restore"` |
| 1. 找出問題 commit(由新到舊列出每次差異;第一次出現錯誤內容的那個 commit 就是問題 commit,它的前一個 `<問題commit>~1` 通常就是好的版本) | `git -C D:\onedream -c core.quotepath=false log -p -- "30-39 Resources/Claude Memory/<檔名>.md"` | `git -C C:\Users\USER\.claude log -p -- "harness/<檔名>.md"` |
| 2. 檢查候選版本的內容 | `git -C D:\onedream show "<好的commit>:30-39 Resources/Claude Memory/<檔名>.md"` | `git -C C:\Users\USER\.claude show "<好的commit>:harness/<檔名>.md"` |
| 3. 還原(檔案被刪掉的也適用) | `git -C D:\onedream checkout <好的commit> -- "30-39 Resources/Claude Memory/<檔名>.md"` | `git -C C:\Users\USER\.claude checkout <好的commit> -- "harness/<檔名>.md"` |
| 4. 生效 | 開新 session(MEMORY.md 與記憶在 session 開場載入,舊 session 的 context 裡仍是舊內容) | 開新 session(同左) |

還原後檔案會留在暫存區,下一次 07:03 後的自動備份會把它 commit;要立刻留紀錄,由使用者執行 `git -C <repo> commit -m "revert: <檔名> to <好的commit>"`。記憶檔的標題或描述有變時,MEMORY.md 索引會在下一次 07:03 重建時跟上。

## 6. 本次落地清單與 settings 快照(audit 對照基準)

- 新檔:`harness\00/10/20/30/40/41/90`、`agents\scout.md`、`agents\verifier.md`、`hooks\harness_guard.py`
- 改寫:`CLAUDE.md`(v2)、`settings.json`(見下)、`scripts\daily-vault-review-prompt.md`(+蒸餾條款)、vault `MEMORY.md`(5 條)
- settings 快照(預期值):`model`:settings.json 無此鍵(2026-10-19 實查)、`effortLevel=xhigh`、`enabledPlugins`:superpowers/playwright/github/ponytail=false 或移除,其餘 true、`hooks`:掛載清單不在本檔手寫,以 `harness\hook-map.md` 為準(由 `scripts\hook_map.py` 從 `settings.json` 與 agents 前言產生;不一致時品質關卡失敗)。已刻意卸載(2026-11-13 健檢 D9,`docs\designs\2026-11-13-健檢複審與重建.md`;腳本檔保留,不是漏掛):graphify hook-guard search/read、Stop 的 claim-guard.ps1、SessionStart 的 ASCII echo 提醒。`skillOverrides`:14 個修剪掉的 firecrawl 技能 ="off"(雙保險:junction 復活也不會回到 context;要用回某技能時從 settings 刪掉那行即可)+ 21 個 ="name-only"(16 個 firecrawl 加 test-driven-development、systematic-debugging、paper-slides、doc-distiller、guizang-ppt-skill;只露名稱省 context)
- 已知取捨:`skipDangerousModePermissionPrompt=true` 保留(使用者選擇);瀏覽器自 2026-10-19 起為二分路由:claude-in-chrome 管「要看畫面」與「要用既有登入」、Playwright CLI 管其他、chrome-devtools 只留 Lighthouse/效能 trace/heap(見 CLAUDE.md 工具環境備忘);2026-10-20 起抓網頁內容一律 firecrawl(Playwright CLI 不再管爬取),`web-research` skill 的研究 agent 的 Bash 白名單只靠派工單合約,沒有技術鎖(見 `skills\web-research\references\security.md` 殘留風險 4)

## 7. 未盡事項(接手者從這裡繼續)

§7 已封存 → `C:\Users\USER\.claude\docs\archive\2026-11-16-90-handover-還原史.md`(:109-:110 已結項目與候選改善);下列兩項為仍待辦,原文留此:

- 待觀察:週一 07:03 headless 蒸餾檢查要跨目錄讀 `C:\Users\USER\.claude\harness\41-lessons.md`(排程只 `--add-dir D:\onedream`),非互動模式可能被權限擋;prompt 已寫防呆(讀不到就記一行)。若下週一 log 顯示讀取失敗 → 黃區提案:排程 ps1 加 `--add-dir "C:\Users\USER\.claude\harness"`。
- 新 session 驗證項:開場快照的「Is a git repository」是否已因 `.git.bak` 改名而消失(00-diagnosis P3 註記)。
