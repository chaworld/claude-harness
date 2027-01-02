---
name: llm-eval
description: 對已部署的 LLM(OpenAI 相容端點,vLLM、SGLang 等)跑一套完整的部署評測(E0–E5):先比對官方分數判斷量化或部署有沒有掉分,再做推理強度掃描、tool calling 分層、長 context 檢索、繁體中文(台灣)、穩定性,最後產出報告。新模型上線前驗收、換量化、換硬體或引擎、比較兩個模型、使用者說「測一下這個模型」「評測 LLM」「跑 eval」「驗收模型」時使用。內附可直接換模型重跑的通用腳本。
---

# LLM 部署評測(E0–E5)

完整方法、判準、陷阱都在 `references\methodology.md`,**開跑前先讀**。報告格式在 `references\report-template.md`。
腳本在 `scripts\`,整個資料夾複製到受測 host 當工作目錄 W。W 裡放腳本、`config.json`、`data\`、`pylib\` 和各實驗的結果。

## 實驗一覽

| 代號 | 問題 | 預設規模 | 判準 |
|---|---|---|---|
| E0 | 量化或部署有沒有掉分(**閘門**) | AIME 2026 30 題 × 4 | avg ≥ 官方 − 10pp 判 PASS;低於官方 − 20pp 判 FAIL,FAIL 就停 |
| E1 | 預設用哪一檔推理強度 | MATH L5 40 題 × 每檔 | 取與最高檔差距 ≤ 3pp 的最低檔;自動判錯的要人工複核 |
| E2 | tool calling 能不能用 | 56 case × 3 | L1–L4 每層 ≥ 90% 才算能用;捏造與宣稱完成要逐筆列出 |
| E3 | 長 context 會不會漏 | 4 長度 × 5 深度 × 3 | 32K 以內每格 ≥ 90%;中段 < 50% 就標紅 |
| E4 | 繁中與台灣用語 | 30 題 × A/B/C | 條件 A:簡體字 0%,陸用語 ≤ 1 次/千字 |
| E5 | 長時間穩定 | 150 次混合 | length ≤ 5%、沒有迴圈、5xx 與錯誤為 0、顯存增加 ≤ 300MiB、restarts 為 0 |

GPU 時間的量級:30B 級模型在兩張 16GB 卡上,E0 約 2 小時,E1–E5 約 2 小時。reasoning 越長越久。

## 流程

### 0. 先問清楚或查清楚(缺一項就問使用者,不要猜)

- 端點 URL、served model name、是否需要 API key。
- tokenizer 在哪,以及模型目錄的路徑。
- 推理強度怎麼控制:system 第一行、`reasoning_effort`、`chat_template_kwargs`,或是不可調。
- 官方建議的取樣參數。
- E0 用的官方分數與它的出處。官方沒公布 AIME 分數時,換一個有公布分數、而且晚於知識截止日的整數答案題組。
- 模型容器名(E5 用來記錄 restarts 與容器記憶體)。
- 伺服器的 max-num-seqs(對應 config 的 `concurrency`)與 max-model-len。
- host 上還有沒有其他工作,例如 k8s pod 會不會一起搶 GPU。

### 1. 建工作目錄並寫 config

```sh
# 本機(Bash 工具)
scp -r "C:/Users/USER/.claude/skills/llm-eval/scripts/." <user>@<host>:~/eval-<模型>/
ssh <user>@<host> 'cd ~/eval-<模型> && cp config.example.json config.json && chmod +x *.sh'
```

改 `config.json`,每個鍵的說明寫在檔案裡的 `_鍵名`。要調的通常是這幾個:

- `model`
- `tokenizer`
- `strength.levels`、`strength.system_prefix` 或 `strength.body`。levels 不是 low/medium/high 時(例如 off/on),`roles` 也要改成 levels 裡的值,否則不會注入
- `official.e0`
- `concurrency`
- `extra_body`

API key 放在 `.env`(`chmod 600`),不要寫進 config,也不要印出來。

### 2. 準備依賴與資料

在 host 上執行 `./prep.sh`。它會把套件裝進 `pylib/`,並下載 AIME 2026、MATH-500、Gutenberg。外網不穩時會自動重試並換鏡像。最後一行出現 `PREP_DONE`,並看到 `data/aime_2026.jsonl`(30 行)和 `data/gutenberg/2600.txt`、`data/gutenberg/2701.txt`,才算完成。

不用 Docker 的話,改用本機 venv:

```sh
pip install -r requirements.txt
EVAL_DIR=<W> python e0_gate.py
```

### 3. 試跑(一定要做,約 10–20 分鐘)

```sh
ssh <host> 'cd ~/eval-<模型>; export CONTAINER=<容器> MODEL_DIR=<模型目錄> \
  ARGS_e0="--limit 2 --samples 1" ARGS_e1="--n 2 --lat-n 1" ARGS_e2="--only L1-01,L4-01,L5-01,L6-01 --runs 1" \
  ARGS_e3="--lengths 4096,16384 --depths 0.5 --needles 1" ARGS_e4="--limit 2" ARGS_e5="--n 10"; \
  setsid nohup ./run_all.sh > run_all.log 2>&1 < /dev/null &'
```

逐項確認以下幾點,都沒問題後**刪掉 e0–e5 資料夾**,再正式跑:

- `e0/raw.jsonl` 的 `content` 有答案,而且 `reasoning` 不是空的。如果答案出現在 reasoning,而 content 是空的,代表 parser 設錯了。
- E2 的 `tool_calls` 有被組起來。
- E3 的 `prompt_tokens` 接近目標長度。
- `tok_mode` 是預期的值。

### 4. 正式跑

指令同上,但不帶 `ARGS_*`。run_all 會先跑 E0 並彙整,`verdict=FAIL` 就寫入 `STOPPED_E0_FAIL` 並停止。

等待時用 Monitor 輪詢 `run_all.log` 的 start/done、`all.done`、`STOPPED_E0_FAIL` 和 Traceback,每 30 秒一次。不要用前景 sleep。

只想重跑某幾個實驗時用 `EXPS="e2 e4"`。中斷後重跑同一個指令,會從斷點續跑。

### 5. 彙整與人工複核(不能省)

彙整指令是 `./run_py.sh summarize.py eN`,run_all 已經自動跑過。以下幾項要人工處理:

- **E1**:執行 `./run_py.sh review_e1.py`,逐筆把判定寫進 `e1_manual_review.json`,再重跑 `summarize.py e1`。`_decision.unreviewed` 必須是 0,才能下強度決策。
- **E2**:讀每一筆 `fails`,標出捏造數值和宣稱已完成這兩種情況。
- **E3**:看 `misses` 的回答,區分是答錯還是被截斷。
- **E4**:把 `examples` 被標的字逐一確認是不是真的簡體(產品名算邊界)。調整字表就改 `zhtw.py`,再用 `check_zh.py "文字"` 實測。
- **E5**:有 `runaway` 就附上原文,並對照 `host_mon.csv` 看顯存曲線。

### 6. 報告與驗收

- 執行 `./run_py.sh make_report.py`,產生 `report-draft.md`。照 `references\report-template.md` 補上解讀,存成 `eval-results.md`,本機與 host 各放一份。
- 評分邏輯有改過(字表、覆寫、grade 規則)時,派 verifier 驗收受影響的實驗。派工單裡要給它:
  - 主機與工作目錄。
  - 要驗哪些項目,以及 PASS 的條件。
  - 這行規定,原文照抄:「ssh 一律用 Bash 工具、前景執行、不開背景指令」。
- 驗收卡住時,開一個新的 verifier,把還沒驗完的項目帶過去,不要一直續派舊的。

## 坑(實際踩過)

- **ssh 走 Bash 工具**:PowerShell 工具的 ssh 可能讀不到金鑰,會卡在提示。長時間的工作用 `setsid nohup … < /dev/null &` 起在遠端。本機那個 ssh 指令要能立刻返回,掛住就用 TaskStop 收掉,遠端的工作不受影響。
- **char-integrity hook**:heredoc 裡有反斜線,或用 python stdin 讀中文原始碼,會被擋下。改用 Write 工具先寫檔,再 scp。
- **API 的 `reasoning_tokens` 常是 0**:一律用 tokenizer 重算,腳本已經這樣做。
- **math-verify 會誤判**:boxed 裡寫 `x=…`、帶單位、把區間寫成不等式,都可能把對的判成錯,強度排序會因此翻轉。所以一定要人工複核。
- **E1 天花板**:四檔都 ≥ 95% 時無法區分強度。結論只能寫「這個難度用最低檔就夠」;難題要用哪一檔,改用 `--data` 指向 AIME 級題組再掃。
- **E4 誤報**:台灣通用字(台、里、群、峰)與台灣通用詞(演算法、數據機、博客來)曾被誤判。字表已修正並經過 3 輪驗收,改動前先用 check_zh 測。
- **Gutenberg 主站常回 503**:prep.sh 會自動換鏡像。
- **長 prompt 的 TTFT**:受伺服器的 `--max-num-batched-tokens` 分塊影響,126K 約 105 秒。報告要寫,不能只寫正確率。
- **重跑 run_all 沒帶 ARGS_\***:會直接開跑完整規模(E0 約 2 小時)。要試跑或測試 gate,每個實驗都要帶上 ARGS;跑錯時先用 `pgrep -af run_all.sh` 找出 PID 並 kill,再用 `docker ps --filter "label=llm-eval=<評測目錄的絕對路徑>"` 找出自己的評測容器並 `docker kill`。不要用映像檔名稱找,同一台主機上別人也可能在用 python:3.12-slim。
- **受測端是 Ollama 時**:
  - `reasoning_effort` low/medium/high 可能完全無效。先比較各檔的 `prompt_tokens`,一樣就代表沒注入,改用 off/on 兩檔(off 用 `"none"`)。
  - `think:false` 或 `none` 常常只是把推理藏起來,用 completion − content − reasoning 估隱藏量,TTFT 也會被拉長。
  - Ollama 沒有 `/metrics`,E5 的 `metrics_errors` 不是 0 是正常的。
  - Ollama 不支援 `ignore_eos`,不能用 `vllm bench serve`;效能用 `/api/chat` 串流 + `num_predict` 自己量。
  - max_model_len 要在 config 手動填(對應 `OLLAMA_CONTEXT_LENGTH`)。
  - (Ollama 0.40 版測得)OpenAI 相容端點不吃 `options.num_ctx`;0.40 在大記憶體主機的預設 context 是 262144,用 `/api/ps` 的 `context_length` 確認,不要假設是 4K。想改 context 只能建衍生模型(`/api/create`),但共用模型目錄裡別人建立的 blob 會讓 create 報 `chtimes ... operation not permitted`,這時直接用預設值。
  - Mistral 5 的 `reasoning_effort` low/high/max 各檔 prompt token 數相同,但輸出長度有差(max 約為 low 的 10 倍),代表有注入;判斷是否注入要同時看輸出長度,不能只看 prompt token。
  - 官方 tokenizer 是 `tekken.json` 的模型(Mistral 系),common.py 讀不了,config 的 tokenizer 填 `"approx"`,報告要註明 reasoning token 是粗估。
- **MATH Level 5 對 2026 下半年的模型常常到天花板**:Mistral 5 Nano 三檔都 40/40。要分出強度差異,E1 一開始就用 `--data` 換 AIME 級題組。
- **skill 沒有程式題**:要評程式能力時,用 `scripts/e6_code.py` + `grade_e6.sh`(20 題函式題、單元測試,判分容器 `--network none --read-only`、只讀掛載評測目錄)。題目只到面試中等難度,報告要寫明不涵蓋專案級任務。
- **E5 顯存「緩升」先看 host_mon.csv 的曲線**:llama.cpp 在多筆長 prompt 同時 prefill 時,會一次跳升數 GB 然後持平,這跟洩漏不一樣。報告要附曲線描述,並補測最壞併發,確認會不會 OOM。
- **k8s 節點**:host 若同時是 k8s GPU 節點,評測期間可能有 pod 排進來搶卡。先用 `nvidia-smi --query-compute-apps` 確認。

## 檔案

| 檔 | 用途 |
|---|---|
| `common.py` | 設定、串流 chat、強度注入、tokenizer(檔案、HF、server、approx)、落檔、續跑、併發 |
| `e0_gate.py` … `e5_stability.py` | 各實驗。參數用 `--help` 查,都支援續跑 |
| `e2_cases.json`、`e4_questions.json`、`e5_prompts.json` | 題目與 case,換題只改這些檔 |
| `summarize.py` | `summarize.py eN [資料夾]` → `summary.json`。門檻可在 config 的 `thresholds` 覆寫 |
| `zhtw.py`、`check_zh.py` | 繁中偵測的字表,以及單句測試 |
| `review_e1.py` | 列出 E1 待人工複核的筆 |
| `make_report.py` | 產生報告草稿 |
| `prep.sh`、`run_py.sh`、`run_all.sh`、`monitor.sh` | 準備資料、用容器跑 Python、依序跑全部、host 端監控 |
