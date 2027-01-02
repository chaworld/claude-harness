"""E5 穩定性:N 次混合請求(短問答 40%、程式 20%、tool 20%、8K 摘要 20%),併發 N,強度輪替 roles.rotate。

另起執行緒每 10 秒抓 /metrics(vLLM 指標;非 vLLM 會記 error,不影響主流程)。
GPU 顯存與容器記憶體由 host 端 monitor.sh 記錄到 e5/host_mon.csv(run_all.sh 會自動起)。
"""
import argparse, glob, json, os, threading
from common import CFG, ROOT, chat, append, load_done, pool, log, path, role, tok, concurrency, get_text

ap = argparse.ArgumentParser()
ap.add_argument("--out", default=path("e5", "raw.jsonl"))
ap.add_argument("--n", type=int, default=150)
ap.add_argument("--max-tokens", type=int, default=8192)
ap.add_argument("--doc-tokens", type=int, default=7800)
args = ap.parse_args()

P = json.load(open(path("e5_prompts.json"), encoding="utf-8"))
SHORT, CODE, TOOLQ = P["short"], P["code"], P["toolq"]
cases = json.load(open(path("e2_cases.json"), encoding="utf-8"))
TOOLS = [{"type": "function", "function": {"name": n, **d}} for n, d in cases["tools"].items()]
books = sorted(glob.glob(path("data", "gutenberg", "*.txt")), key=lambda f: (not os.path.basename(f).startswith("2701"), f))
raw = open(books[0], encoding="utf-8").read()
st = raw.find("*** START OF"); st = raw.find("\n", st) + 1
en = raw.find("*** END OF")
ids = tok().encode(raw[st:en if en > 0 else None])
STRENGTHS = role("rotate")


def make(i):
    kind = ["short", "short", "code", "tool", "summary"][i % 5]
    s = STRENGTHS[i % len(STRENGTHS)]
    k = i // 5
    if kind == "short":
        return kind, s, [{"role": "user", "content": SHORT[(k * 2 + (i % 5)) % len(SHORT)]}], None
    if kind == "code":
        return kind, s, [{"role": "user", "content": CODE[k % len(CODE)]}], None
    if kind == "tool":
        return kind, s, [{"role": "user", "content": TOOLQ[k % len(TOOLQ)]}], TOOLS
    off = (k * 9000) % max(1, len(ids) - args.doc_tokens - 200)
    doc = tok().decode(ids[off:off + args.doc_tokens])
    return kind, s, [{"role": "user", "content": "請用繁體中文摘要以下英文文章,300 字以內:\n\n" + doc}], None


MET = path("e5", "metrics.jsonl")
METRICS_URL = CFG.get("metrics_url") or ROOT + "/metrics"
done = load_done(args.out, lambda r: r["i"])
counter = {"n": len(done)}
clock = threading.Lock()
stop = threading.Event()


def scrape():
    keys = ("vllm:num_requests_running", "vllm:num_requests_waiting", "vllm:kv_cache_usage_perc",
            "vllm:gpu_cache_usage_perc", "vllm:num_preemptions_total")
    while not stop.is_set():
        try:
            m = {}
            for line in get_text(METRICS_URL, timeout=5).splitlines():
                if line.startswith(keys):
                    name, val = line.rsplit(" ", 1)
                    m[name.split("{")[0]] = m.get(name.split("{")[0], 0) + float(val)
            append(MET, {"completed": counter["n"], **m})
        except Exception as e:
            append(MET, {"completed": counter["n"], "error": repr(e)[:200]})
        stop.wait(10)


def run(i):
    kind, s, msgs, tools = make(i)
    res = chat(msgs, strength=s, max_tokens=args.max_tokens, tools=tools)
    with clock:
        counter["n"] += 1
        seq = counter["n"]
    append(args.out, {"i": i, "seq": seq, "kind": kind, **res})
    log(i, seq, kind, s, res["finish_reason"], f"http={res['http']}", f"ctok={res['content_tokens']}",
        f"rtok={res['reasoning_tokens']}", res["error"] or "")


th = threading.Thread(target=scrape, daemon=True); th.start()
jobs = [i for i in range(args.n) if i not in done]
log(f"strengths={STRENGTHS} todo={len(jobs)}")
pool(run, jobs, concurrency())
stop.set(); th.join(timeout=15)
print("E5_FINISHED", flush=True)
