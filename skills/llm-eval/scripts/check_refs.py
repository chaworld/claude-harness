"""確認 e6_problems.json 的每一條測試都能被參考解答通過。"""
import json
import sys
from pathlib import Path

here = Path(sys.argv[1])
probs = json.loads((here / "e6_problems.json").read_text(encoding="utf-8"))["problems"]
src = (here / "ref_solutions.py").read_text(encoding="utf-8")
bad = 0
for p in probs:
    ns: dict = {}
    exec(src, ns)
    for i, t in enumerate(p["tests"]):
        try:
            exec(t, ns)
        except Exception as e:  # noqa: BLE001 只是自我檢查
            bad += 1
            print("FAIL", p["id"], i, repr(e))
print("problems", len(probs), "tests", sum(len(p["tests"]) for p in probs), "failures", bad)
