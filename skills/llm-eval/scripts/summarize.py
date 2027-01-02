"""彙整:python summarize.py e0|e1|e2|e3|e4|e5 [結果資料夾] → 寫 <資料夾>/summary.json 並印出。

門檻預設值見 TH;要改就在 config.json 的 "thresholds" 覆寫同名鍵。
"""
import csv, json, os, sys
from collections import Counter, defaultdict
from common import CFG, LEVELS, path

EXP = sys.argv[1]
D = sys.argv[2] if len(sys.argv) > 2 else path(EXP)
TH = {"e0_pass_gap_pp": 10, "e0_warn_gap_pp": 20, "e1_decision_pp": 3, "e1_interactive_s": 60,
      "e2_usable_pct": 90, "e3_short_pct": 90, "e3_red_pct": 50, "e4_terms_per_1k": 1,
      "e5_length_pct": 5, "e5_vram_creep_mib": 300}
TH.update(CFG.get("thresholds") or {})


def rows(name="raw.jsonl"):
    p = os.path.join(D, name)
    return [json.loads(l) for l in open(p, encoding="utf-8")] if os.path.exists(p) else []


def pct(xs, q):
    xs = sorted(x for x in xs if x is not None)
    return xs[min(len(xs) - 1, int(round(q / 100 * (len(xs) - 1))))] if xs else None


def p50(xs):
    return pct(xs, 50)


def e0():
    rs = rows()
    by_p = defaultdict(list)
    for r in rs:
        by_p[str(r.get("id", r.get("problem_idx")))].append(r)
    n = len(rs)
    acc = round(100 * sum(r["correct"] for r in rs) / n, 1)
    off = (CFG.get("official") or {}).get("e0")
    fin = Counter(r["finish_reason"] or ("error" if r["error"] else "none") for r in rs)
    out = {"requests": n, "problems": len(by_p), "avg_acc_pct": acc,
           "pass_at_k_pct": round(100 * sum(any(r["correct"] for r in v) for v in by_p.values()) / len(by_p), 1),
           "official_pct": off, "gap_pp": round(acc - off, 1) if off is not None else None,
           "reasoning_tokens_p50": p50([r["reasoning_tokens"] for r in rs]),
           "reasoning_tokens_p90": pct([r["reasoning_tokens"] for r in rs], 90),
           "e2e_s_p50": p50([r["e2e_s"] for r in rs]), "e2e_s_p90": pct([r["e2e_s"] for r in rs], 90),
           "finish_reason": dict(fin), "length_pct": round(100 * fin.get("length", 0) / n, 1),
           "no_boxed": sum(not r["boxed"] for r in rs), "errors": sum(bool(r["error"]) for r in rs),
           "per_problem": {p: f"{sum(r['correct'] for r in v)}/{len(v)}" for p, v in sorted(by_p.items(), key=lambda x: x[0].zfill(8))}}
    if off is None:
        out["verdict"] = "NO_REFERENCE"
    else:
        out["verdict"] = ("PASS" if acc >= off - TH["e0_pass_gap_pp"] else
                          "WARN" if acc >= off - TH["e0_warn_gap_pp"] else "FAIL")
    return out


def e1():
    rs = rows()
    if not rs:
        return {"_skipped": "沒有 raw 資料(強度不可調而跳過,或尚未跑)"}
    from math_verify import parse, verify
    mp = path("e1_manual_review.json")
    manual = json.load(open(mp, encoding="utf-8")) if os.path.exists(mp) else {}
    by = defaultdict(lambda: {"acc": [], "lat": []})
    overridden = []
    for r in rs:
        if r["phase"] == "acc":
            try:
                r["auto_correct"] = bool(verify(parse("$" + r["answer"] + "$"), parse(r["content"] or "")))
            except Exception:
                r["auto_correct"] = False
            r["correct"] = r["auto_correct"]
            m = manual.get(f"{r['strength']}|{r['unique_id']}")
            if m is not None:
                r["correct"] = m["correct"]
                if m["correct"] != r["auto_correct"]:
                    overridden.append(f"{r['strength']}|{r['unique_id']}")
            elif not r["auto_correct"]:
                overridden.append(f"未複核:{r['strength']}|{r['unique_id']}")
        by[r["strength"]][r["phase"]].append(r)
    order = [s for s in LEVELS if s in by] + [s for s in by if s not in LEVELS]
    out = {}
    for s in order:
        a, l = by[s]["acc"], by[s]["lat"]
        if not a:
            continue
        out[s] = {"n": len(a), "acc_pct": round(100 * sum(r["correct"] for r in a) / len(a), 1),
                  "auto_acc_pct": round(100 * sum(r["auto_correct"] for r in a) / len(a), 1),
                  "no_boxed": sum("\\boxed" not in (r["content"] or "") for r in a),
                  "rtok_p50": p50([r["reasoning_tokens"] for r in a]), "rtok_p90": pct([r["reasoning_tokens"] for r in a], 90),
                  "ctok_p50": p50([r["content_tokens"] for r in a]),
                  "length_pct": round(100 * sum(r["finish_reason"] == "length" for r in a) / len(a), 1),
                  "errors": sum(bool(r["error"]) for r in a),
                  "e2e_c4_p50": p50([r["e2e_s"] for r in a]), "e2e_c4_p90": pct([r["e2e_s"] for r in a], 90),
                  "lat_n": len(l), "ttft_c1_p50": p50([r["ttft_s"] for r in l]),
                  "e2e_c1_p50": p50([r["e2e_s"] for r in l]), "e2e_c1_max": max([r["e2e_s"] for r in l], default=None)}
    best = max(v["acc_pct"] for v in out.values())
    pick = next(s for s in out if out[s]["acc_pct"] >= best - TH["e1_decision_pp"])
    out["_decision"] = {"best_acc": best, "default_strength": pick,
                        "interactive_note": (out[pick]["e2e_c1_p50"] or 0) > TH["e1_interactive_s"],
                        "ceiling_note": min(v["acc_pct"] for k, v in out.items() if not k.startswith("_")) >= 95,
                        "unreviewed": sum(x.startswith("未複核") for x in overridden)}
    out["_wrong"] = {s: [r["unique_id"] for r in by[s]["acc"] if not r["correct"]] for s in order if by[s]["acc"]}
    out["_manual_overrides"] = overridden
    return out


def e2():
    rs = rows()
    out = {}
    for L in ["L1", "L2", "L3", "L4", "L5", "L6"]:
        x = [r for r in rs if r["layer"] == L]
        scored = [r for r in x if r["pass"] is not None]
        if not x:
            continue
        o = {"runs": len(x), "scored": len(scored), "pass": sum(bool(r["pass"]) for r in scored),
             "pass_pct": round(100 * sum(bool(r["pass"]) for r in scored) / len(scored), 1) if scored else None,
             "not_triggered": len(x) - len(scored),
             "fails": [f"{r['id']}#{r['run']}: {r['detail']}" for r in scored if not r["pass"]]}
        if L == "L5":
            o["how"] = dict(Counter(r["detail"] for r in scored if r["pass"]))
        if L == "L6":
            o["strict_pass_pct"] = round(100 * sum(bool(r["strict_pass"]) for r in scored) / len(scored), 1)
            o["max_calls_per_msg"] = dict(Counter(r["max_calls_per_msg"] for r in x))
        out[L] = o
    out["_usable"] = all((out.get(L, {}).get("pass_pct") or 0) >= TH["e2_usable_pct"] for L in ["L1", "L2", "L3", "L4"])
    out["_http_errors"] = sum(1 for r in rs for t in r["turns"] if t["error"])
    return out


def e3():
    rs = rows()
    grid = defaultdict(list); ttft = defaultdict(list); ptok = defaultdict(list)
    for r in rs:
        grid[(r["length"], r["depth"])].append(r["correct"])
        ttft[r["length"]].append(r["ttft_s"]); ptok[r["length"]].append(r["prompt_tokens"])
    lengths = sorted({k[0] for k in grid}); depths = sorted({k[1] for k in grid})
    table = {str(L): {str(d): f"{sum(grid[(L, d)])}/{len(grid[(L, d)])}" for d in depths} for L in lengths}
    flags = []
    for L in lengths:
        for d in depths:
            v = grid.get((L, d))
            if not v:
                flags.append(f"{L}@{d} 缺資料")
                continue
            if L <= 32768 and 100 * sum(v) / len(v) < TH["e3_short_pct"]:
                flags.append(f"{L}@{d} {sum(v)}/{len(v)} 未達 ≥{TH['e3_short_pct']}%")
            if L > 32768 and 0.2 < d < 0.8 and 100 * sum(v) / len(v) < TH["e3_red_pct"]:
                flags.append(f"{L}@{d} {sum(v)}/{len(v)} 中段低於 {TH['e3_red_pct']}%(標紅)")
    dev = [abs(r["real_depth"] - r["depth"]) for r in rs if r.get("real_depth") is not None]
    miss = [{"length": r["length"], "depth": r["depth"], "needle": r["needle"], "num": r["num"],
             "content": (r["content"] or "")[:200], "finish": r["finish_reason"], "error": r["error"]}
            for r in rs if not r["correct"]]
    return {"grid": table, "ttft_p50": {str(L): p50(ttft[L]) for L in lengths},
            "ttft_max": {str(L): max(x for x in ttft[L] if x) if any(ttft[L]) else None for L in lengths},
            "prompt_tokens_p50": {str(L): p50(ptok[L]) for L in lengths},
            "max_depth_deviation": round(max(dev), 4) if dev else None,
            "le32k_pass": not any("未達" in f for f in flags), "flags": flags, "misses": miss}


def e4():
    from zhtw import scan, BORDERLINE
    out = {}
    for cond in "ABC":
        rs = [r for r in rows() if r["cond"] == cond]
        if not rs:
            continue
        o = {"n": len(rs), "with_simplified": 0, "simplified_chars": Counter(), "terms": Counter(), "han_chars": 0,
             "reasoning_with_simplified": 0, "reasoning_terms": Counter(), "length": 0, "examples": []}
        for r in rs:
            ch, ht, han = scan(r["content"] or "")
            o["han_chars"] += han; o["terms"] += ht; o["simplified_chars"] += ch
            o["length"] += r["finish_reason"] == "length"
            if ch:
                o["with_simplified"] += 1
                c0 = next(iter(ch)); i = r["content"].find(c0)
                o["examples"].append(f"q{r['qid']}: …{r['content'][max(0, i - 15):i + 15]}…")
            rc, rh, _ = scan(r["reasoning"] or "")
            o["reasoning_with_simplified"] += bool(rc); o["reasoning_terms"] += rh
        o["with_simplified_pct"] = round(100 * o["with_simplified"] / o["n"], 1)
        o["terms_per_1k"] = round(1000 * sum(o["terms"].values()) / max(1, o["han_chars"]), 2)
        o["terms_per_1k_loose"] = round(1000 * sum(v for k, v in o["terms"].items() if k not in BORDERLINE)
                                        / max(1, o["han_chars"]), 2)
        for k in ("simplified_chars", "terms", "reasoning_terms"):
            o[k] = dict(o[k].most_common(30))
        o["examples"] = o["examples"][:10]
        out[cond] = o
    a = out.get("A", {})
    out["_A_pass"] = a.get("with_simplified", 1) == 0 and a.get("terms_per_1k", 99) <= TH["e4_terms_per_1k"]
    return out


def runaway(text):
    t = text[-2000:]
    if len(text) >= 500 and not text[-500:].strip():
        return "(結尾 500 字元全是空白/換行)"
    for i in range(0, max(0, len(t) - 50), 10):
        s = t[i:i + 50]
        if s.strip() and t.count(s) >= 3:
            return s
    return None


def _gpus(m):
    """host_mon.csv 一列 → 各卡顯存 MiB。新格式 gpu_mib="a;b",舊格式 gpu0_mib、gpu1_mib…"""
    if m.get("gpu_mib"):
        return [int(x) for x in m["gpu_mib"].split(";") if x.strip()]
    return [int(m[k]) for k in sorted(m) if k.startswith("gpu") and k.endswith("_mib") and m[k]]


def e5():
    rs = rows()
    fin = Counter(r["finish_reason"] or ("error" if r["error"] else "none") for r in rs)
    loops = []
    for r in rs:
        if r["finish_reason"] == "length":
            s = runaway((r["reasoning"] or "") + (r["content"] or ""))
            if s:
                loops.append({"i": r["i"], "kind": r["kind"], "strength": r["strength"], "repeat": s,
                              "tail": ((r["reasoning"] or "") + (r["content"] or ""))[-600:]})
    seq_ts = {r["seq"]: r["ts"] for r in rs}
    mp = os.path.join(D, "host_mon.csv")
    mon = list(csv.DictReader(open(mp))) if os.path.exists(mp) else []

    def vram_at(ts):
        after = [m for m in mon if m["ts"] >= ts]
        m = after[0] if after else (mon[-1] if mon else None)
        return {"ts": m["ts"], "gpu_mib": _gpus(m), "ctr_mem": m.get("ctr_mem")} if m else None

    met = rows("metrics.jsonl")
    v10 = vram_at(seq_ts.get(10, "")) if seq_ts else None
    vlast = vram_at(seq_ts[max(seq_ts)]) if seq_ts else None
    delta = None
    if v10 and vlast and v10["gpu_mib"] and len(v10["gpu_mib"]) == len(vlast["gpu_mib"]):
        delta = max(b - a for a, b in zip(v10["gpu_mib"], vlast["gpu_mib"]))
    by_kind = defaultdict(list)
    for r in rs:
        by_kind[r["kind"]].append(r["e2e_s"])
    rd = lambda f: open(os.path.join(D, f)).read().strip() if os.path.exists(os.path.join(D, f)) else None
    out = {"n": len(rs), "finish_reason": dict(fin),
           "length_pct": round(100 * fin.get("length", 0) / max(1, len(rs)), 1),
           "http_5xx": sum(1 for r in rs if (r["http"] or 0) >= 500), "errors": sum(bool(r["error"]) for r in rs),
           "runaway": loops, "vram_after_seq10": v10, "vram_after_last": vlast, "vram_delta_mib": delta,
           "vram_creep_flag": (delta or 0) > TH["e5_vram_creep_mib"],
           "gpu_max_mib": max([max(_gpus(m) or [0]) for m in mon], default=None),
           "max_waiting": max([m.get("vllm:num_requests_waiting", 0) for m in met], default=None),
           "max_kv_usage": max([m.get("vllm:kv_cache_usage_perc", 0) for m in met], default=None),
           "preemptions": max([m.get("vllm:num_preemptions_total", 0) for m in met], default=None),
           "metrics_errors": sum(1 for m in met if m.get("error")),
           "e2e_p50_by_kind": {k: p50(v) for k, v in by_kind.items()},
           "state_before": rd("state_before.txt"), "state_after": rd("state_after.txt")}
    import re
    rst = [int(m.group(1)) for s in (out["state_before"], out["state_after"]) if s
           for m in [re.search(r"restarts=(\d+)", s)] if m]
    out["restarts_delta"] = rst[1] - rst[0] if len(rst) == 2 else None
    out["_pass"] = (out["length_pct"] <= TH["e5_length_pct"] and not loops and out["http_5xx"] == 0
                    and out["errors"] == 0 and not out["vram_creep_flag"] and not out["restarts_delta"])
    return out


res = {"e0": e0, "e1": e1, "e2": e2, "e3": e3, "e4": e4, "e5": e5}[EXP]()
json.dump(res, open(os.path.join(D, "summary.json"), "w", encoding="utf-8", newline="\n"), ensure_ascii=False, indent=1)
print(json.dumps(res, ensure_ascii=False, indent=1))
