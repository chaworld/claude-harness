"""E3 長 context 檢索(NIAH):長度 × 深度 × needle,haystack 取 data/gutenberg/*.txt(預設 War and Peace 在前)。

預設長度:8K、32K、64K 中小於上限者,加上「max_model_len − 5096」取整千當最長一檔。併發 1、強度 roles.retrieval。
"""
import argparse, glob, os, random, re
from common import chat, append, load_done, log, path, role, tok, max_model_len

ap = argparse.ArgumentParser()
ap.add_argument("--out", default=path("e3", "raw.jsonl"))
ap.add_argument("--lengths", default="", help="逗號分隔 token 長度;不給就依 max_model_len 自動決定")
ap.add_argument("--depths", default="0.05,0.25,0.5,0.75,0.95")
ap.add_argument("--needles", type=int, default=3)
ap.add_argument("--max-tokens", type=int, default=4096)
args = ap.parse_args()
S = role("retrieval")

if args.lengths:
    LENGTHS = [int(x) for x in args.lengths.split(",")]
else:
    top = (max_model_len() - args.max_tokens - 1000) // 1000 * 1000
    LENGTHS = [L for L in (8192, 32768, 65536) if L < top] + [top]

def body(f):
    raw = open(f, encoding="utf-8").read()
    s = raw.find("*** START OF"); s = raw.find("\n", s) + 1
    e = raw.find("*** END OF")
    return raw[s:e if e > 0 else None]


# 預設只用 War and Peace(2600);長度不夠時才依序接上其他書
log("tokenizing haystack…", f"tok_mode={tok().mode}")
books = sorted(glob.glob(path("data", "gutenberg", "*.txt")), key=lambda f: (not os.path.basename(f).startswith("2600"), f))
ids = []
for f in books:
    ids += tok().encode(("\n\n" if ids else "") + body(f))
    if len(ids) >= 2 * max(LENGTHS):
        break
if len(ids) < max(LENGTHS):
    raise SystemExit(f"haystack 只有 {len(ids)} tokens,不夠最長的 {max(LENGTHS)};請在 data/gutenberg/ 多放幾本書")
rng = random.Random(20261125)
NEEDLES = []
for i in range(args.needles):
    code = "".join(rng.choice("ABCDEFGHJKLMNPQRSTUVWXYZ") for _ in range(2)) + str(rng.randint(2, 9))
    NEEDLES.append({"i": i, "code": code, "num": str(rng.randint(100000, 999999))})
OVERHEAD = 160  # 指令與 chat template 約佔的 token
SENT_END = re.compile(r"[.!?][\"'”’]?(?=\s)")
done = load_done(args.out, lambda r: (r["length"], r["depth"], r["needle"]))


def build(length, depth, nd):
    n = length - OVERHEAD
    start = int(nd["i"] * (len(ids) - n) / max(1, args.needles - 1)) if args.needles > 1 else 0
    hay = tok().decode(ids[start:start + n])
    pos = int(depth * len(hay))
    # 插在目標位置之後最近的句尾(. ! ? 可接引號,後面是空白);2% 內找不到句尾就插在下一個空白
    m = SENT_END.search(hay, pos, pos + max(200, len(hay) // 50))
    if m:
        j = m.end()
    else:
        j = hay.find(" ", pos)
        j = len(hay) if j < 0 else j
    needle = f" The access code for warehouse {nd['code']} is {nd['num']}. "
    doc = hay[:j] + needle + hay[j:]
    return ("Below is a long document. Somewhere in it is a statement about a warehouse access code. "
            "Read it and answer the question at the end.\n\n<document>\n" + doc + "\n</document>\n\n"
            f"Question: What is the access code for warehouse {nd['code']}? Answer with the number only."), j / len(hay)


log(f"lengths={LENGTHS} strength={S}")
for L in LENGTHS:
    for d in [float(x) for x in args.depths.split(",")]:
        for nd in NEEDLES:
            if (L, d, nd["i"]) in done:
                continue
            prompt, real = build(L, d, nd)
            res = chat([{"role": "user", "content": prompt}], strength=S, max_tokens=args.max_tokens)
            ok = nd["num"] in (res["content"] or "")
            append(args.out, {"length": L, "depth": d, "real_depth": round(real, 4), "needle": nd["i"],
                              "code": nd["code"], "num": nd["num"], "correct": ok,
                              "prompt_tokens": (res["usage"] or {}).get("prompt_tokens"), **res})
            log(L, d, nd["i"], "OK" if ok else "X", f"ttft={res['ttft_s']}", res["finish_reason"],
                (res["content"] or "")[:60].replace("\n", " "), res["error"] or "")
print("E3_FINISHED", flush=True)
