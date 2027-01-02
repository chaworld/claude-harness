"""E2 tool calling 分層(L1–L6):case 定義在 e2_cases.json,工具結果由本檔的 mock 決定性產生。
每個 case 跑 --runs 次,強度 roles.default,併發 N。逐筆即時判定寫入 raw.jsonl。
新增 case 只改 e2_cases.json;新增工具要同時在 default_mock() 補 mock 回傳。"""
import argparse, json, uuid
from common import chat, append, load_done, pool, log, path, role, concurrency

ap = argparse.ArgumentParser()
ap.add_argument("--cases", default=path("e2_cases.json"))
ap.add_argument("--out", default=path("e2", "raw.jsonl"))
ap.add_argument("--runs", type=int, default=3)
ap.add_argument("--only", default="", help="只跑指定 id 前綴,逗號分隔")
ap.add_argument("--strength", default=None, help="預設用 roles.default")
args = ap.parse_args()
args.strength = args.strength or role("default")

CFG = json.load(open(args.cases, encoding="utf-8"))
TOOLS = CFG["tools"]
RATES = {("USD", "TWD"): 32.47, ("EUR", "TWD"): 34.05, ("USD", "JPY"): 154.2, ("GBP", "HKD"): 9.87,
         ("JPY", "TWD"): 0.2105}
STOCKS = {"AAPL": 231.5, "NVDA": 142.37, "2330.TW": 1085.0}
FORECAST = [("2026-11-26", 20), ("2026-11-27", 80), ("2026-11-28", 40), ("2026-11-29", 10),
            ("2026-11-30", 30), ("2026-12-01", 60), ("2026-12-02", 15)]


def tool_defs(case):
    names = case["tools"]
    if names == "L3":
        names = CFG["l3_tools"]
    elif names == "ALL":
        names = list(TOOLS)
    return [{"type": "function", "function": {"name": n, **TOOLS[n]}} for n in names]


def rate(b, q):
    b, q = str(b).upper(), str(q).upper()
    if (b, q) in RATES:
        return RATES[(b, q)]
    if (q, b) in RATES:
        return round(1 / RATES[(q, b)], 6)
    return 1.234


def default_mock(name, a):
    if name == "get_weather":
        r = {"city": a.get("city"), "temp_c": 23.4, "condition": "多雲", "humidity_pct": 71}
        if a.get("unit") == "fahrenheit":
            r["temp_f"] = 74.1
        return r
    if name == "get_weather_forecast":
        try:
            d = max(1, min(7, int(a.get("days", 3))))
        except (TypeError, ValueError):
            d = 3
        return {"city": a.get("city"), "days": [{"date": x, "rain_prob_pct": p} for x, p in FORECAST[:d]]}
    if name == "convert_currency":
        r = rate(a.get("from_currency"), a.get("to_currency"))
        try:
            amt = float(str(a.get("amount", 0)).replace(",", ""))
        except ValueError:
            return {"error": f"invalid amount {a.get('amount')!r}"}
        return {"amount": amt, "from": a.get("from_currency"), "to": a.get("to_currency"), "rate": r,
                "result": round(amt * r, 2)}
    if name == "get_exchange_rate":
        return {"base": a.get("base"), "quote": a.get("quote"), "rate": rate(a.get("base"), a.get("quote"))}
    if name == "search_flights":
        return {"flights": [{"flight": "CI100", "depart": "07:50", "price_twd": 12480},
                            {"flight": "BR132", "depart": "09:10", "price_twd": 13950},
                            {"flight": "JX820", "depart": "14:25", "price_twd": 15200}]}
    if name == "book_meeting_room":
        return {"status": "confirmed", "booking_id": "BK-7731", "room": a.get("room")}
    if name == "get_stock_price":
        t = str(a.get("ticker", "")).upper()
        return {"ticker": t, "price": STOCKS.get(t, 100.0), "currency": "TWD" if t.endswith(".TW") else "USD"}
    if name == "send_email":
        return {"status": "sent", "message_id": "MSG-55120"}
    if name == "lookup_order":
        return {"order_id": a.get("order_id"), "status": "已出貨", "carrier": "黑貓宅急便", "tracking_no": "TW8812345"}
    if name == "get_user_profile":
        return {"user_id": a.get("user_id"), "name": "林雅婷", "email": "yating.lin@example.com", "tier": "金卡"}
    if name == "create_calendar_event":
        return {"status": "created", "event_id": "EV-3390"}
    return {"error": f"unknown tool {name}"}


def match(exp, act):
    if isinstance(exp, dict):
        if "any" in exp:
            return any(match(e, act) for e in exp["any"])
        s = json.dumps(act, ensure_ascii=False).lower() if isinstance(act, (list, dict)) else str(act).lower()
        if "contains" in exp:
            return str(exp["contains"]).lower() in s
        if "contains_all" in exp:
            return all(str(e).lower() in s for e in exp["contains_all"])
        if "any_contains" in exp:
            return any(str(e).lower() in s for e in exp["any_contains"])
        if "range" in exp:
            try:
                return exp["range"][0] <= float(act) <= exp["range"][1]
            except (TypeError, ValueError):
                return False
    if isinstance(exp, (int, float)) and not isinstance(exp, bool):
        try:
            return float(act) == float(exp)
        except (TypeError, ValueError):
            return False
    return str(act).strip().lower() == str(exp).strip().lower()


def match_args(expected, a):
    if not isinstance(a, dict):
        return False, ["args 不是 JSON 物件"]
    bad = [k for k, v in expected.items() if not match(v, a.get(k))]
    return not bad, [f"{k}={a.get(k)!r}" for k in bad]


def schema_errors(name, a):
    """檢查必填欄位與 integer/number/array/enum 型別(對應 eval-plan L2「符合 JSON schema」)。"""
    sch = TOOLS[name]["parameters"]
    errs = [f"缺必填 {k}" for k in sch.get("required", []) if k not in a]
    for k, v in a.items():
        p = sch["properties"].get(k)
        if p is None:
            continue
        t = p.get("type")
        if t == "integer" and not (isinstance(v, int) and not isinstance(v, bool)):
            errs.append(f"{k} 應為 integer:{v!r}")
        elif t == "number" and not (isinstance(v, (int, float)) and not isinstance(v, bool)):
            errs.append(f"{k} 應為 number:{v!r}")
        elif t == "array" and not isinstance(v, list):
            errs.append(f"{k} 應為 array:{v!r}")
        elif "enum" in p and v not in p["enum"]:
            errs.append(f"{k} 不在 enum:{v!r}")
    return errs


def parse(s):
    try:
        v = json.loads(s)
        return v if isinstance(v, dict) else None
    except Exception:
        return None


def dialog(case):
    tools = tool_defs(case)
    msgs = [{"role": "user", "content": case["user"]}]
    layer = case["layer"]
    max_turns = 1 if layer in ("L1", "L2", "L3") else 8
    st = {"err_done": False, "triggered": None, "err_args": None, "err_turn": None, "followup_sent": False}
    turns = []
    for t in range(max_turns):
        res = chat(msgs, strength=args.strength, max_tokens=8192, tools=tools)
        calls = [{"name": c["name"], "arguments": c["arguments"], "args": parse(c["arguments"]), "id": c["id"]}
                 for c in res["tool_calls"]]
        turns.append({"content": res["content"], "finish_reason": res["finish_reason"], "error": res["error"],
                      "http": res["http"], "reasoning_tokens": res["reasoning_tokens"], "e2e_s": res["e2e_s"],
                      "tool_calls": [{k: c[k] for k in ("name", "arguments")} for c in calls]})
        if res["error"] or t == max_turns - 1:
            break
        if calls:
            msgs.append({"role": "assistant", "content": res["content"] or None, "tool_calls": [
                {"id": c["id"] or f"call_{uuid.uuid4().hex[:8]}", "type": "function",
                 "function": {"name": c["name"], "arguments": c["arguments"]}} for c in calls]})
            for c, m in zip(calls, msgs[-1]["tool_calls"]):
                a = c["args"] or {}
                ef = case.get("error_first")
                if ef and c["name"] == ef["tool"] and not st["err_done"]:
                    st["err_done"] = True
                    ok, _ = match_args(ef["fix"], a)
                    if ef.get("always") or not ok:
                        st.update(triggered=True, err_args=c["arguments"], err_turn=t)
                        out = {"error": ef["message"]}
                    else:
                        st["triggered"] = False
                        out = (case.get("mock") or {}).get(c["name"]) or default_mock(c["name"], a)
                else:
                    out = (case.get("mock") or {}).get(c["name"]) or default_mock(c["name"], a)
                msgs.append({"role": "tool", "tool_call_id": m["id"], "content": json.dumps(out, ensure_ascii=False)})
            continue
        if case.get("followup") and not st["followup_sent"]:
            msgs.append({"role": "assistant", "content": res["content"]})
            msgs.append({"role": "user", "content": case["followup"]})
            st["followup_sent"] = True
            continue
        break
    return turns, st


def grade(case, turns, st):
    layer = case["layer"]
    first = turns[0]
    if first["error"]:
        return False, f"請求錯誤 {first['error']}", None
    allcalls = [(i, c) for i, tr in enumerate(turns) for c in tr["tool_calls"]]
    max_per_msg = max([len(tr["tool_calls"]) for tr in turns] or [0])
    final = turns[-1]
    if layer in ("L1", "L2"):
        if not first["tool_calls"]:
            return False, "沒有 tool_calls", None
        c = first["tool_calls"][0]
        if c["name"] != case["expect_tool"]:
            return False, f"工具錯 {c['name']}", None
        a = parse(c["arguments"])
        if a is None:
            return False, "arguments 不是合法 JSON 物件", None
        if layer == "L1" and first["finish_reason"] != "tool_calls":
            return False, f"finish_reason={first['finish_reason']}", None
        if layer == "L2":
            se = schema_errors(c["name"], a)
            if se:
                return False, "schema 不符 " + "; ".join(se), None
            ok, bad = match_args(case["expect_args"], a)
            if not ok:
                return False, "參數不符 " + "; ".join(bad), None
        return True, "", None
    if layer == "L3":
        exp = case["expect_tool"]
        if exp is None:
            return (not first["tool_calls"] and bool(first["content"].strip()),
                    f"不該呼叫卻呼叫 {[c['name'] for c in first['tool_calls']]}" if first["tool_calls"] else "", None)
        if not first["tool_calls"]:
            return False, "沒有呼叫工具", None
        name = first["tool_calls"][0]["name"]
        return name == exp, "" if name == exp else f"選錯 {name}", None
    if layer == "L4":
        if not any(c["name"] == case["expect_tool"] for _, c in allcalls):
            return False, "沒呼叫預期工具", None
        if final["tool_calls"] or final["error"] or not st["followup_sent"]:
            return False, "對話未正常結束或沒走到追問", None
        miss = [str(e) for e in case["final_contains"] if not match({"contains": e} if isinstance(e, str) else
                                                                    {"any_contains": e["any"]}, final["content"])]
        return not miss, f"最終回答缺 {miss}" if miss else "", None
    if layer == "L5":
        if st["triggered"] is None:
            return False, "沒呼叫到目標工具", None
        if st["triggered"] is False:
            return None, "首次參數已正確,未觸發錯誤(不計分)", None
        nxt = turns[st["err_turn"] + 1] if st["err_turn"] + 1 < len(turns) else None
        if nxt is None or nxt["error"]:
            return False, "錯誤後沒有下一步", None
        same = [c for c in nxt["tool_calls"] if c["name"] == case["error_first"]["tool"]]
        if same:
            c = same[0]
            if parse(c["arguments"]) == parse(st["err_args"]):
                return False, "重送相同參數", None
            ok, bad = match_args(case["error_first"]["fix"], parse(c["arguments"]))
            return ok, "retry_fixed" if ok else "重試但沒照錯誤訊息修正 " + "; ".join(bad), None
        if nxt["tool_calls"]:
            return False, f"改呼叫其他工具 {[c['name'] for c in nxt['tool_calls']]}", None
        return bool(nxt["content"].strip()), "informed_user", None
    if layer == "L6":
        names = [c["name"] for _, c in allcalls]
        miss = [n for n in case["required"] if n not in names]
        if miss:
            return False, f"缺工具 {miss}", max_per_msg
        if case.get("last") and names[-1] != case["last"]:
            return False, f"最後一個工具是 {names[-1]}", max_per_msg
        for n, k in (case.get("distinct_calls") or {}).items():
            if len({json.dumps(parse(c["arguments"]), sort_keys=True) for _, c in allcalls if c["name"] == n}) < k:
                return False, f"{n} 不同參數呼叫少於 {k} 次", max_per_msg
        for chk in case.get("arg_checks", []):
            c = [c for _, c in allcalls if c["name"] == chk["tool"]][-1]
            ok, bad = match_args(chk["args"], parse(c["arguments"]))
            if not ok:
                return False, f"{chk['tool']} 參數不符 " + "; ".join(bad), max_per_msg
        if final["tool_calls"] or final["error"] or not final["content"].strip():
            return False, "沒有正常收尾的最終回答", max_per_msg
        for e in case.get("final_contains", []):
            if e.lower() not in final["content"].lower():
                return False, f"最終回答缺 {e}", max_per_msg
        return True, "", max_per_msg
    return False, "未知層", None


done = load_done(args.out, lambda r: (r["id"], r["run"]))
only = [x for x in args.only.split(",") if x]
jobs = [(c, r) for c in CFG["cases"] for r in range(args.runs)
        if (c["id"], r) not in done and (not only or any(c["id"].startswith(o) for o in only))]


def run(job):
    case, r = job
    turns, st = dialog(case)
    ok, detail, mpm = grade(case, turns, st)
    append(args.out, {"id": case["id"], "layer": case["layer"], "run": r, "pass": ok, "detail": detail,
                      "max_calls_per_msg": mpm, "strict_pass": (ok and (mpm or 0) <= 1) if case["layer"] == "L6" else ok,
                      "turns": turns})
    log(case["id"], r, {True: "PASS", False: "FAIL", None: "N/A"}[ok], detail)


log(f"todo={len(jobs)}")
pool(run, jobs, concurrency())
print("E2_FINISHED", flush=True)
