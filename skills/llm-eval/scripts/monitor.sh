#!/bin/sh
# host 端每 10 秒記錄各卡顯存/使用率與模型容器記憶體:monitor.sh <csv> [container]
# gpu_mib、gpu_util 以 ; 分隔各卡;沒給 container 時 ctr_mem 留空。
out=$1; ctr=$2
[ -f "$out" ] || echo "ts,gpu_mib,gpu_util,ctr_mem" > "$out"
while true; do
  q=$(nvidia-smi --query-gpu=memory.used,utilization.gpu --format=csv,noheader,nounits | tr -d ' ')
  mib=$(echo "$q" | cut -d, -f1 | paste -sd ';' -)
  util=$(echo "$q" | cut -d, -f2 | paste -sd ';' -)
  m=""
  [ -n "$ctr" ] && m=$(docker stats --no-stream --format '{{.MemUsage}}' "$ctr" 2>/dev/null | cut -d/ -f1 | tr -d ' ')
  echo "$(date -u +%FT%T),$mib,$util,$m" >> "$out"
  sleep 10
done
