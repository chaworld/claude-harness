# 30 — 標準化派工 Prompt 模板

STATUS: final
讀者:指揮官。用法:①選模板 ②填空(`{…}` 全部填掉,不留花括號)③**整段逐字貼入 Agent 工具的 prompt**。④每個模板第一行是「第 N 次嘗試」,填數字,不要刪(10-dispatch §2 第 4 條)。
關鍵認知:subagent 是 fresh context,**看不到主對話、看不到 harness 檔**——它需要知道的一切都必須在派工單裡。
Agent 呼叫參數:T1→`subagent_type:"scout"`;T2/T3→`subagent_type:"implementer"` + `model` 依 10-dispatch §3(要用 MCP 工具或上網才用 `general-purpose`);T4→`general-purpose`;T5/T6→`subagent_type:"verifier"`;T7→`subagent_type:"code-test"` + `model:"sonnet"`(固定;禁用 haiku,也不必與實作者錯開:code-test 不下判定,判定由 T5 verifier 負責(verifier 一律 sonnet,10-dispatch §8))(**不可派給 verifier**:T7 要在沙盒裡動手,verifier 是唯讀角色,見 10-dispatch §1)。

## 共同回報格式(每張派工單尾端自帶,不靠 subagent 自覺)

```
【回報格式(嚴格遵守)】
- 第一行:一句話結論。
- 成果與依據:條列,每條附 絕對路徑:行號。
- 全文 ≤30 行;任何代碼引用 ≤5 行,超過改用 path:line 指位。
- 結尾三節:「設計決策:」(我在 X 與 Y 之間選了 X,因為 Z;真的沒有分岔才寫「無替代方案」)、「未完成/未確認:」、「範圍外發現:」(後兩節沒有就寫「無」)。「未完成/未確認」每條開頭標 `[GAP]`(需要但查不到、派工單沒給的資訊)或 `[ASSUMPTION]`(派工單沒寫清楚、你自行採用的解讀)。
```

---

## T0 計畫卡(指揮官在回覆中輸出,不貼進 Agent prompt;規則見 CLAUDE.md 鐵律 12、10-dispatch §0)

```
【計畫 v{n}】{工作名稱}
做完你會看到:{終態,一句話}
怎麼證明:{驗收證據}
不能弄壞:{須保住的東西}
我的假設:{逐條;不做:{對不回需求的項目}}
步驟:{依序列出;有派工就依波次寫:波次 角色(model)交付物}
隱含需求(要派工才寫):{逐條,標來源 ①–④;41-lessons 命中的 L 編號寫這裡}
編隊(要派工才寫):{型態 F1–F9}|agent {N}(另 D2/D7 追加 {k},沒有寫 0)|最大並行 {P}
```

F6 問答不用出卡,F7 小修只寫一行,例:`【計畫】改 {檔案} 的 {什麼} → 自己實跑(符合 CLAUDE.md 鐵律 3 才加 verifier)`。W0 回報後 WU 或型態有變 → 版本號 +1 重出,並標出差異。

**填好範例**:
```
【計畫 v2】報表頁加「匯出 CSV」
做完你會看到:報表頁多一個「匯出 CSV」按鈕,下載的檔案用 Excel 打開不亂碼
怎麼證明:新測試 test_csv_bom 通過;實際匯出一次,檔頭有 UTF-8 BOM
不能弄壞:既有報表頁行為與既有測試
我的假設:匯出目前篩選後的資料,不是全表;使用者用 Windows Excel 開檔;不做:xlsx 匯出
步驟:W0 scout 找報表查詢與路由 → W2 實作(sonnet)→ W3 code-test 突變測試 → W4 verifier(sonnet)
隱含需求:新行為要有新測試(①D2)、README 補用法(①D5)、要過 ruff 關卡(②pyproject)
編隊:F8 單一實作|agent 3(另 D2 追加 1)|最大並行 1
```

---

## T1 搜尋研究(scout;唯讀,不許動檔案)

```
第 {N} 次嘗試{;N 大於 1 必填:上次失敗的原因假設 + 這次派工的差異(10-dispatch §6)}
【目標】{要回答的單一問題,一句話}
【背景】{為什麼要查;已知線索:路徑/關鍵字/大約位置}
【範圍】搜尋範圍限 {目錄};不要碰 {排除項}。
【驗收條件】
1. 回答【目標】的問題,每個結論附 絕對路徑:行號。
2. 若未找到,列出實際搜過的 pattern 與路徑(證明覆蓋率),明說「未找到」。
3. 不提實作建議,不修改任何檔案。
【回報格式(嚴格遵守)】(貼上共同回報格式)
```

**填好範例**:
```
【目標】找出 eye_hand_foot 專案裡模型權重檔的載入點:哪些函數、吃哪個路徑或環境變數。
【背景】要把權重路徑改成可設定;已知程式碼在 D:\python_code\eye_hand_foot,關鍵字可能是 torch.load / load_state_dict / .pth。
【範圍】搜尋範圍限 D:\python_code\eye_hand_foot;不要碰 venv、__pycache__、資料集目錄。
【驗收條件】
1. 列出每個載入點:絕對路徑:行號 + 一行說明(函數名、路徑來源是硬編碼/參數/env)。
2. 若某載入點的路徑來源追不到,明說「未確認」並附你搜過的 pattern。
3. 不提實作建議,不修改任何檔案。
【回報格式(嚴格遵守)】…
```

> 銜接規則:scout 回報的 path:line 結論,由指揮官**逐條貼入**下一張派工單(T2/T3)的【背景】;不得只寫「詳見 scout 回報」——實作者看不到 scout 的對話。

---

## T2 功能實作(implementer;model 依 10-dispatch §3)

```
第 {N} 次嘗試{;N 大於 1 必填:上次失敗的原因假設 + 這次派工的差異(10-dispatch §6)}
【目標】{要新增/修改的行為,一句話}
【背景】{為什麼;相關檔案與現況:path:line;既有慣例:測試怎麼跑、風格參考哪個檔}
【範圍圍欄】in-scope:{可改的檔/目錄};out-of-scope:{明列不可碰的}。動到 out-of-scope = 任務失敗。所有指令的工作目錄設在 repo 根目錄(Push-Location 包在 try/finally,或用絕對路徑);不得在其他目錄執行測試(L243)。
【單向門】{本任務會產生的不可逆或對外副作用,逐條列出並各附還原方式;四類:①寫入真實 repo 或使用者資料 ②推播或任何對外送出(webhook、email、HTTP POST、git push)③刪除或覆蓋檔案 ④修改使用者環境(hook、排程、settings、對裝置送輸入)。一條都沒有就寫「無」。例:「④改 hooks\notify-phone.ps1 → 還原:用動手前的備份 Copy-Item 蓋回」}
  有任何一條時:開發與測試一律打隔離目標——暫存目錄、假 webhook 或 DRYRUN 開關、測試用 repo,不得對真實目標跑測試。會被系統自動觸發的檔案(hook、排程)也算真實目標:在副本上開發與測試,驗收 PASS 後才替換正本。
【品質關卡】{專案根目錄}\.claude\quality.json:{存在|不存在|不適用(repo 未受信任,見 T5 信任邊界)}。寫「不存在」時,下面【驗收條件】第 1 條固定為:「建立 {專案根目錄}\.claude\quality.json,至少含 lint 或 type check 指令一條、測試指令一條(格式見 C:\Users\USER\.claude\scripts\quality.example.json),指令範圍限本任務 in-scope 的檔案或目錄;`pwsh -NoProfile -File C:\Users\USER\.claude\scripts\quality-gate.ps1 -Root {專案根目錄}` 輸出「關卡結果:通過」」,其餘條件依序往後編號,並把 `.claude\quality.json` 加進【範圍圍欄】的 in-scope。
【驗收條件】(verifier 會逐條實測,寫可判定的)
1. {行為描述:給輸入 X 應得輸出 Y}
2. 新增測試 {建議測試位置/命名},執行 {測試指令} exit 0。測試 mock 或 stub 外部呼叫時,斷言傳給外部的完整參數(argv、路徑、URL),期望值寫字面值或由測試自己組出,不引用實作裡的常數或變數。{修正既有 bug 且使用者沒要求新增測試時,本條整條換成「不新增、也不修改任何測試檔;回報列出建議補的測試:輸入與期望結果」(20-judgment 表二 D2);否則刪掉這個括號}
3. 既有測試不退步:{全套測試指令} exit 0。
4. 無殘留 TODO/debug print。
【完成定義】你只能回報「已實作,待驗收」;是否完成由指揮官驗收後決定,不得自行宣告完成。
【突變探測】派 verifier 前,指揮官依 20-judgment 表二 D2 的 T7 觸發條件決定是否先派一輪 T7(code-test,固定 sonnet);有派時,證據包附進 T5,由同一次 verifier 一起判定。
【回報格式(嚴格遵守)】(貼上共同回報格式)
```

**填好範例**:
```
【目標】photo_sel CLI 新增 --min-score 參數:低於分數門檻的照片不進入輸出清單。
【背景】入口在 D:\python_code\photo_sel\main.py:35 的 argparse 區;評分已存在 score_photo()(scoring.py:12);測試用 pytest,測試在 tests\。
【範圍圍欄】in-scope:main.py、scoring.py、tests\、.claude\quality.json;out-of-scope:模型檔、requirements.txt、其他一切。
【單向門】無(只讀樣本目錄、只印清單;不寫入使用者資料、不對外送出、不刪檔、不動環境)。
【品質關卡】D:\python_code\photo_sel\.claude\quality.json:不存在。
【驗收條件】
1. 建立 D:\python_code\photo_sel\.claude\quality.json,含 `"寫法檢查": "ruff check main.py scoring.py tests"` 與 `"測試": "pytest -q"` 兩條;`pwsh -NoProfile -File C:\Users\USER\.claude\scripts\quality-gate.ps1 -Root D:\python_code\photo_sel` 輸出「關卡結果:通過(2/2)」。
2. `python main.py --min-score 0.8 <樣本目錄>` 輸出只含 score≥0.8 的檔名;不給參數時行為與現在完全相同。
3. 新增 tests\test_min_score.py 覆蓋:有門檻/無門檻/邊界值 0 與 1;`pytest tests\test_min_score.py -q` exit 0。
4. `pytest -q` 全套 exit 0。
5. 無殘留 TODO/debug print。
【完成定義】你只能回報「已實作,待驗收」;是否完成由指揮官驗收後決定。
【回報格式(嚴格遵守)】…
```

---

## T3 代碼重構(implementer;行為不變是硬約束)

```
第 {N} 次嘗試{;N 大於 1 必填:上次失敗的原因假設 + 這次派工的差異(10-dispatch §6)}
【目標】{重構什麼、成什麼形狀,一句話。不新增任何行為}
【背景】{重複/壞味道在哪:path:line;呼叫方有哪些(先派 scout 查好再填)}
【範圍圍欄】in-scope:{…};out-of-scope:{…}。
【行為不變證明義務】
1. 重構前先跑 {測試指令} 記錄基線(哪些過、哪些本來就失敗)。
2. 重構後同指令結果與基線完全一致;不得修改任何既有測試的斷言。
3. 若沒有測試覆蓋:先補「特徵測試」鎖住現行為,再動手。
【驗收條件】
1. {重複邏輯} 收斂到 {單一位置};舊呼叫點全部改走新路徑(列出每個呼叫點 path:line)。
2. 基線對照通過(上述證明義務)。
3. 淨行數不增加(重構加碼 = 可疑)。
【完成定義】你只能回報「已實作,待驗收」;是否完成由指揮官驗收後決定。
【回報格式(嚴格遵守)】(貼上共同回報格式)
```

**填好範例**:
```
【目標】把 photo_sel 中三處重複的 EXIF 讀取邏輯抽成 exif.py 的單一函數 read_exif(path)。不改任何行為。
【背景】重複在 main.py:58、scoring.py:44、export.py:21(scout 已確認呼叫方僅此三處)。
【範圍圍欄】in-scope:上述三檔 + 新檔 exif.py + tests\;out-of-scope:其他一切。
【行為不變證明義務】重構前跑 `pytest -q` 記錄基線 → 重構後結果須與基線完全一致;EXIF 讀取目前無直接測試 → 先補 tests\test_exif.py 特徵測試(對 tests\fixtures 樣本圖,鎖現值)再動手。
【驗收條件】1. 三處呼叫點全走 read_exif()(附 path:line);2. 基線對照一致 + 新特徵測試 exit 0;3. 淨行數不增加。
【完成定義】…(同上)
【回報格式(嚴格遵守)】…
```

---

## T4 代碼審查(general-purpose;審查者不改碼)

```
第 {N} 次嘗試{;N 大於 1 必填:上次失敗的原因假設 + 這次派工的差異(10-dispatch §6)}
【目標】審查 {變更範圍:diff/檔案清單},找正確性缺陷與明確的簡化機會。
【背景】{這次變更要達成什麼(原任務一句話);怎麼跑測試}
【審查重點】{本次特別要盯的 1–3 點,如:邊界值/資源釋放/錯誤處理}
【驗收條件】
1. 每個 finding:嚴重度(BLOCKER=會出錯的邏輯/MAJOR=風險或明顯壞味道/MINOR=小疵)+ 絕對路徑:行號 + 一句缺陷描述 + 具體失敗情境(什麼輸入會壞)。
2. 猜測性 finding 要標「未驗證」;能用一條指令驗證的,驗證後再報。
3. 不修改任何檔案;沒有 finding 就明說「無發現」,不硬湊。
【回報格式(嚴格遵守)】(貼上共同回報格式;findings 由重到輕排序)
```

**填好範例**:
```
【目標】審查 photo_sel 本次 --min-score 變更(main.py、scoring.py、tests\test_min_score.py 的新 diff)。
【背景】變更目的:分數門檻過濾;測試指令 `pytest -q`。
【審查重點】1) 門檻比較的邊界(>= 還是 >)與文件是否一致;2) score 為 None/NaN 時的行為;3) argparse 預設值是否改變無參數時的舊行為。
【驗收條件】(同模板)
【回報格式(嚴格遵守)】…
```

---

## T5 驗收(verifier;實作的子代理不得替自己填這張。主對話自己實作時由主對話填,驗收條件照任務原始要求寫,不照自己的實作寫)

```
第 {N} 次嘗試{;N 大於 1 必填:上次失敗的原因假設 + 這次派工的差異(10-dispatch §6)}
【驗收對象】{實作者宣稱完成的東西,一句話 + 成果檔案清單(絕對路徑)};code-test 證據包:{manifest.md 絕對路徑,沒有寫「無」};設計文件:{絕對路徑,沒有寫「無」}
【驗收清單】(逐字複製原派工單的【驗收條件】,不增不減)
1. {…}
2. {…}
【執行要求】
- **第一步先跑品質關卡**:執行 `pwsh -NoProfile -File C:\Users\USER\.claude\scripts\quality-gate.ps1 -Root {專案根目錄} -Changed {本任務變更檔,逗號分隔,相對於契約根目錄}`(削弱:條目的 `when` 只列該測試直接讀取或執行的檔,變更檔若經由未列入 `when` 的路徑影響某測試,該測試不會跑;補償:下一條所列三個條件跑全套),把總表每條的回傳碼逐條列進判定表。輸出「關卡結果:不通過」= 該項 FAIL;輸出「關卡結果:略過」= 本專案無 `.claude\quality.json` 契約檔,必須在 VERDICT 行後加註「本專案無品質關卡,以下判定僅涵蓋人工檢查項」。
- 變更檔清單由指揮官在派工單列出;派工單沒有列出本任務變更檔清單、或變更涉及 hook 接線(`settings.json`)、或派工單註明是合併前最後一次驗收 → 不帶 `-Changed`,跑全套。
- **信任邊界(硬性)**:專案來源非使用者本人或已知可信來源時(clone 自陌生 repo、第三方樣板、下載的壓縮檔)**禁止執行品質關卡**,改為人工檢查並在 VERDICT 行後加註「repo 未受信任,略過品質關卡」。理由:品質指令本身會執行 repo 內程式碼(pytest 載入 conftest.py、npm test 跑 package.json scripts),閘門隔離不了這件事;且 `quality-gate.ps1` 會從 `-Root` 向上搜尋契約檔並以 `Invoke-Expression` 執行其內容(`:18-29`、`:74`),契約檔來自 repo 時等同執行 repo 作者的任意指令。
- **關卡通過不等於檢查項真的過**:關卡目前只看回傳碼、不看輸出內容(`quality-gate.ps1:75`),指令若沒設定回傳碼會被判成通過(見 L52)。判定表每條都要附關鍵輸出,不能只抄回傳碼。
- 設計文件不是「無」時:先 `Test-Path` 確認存在(不存在 = 判定表加一條「設計文件」FAIL);再逐節對照成果找 4 類 drift,每類一條列進判定表:①缺功能:文件寫了、程式沒有 ②結構不全:資料結構缺文件指定的欄位 ③偷懶寫死:文件要動態邏輯,程式寫死值 ④架構偏離:用了與文件不同的模式或函式庫。另查反向:程式有、文件沒提的對外行為也算 drift。每條 drift 須已依 D5 處理(改碼或回寫文件附原因),未處理 = FAIL。只報差異,吻合的不列。
- 讀成果:從磁碟讀成果檔案,核對內容與清單、宣稱一致;由腳本或指令產生的檔,另外確認存在、非空、結尾完整。
- 清單中的指令親自執行,記錄 exit code 與關鍵輸出。
- 每條依 verifier 定義的六級判定給一級,附「方式@環境」與證據;證據拿不到給 BLOCKED 或 UNVERIFIABLE,絕不給 PASS。
- 有 code-test 證據包時:讀 manifest 的 S0、SE 列,親自重跑 S0 掃描指令和 `code-test-se-snapshot.ps1 -Compare`(只輸出到 stdout,不寫檔)。缺列、S0 非 0、或 SE 差異非 0 又沒有還原後的快照 → 判定表另加一條「證據包衛生」判 FAIL;這條不記實作者失敗(10-dispatch §5 E3 反例),由指揮官補派 T7。
【回報格式】依 verifier 定義:第一行 `VERDICT: PASS(n/n)` 或 `VERDICT: FAIL(a PASS / b PARTIAL / c FAIL / d BLOCKED / e NOT-REACHABLE / f UNVERIFIABLE)`;表格:| # | 條件 | 判定 | 方式@環境 | 證據 |;PASS 以外附最小復現。全文 ≤45 行。
```

**填好範例**:
```
【驗收對象】--min-score 功能實作;成果:D:\python_code\photo_sel\main.py、scoring.py、tests\test_min_score.py。
【驗收清單】(複製 T2 範例的 5 條,一字不改)
【執行要求】(同模板)
【回報格式】(同模板)
```

---

## T6 驗證秘密未外洩(verifier;指令層級禁令,見 20-judgment H8 / 41-lessons L42)

```
第 {N} 次嘗試{;N 大於 1 必填:上次失敗的原因假設 + 這次派工的差異(10-dispatch §6)}
【驗收對象】{哪個秘密(如 GEMINI_API_KEY,存於 path)要確認沒有外洩到哪些檔案/範圍}
【硬性限制(不可違反,不論下面驗收條件怎麼寫)】
- 只能用回傳布林值/計數的指令判定有無外洩,例如:
  grep -qF "$SECRET" <file> && echo LEAK || echo CLEAN
  grep -c "$SECRET" <file>
  [ -n "$VAR" ] && echo SET || echo UNSET
- 禁止會把秘密值或其片段印進你自己工具輸出的指令:cut、head -c、grep -o/--only-matching、
  sed -n、awk '{print...}'、base64 -d、PowerShell .Substring()/[0..N] 切片、printenv、
  env(裸用或配 grep)。即使你打算在回報裡遮罩,指令執行當下就已經外洩,回報措辭補救不了。
- 需要確認秘密檔的格式(例如檢查 .env 是否為空)時,也不讀本體(不用 Read、cat),改用只回布林值或計數的指令:`[ -s <file> ] && echo NONEMPTY || echo EMPTY`、`grep -cE '^[A-Za-z_][A-Za-z0-9_]*=.+' <file>`(有幾個變數有值)。
【驗收清單】
1. {逐條列出要檢查「不得出現該秘密」的檔案/目錄,每條用上述安全指令判定}
2. {…}
【回報格式】第一行 `VERDICT: PASS(n/n)` 或 `VERDICT: FAIL(a PASS / b PARTIAL / c FAIL / d BLOCKED / e NOT-REACHABLE / f UNVERIFIABLE)`;證據欄只能寫「LEAK/CLEAN」或計數,絕對不可貼出秘密值本身(即使只是片段);全文 ≤25 行。
```

**填好範例**:
```
【驗收對象】GEMINI_API_KEY(存於 D:\dgx\.env)不得出現在 D:\dgx\graphify-out\ 下任何檔案、CLAUDE.md、.claude\settings.json。
【硬性限制】(同模板)
【驗收清單】
1. `grep -qrF "$GEMINI_API_KEY" D:\dgx\graphify-out D:\dgx\CLAUDE.md D:\dgx\.claude 2>/dev/null && echo LEAK || echo CLEAN` → 應為 CLEAN。
【回報格式】(同模板)
```

---

## T7 探測蒐證(code-test,只用於交付物含程式碼的任務;`model` 固定 sonnet;實作者本人永遠不得執行這張)

```
第 {N} 次嘗試{;N 大於 1 必填:上次失敗的原因假設 + 這次派工的差異(10-dispatch §6)}
【探測對象】實作檔:{絕對路徑};本次新增測試:{絕對路徑};測試指令:{指令}
【為什麼做這張】verifier 是唯讀的,需要先動手(弄壞程式、渲染、觸發)才能驗的項目由你在沙盒裡做完,留下原始證據;判定由 verifier 依你的證據包另外做。
【不屬於這張】產出交付物(使用者要的截圖總覽、合成圖、報告、安裝包、文件),以及修改程式。截圖只當證據存在 raw\;合成、排版、打包另派實作者(T2),再走一般驗收。
【沙盒目錄】{session scratchpad}\code-test-sandbox\{任務名}\(所有寫入只准在這裡)。所有測試指令的工作目錄設在沙盒副本根目錄(Push-Location 包在 try/finally);不得在其他目錄執行 pytest(L243)。
【複製規則】任何把專案或資料夾複製進沙盒的步驟,一律排除 .git、venv、.venv、node_modules、build、dist,以及秘密檔 .env、.env.*、*.pem、*.key、*.p12、*.pfx、*.jks、*.keystore、credentials*。測試需要環境變數時用 monkeypatch、conftest 或假值,不複製真檔;少了被排除的檔就跑不起來 → 停手,寫進「未完成」。測試用 pytest 時,設 `PYTEST_DEBUG_TEMPROOT=<沙盒>\tmp` 或加 `--basetemp=<沙盒>\tmp`,不讓 tmp_path 落到沙盒外(L247)。
複製完立刻跑 S0 秘密檔掃描,輸出直接寫檔(不手抄):
(Get-ChildItem -LiteralPath <沙盒> -Recurse -Force -File -Include .env,.env.*,*.pem,*.key,*.p12,*.pfx,*.jks,*.keystore,credentials* | Measure-Object).Count
結果非 0 → 刪掉那些副本後再掃一次,兩次輸出都存進證據包;manifest 必有 S0 列。
【要做的探測】(只做勾選的項目)
[ ] 突變測試:依【複製規則】複製專案到沙盒並跑完 S0,先證明測試跑的是副本,再依序弄壞三處(判斷條件反過來、拿掉一處邊界處理、回傳值變空),每次只壞一處、跑測試、存輸出、還原副本。
[ ] 渲染:把 {成果檔} 複製到沙盒(記錄兩邊 SHA256),對副本匯出 {PDF/PNG/截圖}。
[ ] 端到端觸發:只做【允許觸發】列出的動作,觸發前後用同一組指令各探測一次。
[ ] 副作用盤點與還原(有端到端觸發、或要啟動任何程式時必勾):開工前、收工前各跑一次
    pwsh -NoProfile -File C:\Users\USER\.claude\scripts\code-test-se-snapshot.ps1 -Sandbox <沙盒> -Project <專案根> -Out <沙盒>\SE_before.json(收工前改 SE_after.json)
    再跑 -Compare <沙盒>\SE_before.json <沙盒>\SE_after.json > <沙盒>\SE_diff.txt;
    差異非 0 → 做還原,再拍一次 SE_after2.json 並重比。裝置或模擬器狀態另用 {查詢指令} 前後各查一次(例:adb shell pm list packages -d、DB 檔 SHA256),輸出存檔。
【允許觸發】{逐條列出;沒有寫「無」。推播、發信、付費 API、push 不得列入(41-lessons L26)}要啟動入口程式時,指揮官派工前先 grep 入口檔的 `webbrowser|VideoCapture|smtplib|Popen|messagebox|subst`,命中的逐條寫在這裡,決定允許或改用 stub;允許的話,派工前一行先告訴使用者(例:測試會短暫開瀏覽器)。
【對應驗收條件】{每項探測對應 T5 驗收清單第幾條}
【回報格式】依 code-test 定義:第一行 `EVIDENCE: <沙盒>\manifest.md(n 項)`;不得給 PASS/FAIL。
```

**判讀**:突變測試由 verifier 依 manifest 判定;任一處弄壞後測試仍全綠 = 該處沒有有效測試,verifier 判 FAIL 並指出 path:line。存活的突變若 verifier 能用讀碼或記憶體重探證明對外行為等價(例:只改錯誤訊息、例外型別不變),該處記為「等價突變」不計入 FAIL,證據欄附等價理由與重探輸出;證明不了才判 FAIL(L246)。code-test 證明不了測的是副本時(例如套件以 editable 模式安裝,測試會載入原始碼),退回舊做法:派 general-purpose 原地弄壞再還原,附 `git status --porcelain` 或檔案雜湊證明已還原。

**填好範例**:
```
【探測對象】實作 D:\python_code\photo_sel\scoring.py;新增測試 tests\test_min_score.py;測試指令 `pytest tests\test_min_score.py -q`。
【沙盒目錄】C:\Users\USER\AppData\Local\Temp\claude\<session>\scratchpad\code-test-sandbox\photo_sel_min_score\
【要做的探測】[x] 突變測試:scoring.py:31 的 `score >= threshold` 改成 `>`;拿掉 threshold 為 0 的特判(scoring.py:28);讓 score_photo() 直接回 0。
【允許觸發】無
【對應驗收條件】突變三處 → T5 第 3 條「新增測試覆蓋」
【回報格式】(同模板)
```

---

## T8 設計文件、T9 設計審查

2026-11-25 起搬到 skill `design-review`(`C:\Users\USER\.claude\skills\design-review\SKILL.md`),編號 T8、T9 保留在該 skill 內。

---

## 派工前檢查(指揮官)

- 驗收條件裡的指令、預期數字、字面字串,派出前在已知正確的資料(或現況)上實跑一次,回傳碼與輸出符合預期才派;「不得出現 X」類條件先 grep 派工單自附的骨架與範例,確認不互相衝突;數量、編號類先用指令列舉,不憑記憶寫(L14、L33、L120、L129、L145、L170、L194、L241)。
