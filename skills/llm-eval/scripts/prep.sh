#!/bin/sh
# 準備依賴與資料(在跑評測的 host 上、工作目錄內執行一次):./prep.sh
# - Python 套件裝到 ./pylib(給 run_py.sh 的容器用;本機 venv 跑的話改用 pip install -r requirements.txt)
# - data/aime_2026.jsonl(MathArena/aime_2026)、data/math500/test.jsonl、data/gutenberg/{2600,2701}.txt
# 外網不穩時每步重試 20 次;Gutenberg 主站常 503,依序換鏡像。
cd "$(dirname "$0")" || exit 1
D=$PWD
mkdir -p data/math500 data/gutenberg pylib
PY="docker run --rm --user $(id -u):$(id -g) -e HOME=/tmp -e PYTHONPATH=/eval/pylib --network host -v $D:/eval python:3.12-slim"
retry() { for i in $(seq 1 20); do "$@" && return 0; sleep 5; done; return 1; }

if [ ! -f pylib/.ok ]; then
  retry $PY pip install -q --target /eval/pylib -r /eval/requirements.txt && touch pylib/.ok && echo PIP_OK
fi
[ -f data/math500/test.jsonl ] || retry $PY python -c "
from huggingface_hub import snapshot_download as s
s('HuggingFaceH4/MATH-500', repo_type='dataset', local_dir='/eval/data/math500')" && echo MATH500_OK
[ -f data/aime_2026.jsonl ] || retry $PY python -c "
import glob, json, pandas as pd
from huggingface_hub import snapshot_download as s
p = s('MathArena/aime_2026', repo_type='dataset', local_dir='/eval/data/aime_2026_raw')
df = pd.concat(pd.read_parquet(f) for f in sorted(glob.glob(p + '/**/*.parquet', recursive=True)))
with open('/eval/data/aime_2026.jsonl', 'w', encoding='utf-8') as f:
    for r in df.sort_values('problem_idx').itertuples():
        f.write(json.dumps({'id': str(r.problem_idx), 'problem': r.problem, 'answer': int(r.answer)}, ensure_ascii=False) + '\n')
print(len(df), 'problems')" && echo AIME_OK

fetch() {  # fetch <書號> <目錄路徑 如 2/6/0/2600>
  out=data/gutenberg/$1.txt
  [ -s "$out" ] && return 0
  for u in "https://www.gutenberg.org/cache/epub/$1/pg$1.txt" \
           "https://mirror.csclub.uwaterloo.ca/gutenberg/$2/$1-0.txt" \
           "https://aleph.gutenberg.org/$2/$1-0.txt" \
           "https://gutenberg.pglaf.org/$2/$1-0.txt"; do
    for i in 1 2 3; do
      curl -fsSL --max-time 180 -o "$out.tmp" "$u" && grep -q "START OF" "$out.tmp" && mv "$out.tmp" "$out" && echo "GB_OK $1 <- $u" && return 0
      sleep 5
    done
  done
  rm -f "$out.tmp"; echo "GB_FAIL $1"; return 1
}
fetch 2600 2/6/0/2600   # War and Peace(E3 haystack)
fetch 2701 2/7/0/2701   # Moby Dick(E5 摘要)
ls -la data data/gutenberg
echo PREP_DONE
