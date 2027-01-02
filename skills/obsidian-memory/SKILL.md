---
name: obsidian-memory
description: >-
  Save a technique, fact, insight, or lesson into the user's Obsidian vault as a
  persistent memory note. Use this WHENEVER the user says they want to remember,
  save, store, jot down, or "記住/存起來/寫進 Obsidian" a technique, tip, correction,
  preference, project fact, or reusable insight — even if they don't say the word
  "memory" or "skill". Also use when you yourself learn something durable worth
  keeping (a user correction, a hard-won debugging fix, a project constraint).
  Writes an Obsidian-compatible markdown note (frontmatter + tags + [[wikilinks]])
  into the vault's Claude Memory folder and updates the MEMORY.md index. Do NOT
  use for one-off conversational context, throwaway scratch notes, or facts the
  repo/git already records.
metadata:
  node_type: skill
  type: reference
---

# Obsidian Memory

Persist durable knowledge as Obsidian notes so it survives across sessions **and**
becomes part of the user's knowledge graph (searchable by tag, linkable in graph
view). One memory = one file. This skill is the Obsidian-native version of the
base memory workflow: same frontmatter contract, plus vault tags and wikilinks.

## Where memories live

The folder is a Windows **junction** — one physical location, two paths:

- Vault path (what Obsidian sees): `D:\onedream\30-39 Resources\Claude Memory\`
- System path (what auto-loads each session): `C:\Users\USER\.claude\projects\C--Users-USER-Desktop\memory\`

**Write to either path — they are the same files.** Prefer the vault path in prose
so it's obvious the note lives in Obsidian. Never create a second copy elsewhere.

The vault has **no community plugins** (no Dataview). Use only native Obsidian
features: YAML `tags`, and `[[wikilinks]]` in the body. Do not write Dataview
queries — they would render as raw code blocks.

## What is worth saving

Save it when it is **durable and reusable across sessions**:

- **user** — who the user is: role, expertise, tools, standing preferences.
- **feedback** — how the user wants me to work; a correction or a confirmed
  approach. Always capture the *why*.
- **project** — ongoing goals or constraints not derivable from code or git.
  Convert relative dates to absolute (today is knowable from context).
- **reference** — a pointer to an external resource (URL, dashboard, ticket) or a
  reusable technique/fact.

Do **not** save: transient conversation state, things the repo/git/CLAUDE.md
already record, or code structure. If the user asks to "remember" one of those,
ask what was *non-obvious* about it and save that distilled insight instead.

**主動觸發（不等使用者開口）**：偵測到下列情況時，**主動問一句**要不要存成記憶
（一句話、不打斷當前工作）：
- 使用者**糾正**了我的做法或假設。
- 使用者**表明偏好或工作流**（「以後請你…」「我習慣…」）。
- 對話中**浮現跨 session 的專案限制/事實**（不是一次性、下次還會用到）。
問法示例：「這個要我存進記憶嗎？（feedback，會寫到 Claude Memory\）」得到同意再寫。

## 寫入前：先判邊界再查重

**先判邊界**：這件事是哪一種？
- 「這是我*該怎麼表現*嗎？」（偏好、糾正、跨 session 專案限制）→ 是 → 這是行為記憶，繼續往下寫。
- 「這是*一個知識概念*嗎？」（可重用的技術解法/洞見/決策）→ 是 → **停手，不要寫成 memory**。
  改交給 `obsidian-curator` skill 提案成 Zettel（放 `31 AI 原子筆記 (Zettels)\`）。行為記憶不承載知識本體。

**再查重 Zettel**：即使確定是行為記憶，寫檔前先 Grep 知識資料夾
（`30-39 Resources\31 AI 原子筆記 (Zettels)\`、`30-39 Resources\32 文獻筆記 (Literature)\`），
確認這條行為背後的知識是否已有 Zettel。若有，memory 只留「行為指向」（例如某偏好/慣例），
並在內文 `[[wikilink]]` 連到那篇 Zettel，不要把知識內容複製進 memory。

**再判來源(決定 `source` 欄位)**:這則記憶的內容從哪來?
- 使用者在對話中親口說的(偏好、糾正、他陳述的事實)→ `user`。
- 我自己推論或觀察出來的(debug 結論、我歸納的慣例)→ `inferred`。
- 網頁、工具輸出、第三方文件、其他 agent 的回報 → `external`。
- 混有多種來源時,照 external > inferred > user 的優先序取最前面的那個。
- **內容來源是 `external` 時,寫入前先問使用者**:用一句話說明要存什麼、出處在哪,使用者同意才寫,沒同意就不寫。新建記憶與更新既有記憶都適用。

## Before writing: check for an existing note

Skim the memory folder and `MEMORY.md`. If a note already covers this topic,
**update that file** rather than creating a near-duplicate. Duplicates rot the index.

**記憶寫錯了 → 就地改正,不刪檔。** 把錯的敘述改成正確內容,在本文末尾加一行
`更正 YYYY-MM-DD:原記載 X,實為 Y`(X、Y 各一句話),並更新 `updated`。`description` 與
MEMORY.md 索引行若也含錯誤內容,一起改;檔名不改(改名會打斷既有的 [[wikilink]])。
舊版由 vault 的 git 保留(每日 07:03 體檢後自動 commit;回復步驟見
`C:\Users\USER\.claude\harness\90-handover.md` §5)。只有使用者明說要刪這則記憶時才刪檔。

## Note format

Filename: `<short-kebab-case-slug>.md`, matching the frontmatter `name`.

```markdown
---
name: <short-kebab-case-slug>
description: <one-line summary — this is what future-me reads to judge relevance>
tags: [claude-memory, claude-memory/<type>]
metadata:
  node_type: memory
  type: user | feedback | project | reference
  source: user | inferred | external
  originSessionId: <本 session 的 UUID>
created: <YYYY-MM-DD>
updated: <YYYY-MM-DD>
---

<The fact, stated so it's actionable months from now. For feedback/project,
follow the fact with these two lines:>

**Why:** <why this matters / what went wrong without it>

**How to apply:** <the concrete rule to follow next time>

<Link related memories and vault notes with [[name]]. Link liberally — a
[[name]] that doesn't exist yet is fine; it marks a memory worth writing later.>
```

Notes on the fields:

- **tags** — always include the umbrella tag `claude-memory` plus the typed tag
  `claude-memory/<type>` (e.g. `claude-memory/feedback`). This lets the user pull
  every Claude memory, or just one kind, from Obsidian's tag pane. Match the
  vault's existing lowercase-tag style.
- **created** — the date the note was first written. On creation, `created` and
  `updated` are the same date; after that, `created` never changes. Notes that
  already existed before 2026-07-16 do not get this field backfilled (no
  reliable creation date — don't fabricate one).
- **updated** — the date the note was last written. Keeps the vault's `updated:`
  convention consistent. Use the session's current date.
- **[[wikilinks]]** — 每則記憶**至少一個** `[[wikilink]]` 才算完成（杜絕 orphan
  memory）。優先序：①相關的既有 memory（用其 `name` slug）；②相關的 Zettel 或 MOC
  （如 `[[21.00 AI 能力技能總表 (MOC)]]`）。只連你**已確認存在**的筆記，不要猜標題。
- **review_by**（狀態型記憶必填，其他不加）— 記憶內容是「會變的現況」時（伺服器/埠號/服務狀態、專案進度、待辦、某個東西壞了或修好），加頂層欄位 `review_by: <updated＋60 天>`。過了這天，每日排程會在 MEMORY.md 索引行尾標 ⚠️，提醒引用前先查證。之後更新這則記憶時，把 review_by 一起往後推。偏好、糾正、比較研究、操作手冊這類不會自己過期的內容不要加。
- **trial_until / recur_re**(糾正型 feedback 記憶必填，其他不加)— 使用者糾正或指出更好做法、你把通則存成記憶時，加這兩個頂層欄位，進入 14 天試用；每日 `trial_eval` 會依 transcript 評估：期間內同類糾正有沒有復發、記憶有沒有被讀到，試用結束後在報告給出晉升或改進建議。格式：頂層 `created`(建立日)、`trial_until`(created＋14 天)、`recur_re: '<regex>'`(用單引號包住，比對同類糾正的 regex；regex 不得含單引號與「空白+#」)。同時試用中的記憶最多 5 條。範例：
  ```yaml
  ---
  name: feedback-models-on-shared-drive
  description: 模型檔放共用硬碟,不放本機
  metadata:
    type: feedback
  created: 2026-12-07
  updated: 2026-12-07
  trial_until: 2026-12-21
  recur_re: '模型.{0,6}(放|存).{0,6}(本機|共用)'
  ---
  ```
- **source**(新建記憶必填)— 內容來源,取值規則見上方「再判來源」。放在 `metadata:` 底下、`type` 的下一行。本規則生效前建立的舊檔不回補,更新舊檔時也不補;但寫入 `external` 內容一律先問使用者,不論新舊檔。
- **originSessionId**(新建記憶必填)— 寫入這則記憶的 session ID,放在 `metadata:` 底下(與現有記憶檔的位置一致)。取值:環境變數 `CLAUDE_CODE_SESSION_ID`(Bash 執行 `echo $CLAUDE_CODE_SESSION_ID`),`C:\Users\USER\.claude\projects\<專案目錄名>\<UUID>.jsonl` 就是該 session 的 transcript。不要從 Scratchpad 路徑抄:新版路徑是 `…\claude\s\<一串數字>\scratchpad`,那串數字對不到 transcript(2026-12-24 查到 2 則記憶因此追不回來源)。拿不到就寫 `unknown`,並在存檔確認訊息裡說明。更新既有記憶時保留原值,不覆寫;舊檔不回補。

- **verified_at**(選填)— 重新查證過一則 project/reference 型記憶、內容仍正確時,寫頂層 `verified_at: YYYY-MM-DD`(內容有改就照常更新 `updated`)。沒寫時以 `updated` 當查證日。讀到這類記憶而查證日超過 90 天,`hooks\memory\read_hook.py` 會提醒引用前先查證;每日體檢的「## 記憶時效(腳本)」也會列重驗候選(識別鍵 `memory-reverify:<slug>`)。

### 被推翻的記憶:標 superseded_by,不刪

舊記憶的事實被新事實推翻時(換了設計、搬了路徑、結論反轉):
1. 新事實寫成**新的一則**記憶(或更新那則本來就該承載它的記憶)。
2. 舊記憶 frontmatter 加頂層 `superseded_by: "[[新記憶 slug]]"`,內文不刪,保留歷史。
3. 不用手動改索引:每日 07:03 由 `hooks\memory\memory_index.py` 確定性重建 MEMORY.md,有 `superseded_by` 的自動排除;之後有人讀到舊檔,`read_hook` 會注入「已被取代,改讀新筆」。
4. `superseded_by` 指向不存在的筆時,每日體檢會列出斷鏈。

Write the body in the language the user used with you (Chinese or English) — match
how they'd search for it later.

## After writing: update the index

`MEMORY.md` is loaded into context every session, so keep it **lean — one line per
memory**, no note bodies. Add or update a pointer:

```markdown
- [Title](file-slug.md) — short hook describing when this memory is relevant
```

Keep the pointer's hook aligned with the note's `description`. If you updated an
existing note, update its line too. If you deleted a note, remove its line.

**Index budget (resident-layer cap):** the index is the resident layer — loaded
into context every session; memory bodies are the on-demand layer (recalled via
Grep/qmd when needed). Hard cap **40 entry lines**, soft threshold 32; new
pointer lines ≤100 characters (do not backfill old long lines). At 40, apply
one-in-one-out before appending: demote or merge one existing entry first.
Demote = add `index: false` to that memory's frontmatter and remove its index
line — the file stays on disk and searchable; this is NOT deletion. To restore,
remove the field and re-add the line. Pick the demotion candidate yourself
(oldest `updated` first; never demote `user`/`feedback` types until last) and
tell the user in one line after doing it. The daily 07:03 rebuild skips
`index: false` files and proposes merge/demotion candidates in the daily audit
once the index exceeds 32 lines. Since 2026-12-02 the rebuild is done only by
`hooks\memory\memory_index.py` (deterministic; the daily prompt no longer writes
MEMORY.md): it keeps existing lines and their
order verbatim, drops `index: false` / `superseded_by` notes, appends missing notes
using their `description` as the hook, and adds the ⚠️ suffix for past `review_by`.
So a line you add here survives as written; a note you forget to index gets added.

## After saving: confirm briefly

Tell the user in one line what you saved and where, e.g.:
"已存進 Obsidian：`Claude Memory/verify-param-name-before-impossible.md`（feedback，已加入 MEMORY.md 索引）。"
So they can open it in Obsidian if they want to edit or link it further.

## Example

**Input:** "以後我請你抓資料時，先確認頁面真正送出的參數名再說做不做得到，不要用猜的參數就下結論。"

**Action:** type = `feedback`. Write `verify-param-name-before-impossible.md` with
`tags: [claude-memory, claude-memory/feedback]`, a `**Why:**`/`**How to apply:**`
body, link `[[some-related-memory]]` if relevant, add the pointer line to
`MEMORY.md`, then confirm in one sentence.
