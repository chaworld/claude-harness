"""E6 判分:取出模型回覆的 Python 程式碼,逐題跑單元測試,寫出 e6/summary.json。

一定要在隔離容器內執行(模型寫的程式碼不可信),用 grade_e6.sh 啟動:
    docker run --network none --memory 1g --pids-limit 256 ...
每一筆答案在獨立的子程序裡跑,逾時 10 秒算失敗。
"""
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile

W = os.environ.get("EVAL_DIR", "/eval")
PROBS = {p["id"]: p for p in json.load(open(os.path.join(W, "e6_problems.json"), encoding="utf-8"))["problems"]}
RAW = os.path.join(W, "e6", "raw.jsonl")
TIMEOUT_S = 10

HARNESS = """
import json, sys
src = open(sys.argv[1], encoding="utf-8").read()
tests = json.load(open(sys.argv[2], encoding="utf-8"))
ns = {"__name__": "solution"}
try:
    exec(compile(src, "solution.py", "exec"), ns)
except BaseException as e:
    print(json.dumps({"compile_error": repr(e)[:300]})); sys.exit(0)
res = []
for t in tests:
    try:
        exec(t, dict(ns)); res.append(None)
    except BaseException as e:
        res.append(repr(e)[:200])
print(json.dumps({"results": res}))
"""


def extract_code(text: str) -> str:
    """取最後一個 ```python 區塊;沒有就取最後一個 ``` 區塊;都沒有就回傳空字串。"""
    blocks = re.findall(r"```(?:python|py)\s*\n(.*?)```", text, re.S)
    if not blocks:
        blocks = re.findall(r"```\s*\n(.*?)```", text, re.S)
    return blocks[-1] if blocks else ""


def grade(code: str, tests: list[str]) -> dict:
    if not code.strip():
        return {"status": "no_code", "passed": 0, "total": len(tests)}
    with tempfile.TemporaryDirectory() as d:
        sp, tp, hp = (os.path.join(d, n) for n in ("solution.py", "tests.json", "h.py"))
        with open(sp, "w", encoding="utf-8", newline="\n") as f:
            f.write(code)
        with open(tp, "w", encoding="utf-8", newline="\n") as f:
            json.dump(tests, f)
        with open(hp, "w", encoding="utf-8", newline="\n") as f:
            f.write(HARNESS)
        try:
            cp = subprocess.run([sys.executable, hp, sp, tp], capture_output=True, text=True, timeout=TIMEOUT_S, cwd=d)
        except subprocess.TimeoutExpired:
            return {"status": "timeout", "passed": 0, "total": len(tests)}
    try:
        r = json.loads(cp.stdout.strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError):
        return {"status": "crash", "passed": 0, "total": len(tests), "stderr": cp.stderr[-300:]}
    if "compile_error" in r:
        return {"status": "compile_error", "passed": 0, "total": len(tests), "detail": r["compile_error"]}
    fails = [(i, e) for i, e in enumerate(r["results"]) if e]
    return {"status": "pass" if not fails else "fail", "passed": len(tests) - len(fails),
            "total": len(tests), "fails": fails[:5]}


def main() -> None:
    rows = [json.loads(l) for l in open(RAW, encoding="utf-8")]
    per, recs = {}, []
    for r in rows:
        p = PROBS[r["pid"]]
        g = grade(extract_code(r.get("content") or ""), p["tests"]) if not r.get("error") else \
            {"status": "request_error", "passed": 0, "total": len(p["tests"]), "detail": r["error"]}
        recs.append({"pid": r["pid"], "run": r["run"], "strength": r.get("strength"),
                     "finish_reason": r.get("finish_reason"), "reasoning_tokens": r.get("reasoning_tokens"),
                     "e2e_s": r.get("e2e_s"), **g})
        per.setdefault(r["pid"], []).append(g["status"] == "pass")
    n = len(recs)
    ok = sum(1 for x in recs if x["status"] == "pass")
    e2e = [x["e2e_s"] for x in recs if x.get("e2e_s")]
    rtok = [x["reasoning_tokens"] for x in recs if x.get("reasoning_tokens") is not None]
    summary = {
        "n": n,
        "pass_rate": round(ok / n, 4) if n else None,
        "pass_at_all_runs": sum(all(v) for v in per.values()),
        "pass_at_any_run": sum(any(v) for v in per.values()),
        "problems": len(per),
        "status_counts": {s: sum(1 for x in recs if x["status"] == s) for s in sorted({x["status"] for x in recs})},
        "length_cut": sum(1 for x in recs if x["finish_reason"] == "length"),
        "e2e_p50_s": statistics.median(e2e) if e2e else None,
        "reasoning_tokens_p50": statistics.median(rtok) if rtok else None,
        "failed": [x for x in recs if x["status"] != "pass"],
    }
    # 評測目錄在容器內是只讀掛載:完整結果印到 stdout,由 grade_e6.sh 寫回主機的 e6/summary.json
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    print(json.dumps({k: v for k, v in summary.items() if k != "failed"}, ensure_ascii=False), file=sys.stderr)


if __name__ == "__main__":
    main()
