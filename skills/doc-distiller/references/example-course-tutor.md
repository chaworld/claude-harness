# 範例導覽：course-tutor（計算機網路助教）

已完成的 tutor 模式範例，用來參考結構。

## 位置與目錄
範例本體的內容來自有版權的課程講義，沒有收錄在公開版；這裡只說明它的結構與做法。

```
course-tutor/
├── SKILL.md            62 行（路由表 6 列、提示階梯、講義外、回答格式）
├── CHANGELOG.md        37 行
├── MAINTAINING.md      93 行
├── glossary.md         160 行（154 列術語）
├── chapters/           6 份章節檔
├── source/             6 份 PDF
└── tests/test-questions.md   74 行（33 題）
```

沒有 distill.json（當時還沒有這個設定檔；現在 `lint.py` 可推斷）。

## 章節檔

| 章節檔 | 來源 | 行數 | 有 ## 目錄 | [待確認] |
|---|---|---|---|---|
| chapters/ch01-intro.md | source/ch01.pdf（Introduction） | 262 | 否 | 0 |
| chapters/ch02-application.md | source/ch02.pdf（Application Layer，一頁兩張投影片） | 366 | 是 | 0 |
| chapters/ch03-transport.md | source/ch03.pdf（Transport Layer） | 349 | 是 | 1 |
| chapters/ch04-network-data-plane.md | source/ch04.pdf（Network Layer: Data Plane，一頁多張投影片） | 299 | 是 | 1 |
| chapters/ch04x-switch-fabric.md | source/ch04x.pdf（補充教材，多為圖） | 93 | 否 | 1 |
| chapters/ch05-network-control-plane.md | source/ch05.pdf（Control Plane） | 347 | 是 | 0 |

來源是一門網路課程的講義投影片。超過 300 行的檔案都有目錄。

## 其他數字
- glossary.md：154 列（不含表頭），依英文字母排序。
- 測試題：33 題，8 類型各 3 題以上，另有路由補測題 T33；附驗收標準與對照組做法。
- 引用格式：（ch03 講義 p.12）。

## 驗收經過
- 第一輪（獨立驗收者實測 25 項）：20 PASS、2 PARTIAL、1 FAIL、2 UNVERIFIABLE。
- 修了 3 處後 PASS：
  1. SKILL.md 部分規則沒附理由，且把 Ethernet、WiFi 全列為講義外，與第 1 章的內容矛盾（pitfalls 第 8 條）。
  2. 一份章節檔寫了講義沒有的計算順序（pitfalls 第 9 條）。
  3. 一份章節檔把功能歸給錯的元件（pitfalls 第 9 條）。
- 之後另補 T33（WiFi 速率，確保不誤拒）。詳見該 skill 的 CHANGELOG.md。
- 留下 3 條 [待確認]：同一個概念兩處寫法不同、表格與說明的數字矛盾、一個例子套不進它自己的前提。

## 可以照抄的地方
- SKILL.md 的結構：找章節（路由表＋跨章規則＋多章共用詞）、判斷題型、提示階梯、講義外、回答格式，每條規則後的「原因：…」寫法。
- 路由表裡「同一個詞在多章出現時依情境讀」的處理方式（例：traceroute、RTT、TTL）。
- 章節檔的標題順序與「小節頁碼地圖」。
- CHANGELOG 的「與設計文件的差異及理由」「驗收修正」「已知待確認」三段格式。
- 測試題的欄位（編號、類型、提問、預期行為、應讀檔案、結果）與備註區的 grep 紀錄。

## 不要照抄的地方
- 講義外清單：course-tutor 的清單（鏈結層運作等）是依它的來源重寫的；你的清單要依自己的來源，先 grep 再列。
- 路由表關鍵字、跨章例子、多章共用詞：全是網路課程的內容，要依自己的章節重寫。
- description 的關鍵字：換成你的使用者實際會講的詞。
- 引用格式的「講義」二字：reference 模式請改成（{chapter} p.{page}）。
- 測試題內容與頁碼：只借結構，題目與頁碼要查你自己的章節檔。
- 版權註記：依你的來源重寫。
