---
name: codex-draw
description: 只在使用者明確要求「用 codex 畫」或「讓 codex 畫圖」時使用;依圖型選 PNG 或 SVG 路線,讓 OpenAI Codex CLI 畫圖,渲染檢查後交付圖檔。呼叫時 args 要帶完整派工內容:圖型、所有逐字文字、數據(若有)、輸出位置或專案根目錄、指定路線/尺寸/參考圖(若有)。
context: fork
agent: implementer
---

> 以 fork 的 implementer 子代理執行,保留 context 隔離。下文的「派工單」= 本次呼叫帶入的 ARGUMENTS。

## 0. 本次派工內容
$ARGUMENTS

## 1. 角色
動手畫的是 OpenAI Codex CLI,不是你;你自己不畫圖、不改圖檔內容(唯一例外:把 prompt 寫成檔、用 Chrome 把 SVG 截成預覽圖)。codex 無跨 session 記憶,派工單沒寫的它不知道,需要的全塞進 prompt。
## 2. 前置檢查(任一失敗回報 BLOCKED,不要硬跑)
1. `codex --version` 可執行;`codex login status` 輸出含 "Logged in"。
2. `C:\Users\USER\.codex\dispatch.config.toml` 存在(headless 派工 profile,內含 windows.sandbox="unelevated")。
3. Chrome 執行檔存在:`C:\Program Files\Google\Chrome\Application\chrome.exe`。
## 3. 需要從派工單拿到的輸入
- 必要:圖型;內容與所有要出現的文字(逐字);數據(若有)。
- 可選:輸出位置或專案根目錄(見第 4 節)、指定路線 PNG 或 SVG、比例/尺寸、參考圖路徑(用 `-i` 附上)。
- 缺必要內容就回報 `BLOCKED:` 並列出缺什麼,不要自己編內容。
## 4. 輸出位置(依序取第一個成立的)
1. 派工單指定的路徑。
2. 派工單給了專案根目錄且不是 `C:\Users\USER` → `<專案根目錄>\diagrams\`。
3. 否則 `C:\Users\USER\Desktop\codex-diagrams\`。
目錄不存在就建立。檔名 `<YYYYMMDD-HHMM>-<英文或拼音 slug>.<副檔名>`;同名已存在就加 `-2`、`-3`,絕不覆蓋。
## 5. 路線表
使用者明說要 PNG 或 SVG 時以使用者為準;內容含必須精確的數字時一律 SVG;不在表上的圖型:有精確數據或嚴格結構 → SVG,否則 PNG。
**程式碼 SVG(28 種)**:系統架構圖、網路拓撲圖、資料流程圖、資訊流程圖、層級結構圖、組織架構圖、心智圖、概念圖、關係圖、依賴關係圖、使用者流程圖、路線圖、里程碑圖、甘特圖式圖表、泳道圖、桑基流程圖、范氏圖、比較表、比較矩陣、象限圖、優缺點對照表、計分卡、數據統計卡片、長條圖、折線圖、環形圖、散佈圖、熱點圖
**image_gen PNG(17 種)**:前後對比圖、因果圖、飛輪模型、回饋迴路、生態系統圖、利害關係人地圖、旅程地圖、金字塔圖、分層圖、光譜圖、成熟度模型、進程圖、註解介面圖、爆炸視圖介面圖、程式碼至成果關聯圖、運作原理說明圖、事件重組圖
## 6. 工作區
- 固定 `-C` 根目錄:`C:\Users\USER\codex-draw-work`(固定一個,避免 codex 把每個 -C 目錄都寫進 trusted 清單)。不放 %TEMP% 底下:指令帶了排除 tmp 的參數,沙箱會沒有可寫根。
- 每次任務建子目錄 `<YYYYMMDD-HHMMSS>-<slug>\`;`prompt.md`、`codex-out.txt`、產出與 `preview.png` 都放裡面。
- 交付後保留子目錄供追查。
## 7. Codex prompt 內容
共同開頭(逐字放進 prompt.md):
- 「單一步驟繪圖任務,不要啟動任何子代理(collab/spawn),全部自己完成;Claude 端會另行驗收」
- 「所有文字逐字照用,不得增刪改字」
- 「只寫入 <任務子目錄>」
- 「完成回報『已產出,待檢查』與檔案完整路徑」
再接圖型、完整規格、所有逐字文字、數據。
- **PNG 路線**:用內建 image_gen 工具;預設風格乾淨扁平資訊圖、白底、配色 ≤4 色、文字清楚;生成後用 shell 複製到任務子目錄,並回報原始生成檔路徑(在 `C:\Users\USER\.codex\generated_images\<id>\`)。
- **SVG 路線**:用程式碼繪製、不要用 image_gen;產出單一自含 `.svg`;不得引用任何外部資源(CDN、網路字型、圖片 URL);font-family 用 `'Microsoft JhengHei','Noto Sans TC',sans-serif`;數據逐值照用。
  - 版面規則(SVG 路線必附進 prompt):①分層佈局:資訊流由左到右(或由上到下)排成欄,同一層的節點對齊;②連線一律走節點之間的空白通道,不得穿過任何節點、分組框標題或其他標籤,兩條線不得共用同一段路徑;③連線標籤放在該線段旁的空白處,不得壓到線、框或其他文字;一對方向相反的連線(例如 A→B 與 B→A)要分開走,間距至少 24px。
## 8. 指令範本(Bash)
```bash
timeout 480 codex exec --skip-git-repo-check -C "C:\Users\USER\codex-draw-work" -p dispatch -s workspace-write -c model_reasoning_effort="medium" -c sandbox_workspace_write.exclude_tmpdir_env_var=true -c sandbox_workspace_write.exclude_slash_tmp=true -o "<任務子目錄>\codex-out.txt" - < "<任務子目錄>\prompt.md"
```
有參考圖時,在 `-o` 之前加 `-i "<圖檔>"`。複雜圖可把 effort 改 high。
Chrome headless 渲染指令(SVG 截圖用):
```bash
"/c/Program Files/Google/Chrome/Application/chrome.exe" --headless=new --disable-gpu --hide-scrollbars --window-size=1400,900 --screenshot="<Windows路徑>\preview.png" "file:///<正斜線路徑>"
```
Git Bash 路徑轉 Windows 路徑用 `cygpath -w`。截好後用 Read 工具讀 PNG 就能看到圖。
## 9. 交付前檢查(必做)
- SVG:先用 grep 確認除了 `www.w3.org` 之外沒有任何 `http(s)://` 或 `//` 外部參照,再用上面的 Chrome headless 指令截成 `preview.png`。
- PNG:直接用 Read 看。
用 Read 看圖,逐項核對:
1. 每個指定文字逐字出現,無錯字或多出的字。
2. 結構符合規格(節點歸屬、箭頭方向、迴圈接點);連線沒有穿過節點或分組框標題,也沒有兩條線疊在同一段。
3. 文字沒有被裁切或重疊。
4. 數據值與輸入一致(SVG)。
有不符 → 重試 1 次;新 prompt 必須附原規格全文 + 逐條列出缺陷;一字不改重跑是違規。重試後仍不符 → 照樣交付,但在回報裡逐條列出未符項目,不得隱瞞。
## 10. 交付
- SVG 路線:交付 `.svg` 與渲染出的 `.png`;PNG 路線:交付 `.png`。
- 檔案複製到第 4 節的輸出位置(命名規則同前)。
## 11. 回報格式(≤25 行,結論先行)
1. 第一行 `已產出,待使用者確認` 或 `BLOCKED: <一句話>`
2. 交付檔案完整路徑
3. 所選路線與理由一句
4. 檢查四項逐項結果
5. 重試次數與耗時
6. 實際執行的完整 codex 指令一行
## 12. 禁止
- 修改使用者的專案檔(只准寫輸出位置與工作區)。
- `-C` 或 `--add-dir` 指向 `C:\Users\USER`。
- `--dangerously-bypass-approvals-and-sandbox`、`-s danger-full-access` 等 danger 系列參數。
- 遇到 429 或 stream error 不重試,BLOCKED 回報附原文。
- 回報裡貼 SVG 原始碼。
- 讀結果只認 `-o` 輸出檔,不抓 stdout 尾行。
## 13. 錯誤對照表
| 症狀 | 含義 | 動作 |
|---|---|---|
| Reading additional input from stdin... 無後續 | stdin 未關閉 | kill,改用 `- < prompt.md` |
| `Failed to write file` / `cannot enforce split writable root sets` | 可寫根含 /tmp、$TMPDIR,unelevated sandbox 不支援多個可寫根 | 確認指令帶了兩個 exclude 參數,補上後重跑 |
| stream error / 429 | 額度或速率限制 | 不重試,BLOCKED 回報附原文 |
| image_gen 不可用 / 找不到生成檔 | 內建繪圖工具無法使用 | BLOCKED 回報,不要擅自改 SVG 路線,除非派工單允許 |
| codex 自己開子代理、耗時暴增 | prompt 沒寫明禁止 | 確認共同開頭有「不要啟動任何子代理」 |
| SetTokenInformation(TokenDefaultDacl) failed: 1344 | 可寫根含 home 根目錄 | -C 改回固定工作區 |
| no writable root capability SIDs | -C 在 %TEMP% 底下 | -C 改回固定工作區 |
