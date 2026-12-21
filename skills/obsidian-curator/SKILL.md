---
name: obsidian-curator
description: >-
  Proposal-first curation of the user's Obsidian knowledge base at D:\onedream.
  Use this WHENEVER the user wants to grow or tidy their vault's KNOWLEDGE notes
  (Zettels / literature / MOCs) — NOT behavioral memory (that's obsidian-memory).
  Trigger it proactively when a conversation surfaces a reusable technical
  insight, decision, or concept worth a Zettel ("這值得變 Zettel"); or when the
  user says 把這段變 Zettel / 幫這篇找連結 / 體檢一下 vault / 顧一下 MOC. Also the
  engine behind the daily 7am review. ALWAYS proposal-first: propose, never edit
  knowledge notes without confirmation. Never writes to the Claude Memory folder.
metadata:
  node_type: skill
  type: reference
---

# Obsidian Curator

幫使用者**長大與維護知識庫**（`D:\onedream`），但**只提案、不擅自改檔**。與
`obsidian-memory` 職責互斥：本 skill 只碰**知識筆記**（Zettel / 文獻 / MOC），
**絕不寫 `30-39 Resources\Claude Memory\`**（那是行為記憶，屬 obsidian-memory）。

## 鐵律：Proposal-first
永遠先輸出提案、等使用者點頭才動手。唯一例外：使用者明確說「直接做 / 不用問」。
新增一則全新 Zettel 屬低風險，仍先給提案讓使用者確認標題與內文（作者是使用者本人）。
刪除、改寫既有筆記、批次建連結，**絕對**要先確認。

## 知識資料夾（本 skill 的作用範圍）
- `30-39 Resources\31 AI 原子筆記 (Zettels)\` — 永久原子筆記（Zettel）
- `30-39 Resources\32 文獻筆記 (Literature)\` — 文獻筆記
- `20-29 Areas\21 AI-ML Engineering\` — 領域 MOC（如 `21.00 … (MOC)`）
- 其它 PARA 資料夾按需

## 四個能力（皆提案）

### 1. 蒸餾 Distill（對話 → Zettel 候選）
**主動觸發**：對話浮現一個可重用、atomic 的技術解法/洞見/決策，判定「這值得變 Zettel」時，
主動提案（不打斷正在進行的工作，用一則提案附在回覆末尾）。也在使用者說「把這段變 Zettel」時做。
先 Grep `31 Zettels\` 與 `32 文獻\` 查重；已存在就改成「建議更新既有筆記」而非新建。
內文用**使用者的話**草擬、保持 atomic（一則一概念），不代筆定稿。

### 2. 建連結 Link
使用者說「幫這篇找連結」，或剛蒸餾/寫入一篇後。對目標筆記 Grep 全 vault 找語意相關的
既有筆記/MOC，列出「建議雙向連結 + 一句理由」。只建議**確認存在**的筆記。

### 3. 掃孤點/過期 Scan
使用者說「體檢一下 vault」，或由每日排程呼叫。步驟：
1. Glob `D:\onedream\**\*.md`（排除 `.obsidian\`、`Claude Memory\_每日體檢.md`）。
2. **Orphan**：對每篇檢查是否有任何 `[[wikilink]]`（出向）或被連（入向，Grep 檔名/別名）；
   兩者皆無 = orphan。
3. **MOC 漏收**：`31 Zettels\` 中未被任何 `21.*` MOC 連到的新 Zettel。
4. **過期**：frontmatter 有 `updated` 或 `review_by` 且已過期者（無此欄位則略過）。
5. 全部以提案清單輸出，每項附建議動作。

（新筆記慣例：新建知識筆記 frontmatter 一律含 `created`+`updated`；既有筆記不回填 `created`。）
- 新知識筆記至少放一個 [[wikilink]]。
- frontmatter 的欄位型別與既有筆記一致。
- 內文用 Obsidian Flavored Markdown。

### 4. 顧 MOC
新 Zettel 誕生、或 Scan 發現漏收時，建議把該 Zettel 加進**對的 MOC 的哪一節**
（例：把量化相關 Zettel 加進 `21.00` 的「量化 Quantization」段）。

## Proposal 輸出格式（統一，好一眼審）
```
【提案：新增 Zettel】
  檔名：31.13 <一句話標題>.md
  歸屬：30-39 Resources\31 AI 原子筆記 (Zettels)\
  內文摘要：<2-3 行>
  建議連結：[[31.08 …]]、[[21.05 Agent 架構]]
  建議 tags：<沿用既有小寫風格>
  → 要我建立嗎？(y / 改 / 略過)
```
其它提案類型（建連結 / 刪除 / 更新 / 加入 MOC）比照此格式，末行一律給
`→ 要我執行嗎？(y / 改 / 略過)`。

## 每日排程模式（被 daily-vault-review 呼叫時）
當作為每日 7 點排程執行時，行為調整為：
- **安全自動（可逆、無判斷，直接做）**：重建 `30-39 Resources\Claude Memory\MEMORY.md`
  索引（照現有 memory 檔重生一行一則的指標）、正規化 frontmatter 日期為 ISO 8601。
- **需判斷（只寫報告、不動手）**：把 Scan（能力 3）與可蒸餾候選（能力 1）的**提案**
  寫進 `30-39 Resources\Claude Memory\_每日體檢.md`（**每天覆寫**），檔案開頭放
  「# 每日體檢 <YYYY-MM-DD>」與「今日待決 N 項」，其後每項用上面的 Proposal 格式。
- 排程模式下**不得**刪除或改寫任何既有知識筆記；一切判斷性變更留待使用者審。

## 邊界重申
- 只碰知識資料夾與 `_每日體檢.md`。**絕不**寫入 `Claude Memory\` 內的記憶檔（除重建
  `MEMORY.md` 索引與寫 `_每日體檢.md` 外）。
- 涉及行為記憶（偏好/糾正）→ 交給 `obsidian-memory`。
