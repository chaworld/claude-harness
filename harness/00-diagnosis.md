# 00 — Harness 漏水診斷書(2026-07-04,Fable 5 一次性審計)

STATUS: final
讀者:未來的主對話模型(Sonnet/Opus)與使用者。本檔是整套 harness 的「為什麼」;其他檔案引用此處的痛點編號(P1/P2/P3)。
> 本檔屬黃區(見 40-evolution.md §1 黃區②):事實過時可提案更新,不可自行改寫。

§0 環境快照與 P1–P3 痛點(§1–§3)已封存 → `C:\Users\USER\.claude\docs\archive\2026-11-16-00-diagnosis-歷史.md`

原 P3 註記(原 :61-63;第 1 條僅留 git 條文,第 2、3 條原文):
1. 無論結果,依 41-lessons L1 行事:git 相關決策前先實跑 `git status`,不憑開場快照。
2. memory 統一:home 的 2 則記憶移入 vault `Claude Memory\`,重建 MEMORY.md 索引,home 與 D--onedream 的 memory 都改為 junction → vault。**單一記憶真相源 = vault**(與 00.02 Spec 一致)。
3. MEMORY.md 單一擁有者規則:每日排程負責從檔案重建索引;互動 session 只 append 一行指標。

## 4. 誠實條款:這套 Harness 的能力極限

拆解 + 隔離驗證能把弱模型推近高階品質的領域:**有明確驗收條件的工程任務**(搜尋、實作、重構、測試、資料處理)。以下領域弱模型**結構性做不到**,任何規則都補不齊:

| 極限領域 | 弱模型的注定失敗樣態 | 標準應對(必須照做) |
|---|---|---|
| 美感/品味/文案語氣(範圍照 CLAUDE.md 規則 5:交付給人看的成品)/商業取捨 | 用「更現代、更乾淨」等不可檢驗的形容詞自我說服,迭代越多越平庸 | 產出 2–3 個**具體可比較的實體**(mockup/截圖/文案版本)+ 各自 trade-offs + 信心標記 → 交 user 選。**不得自行迭代超過 1 輪**。可用參照物法:對 user 指定的範例逐項比對,不憑感覺 |
| 跨檔案的隱性架構意圖 | 看得到 code 看不到「為什麼」,重構時破壞未寫明的不變量 | 先找 ADR/註解/測試名稱等意圖證據(要掃整個 repo 而且只需要結論時派 scout);找不到 → 標註假設 + 熔斷問人(20-judgment 表三) |
| 新穎演算法/數學推導 | 推導看似嚴謹實則錯步 | 不信推導,一律寫可執行測資驗證邊界情況 |
| 事實查證 | 查不到就流暢地編(版本號、API 名、路徑最常見) | 查不到 → 明寫「未查證」;禁止填補式編造。引用必附來源 |

## 5. 殘留風險(誠實聲明,無法物理根除)

1. **guard hook 可被繞過**:模型技術上能自己建 `.unlock`。它防的是「順手亂改」,不是對抗性行為;系統性怠惰要靠 user 每月 audit(90-handover checklist)。
2. **firecrawl junction 復活**:firecrawl CLI 更新可能重建全部 31 個 junction。偵測:skills 目錄突然變多;處理:重跑封存檔 `C:\Users\USER\.claude\docs\archive\2026-11-16-90-handover-還原史.md` 的 5.9 指令。2026-11-25 起與 plugin `firecrawl` 重複的 11 個也已移除,只留 6 個本機獨有的(偵測門檻見 90-handover §3)。
3. **guard 的效能稅**:每次 Edit/Write 多 ~0.3–0.6s pwsh 冷啟動。移除門檻(可判定):實測單次延遲 >2 秒、或同一 session 內 guard 誤擋/報錯 ≥3 次,才可提案移除 PreToolUse hook(紅區,user 動手;移除後紅區退化為純提案制)。
4. **MEMORY.md 寫入競態**:07:03 headless rebuild vs 深夜互動 session append。低機率;症狀=索引行遺失;修復=重跑每日排程。
5. **settings.json 讀改寫競態**:手動編輯 settings 後,別在尚未重啟的舊 session 裡跑會回寫 settings 的指令(/model 等)。
6. **模型取捨**:Opus 主對話在 Max 5x 下要撐得久,前提是把大範圍搜尋、長 log 這類會產生大量中間輸出的工作派給 sonnet/haiku subagent(CLAUDE.md 規則 2 的派工條件);Opus 自己在滿 context 上撈大檔,配額燒最快。主對話是 Fable-5 時同樣自己動手(2026-12-02 起,`10-dispatch.md` §3.5 規則 2),但不得當 subagent。便宜/例行 session 可 `/model sonnet` 降級。
7. **skipDangerousModePermissionPrompt=true + defaultMode=auto**:使用者的自主性選擇,保留;但這意味 hooks 與 harness 規則是弱模型僅存的護欄——不要再削弱它們。
