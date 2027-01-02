"""由各實驗 summary.json 產生報告草稿 report-draft.md(只填數字;解讀、風險、建議由人補)。
python make_report.py [輸出檔]"""
import json, os, sys
from common import CFG, MODEL, BASE, path

OUT = sys.argv[1] if len(sys.argv) > 1 else path("report-draft.md")


def S(e):
    p = path(e, "summary.json")
    return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else None


L = []
dep = CFG.get("deployment") or {}
L += [f"# {MODEL} 評測結果(E0–E5)草稿", "",
      f"- 受測:`{BASE}`,model `{MODEL}`;" + ";".join(f"{k} {v}" for k, v in dep.items() if v and not k.startswith("_")),
      "- 方法:llm-eval skill(references/methodology.md);原始資料:各 e*/raw.jsonl 與 summary.json", "",
      "## 總表", "", "| 實驗 | 判定 | 一句話 |", "|---|---|---|"]
rows = []
e0, e1, e2, e3, e4, e5 = (S(f"e{i}") for i in range(6))
e1_skip = e1.get("_skipped") if e1 and "_decision" not in e1 else None
if e1_skip:
    e1 = None
if e0:
    rows.append(f"| E0 部署關卡 | **{e0['verdict']}** | avg@k {e0['avg_acc_pct']}%,官方 {e0['official_pct']},差 {e0['gap_pp']}pp |")
if e1_skip:
    rows.append(f"| E1 推理強度 | 跳過 | {e1_skip} |")
if e1:
    d = e1["_decision"]
    rows.append(f"| E1 推理強度 | 預設 **{d['default_strength']}** | 最高 {d['best_acc']}%"
                + (";已到天花板,區分度不足" if d.get("ceiling_note") else "")
                + (f";**{d['unreviewed']} 筆自動判錯未人工複核**" if d.get("unreviewed") else "") + " |")
if e2:
    rows.append(f"| E2 Tool calling | **{'能用' if e2['_usable'] else '未達'}** | "
                + "、".join(f"{k} {v['pass']}/{v['scored']}" for k, v in e2.items() if not k.startswith("_")) + " |")
if e3:
    rows.append(f"| E3 長 context | **{'PASS' if e3['le32k_pass'] and not e3['flags'] else '見 flags'}** | "
                f"失誤 {len(e3['misses'])} 筆;最長 TTFT P50 {list(e3['ttft_p50'].values())[-1]}s |")
if e4:
    a = e4.get("A", {})
    rows.append(f"| E4 繁中 | 條件 A **{'PASS' if e4['_A_pass'] else '未過'}** | "
                f"A 含簡體 {a.get('with_simplified')}/{a.get('n')}、陸用語 {a.get('terms_per_1k')}/千字 |")
if e5:
    rows.append(f"| E5 穩定性 | **{'PASS' if e5['_pass'] else '見明細'}** | {e5['n']} 次,錯誤 {e5['errors']}、"
                f"length {e5['length_pct']}%、迴圈 {len(e5['runaway'])}、顯存增量 {e5['vram_delta_mib']} MiB |")
L += rows + [""]

if e0:
    L += ["## E0 部署關卡", "", f"- avg {e0['avg_acc_pct']}%、pass@k {e0['pass_at_k_pct']}%;finish_reason {e0['finish_reason']};"
          f"reasoning tokens P50/P90 {e0['reasoning_tokens_p50']}/{e0['reasoning_tokens_p90']}",
          f"- 未全對的題:" + ", ".join(f"{p} {v}" for p, v in e0["per_problem"].items() if v.split("/")[0] != v.split("/")[1]), ""]
if e1:
    L += ["## E1 推理強度", "", "| 強度 | 正確率(複核後) | 自動評分 | reasoning P50/P90 | 截斷 | E2E P50 併發1 | E2E P50/P90 併發N |",
          "|---|---|---|---|---|---|---|"]
    for s, v in e1.items():
        if not s.startswith("_"):
            L.append(f"| {s} | {v['acc_pct']}% | {v['auto_acc_pct']}% | {v['rtok_p50']}/{v['rtok_p90']} | {v['length_pct']}% "
                     f"| {v['e2e_c1_p50']}s | {v['e2e_c4_p50']}s/{v['e2e_c4_p90']}s |")
    L += ["", f"- 人工覆寫:{len([x for x in e1['_manual_overrides'] if not x.startswith('未')])} 筆;未複核 {e1['_decision']['unreviewed']} 筆", ""]
if e2:
    L += ["## E2 Tool calling", "", "| 層 | 通過 | 失敗內容 |", "|---|---|---|"]
    for k, v in e2.items():
        if not k.startswith("_"):
            extra = f"(另 {v['not_triggered']} 次未觸發)" if v.get("not_triggered") else ""
            L.append(f"| {k} | {v['pass']}/{v['scored']}{extra} | {'; '.join(v['fails'][:4]) or '–'} |")
    L += ["", f"- 每則訊息 tool call 數分布(L6):{e2.get('L6', {}).get('max_calls_per_msg')}", ""]
if e3:
    ds = list(next(iter(e3["grid"].values())).keys()) if e3["grid"] else []
    L += ["## E3 長 context", "", "| 長度(prompt tokens P50) | " + " | ".join(ds) + " | TTFT P50 |",
          "|---|" + "---|" * (len(ds) + 1)]
    for Ln, g in e3["grid"].items():
        L.append(f"| {Ln}({e3['prompt_tokens_p50'][Ln]}) | " + " | ".join(g.values()) + f" | {e3['ttft_p50'][Ln]}s |")
    L += ["", f"- flags:{e3['flags'] or '無'};needle 實際深度最大偏差 {e3.get('max_depth_deviation')}", ""]
if e4:
    L += ["## E4 繁體中文", "", "| 條件 | 含簡體字的回覆 | 陸用語/千字 | 排除邊界詞 | 主要命中 | reasoning 含簡體 |", "|---|---|---|---|---|---|"]
    for c in "ABC":
        if c in e4:
            o = e4[c]
            top = "、".join(f"{k} {v}" for k, v in list(o["terms"].items())[:3]) or "–"
            L.append(f"| {c} | {o['with_simplified']}/{o['n']} | {o['terms_per_1k']} | {o['terms_per_1k_loose']} | {top} "
                     f"| {o['reasoning_with_simplified']}/{o['n']} |")
    L += ["", "- 被標簡體的例句(逐筆人工確認是否真簡體):"] + [f"  - {c}: {x}" for c in "ABC" if c in e4 for x in e4[c]["examples"][:3]] + [""]
if e5:
    L += ["## E5 穩定性", "", f"- finish_reason:{e5['finish_reason']};HTTP 5xx {e5['http_5xx']};錯誤 {e5['errors']};迴圈 {len(e5['runaway'])}",
          f"- 顯存:第 10 筆後 {e5['vram_after_seq10']},最後 {e5['vram_after_last']},增量 {e5['vram_delta_mib']} MiB;restarts 增量 {e5.get('restarts_delta')}",
          f"- vLLM:waiting 最大 {e5['max_waiting']}、KV 使用率最高 {round(100 * e5['max_kv_usage'], 1) if e5['max_kv_usage'] is not None else None}%、preemption {e5['preemptions']}",
          f"- E2E P50:{e5['e2e_p50_by_kind']}", ""]
L += ["## 部署建議", "", "(人工填:預設強度、system prompt、agent 防呆、長文延遲預期)", "",
      "## 限制與驗收紀錄", "", "(人工填:每個實驗沒測到什麼;verifier 輪次與結論)", ""]
open(OUT, "w", encoding="utf-8", newline="\n").write("\n".join(L))
print(f"寫入 {OUT}")
