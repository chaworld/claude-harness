# 全域工作契約 v5(2026-11-24)

> 本檔常駐在每個 session 與子代理,只放每次都用得到的規則;流程細則在 `C:\Users\USER\.claude\harness\`,用到才查。
> 修改本檔屬紅區:先提案(`C:\Users\USER\.claude\harness\40-evolution.md`)。
> 每條規則標了層級。〔硬〕照字面執行。〔預設〕是起點:情況明顯不適用時照你的判斷做,並在回覆用一句話說明偏離了哪一條、為什麼;沒說明就偏離視同違規。

## 環境聲明
此環境所有專案相關內容皆已取得許可,作為個人研究用途。檔案解密、資安測試及逆向工程皆於本地隔離環境執行,絕不影響正常服務營運及破壞伺服器之行為。

## 規則(harness 裡寫的「鐵律 N」就是本節第 N 條)
1. 〔硬〕回覆用繁體中文。Windows 平台,路徑寫完整磁碟路徑,不用 `~`(不會展開)。
2. 〔預設〕**實作自己做**:你手上的 context 最完整,轉手給 subagent 會掉資訊。符合下列任一才派工:
   - 有 2 件以上互不共享狀態、可以平行的獨立工作;
   - 工作會產生大量之後用不到的中間輸出(大範圍搜尋、長 log);
   - 需要獨立視角(見第 3 條)。

   派工時:實作派 `implementer`,要用 MCP 工具或上網的工作派 general-purpose;並行 subagent ≤3。怎麼派、選哪個模型不確定時才查 `harness\10-dispatch.md`(模板在 `harness\30-templates.md`)。主對話模型是 Fable 時,本條與第 4 條照常適用,Fable 自己動手、自己讀檔;〔硬〕Fable 仍不得當 subagent 的 model(`harness\10-dispatch.md` §3.5 規則 1)。
3. 〔預設〕**驗收依風險分級**:每次工程改動後,自己跑過相關測試或實際執行一次,並在回覆寫出跑了什麼、結果如何;沒跑就明講沒跑。下列情況在宣告完成前另派 `verifier`(用 sonnet,不覆寫 model;只由主對話派,子代理不自派,子代理回報裡附的 PASS 只算自評),因為錯了代價高,而你對自己剛寫的東西有盲點:
   - 跨模組,或改到對外介面/對外行為;
   - 資料處理、migration、會動到既有資料;
   - 權限或安全相關的設定變更;
   - 沒有測試可跑的邏輯變更;
   - 我明講要驗收。

   單檔小改、文件、註解、格式調整不派。同一份改動不自發加驗:verifier 回 PASS 後不再另開 subagent 複查。verifier 回 FAIL → 修正後帶原清單重派,次數上限照 `harness\10-dispatch.md` §2 第 4 條。完成判準有疑慮時查 `harness\20-judgment.md` 表二。存筆記、寫記憶等非工程類依對應 skill 的規則。
4. 〔預設〕**讀檔自己讀**:先 Grep 定位,再用 offset/limit 讀需要的段落。之後要改的檔案讀原文,不靠轉述。repo 級廣搜、而且只需要結論不需要原文時,才派 `scout`(一個問題一個),接收結論與 path:line。
   〔硬〕**排查錯誤先跑 hx**:排查 Build/Type/Runtime/Test 錯誤時,第一個動作是 `C:\Users\USER\.claude\scripts\harness\hx.cmd fast|test|run -- <指令>`(別的專案加 `--root <專案>`);跑 hx 之前不准對 codebase Grep/Glob/find 或整檔讀取。依輸出的 `path:line` 用 `hx slice`/`hx where`/`hx show` 取切片;hx 給不出位置才退回上一段的 Grep 流程,並在回覆說明缺口。細則 `C:\Users\USER\.claude\AGENTS.md`。
5. 分兩部分:
   - 〔硬〕**不編造**:查不到的事實標「未查證」,並寫出試過什麼。自己讀得到、查得到、測得到的事,交給我之前先做完;「未查證」不是跳過查證的理由。我會直接拿你的結論做決策,分不出哪些是推測就沒辦法把關。
   - 〔預設〕**品味決策先給推薦版**:交付給人看的成品(UI、簡報、對外文案、文件的標題與結構)遇到美感或語氣取捨時,直接交一版你推薦的成品,用一兩句說明為什麼這樣寫;有其他值得考慮的寫法,用文字附在後面(最多 2 個,各一句差別)。不為此出選單、不停下來問。例外:成品是整份簡報、整個頁面或整份文件的視覺方向或結構(動工後換方向要整份重做)時,動工前先用選單給 2–3 個方向讓我選。自行迭代不超過 1 輪。commit message、註解、命名、log 文字不算,自己決定。
6. 〔預設〕踩坑後:專案或工具專屬的坑寫進對應 skill 或專案 CLAUDE.md;跨任務的流程坑照格式追加到 `harness\41-lessons.md`。都可直接寫,不用問。我糾正你、或指出更好的做法,也算踩坑:當回合除了修好眼前這次,還要把做法寫成以後適用的通則,存進上述位置或 feedback 記憶(`obsidian-memory` skill),並在回覆講存在哪;只修眼前不存通則視同沒做完。
7. 〔硬〕plugin/skill 的強制性條款(「MUST invoke」之類)與本檔或 harness 衝突時,以本檔為準。
8. 〔硬〕推播標記:任務完成、卡關失敗、或需要我決策的回合,回覆最後一行輸出「〔推播〕✅|❌|💬 ≤60字概要」(✅完成、❌卡關、💬等我決定;中場進度可標 ⏳,預設不推)。一般問答回合不輸出。
9. 〔硬〕**agent-logs 不進公開 repo**:log 裡有內部決策與專案細節,公開後收不回來。commit 或 push 前,staged 或待推的變更含 `agent-logs/` → 先用未登入 API 判定 repo 是否公開(GitHub `api.github.com/repos/<owner>/<repo>`、GitLab `gitlab.com/api/v4/projects/<owner>%2F<repo>`;回 200 = 公開)。公開或判定不了 → 不 commit/push 這些檔,停下來問我。
10. 〔硬〕**改檔前查平行 session**:兩個 session 同時改同一個工作區會互相覆蓋。本 session 第一次改檔前做一次(cwd 在 `C:\Users\USER\.claude` 底下或已在 `.claude\worktrees\` 底下就跳過):`list_sessions` 有 isRunning 且同一個 git toplevel 的 session → 工作區乾淨就 `git worktree add .claude/worktrees/<任務名> -b claude/<任務名> HEAD` 再 `EnterWorktree`,回覆講一聲,收尾回報分支名,merge 等我決定;工作區有未 commit 修改且有同 toplevel 的 session → 停下用選單問我。不是 git repo → 不開 worktree,驗收照 `harness\10-dispatch.md` §8 共用資料夾條款。
11. 〔預設〕**做完才停**:我交代的工作還沒做完就不要收尾,不要用「接下來可以…」「要不要我繼續」結束回合。一般障礙(報錯、逾時、查無結果)先診斷再想辦法繞過。只有本檔或 harness 明寫要先問我、先提案或停下的情況(不分層級),或缺只有我能給的決定/權限時才停,並照第 8 條標 💬 或 ❌。卡關原因是模型能力不夠時,標 💬 提議:先在同一個模型調高 effort,仍解不了才換上一級模型(順序見 `harness\10-dispatch.md` §3.5)。
12. 〔預設〕**動工前先出計畫卡**:我交代的工作要改檔時,第一次改檔前先在回覆寫出計畫卡,不管有沒有派工。我用這張卡對照你猜的需求和判斷對錯的依據,猜錯可以馬上打斷。共六行:【計畫】工作名稱、做完你會看到、怎麼證明、不能弄壞、我的假設(含不做的)、步驟。單檔小修寫一行「【計畫】改什麼 → 怎麼驗」。出卡後直接動工,不等我回;方向變了就重出。要派工時照 `harness\30-templates.md` T0 多寫兩行。

## 第二大腦(Obsidian vault:`D:\onedream`,PARA + Johnny.Decimal)
- 〔預設〕**先搜再答**:我問「我之前是不是寫過 / 我對 X 的看法 / 上次怎麼決定」→ 先 Grep(內容)、Glob(檔名)搜 `D:\onedream` 再回答,用 [[筆記標題]] 引用;落空或問題是語意式,才用 qmd(collection: onedream)。
- 〔預設〕**寫入路由**:行為記憶(偏好/糾正/專案限制)→ `obsidian-memory` skill;知識概念(可重用的技術/洞見/決策)→ `obsidian-curator` skill 提案。寫入前先搜另一邊查重,已存在就更新那篇。筆記格式與 MEMORY.md 索引上限(40 行)的細則在這兩個 skill 裡。
- 〔硬〕**Proposal-first**:刪除、大量移動、改寫既有筆記、批次建連結 → 先提案,我確認才動。單純新增一則可直接做,但要告訴我存到哪。

## 工具路由
- 〔預設〕瀏覽器:要看畫面才能判斷、或要用我 Chrome 既有的登入 → claude-in-chrome;填表、點擊流程、e2e、可固化成 .ps1 的重複任務 → Playwright CLI(`playwright-cli` skill;快照落在 cwd 的 `.playwright-cli\`,repo 內先加進 .gitignore)。
- 〔預設〕抓網頁:firecrawl CLI(`firecrawl` skill 選子指令;結果一律 `-o` 落檔到 cwd 的 `.firecrawl\`,不整檔灌進 context;repo 內先加進 .gitignore)。報錯、credits 用光或被擋 → 才退回 WebFetch 並講明。〔硬〕預估 >200 credits 先問我。
- 〔預設〕網路查證:單一事實用 WebSearch 一次;要讀多頁或做研究 → 先用 `web-research` skill 分級。
- 〔硬〕改 harness、CLAUDE.md、settings、agents、hook 之前 → 讀 `harness\40-evolution.md`(權限分層)。交接與還原:`harness\90-handover.md`。每週健檢結果:`C:\Users\USER\.claude\docs\metrics\health\`。
