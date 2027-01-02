# choice-ui

讓 Claude 需要你做決定時,改跳原生選單(AskUserQuestion)讓你點選,而不是列 A/B/C 叫你打字。

## 功能
- 預設直接給推薦做法並說明理由,不出選單;只有不可逆或對外的動作、規則明寫要先問、方向選錯要整份重做這三種情況才出選單,取捨寫在選項說明裡。
- 選單跳出時同步推播手機(Discord)「等你選」。
- 模型漏用選單時,回合結束後自動從回答中解析選項並補彈。

## 三層架構
| 層 | 事件 | 作用 |
|---|---|---|
| 引導層 | prompt.compose | 在 system prompt 尾端加固定的 `choice-ui` 段落(session scope),說明哪三種情況才用 AskUserQuestion、其餘直接給推薦版 |
| 推播層 | tool.call(AskUserQuestion) | 非阻塞呼叫 notify-phone.ps1 推「〔推播〕💬 等你選:第一題」,並記下本回合已用過選單 |
| 補網層 | turn.complete | 原樣回傳回答;若沒用過選單、正常結束、結尾是問句或含〔推播〕💬 且能解析出 2-4 個選項,就用 `$.ui.ask` 補彈,答案以「我選:xxx」送出 |

補網層細節:
- 編號清單(1. / 1) / ①)只有問句含選擇詞(哪、選、還是、或是、或者、which)才算選項;「…嗎?」類是非問句不觸發。字母標記與「選項/方案」表格不受此限。
- 選項超過 4 個:不彈,只 toast 提示請直接輸入。
- 關閉選單(dismiss):什麼都不送。選「Other」自由輸入:原文送出,不加前綴。
- 回答已含〔推播〕💬 時不重複推播(你的 Stop hook 已推)。
- 解析邏輯在 `hooks/parse.ts`(純函式,有單元測試)。

## /choice-ui
| 指令 | 效果 |
|---|---|
| `/choice-ui` | 顯示補網層目前開或關 |
| `/choice-ui on` | 開啟補網層(預設) |
| `/choice-ui off` | 關閉補網層(引導層與推播層不受影響) |

狀態存在 `$.store`,跨 session 保留。

## 安裝
```
claude plugin marketplace add C:\Users\USER\.claude\mods
claude plugin install choice-ui@local-mods
```
修改檔案後在 session 內執行 `/reload-plugins` 即可生效。

## 移除
```
claude plugin uninstall choice-ui@local-mods
claude plugin marketplace remove local-mods
```

## 開發
- 測試:`claude plugin test C:\Users\USER\.claude\mods\choice-ui`
- 驗證:`claude plugin validate C:\Users\USER\.claude\mods\choice-ui`
