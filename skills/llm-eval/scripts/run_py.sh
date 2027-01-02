#!/bin/sh
# 用一次性 python:3.12-slim 容器跑評測腳本(host 不用裝 Python 套件):
#   [MODEL_DIR=/path/to/model] ./run_py.sh <script.py> [args...]
# 工作目錄(本檔所在資料夾)掛成 /eval;MODEL_DIR 有給就唯讀掛成 /model(config 的 tokenizer 可寫 /model/tokenizer.json)。
# 需要 API key 時寫在同資料夾的 .env(KEY=VALUE,chmod 600),以 --env-file 帶入,不出現在指令列。
D=$(cd "$(dirname "$0")" && pwd)
script=$1; shift
MNT=""; [ -n "$MODEL_DIR" ] && MNT="-v $MODEL_DIR:/model:ro"
ENVF=""; [ -f "$D/.env" ] && ENVF="--env-file $D/.env"
# shellcheck disable=SC2086
exec docker run --rm --label "llm-eval=$D" --user "$(id -u):$(id -g)" -e HOME=/tmp -e PYTHONPATH=/eval/pylib -e PYTHONUNBUFFERED=1 \
  -e EVAL_DIR=/eval $ENVF --network host -v "$D:/eval" $MNT python:3.12-slim python "/eval/$script" "$@"
