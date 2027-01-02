---
name: doc-distiller
description: 把講義、課本、PDF、投影片、手冊、規範、筆記、技術文件蒸餾成另一個 Claude skill 的可重複流程，支援課程助教（提示階梯、不給作業答案）與參考知識（直接回答並附出處頁碼）兩種模式。使用者想把某份文件「做成 skill」「蒸餾成 skill」「做成課程助教」「做成知識庫 skill」「讓 Claude 依這份文件回答」時使用，即使沒說「蒸餾」。也用於維護已用這個方法做出的 skill，例如加章節、來源改版重轉、校對頁碼、跑 lint 驗收、部署到 skills 目錄、測試題設計。
---

# 文件蒸餾成 skill（doc-distiller）

把一批來源文件（PDF 為主）轉成精簡、附頁碼、可校對的 markdown 章節檔，打包成一個 skill。模型不用訓練，使用者提問時才載入對應章節。

## 先選模式（階段 0 要確認）

| 項目 | tutor（課程助教） | reference（參考知識） |
|---|---|---|
| 對象 | 修課學生 | 需要查規格、手冊、規範的人 |
| 回答方式 | 提示階梯，引導自己解題 | 直接回答並附出處頁碼 |
| 作業或考題 | 不給答案 | 不適用 |
| 文件沒寫 | 回「講義沒提到」，建議問老師 | 回「文件沒寫」，建議去哪裡查，不自己補 |
| 章節檔專屬標題 | 解題步驟、講義例題 | 操作步驟、範例 |
| 範本 | `templates/SKILL-tutor.md`、`templates/chapter-tutor.md`、`templates/test-questions-tutor.md` | `templates/SKILL-reference.md`、`templates/chapter-reference.md`、`templates/test-questions-reference.md` |

判斷不出來就問使用者；兩種都要就做成兩個 skill。原因：兩種模式的回答規則互相衝突（一個不給答案、一個要直接給），混在同一個 SKILL.md 模型會搖擺。

## 核心原則（細節與理由在 `references/design-principles.md`）

- 一份來源集合對一個 skill，章節檔放第三層，所有檔案從 SKILL.md 直接連出，章節檔不再連到別的檔。
- 每條知識附 PDF 頁碼與來源代號；來源沒寫就不補。原因：要讓使用者能回去查證，也避免把模型記憶混進去。
- 規則都寫理由。原因：只寫「必須」，模型遇到邊界情況容易判斷錯。
- skill 內容視為公開，作業或考題解答一律不放。
- 踩坑清單在 `references/pitfalls.md`，動手前先掃過一遍；完整做過的範例見 `references/example-course-tutor.md`。

## 流程（階段 0 到 7）

**0 確認需求**。問清楚：模式、來源（路徑，或要上網找）、skill 名稱（小寫英文加連字號，≤64 字元）、stage 目錄（先在這裡做，不要直接寫進 skills 目錄）、安裝位置（預設 `C:\Users\USER\.claude\skills\<name>\`）。上網下載前先告知檔名、來源、大小並取得同意。產出：確認過的五項需求。判準：使用者明確同意。

**1 盤點來源**。每份 PDF 跑 `pdf_dump.py`，輸出到 `<pages-root>/<來源檔名不含副檔名>/`。看 `summary.json` 的 `suspect_pages`，文字層壞掉的頁改用 `--png` 渲染成圖來看。不要用 Read 工具讀 PDF（本機失敗或回空）。產出：逐頁文字與頁數表。判準：每份 PDF 都有 summary.json，suspect 頁都有處理方式。

**2 定介面**。決定來源代號（如 ch01）、章節檔名（`chapters/ch01-xxx.md`）、引用格式，複製 `templates/distill.json` 與 `templates/glossary.md` 填成初版。產出：distill.json、glossary 初版。判準：每個來源代號都在 distill.json 的 sources 與 chapters 對得上。

**3 範例章**。挑觀念多、題型多的一章：填 `templates/convert-prompt.md`（選對模式分支）並搭配章節模板（`templates/chapter-tutor.md` 或 `templates/chapter-reference.md`）轉檔，再跑 lint 與 page_check，照 `templates/MAINTAINING.md` 的校對清單人工查。原因：先用一章把格式與規則磨穩，再複製到其他章，錯誤才不會乘上章數。產出：第一份通過驗證的章節檔。判準：lint exit 0、page_check rate ≥0.9、人工抽查 ≥5 處頁碼與表格無誤。

**4 批次其餘章**。有子代理就平行；每個寫入者的寫入範圍必須不相交；每波前後各 `snapshot.py take`，事後 `diff`。沒有子代理就依序做。原因：平行寫入若沒快照，事後無法證明沒動到別人的檔。產出：全部章節檔。判準：snapshot diff 只出現預期的新增，其餘都是 ALLOWED 或無差異。

**5 收尾**。填 SKILL.md 範本（`templates/SKILL-tutor.md` 或 `templates/SKILL-reference.md`），合併各章用到的術語進 glossary，寫測試題（`templates/test-questions-tutor.md` 或 `templates/test-questions-reference.md`）、`templates/CHANGELOG.md`、`templates/MAINTAINING.md`。範圍外清單先 grep 所有章節檔與逐頁文字再寫。產出：完整 skill 目錄。判準：lint 無 FAIL。

**6 驗收**。lint exit 0；page_check 用「從原始 PDF 重新抽出」的頁面文字，rate ≥0.9；人工檢查：有無範圍外內容、有無作業解答、範圍外清單有無誤拒、所有 [待確認] 都列進 CHANGELOG 的「已知待確認」。實作者不自我驗收，另派驗收者。產出：驗收報告。判準：全部通過。

**7 部署**。`deploy.py` 部署到 skills 目錄，然後開一個新 session 逐題跑測試題，結果填回測試題檔。原因：新 skill 在當前 session 會熱載入，但乾淨環境才看得出真正的觸發與路由。產出：已部署的 skill 目錄，以及填好結果欄的 tests/test-questions.md。判準：測試題達到驗收標準。

## 維護流程

- 加章節：把新來源加進 distill.json，走階段 2（只補該章）、3、5（路由表與 glossary）、6，CHANGELOG 記一筆。
- 來源改版：用 `pdf_dump.py` 重抽新版，重轉該章，與舊檔 diff，只更新有變動處；更新頁數與版本說明，重跑 lint 與 page_check。
- 出現問題：依症狀找修法，見 `references/design-principles.md` 的「症狀 → 修哪裡」；一次只改一處，改完重跑測試題，並記進 CHANGELOG。
- 每次改動前後用 `snapshot.py` 留證。

## 腳本用法速查

腳本在本 skill 的 `scripts/`。下列寫相對路徑；實際執行時一律用絕對路徑並加 `python -I`，例如 `python -I C:\Users\USER\.claude\skills\doc-distiller\scripts\lint.py <skill_dir>`。exit code：0 通過、1 檢查不通過、2 用法或 I/O 錯誤。共通選項 `--log-dir` 可覆寫 log 位置。

| 腳本 | 用法 | 說明 |
|---|---|---|
| `scripts/pdf_dump.py` | `pdf_dump.py <pdf> <out_dir> [--png PAGES] [--zoom 1.5]` | 逐頁文字寫 p001.txt…，另寫 summary.json；`--png "3,5-7"` 渲染成圖 |
| `scripts/lint.py` | `lint.py <skill_dir> [--report FILE] [--fix-eol]` | 結構、頁碼範圍、用語、EOL、glossary 檢查；有 FAIL 則 exit 1 |
| `scripts/page_check.py` | `page_check.py <skill_dir> --pages-root <dir> [--sample N] [--seed S] [--min-rate R] [--report FILE]` | 抽樣比對引用頁的原文關鍵詞；證據供人工複查 |
| `scripts/snapshot.py` | `snapshot.py take <dir> <out.json>`、`snapshot.py diff <a.json> <b.json> [--allow GLOB ...]` | 檔案雜湊快照與比對，未被允許的差異 exit 1 |
| `scripts/deploy.py` | `deploy.py <stage_dir> <target_dir> [--replace] [--no-lint] [--allow-any-parent]` | 先 lint 再複製並逐檔驗雜湊；已存在須加 `--replace`（舊目錄改名備份） |
| `scripts/logger.py` | 其他腳本內部使用 | 雙通道 log，不單獨執行 |

踩過的坑:
- `page_check.py --report FILE` 不會建 FILE 的上層資料夾，資料夾不存在時跑完整輪才在寫報告時報 io-failure；先 `mkdir` 再跑。
- 在 Git Bash 裡執行要寫 `python -X utf8 -I`：`-I` 會忽略 PYTHONUTF8，中文輸出在 cp950 主控台會亂碼(char-integrity hook 會擋)。
- page_check 的 MISS 多數落在純圖片頁；要判斷是不是真的頁碼錯，先把 MISS 分成「該頁抽得到字 / 抽不到字」，只人工看抽得到字的那幾筆。

## 檔案索引（全部從這裡直接連出）

模板：`templates/SKILL-tutor.md`、`templates/SKILL-reference.md`、`templates/chapter-tutor.md`、`templates/chapter-reference.md`、`templates/convert-prompt.md`、`templates/glossary.md`、`templates/distill.json`、`templates/CHANGELOG.md`、`templates/MAINTAINING.md`、`templates/test-questions-tutor.md`、`templates/test-questions-reference.md`。
參考：`references/design-principles.md`、`references/pitfalls.md`、`references/example-course-tutor.md`。
每個模板開頭有 `<!-- 填寫說明 -->`，填完要刪掉；模板內 `{{...}}` 是要換掉的佔位符。
