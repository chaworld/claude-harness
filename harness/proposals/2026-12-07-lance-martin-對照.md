# 提案:依 Lance Martin〈你的舊提示詞正在拖累 Claude〉對照 harness 現況

狀態:結案(2026-12-28 使用者同意;P2、P1 已執行(2026-12-08,使用者授權「只做 P2→P1」),P3–P6 不再執行) ・ 日期:2026-12-07
- P2 結果:216 runs,verifier 維持 sonnet + xhigh(S-low 便宜但誤報超標,Opus 各配置都較貴);詳見 `C:\Users\USER\.claude\bench\results\p2\README.md`。
- P1 結果:主對話預設 effort 維持 xhigh(只有 O-xhigh 抓到題組全部缺陷),settings.json 不改;`harness\10-dispatch.md:114-118` 的調 effort 階梯改成從預設 xhigh 起算(使用者選「你直接建」,.unlock 用完即刪)。
- 對 P3 的提示:P2 題組在 O-xhigh 已達 100%,沒有餘裕;要分辨 xhigh 以上的差異需要更難的題。
來源:https://finance.biggo.com.tw/podcast/9e959996eab5d7c8(AI Engineer 頻道演講的中文摘要;原片 youtube ys6YQ2yfBpM,未看原片,只讀摘要)
證據檔:`C:\Users\USER\.claude\docs\metrics\2026-12-07-lance-martin\`(量測腳本、log、原文落檔)

## 1. 文章五個槓桿 × 現況

| 槓桿 | 文章主張 | 現況(實測) | 判定 |
|---|---|---|---|
| 提示債 | 刪掉 think step by step、double check、be thorough 這類儀式;矛盾規則會讓尖端模型困惑 | Grep 掃 CLAUDE.md、harness 00–90、agents、skills:沒有這類儀式(L582 早就定了「不靠音量」)。**但有一處矛盾**:settings.json `effortLevel: xhigh`,10-dispatch §3.5 調 effort 階梯第 2 步寫「低於 high 才調 high」、第 4 步「Opus 在 high 解不了才調 xhigh」,預設已是 xhigh,這兩步永遠不會發生 | 儀式已達標;矛盾要修(P1) |
| 提示快取 | 前綴穩定才命中;很多框架做錯,能省到 72% | 近 7 天 612 個 transcript:主對話命中率 97.6%、子代理 96.3%。前綴失效 183 次、重寫 18.6M tokens:閒置超過 1 小時 71 次、5 分到 1 小時 34 次、切模型 11 次、其他(壓縮、工具或上下文變動)67 次。開場前綴中位數約 80k tokens,首次呼叫讀快取 54% | Claude Code 已正確分層,文章那種省法不適用,不動 |
| 強度與模型 | 強模型配低強度,常比弱模型配高強度便宜又好;先從低強度開始 | 全域 xhigh;5 個自訂子代理全設 sonnet。子代理輸出量(保留期間):general-purpose 9.1M、verifier 8.2M(441 次,平均 18.5k/次)、implementer 4.2M(平均 46k/次)。近 7 天子代理 sonnet 平均 1,144 輸出/呼叫,opus 729/呼叫(任務不同,只是線索,不是對照實驗)。子代理實際用的 effort:meta.json 沒記,**未查證** | 最值得試,但要先量再改(P2) |
| 評估可攀登 | 好評估四性質:換大模型分數升、多思考分數升、還有餘裕、變異低 | harness-bench G 組 C0 opus 100%、每組 18 次、CI ±30pp(2026-12-01 設計文件自述)→ 缺「有餘裕」「低變異」。E1 待人工標註、E2 待校準實跑,12-01 起停著。cn-tutor 有 tests/test-questions.md,CHANGELOG 寫「尚未跑」 | 評估要先修(P3),否則 P4、P5 量不出東西 |
| 爬山與過擬合 | 文字介面(提示、skill)是爬山最佳起點;train/test 切分防過擬合;別用對抗式取樣 | 41-lessons 是失敗導向累積,本質就是文章警告的對抗式取樣:不少規則針對過去較弱模型的失敗口袋(40-evolution 設計原理即寫「弱模型會…」)。cn-tutor 是最常用的 skill(288 次呼叫),有真實 trace 可用 | 規則做移除測試(P4);cn-tutor 當第一個爬山對象(P5) |
| 長時程代理 | 大腦/手腳解耦、只追加的工作階段日誌、機密不給模型看、獨立可查詢的上下文庫 | progress 檔 + agent-logs(只追加)+ secret_guard + settings.json 的 env 沒有秘密 + vault/qmd 當獨立上下文庫 | 已一致,不動 |

另外查到:
- verifier 有在抓錯,不是儀式:能解析出 VERDICT 的 122 次中 PASS 60%、FAIL 40%(19 次含實質 FAIL 項、25 次僅 PARTIAL)。但 441 次中有 319 次最後一段文字解析不到 VERDICT 行,是格式遵循問題還是解析器抓錯段落,**未查證**(P2 第 1 步先釐清)。
- 文章提到的 `claude api prompt audit`、`build eval`、`hill climb`、`managed onboard`:本機 claude-api skill 的描述沒有這些子功能,npm 安裝目錄全文搜尋也沒有 → 這版有沒有,**未查證**。計畫不依賴它們,用既有的 bench/loop、skill-creator eval 自己做。
- 7 週內 0 次呼叫的 skill:obsidian plugin 8 個、andrej-karpathy-skills、frontend-design、自建 firecrawl-* 6 個;remotion 13 個共 2 次、firecrawl plugin 共 2 次;skill-creator 有兩份(plugin 與 anthropic-skills)。remotion、firecrawl plugin 不在 settings.json 的 enabledPlugins,從哪裡啟用的**未查證**。

## 2. 修改計畫

| # | 做什麼 | 分層 | 依賴 | 耗額度 |
|---|---|---|---|---|
| P1 | 修 effort 預設與調 effort 階梯的矛盾 | 紅(settings.json)+ 黃(10-dispatch §3.5) | P2 結果 | 否 |
| P2 | 子代理「模型 × effort」A/B,先從 verifier 開始 | 量測本身不碰受保護檔;依結果改 agent 定義才是紅/黃 | 無 | 是 |
| P3 | 把 harness-bench 修成可攀登 | 不碰受保護檔(bench\ 不在保護清單) | 無 | 是 |
| P4 | 規則移除測試(ablation) | 黃(10/20/30)、紅(CLAUDE.md) | P3 | 是 |
| P5 | cn-tutor 建評估並爬山 | 一般(skills\cn-tutor 不在保護清單) | 無 | 是 |
| P6 | 停用 7 週 0 次使用的 plugin | 紅(settings.json) | 無 | 否 |

### P2 子代理模型 × effort A/B(建議第一個做)
1. 先修量測:釐清 319 次解析不到 VERDICT 的原因(看 10 個樣本),修好 `verifier_stats.py`。
2. 題組:從過去 verifier 判過 FAIL 的真實案例取 12 題(答案已知:應抓到的缺陷)+ 判 PASS 的 8 題(檢查誤報)。
3. 配置:sonnet 預設 effort、sonnet low、opus low、opus medium(Fable 依鐵律 2 不當子代理,不列入);每題每配置跑 3 次。
4. 量:抓到已知缺陷的比例、誤報、輸出 tokens、依定價換算的成本、牆鐘時間、三次之間的變異。5.5 系列定價**未查證**,換算前先查 claude-api skill 的定價表。
5. 判準(先寫死,跑完不改):某配置召回 ≥ 現行、誤報不增加、換算成本 ≤ 現行 → 提議改 verifier 前言(紅區,需你逐項授權);scout、code-test、implementer 依同法排第二輪。

### P1 effort 矛盾(P2 跑完後做)
- 依 P2 主對話部分的結果,選一個預設 effort 寫進 settings.json,再把 10-dispatch §3.5 階梯改成從那個預設往上調。
- 文章建議「先低再往上調」;但你的工作偏長鏈工程任務,直接降可能退步,所以不先改,等數據。

### P3 harness-bench 可攀登化
1. 剔除各配置都 0 踩或都 100% 的題(沒有鑑別力)。
2. 新題的收題門檻用文章四性質當驗收:haiku < sonnet < opus 分數遞增、同模型 low < high 分數遞增、最強配置仍未滿分、三次重跑變異小於配置間差距。
3. 接上既有待辦:E1 人工標註(要你做)、E2 校準實跑。

### P4 規則移除測試
- 對 10/20/30 與 CLAUDE.md 的規則逐條標註「由哪條 lesson、哪個模型時期觸發」。
- 在 P3 的評估上做「拿掉 vs 保留」;拿掉後沒有退步的規則,依 40-evolution §3 格式逐條提案移入封存(一進一出精神)。
- 與記憶裡待辦的「規則對照測試」合併,不另開。

### P5 cn-tutor 爬山
1. 題源:tests/test-questions.md 既有題 + 從 288 次真實呼叫抽樣(先給你看原始資料再定評分,呼應 Hamel Husain 的批評)。
2. 評分改成多個二元判斷:有沒有附章別頁碼、有沒有直接給作業答案、講義外題目有沒有正確說明並建議問老師、講義內題目有沒有誤拒。
3. 切 train/test(約 70/30);只看 train 改 SKILL.md 與章節檔,每輪並排看 test;train 升 test 平 = 過擬合,停。連續 2 輪停滯 → 把失敗分群,先查題目本身是否模糊。
4. 每輪結果記進 CHANGELOG(照 MAINTAINING.md 的「一次只改一處」)。

### P6 前綴瘦身(低優先)
- 停用 obsidian、andrej-karpathy-skills、frontend-design plugin;skill-creator 留一份。查明 remotion、firecrawl plugin 的啟用來源後再決定。
- 省的是注意力與誤觸發,不是錢(這些都在快取裡)。

## 3. 不做的事
- 快取結構:命中率已 96–98%,剩下的失效多半是閒置超過 TTL,改不了也不值得改。
- 提示反模式掃除:掃過,沒有可刪的儀式。
- 長時程代理架構:已與文章一致。
- 砍 verifier:它有抓到實質錯誤(19 次),只調模型與 effort,不砍流程。
