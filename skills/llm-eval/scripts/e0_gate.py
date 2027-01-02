"""E0 部署關卡:整數答案數學題組(預設 AIME 2026,data/aime_2026.jsonl)× N 次取樣,對照官方自報分數。

題組 jsonl 每列:{"id", "problem", "answer"(整數)}。可中斷續跑:已完成的 (id, sample) 會跳過。
"""
import argparse, json, re
from common import CFG, chat, append, load_done, pool, log, path, role, concurrency

ap = argparse.ArgumentParser()
ap.add_argument("--data", default=path("data", "aime_2026.jsonl"))
ap.add_argument("--out", default=path("e0", "raw.jsonl"))
ap.add_argument("--samples", type=int, default=4)
ap.add_argument("--limit", type=int, default=0, help="只跑前 N 題(試跑用)")
ap.add_argument("--strength", default=None, help="預設用 roles.hard")
ap.add_argument("--max-tokens", type=int, default=CFG.get("max_tokens_reasoning", 32768))
args = ap.parse_args()
INSTR = "Please reason step by step, and put your final answer within \\boxed{}."
S = args.strength or role("hard")

probs = [json.loads(l) for l in open(args.data, encoding="utf-8")]
probs.sort(key=lambda r: str(r["id"]).zfill(8))
if args.limit:
    probs = probs[:args.limit]
done = load_done(args.out, lambda r: (str(r["id"]), r["sample"]))
jobs = [(p, s) for p in probs for s in range(args.samples) if (str(p["id"]), s) not in done]


def last_boxed(text):
    i = text.rfind("\\boxed{")
    if i < 0:
        return None
    j, depth = i + len("\\boxed{"), 1
    k = j
    while k < len(text) and depth:
        depth += {"{": 1, "}": -1}.get(text[k], 0)
        k += 1
    return text[j:k - 1] if depth == 0 else None


def extract(content):
    b = last_boxed(content or "")
    src = b if b is not None else (content or "")
    nums = re.findall(r"-?\d+", src.replace(",", ""))
    return (int(nums[-1]) if nums else None), (b is not None)


def run(job):
    p, s = job
    res = chat([{"role": "user", "content": f"{p['problem']}\n\n{INSTR}"}], strength=S, max_tokens=args.max_tokens)
    pred, boxed = extract(res["content"])
    ans = int(p["answer"])
    append(args.out, {"id": str(p["id"]), "sample": s, "answer": ans, "pred": pred, "boxed": boxed,
                      "correct": pred == ans, "max_tokens": args.max_tokens, **res})
    log(f"{p['id']} s{s} pred={pred} ans={ans}", "OK" if pred == ans else "X", res["finish_reason"],
        f"rtok={res['reasoning_tokens']} e2e={res['e2e_s']}s", res["error"] or "")


log(f"strength={S} todo={len(jobs)} done={len(done)}")
pool(run, jobs, concurrency())
print("E0_FINISHED", flush=True)
