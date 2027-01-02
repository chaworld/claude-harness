---
name: gpu-host-debug
description: 在 GPU 主機上部署或除錯模型服務(vLLM、Ollama、llama.cpp)、Docker 容器、Prometheus/Grafana/DCGM 監控,或透過 ssh 對遠端 GPU 主機下指令前使用。收錄部署前檢查、常見錯誤的判讀,以及會造成損害的操作要怎麼避開。
---

# GPU 主機部署與除錯

主機位址、帳號、模型路徑都由使用者提供,不要猜。下面的參數與行為會隨軟體版本改變,動手前先看當下的版本與 `--help`。

## 界線
- 共用主機上,不停別人的行程、容器或模型。要停之前先查是誰的、在做什麼,再問使用者。
- 不用 sudo、不清系統快取、不重開機,除非使用者同意。
- 只寫在專案資料夾內,只刪自己建立的東西。`.env`、金鑰不上傳,也不印出來。

## 部署前檢查

| 要確認的事 | 做法 | 為什麼 |
|---|---|---|
| 顯示卡被誰用 | `nvidia-smi --query-compute-apps=pid,process_name,used_memory --format=csv` | 只看剩餘顯存不知道是誰在用 |
| 容器 | `docker ps` | 找出同一張卡上的其他服務 |
| Ollama | `ollama ps` 或 `/api/ps` | 有請求才載入、閒置才卸載,現在空著不代表等一下空著 |
| Kubernetes | 從 GPU 行程的父行程往上追 | containerd 的容器不會出現在 `docker ps` |
| 磁碟 | `df -h`、`du -x` | 權重與映像檔很大,`-x` 避免算進其他掛載點 |
| 驅動 | `nvidia-smi` 能正常執行 | 見下一段 |

**停掉長時間執行的容器之前**,先確認兩件事,否則停了可能起不來:
1. `nvidia-smi` 正常。系統自動更新驅動後會出現 driver/library version mismatch,舊容器還能跑,新容器起不來。用 `cat /proc/driver/nvidia/version` 與 `/var/run/reboot-required` 判斷是否要重開機。
2. 權重檔還在原本的路徑,沒有被搬走或刪掉。

## vLLM

| 症狀 | 判讀與做法 |
|---|---|
| KV cache 是 0 blocks,顯存剩不到 1 GiB | 不要再調高 `--gpu-memory-utilization`。改用更小的量化、縮短 context 或分到多張卡 |
| 視覺模型處理大圖時顯存不足 | 視覺編碼器要另外留顯存(至少 1.5 GiB),並用 `--mm-processor-kwargs` 限制像素 |
| 手動指定 `--kv-cache-memory-bytes` 後偶爾顯存不足 | 從剩餘量再減至少 0.5 GiB,並用長 prompt 壓測,不要只測短句 |
| NVFP4 的 MoE 模型在 Blackwell 以前的卡上起不來 | 試 `--moe-backend marlin`;報寬度錯誤再加 `--enable-expert-parallel` |
| 第一個 token 就停 | 檢查 `generation_config.json` 的 `eos_token_id` 是否含思考用的 token。修正版用唯讀方式掛進去,不改原檔 |
| 400 錯誤說 prompt 至少 N 個 token | N 是下限,不是實際長度。用 `/tokenize` 算 |
| 找不到 ninja | 沒有啟用虛擬環境時,要把 `.venv/bin` 加進 `PATH` |
| 查不到 bench 參數 | `vllm bench serve --help=all` |

**判斷有沒有啟動成功**:在 `docker logs --tail` 找 `Application startup complete`,再打 `/v1/models`。容器顯示 Up 只代表主行程還在,引擎可能已經掛了。

## Ollama 與 llama.cpp
- MLX 格式的模型標籤在 Linux 主機跑不起來,改用 GGUF。
- 多人共用模型目錄時,manifest 與 blob 的擁有者不同會造成權限錯誤。先看檔案擁有者,不要直接 `chmod -R`。
- 下載大模型不要掛在 ssh 前景,斷線就中斷。
- llama.cpp 映像檔內建的健康檢查用固定的埠。自己改了埠,容器會顯示 unhealthy,但服務是好的。
- 首次推論比較慢,量效能前先暖機。

## CPU 與 GPU 共用記憶體的主機
- 看 `free` 的 free 欄,不只看 available。快取佔住記憶體時,available 很大也可能配置失敗。
- 出現 `NV_ERR_NO_MEMORY` 但總量足夠時,看 `/proc/buddyinfo`。右側高階區塊都是 0 代表記憶體碎片化。清快取會影響其他人,先問。
- 沒有 swap 的主機沒有緩衝,要設記憶體監看門檻,在系統開始殺行程之前先停自己的工作。
- 用 safetensors 的 `load_file(path, device="cuda")` 直接讀到 GPU,避免同一份權重佔兩份記憶體。

## Docker 與權重檔
- Hugging Face 快取的 `snapshots/` 是指向 `blobs/` 的連結。要掛整個 `models--<組織>--<模型>` 資料夾,只掛 snapshot 會找不到檔案。
- 下載後檢查斷掉的連結:`find <目錄> -type l ! -exec test -e {} \; -print`。下載工具建立了指向目錄外的連結時,設 `HF_HUB_DISABLE_XET=1` 重新下載。
- `docker run -v <名稱>:/path` 的名稱打錯,會自動建立一個空的 volume,看起來像資料不見。先 `docker volume inspect`。
- `docker compose config` 會把展開後的密碼印出來。只驗語法時加 `-q`。
- 容器以 root 寫入掛載目錄,主機上會留下 root 擁有的檔案。用 `--user "$(id -u):$(id -g)"`。
- 設定檔掛整個目錄,不掛單一檔案。編輯器存檔會換掉檔案本體,容器仍看到舊的。
- `docker system df` 的可回收數是估計值。刪掉標籤後,要再清掉沒有標籤的映像檔才會釋放空間。清理前列出清單給使用者看。

## 監控
- 曲線平平的不一定是數值沒變,也可能是停止更新。用 `time() - timestamp(指標)` 看最後一筆是多久以前。
- DCGM 的指標名稱依版本與設定不同,先查 `/metrics` 實際有哪些再寫面板。
- Grafana 的即時查詢用瀏覽器的時間。主機時鐘有偏差時會查不到資料,根本解法是對時。`irate(x[1m])` 這類短範圍最容易落空,暫時把範圍放大到超過偏差量(例如 `[5m]`)可以先看到資料。
- cAdvisor 抓不到容器名稱時,先確認版本是否支援目前的 Docker。

## ssh 遠端操作
- 背景執行要寫完整:`nohup <指令> < /dev/null > run.log 2>&1 &`。少了輸入輸出的重新導向,ssh 可能不會結束。
- 停行程先 `pgrep -af <關鍵字>` 看清單,再 `kill <PID>`。用關鍵字直接停,會比對到你自己這次的 ssh 指令。
- 停掉外層 shell 不會停掉它的子行程,停完要再查一次。
- 從 Windows 送中文 JSON,先寫成 UTF-8 檔案,再用 `curl --data-binary @檔案`。
- 大檔案分片傳或用可以續傳的方式,傳完比對雜湊值。

## 長時間評測
- 自動重啟模型的監看程式,每次重啟都要留下紀錄檔。否則中途換過的設定會混進同一份結果。
- 重啟後先確認 `/v1/models` 的 `max_model_len` 與原本相同,再繼續。

## 回報
寫出執行的指令、看到的輸出、判斷依據。沒有確認到的寫「未確認」。服務「已啟動」要以實際打一次推論請求成功為準。
