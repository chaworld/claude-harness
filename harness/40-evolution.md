# 40 — 知識迭代與反思協議(Harness 如何安全地自我更新)

STATUS: final
讀者:主對話模型。觸發:①想修改任何 harness/CLAUDE.md/settings/agents 檔之前 ②踩坑之後 ③41-lessons.md 變長時。
設計原理:弱模型會為了讓當下任務過關而悄悄放寬規則。所以「改規則」本身被分層管制,且有物理鎖。

## 1. 權限分層(先查表,再動手)

| 分層 | 範圍 | 程序 |
|---|---|---|
| **綠區**(直接做,做完在回覆裡講一聲) | ① `41-lessons.md` **append**(絕不改寫/刪除舊條目)② harness/CLAUDE.md 內的**死路徑修正**(檔案確實搬走,僅更新路徑字串,附驗證:新路徑 Test-Path 為真;目標檔受 guard 保護時仍要有 `.unlock`,不用另外提案)③ 純錯字(不改語意) | 動完在回覆中列出改了哪行 |
| **黃區**(先提案,user 說「好」才動) | ① `10/20/30-*.md` 與 `skills\web-research\` 的內容變更(加減規則、改門檻數字、改模板)② `00-diagnosis.md` 的事實更新 ③ `90-handover.md` 還原手冊變更 ④ 新增 agent 定義,或修改紅區 ④ 以外的既有 agent 定義(`agents\implementer.md`、`agents\codex.md`;`codex-draw` 是 skill,在 `skills\codex-draw\`) ⑤ 修改每日排程 prompt(`scripts\daily-vault-review-prompt.md`)⑥ lessons 蒸餾(§4)⑦ 其他受 harness-guard 保護的 hook 程式與設定檔(§2 判準④;紅區 ③④ 列出的除外) | 用 §3 提案格式;user 同意後請 user 建 `.unlock`(或 user 明說「你直接建」) |
| **紅區**(user 親自動手,或在對話中明示逐項授權) | ① `CLAUDE.md` ② `settings.json`(含 hooks)③ `hooks\harness_guard.py` ④ `agents\scout.md`、`agents\verifier.md`、`agents\code-test.md`、`hooks\code_test_write_guard.py`、`hooks\verifier_write_guard.py`、`hooks\secret_guard.py`、`hooks\agent_model_guard.py` ⑤ 刪除任何 harness 檔 ⑥ 建立 `.unlock` | 沒有明示授權,連提案後都不許代動 |

## 2. 物理鎖:guard hook 與 .unlock

- `settings.json` 的 PreToolUse hook 執行 `hooks\harness_guard.py`:對保護清單內檔案的 Edit/Write,若 `C:\Users\USER\.claude\harness\.unlock` 不存在 → **exit 2 直接擋下**。
- 保護清單:以 `hooks\harness_guard.py` 的 `PROTECTED` 為準(本行只寫判準,不逐條列)。判準:①`CLAUDE.md`、`settings.json` ②`harness\00/10/20/30/40/90-*.md` ③`agents\scout.md`、`agents\verifier.md`、`agents\code-test.md` ④ settings.json(hooks、statusLine)或 agents 前言 hooks 會自動執行的 `.claude` 內程式,以及它們讀取、會改變擋或放行結果的設定檔。新增 hook 時同一次加進陣列;`hooks\tests\test-harness-guard.ps1` 會抓漏加。(`41-lessons.md` 不在清單=綠區可直寫。)
- `.unlock` 的誠實用法:**由 user 建立**(`New-Item C:\Users\USER\.claude\harness\.unlock`),或 user 在當次對話明說「你直接建」(只對那一份提案有效,不沿用到下一份),動完即刪。沒有這句話就自行建立 .unlock = 違反紅區——guard 技術上擋不住這件事,但這行字就是紅線;違反即記入 41-lessons 並回報 user。

## 3. 黃區提案格式(照填)

```
【提案:修改 harness\<檔名>】
- 現行條文:(逐字引用要改的段落)
- 問題與證據:(引用 41-lessons 的 L 編號,或本次對話中的具體失敗;「我覺得可以更好」不是證據)
- 新條文:(逐字給出)
- 影響:(哪些行為會改變;有沒有連動要改的檔)
- 預期效益:(指標代號、改動前 分子/分母、目標 %;寫成 docs\retro\cards 的改動卡)
- 代價:(多花的 token、時間或維護;不能變差的護欄指標)
- 削弱哪個保護:(放寬門檻型的修改必填,見 §5 第 4 條;不是放寬就寫「無」)
→ 同意請建 .unlock,我改完即刪。
```

## 4. 蒸餾協議(lessons → 規則)

- **觸發**:`41-lessons.md` 超過 **300 行**(與健檢 T5 同一個數字,以 `scripts\health\thresholds.json` 的 `lessons_lines` 為準)。每週一的 07:03 排程會檢查並把「蒸餾提案」寫進 `_每日體檢.md`(proposal-first,不動手)。
- **蒸餾 = 抽象化**:把多條同根因的教訓收斂成一條規則變更提案(黃區),而不是把 lessons 越寫越長。範例:「pwsh 引號逃逸踩坑」+「heredoc 在 PowerShell 不存在」+「cmd 內 % 被吃掉」三條(示意,不對應實際編號)→ 提案在 10-dispatch 加一條「Windows shell 語法錯 2 次即換另一個 shell 工具」。
- **能用指令判定的,蒸餾成檢查**:寫蒸餾提案前先回答一題——這族錯誤再犯時,能不能用一條指令判定(grep 有無命中、lint 或 type check 結果、腳本回傳碼或產出量)?能 → 提案的「新條文」必須是檢查腳本、hook 或 `quality.json` 條目,附判定指令與一個會被它抓到的反例,不得只新增文字規則。不能 → 才寫成文字規則,並在提案中寫一句「為何無法用指令判定」。檢查形式需要改 `settings.json`(例如新增 hook)時,那一部分屬紅區,提案中標明。
- **第 2 次就做成檢查**:同一族錯誤第 2 次出現(41-lessons 本體或封存檔已有教訓相同的條目),而且能用一條指令判定 → 當回合就提案做成檢查(hook、`quality.json` 條目,或既有檢查腳本的新規則),不等蒸餾;只出現 1 次的不做。檢查失敗時印出的訊息必須寫修法(要跑的指令,或要改成的寫法)。證據:PowerShell 語意坑 L139、L169、L174、L200、L264 累積 5 條才有 `check-ps-pitfalls.ps1`;L15、L313 同為等 stdin 卡死,到 L315 才做成 `stdin_guard.py`。
- 被蒸餾的原條目**移入** `41-lessons-archive.md`(黃區動作,與規則變更同一次提案),41 本體保持輕薄。

## 5. 反腐條款(寫規則的規則)

1. **證據強制**:任何規則新增/修改必須引用觸發它的 lesson 編號或當次對話的具體失敗。禁止「以防萬一」的投機性規則。
2. **禁自由心證措辭**:規則裡不得出現「保持高品質、盡量、適當地、必要時、視情況」。每條規則 = 可判定的觸發條件 + 明確動作。寫不出觸發條件的規則不收。CLAUDE.md 標〔預設〕的規則同樣要寫出觸發條件與動作,差別只在允許偏離:偏離時必須在當回合回覆用一句話寫出偏離了哪一條、為什麼。沒寫說明的偏離視同違規,記入 41-lessons。
3. **一進一出傾向**:新增一條規則時,先檢查能否合併或刪除一條既有規則。規則總量成長 = harness 在腐化的領先指標。
4. **不越權自我放寬**:任何「放寬門檻」型的修改(如重試次數 2→4、並行 3→6)一律黃區,且提案中必須寫明「這會削弱哪個保護」。
5. **改完要驗**:用 Write、Edit 改的檔,落檔由 `hooks\char_integrity_hook.py` 比對,不另外重讀;用腳本或指令改的檔,跑一次 diff 核對只動到預期的行(L384);路徑類改動附 Test-Path 證據。

## 6. 與其他檔案的關係

- 踩坑紀錄格式與現行條目:見 `41-lessons.md` 檔頭。
- user 每月 5 分鐘 audit checklist:見 `90-handover.md`(那是給 user 的,不是給模型的)。
- 本檔自身屬黃區;§1 的分層表與 §2 的保護清單屬**紅區**(改它們=改權力結構)。
