"""E1 推理強度掃描:同一組題目 × 每個強度各 1 次(併發 N 量正確率),另每強度前 K 題併發 1 量延遲。

預設題組:MATH-500 Level 5 固定 seed 抽 40 題(data/math500/test.jsonl)。
--data 可換成任意 jsonl({"id","problem","answer"},答案用 LaTeX 字串),例如 AIME 級題組。
評分在 summarize.py e1(math-verify),自動判錯的要人工複核(review_e1.py)。
"""
import argparse, json, random, sys
from common import CFG, LEVELS, chat, append, load_done, pool, log, path, concurrency

ap = argparse.ArgumentParser()
ap.add_argument("--out", default=path("e1", "raw.jsonl"))
ap.add_argument("--data", default="", help="自訂題組 jsonl;不給就用 MATH-500 Level 5")
ap.add_argument("--n", type=int, default=40)
ap.add_argument("--lat-n", type=int, default=5)
ap.add_argument("--levels", default=",".join(LEVELS))
ap.add_argument("--seed", type=int, default=20261125)
ap.add_argument("--max-tokens", type=int, default=CFG.get("max_tokens_reasoning", 32768))
args = ap.parse_args()
INSTR = "Please reason step by step, and put your final answer within \\boxed{}."
levels = [x for x in args.levels.split(",") if x]
if not levels:
    print("E1_SKIPPED:config 的 strength.levels 是空的(模型沒有可調強度)", flush=True)
    sys.exit(0)

if args.data:
    pool_rows = [json.loads(l) for l in open(args.data, encoding="utf-8")]
    for r in pool_rows:
        r["unique_id"] = str(r["id"]); r.setdefault("subject", "")
else:
    rows = [json.loads(l) for l in open(path("data", "math500", "test.jsonl"), encoding="utf-8")]
    pool_rows = sorted([r for r in rows if int(r["level"]) == 5], key=lambda r: r["unique_id"])
probs = random.Random(args.seed).sample(pool_rows, min(args.n, len(pool_rows)))
done = load_done(args.out, lambda r: (r["phase"], r["strength"], r["unique_id"]))


def run(job):
    phase, s, p = job
    res = chat([{"role": "user", "content": f"{p['problem']}\n\n{INSTR}"}], strength=s, max_tokens=args.max_tokens)
    append(args.out, {"phase": phase, "unique_id": p["unique_id"], "subject": p.get("subject", ""),
                      "answer": str(p["answer"]), **res})
    log(phase, s, p["unique_id"], res["finish_reason"], f"rtok={res['reasoning_tokens']}",
        f"e2e={res['e2e_s']}s", res["error"] or "")


acc = [("acc", s, p) for s in levels for p in probs if ("acc", s, p["unique_id"]) not in done]
lat = [("lat", s, p) for s in levels for p in probs[:args.lat_n] if ("lat", s, p["unique_id"]) not in done]
log(f"levels={levels} acc todo={len(acc)} lat todo={len(lat)}")
pool(run, acc, concurrency())
pool(run, lat, 1)
print("E1_FINISHED", flush=True)
