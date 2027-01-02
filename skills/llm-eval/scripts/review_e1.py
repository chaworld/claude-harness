"""列出 E1 自動判錯、尚未人工複核的筆:python review_e1.py [--all]

逐筆看「標準答案」與「最後一個 boxed / 結尾」,判定後寫進 e1_manual_review.json:
  {"<strength>|<unique_id>": {"correct": true, "note": "boxed 寫成 x=…,值相同"}}
再跑 summarize.py e1。--all 連已複核的也列出。
"""
import json, os, sys
from common import path

from math_verify import parse, verify

mp = path("e1_manual_review.json")
manual = json.load(open(mp, encoding="utf-8")) if os.path.exists(mp) else {}
show_all = "--all" in sys.argv


def last_boxed(t):
    i = t.rfind("\\boxed{")
    if i < 0:
        return None
    j, d, k = i + 7, 1, i + 7
    while k < len(t) and d:
        d += {"{": 1, "}": -1}.get(t[k], 0); k += 1
    return t[j:k - 1]


n = 0
for line in open(path("e1", "raw.jsonl"), encoding="utf-8"):
    r = json.loads(line)
    if r["phase"] != "acc":
        continue
    try:
        ok = bool(verify(parse("$" + r["answer"] + "$"), parse(r["content"] or "")))
    except Exception:
        ok = False
    key = f"{r['strength']}|{r['unique_id']}"
    if ok or (key in manual and not show_all):
        continue
    n += 1
    b = last_boxed(r["content"] or "")
    print(f"=== {key}  finish={r['finish_reason']}  已複核={manual.get(key)}")
    print("  標準答案:", r["answer"])
    print("  boxed   :", b if b is not None else "(無 boxed)")
    if b is None:
        print("  結尾    :", (r["content"] or "")[-300:].replace("\n", " "))
print(f"共 {n} 筆待看;判定寫入 {mp}")
