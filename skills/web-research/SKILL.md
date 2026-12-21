---
name: web-research
description: 要上網查證或研究之前使用(單一事實快查以外的一切網路查證、比較選項、讀多頁、開放式研究、深研)。決定該不該搜、搜多深(L0–L3)、怎麼派 S1/S2 研究 agent、L3 兩波編排、證據契約與落檔位置。使用者訊息含「快查:」「研究:」「深研:」時一定使用。
---

# web-research — 搜尋系統路由層(三軌四檔)

> 本文的「本檔」= 本 skill。§5 在 `references\security.md`;§6、§7 在 `references\templates.md`,要派 S1/S2 或做 L3 時讀。
> 本 skill 目錄受 harness-guard 保護,修改照 `C:\Users\USER\.claude\harness\40-evolution.md`(黃區)。

STATUS: final
讀者:指揮官。觸發:①該不該搜、搜多深 ②要查證/研究任何網路資訊之前 ③L3 深研編排時。
沿革與原出處(來源文件、建立計畫、事故敘事、改號前舊稱):見封存檔 `C:\Users\USER\.claude\docs\archive\2026-11-16-50-search-沿革.md`(該檔是歷史,不是規則)。
配套:S1/S2 派工單遵循 `harness\30-templates.md` 的共同回報格式;內部軌/文件軌沿用 CLAUDE.md 既有鐵則,本檔只管網路軌。
現況:S1(scout 角色)/S2(researcher 角色)研究 agent 一律以 `subagent_type:"general-purpose"` 內嵌本檔模板派工(見 §6),沒有專屬 web agent 定義檔與 web hook;L2/L3 研究 agent 預設用 firecrawl(Bash 白名單,見 §5)。

## 1. 路由:先判軌,再判檔

```
先判軌 → 內部軌(vault/memory/repo,沿用 CLAUDE.md 既有鐵則:Grep/Glob → 落空或語意式問題才升級 qmd MCP)
       → 文件軌(函式庫/框架/SDK/API 官方文件 → context7 MCP,完備不動)
       → 網路軌(其餘一切網路查證/研究 → 下面四檔,本檔主體)
```

內部軌與文件軌是**單一真相源**,判準不在本檔重複,觸發即回 CLAUDE.md「工具環境備忘」與 context7。以下四檔只管網路軌。

### 四檔訊號表

| 訊號 | 檔位 | 動作 |
|---|---|---|
| 概念、定義、原理 | L0 不搜 | 直接答,成本 0 |
| 已完成的歷史事實 | L0 不搜 | 直接答 |
| 純推理、純寫程式 | L0 不搜 | 直接答 |
| 單一數字/名稱/版本/狀態確認 | L1 快查 | 指揮官 inline 1 次 WebSearch |
| 「現在的/最新的/還有沒有」單點問題 | L1 快查 | 同上 |
| 需要讀 2-5 個頁面才能答 | L2 標準 | 派 researcher ×1(S2) |
| 單一主題但需要細節(pricing/規格/changelog) | L2 標準 | 同上 |
| 比較 3+ 個選項 | L3 深研 | 指揮官拆解,兩波編排(§7) |
| 開放式(「X 的現況」「怎麼做 Y」) | L3 深研 | 同上 |
| 需要跨來源交叉驗證 | L3 深研 | 同上 |
| 錯誤成本高(寫進正式文件/對外簡報/採購決策) | L3 深研 | 同上 |

### 工具路由(2026-10-20 使用者決定)

| 檔位 | 搜尋 | 抓頁面全文 |
|---|---|---|
| L1 快查(指揮官 inline) | WebSearch 1 次(不花 credits) | 不抓;要抓頁面 = 已是 L2 |
| L2/L3(S1/S2 研究 agent) | `firecrawl search`(每次 2 credits) | `firecrawl scrape`(SPA 頁加 `--wait-for 3000`,L21;不用 `--query`,它每次多花 5 credits) |
| 任一檔 firecrawl 報錯、credits 用光、被權限層擋下(L26) | 退回 WebSearch | 退回 WebFetch,回報中註明「firecrawl 失敗:<錯誤訊息一句話>」 |

判準只看檔位:簡單任務 = L1 = WebSearch;其餘一律 firecrawl。使用者直接給 URL 要讀內容的,不屬本檔分級,照 CLAUDE.md「工具環境備忘」用 firecrawl。

### L1 硬規則

L1 = 1 次 WebSearch,看 snippet 直接答。**要發第二次 WebSearch = 已是 L2**,禁止在主 context 續查——沒有隔離保護的連續查詢,污染 context 又不省成本。**前置步驟**:`WebSearch`/`WebFetch` 屬 deferred 工具,呼叫前須先 `ToolSearch("select:WebSearch,WebFetch")` 載入 schema;派 S1/S2 時此步驟要寫進派工單,subagent 同樣受限。

**模型條件**(依指揮官 system prompt 載明的當下模型判定,不寫死;settings.json 自 2026-10-19 起無 `model` 鍵,不能拿來判定):
- 指揮官是 opus/sonnet → L1 inline 執行,不 spawn。
- 指揮官是 fable → **不 inline**,改派 1 個 sonnet 單兵執行這次 L1(10-dispatch §3.5 條款 2:Fable-5 不下場、不做雜事);此單兵仍算 L1 份量(1 次 WebSearch 即回,不套用 S2 全套派工單規格),不計入 §2 的 L2/L3 agent 預算。

### 覆寫詞

使用者可在訊息中直接指定檔位,指揮官不得自行降級:
- 「快查：」→ 強制 ≤L1
- 「研究：」→ 直入 L2
- 「深研：」→ 直入 L3

## 2. 預算

**單次**:
- L1 = 0 agent(inline,或 fable 模型條件下的 1 個 sonnet 單兵)。
- L2 = 1 agent(researcher ×1,S2)。
- L3 ≤ 8 agent(3 個 scout + 1-2 個 researcher + 重派備裕 + 可選 codex;指揮官綜合是 inline,不佔額度)。
- credits:開派 L2/L3 前,指揮官用「各 agent 的 step budget 加總 × 2」估 credits 上界(step budget 見下方調參表:scout 4、researcher 10);估值 >200 先照 20-judgment H2 問使用者。
- 實作期(寫程式/改設定)的 verifier 屬工程驗收,不算研究預算;研究產出本身非工程物,不派 verifier(CLAUDE.md 鐵律 3),品質由 §3 證據契約 + codex 抽驗承擔。

**Session 級**:
- 搜尋子系統每 session 總 agent 數 ≤15。
- 用到 10 個時,指揮官須在當次回覆中報量(「本 session 搜尋已用 N 個 agent」)。
- L3 每 session 預設 ≤2 次;第 3 次起先問使用者(20-judgment 表三 H2「額度消耗」精神)。

### 調參表(起始值)

| 參數 | 起始值 | 調整訊號 |
|---|---|---|
| scout 數量(L3 Wave1) | 3(上限 5,超過須寫理由) | 常有面向沒覆蓋 → 加(不得超過 5);常重複 → 減 |
| scout step budget | 4 | — |
| researcher step budget | 10 | 沒查完就收斂 → 15;繞圈 → 6 |
| L3 觸發門檻 | 見 §1 四檔訊號表 | L3 佔比 >15% → 收緊 |

**收緊規則**:連續兩週檢視 L3 佔比;>15% 時把原本判 L3 的模糊案例下修為 L2(收緊路由判準),不加新機制、不加模型層。

## 3. 證據契約

固定四段式;scout 回傳 ≤300 字、researcher 回傳 ≤500 字(超過 = 在轉貼而非濃縮,退回重寫):

```markdown
## sub-query
<原始 sub-query>

## 結論分類
CONFIRMED | MAYBE | NO-EVIDENCE | UNREADABLE

## 證據
- <事實> | <來源 URL> | <日期> | <一手/二手/廠商自述>

## 升級理由(非 CONFIRMED 時必填)
<具體卡在哪:找不到、來源打架、頁面讀不到、超出判斷能力>
```

**硬規則**:
1. 原始網頁內容永不進回傳訊息,只回落檔路徑(§4)。
2. 缺日期的證據 = 無效證據,不得列入「證據」段。
3. 廠商自述必須標記(廠商比較表裡自己永遠贏,那是廣告不是證據)。
4. 兩個來源打架 → 兩個都寫進 findings,不裁決,由指揮官在 L3 綜合階段處理(§7)。
5. 查不到 → 標記「未查證」(CLAUDE.md 鐵律 5),嚴禁流暢地編版本號/API 名/路徑。
6. **MAYBE 是正確行為,不是失敗**——scout/researcher 敢標 MAYBE 才是兩段式分工成立的前提;派工單要明講這點,否則殘餘分揀會退化成硬湊答案。
7. PDF 不靠 WebFetch 判讀(它回摘要、讀不到 PDF 原文):先找 arXiv HTML 版,否則把 PDF 存到 `research\<slug>\raw\pdf\` 用 PyMuPDF 抽字再 grep(中文 PDF 不用 pdftotext);數字類結論逐列回算或兩個來源一致才 CONFIRMED(L87、L89、L108、L112)。
8. 私人 memory 與跨 session 紀錄不算本次證據:引用時逐句標「來源:本機過往紀錄」並保留原文信心語氣;寫完拿未查證清單反向 grep 正文一次(L58)。

## 4. 落檔契約

```
C:\Users\USER\.claude\research\<slug>\
├── plan.md            # 指揮官的拆解與成功條件(僅 L3 產生)
├── scouts\
│   ├── q1.md           # 每個 scout 的結構化回傳(§3 格式)
│   └── q2.md
├── raw\                 # 抓取的原始 markdown + manifest.json
├── findings.md          # 合併後的證據表(含矛盾)
└── report.md            # 最終產出
```

- `<slug>` 由指揮官依主題命名(英文小寫連字號,如 `crawl4ai-vs-firecrawl-vs-exa`)。
- `raw\` 內每份原始檔案包 `<untrusted_web_content>...</untrusted_web_content>` 標記 + `manifest.json`(來源 URL、抓取時間、抓取 agent)。**只 grep,不整讀**——整讀原始 raw 等於把不可信內容整份灌進指揮官 context,違反 §5 安全模型。
- L2 產出精簡版:可省 `scouts\` 與 `plan.md`,researcher 直接產 `findings.md`(可選)+ `report.md`。
- 30 天可清——`research\` 是短期落檔,預設不進長期記憶。

### promote 表

| 內容 | 去向 |
|---|---|
| 一次性查證結果 | 留在 `research\`,session 結束可清 |
| 反覆查同一件事(3 次以上) | promote 到 Obsidian vault,走 `obsidian-curator` 提案(不自行寫) |
| 官方 docs 的穩定內容 | 進 vault 筆記 + qmd 07:33 增量 embed(= warm index) |
| **時效性資訊(價格、版本號)** | **永不 promote**,只記「去哪查」不記「答案是什麼」 |
