<!-- 填寫說明：改版紀錄模板，給維護者看，不從 SKILL.md 連出，模型不會讀。
1. 每次改動新增一個版本段落（新的在上）；記「改了什麼、因為什麼症狀、測試結果」。
2. 「已知待確認」段要與章節檔實際的 [待確認] 一致：每條寫成 `檔名:行號`（例 chapters/ch03-x.md:260）。lint 的 PENDING 會比對這個集合，不一致就警告；章節檔行號變動後要同步更新。
3. 與設計文件或本方法預設不同的地方，寫在「與預設的差異及理由」。
4. 填完刪掉本註解。 -->
# CHANGELOG

## v{{VERSION}}（{{DATE}}）

### 改了什麼
- {{CHANGE}}

### 為什麼
- {{REASON_OR_SYMPTOM}}
- 來源：{{SOURCE_DESC}}。{{COPYRIGHT_NOTE}}

### 與預設的差異及理由
- {{DEVIATION_AND_REASON}}

### 驗收修正（{{DATE}}）
1. {{FIX_DESCRIPTION}}

### 已知待確認
chapters 下 grep「[待確認]」共 {{N}} 條：
1. {{CHAPTER_FILE_AND_LINE}}：{{WHAT_IS_UNCERTAIN}}

### 測試結果
{{TEST_RESULT_OR_NOT_RUN}}，見 tests/test-questions.md。
