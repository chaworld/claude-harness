"""E6 程式能力(補充實驗):20 題 Python 函式題 × runs,強度 roles.default,併發 N。

只負責產生答案並落檔到 e6/raw.jsonl。判分用 grade_e6.py,在沒有網路的容器裡執行模型寫的程式。
"""
import argparse
import json

from common import append, chat, concurrency, load_done, log, path, pool, role

ap = argparse.ArgumentParser()
ap.add_argument("--out", default=path("e6", "raw.jsonl"))
ap.add_argument("--problems", default=path("e6_problems.json"))
ap.add_argument("--runs", type=int, default=2)
ap.add_argument("--only", default="", help="逗號分隔的題號,例 P01,P05")
ap.add_argument("--strength", default="", help="指定強度;不給就用 roles.default")
ap.add_argument("--max-tokens", type=int, default=16384)
args = ap.parse_args()

PF = json.load(open(args.problems, encoding="utf-8"))
SYS, PROBS = PF["system"], PF["problems"]
if args.only:
    keep = set(args.only.split(","))
    PROBS = [p for p in PROBS if p["id"] in keep]
S = args.strength or role("default")
done = load_done(args.out, lambda r: (r["pid"], r["run"], r["strength"]))


def run(job):
    p, k = job
    msgs = [{"role": "system", "content": SYS}, {"role": "user", "content": p["prompt"]}]
    res = chat(msgs, strength=S, max_tokens=args.max_tokens)
    append(args.out, {"pid": p["id"], "run": k, "entry": p["entry"], **res})
    log(p["id"], k, res["finish_reason"], f"rtok={res['reasoning_tokens']}", f"e2e={res['e2e_s']}", res["error"] or "")


jobs = [(p, k) for p in PROBS for k in range(args.runs) if (p["id"], k, S) not in done]
log(f"strength={S} todo={len(jobs)}")
pool(run, jobs, concurrency())
print("E6_FINISHED", flush=True)
