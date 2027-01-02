#!/bin/sh
# 依序跑評測(在 host 上 setsid nohup 執行,ssh 斷線不影響):
#   [CONTAINER=<模型容器名>] [MODEL_DIR=<模型目錄>] [EXPS="e0 e1 e2 e3 e4 e5"] setsid nohup ./run_all.sh > run_all.log 2>&1 < /dev/null &
# 試跑時可用 ARGS_e0="--limit 2 --samples 1" 這類變數把參數帶給各實驗腳本。
# - e0 先跑並彙整;verdict=FAIL 就停(後面數字不可信),寫 STOPPED_E0_FAIL。
# - 各實驗可續跑(已完成的筆會跳過),重跑同一指令即可。
# - CONTAINER 有給才記錄容器 restarts/health 與容器記憶體。
cd "$(dirname "$0")" || exit 1
R=./run_py.sh
EXPS=${EXPS:-"e0 e1 e2 e3 e4 e5"}
snap() {
  nvidia-smi --query-gpu=index,memory.used --format=csv,noheader > "$1" 2>/dev/null
  [ -n "$CONTAINER" ] && docker inspect -f 'restarts={{.RestartCount}} health={{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$CONTAINER" >> "$1"
}
script_of() {
  case $1 in e0) echo e0_gate.py;; e1) echo e1_strength.py;; e2) echo e2_tools.py;;
             e3) echo e3_needle.py;; e4) echo e4_zh.py;; e5) echo e5_stability.py;; esac
}
rm -f all.done STOPPED_E0_FAIL
for e in $EXPS; do
  mkdir -p "$e"
  echo "[$(date -u +%FT%T)] start $e"
  if [ "$e" = e5 ]; then
    snap e5/state_before.txt
    ./monitor.sh e5/host_mon.csv "$CONTAINER" &
    MON=$!
    # shellcheck disable=SC2086
    $R e5_stability.py $ARGS_e5 > e5.log 2>&1
    sleep 30; kill "$MON"
    snap e5/state_after.txt
  else
    [ "$e" = e1 ] && snap state_before_e1.txt
    eval "extra=\${ARGS_$e}"
    # shellcheck disable=SC2086
    $R "$(script_of "$e")" $extra > "$e.log" 2>&1
  fi
  $R summarize.py "$e" > "$e/summary.log" 2>&1
  echo "[$(date -u +%FT%T)] done $e"
  if [ "$e" = e0 ] && grep -q '"verdict": "FAIL"' e0/summary.json 2>/dev/null; then
    date -u +%FT%T > STOPPED_E0_FAIL; echo "E0 FAIL,停止"; exit 2
  fi
done
$R make_report.py > make_report.log 2>&1
date -u +%FT%T > all.done
