#!/bin/sh
# E6 判分:在沒有網路、限制記憶體與行程數的容器裡執行模型寫的程式碼。
# 評測目錄以只讀掛載,模型程式碼改不到題目與原始資料;完整結果由 stdout 寫回 e6/summary.json。
D=$(cd "$(dirname "$0")" && pwd)
tmp="$D/e6/summary.json.tmp"
docker run --rm --network none --memory 1g --pids-limit 256 --cpus 2 --read-only --tmpfs /tmp:rw,size=256m \
  --user "$(id -u):$(id -g)" -e HOME=/tmp -e EVAL_DIR=/eval \
  -v "$D:/eval:ro" python:3.12-slim python /eval/grade_e6.py > "$tmp" || { rm -f "$tmp"; exit 1; }
mv "$tmp" "$D/e6/summary.json"
