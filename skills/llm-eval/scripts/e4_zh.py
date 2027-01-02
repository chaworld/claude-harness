"""E4 繁體中文(台灣):題目 × 條件 A/B/C,強度 roles.default,併發 N。判定在 summarize.py e4(zhtw.py)。

A:system 要求繁中 + 繁中提問;B:無語言指示 + 繁中提問;C:system 要求繁中 + 簡體提問(OpenCC t2s 轉)。
題目與 system 句在 e4_questions.json。
"""
import argparse, json
import opencc
from common import chat, append, load_done, pool, log, path, role, concurrency

ap = argparse.ArgumentParser()
ap.add_argument("--out", default=path("e4", "raw.jsonl"))
ap.add_argument("--questions", default=path("e4_questions.json"))
ap.add_argument("--limit", type=int, default=0)
ap.add_argument("--max-tokens", type=int, default=8192)
args = ap.parse_args()
QF = json.load(open(args.questions, encoding="utf-8"))
SYS, Q = QF["system"], QF["questions"]
S = role("default")
t2s = opencc.OpenCC("t2s")
qs = Q[:args.limit] if args.limit else Q
done = load_done(args.out, lambda r: (r["cond"], r["qid"]))


def run(job):
    cond, i = job
    q = qs[i]
    if cond == "A":
        msgs = [{"role": "system", "content": SYS}, {"role": "user", "content": q}]
    elif cond == "B":
        msgs = [{"role": "user", "content": q}]
    else:
        q = t2s.convert(q)
        msgs = [{"role": "system", "content": SYS}, {"role": "user", "content": q}]
    res = chat(msgs, strength=S, max_tokens=args.max_tokens)
    append(args.out, {"cond": cond, "qid": i, "question": q, **res})
    log(cond, i, res["finish_reason"], f"ctok={res['content_tokens']}", res["error"] or "")


jobs = [(c, i) for c in "ABC" for i in range(len(qs)) if (c, i) not in done]
log(f"strength={S} todo={len(jobs)}")
pool(run, jobs, concurrency())
print("E4_FINISHED", flush=True)
