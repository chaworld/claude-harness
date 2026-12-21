"""fast tier 自我量測:冷(清快取)、熱(無變更)、改一個 .py、改一個 .ps1、改 settings.json 五種情境。

改檔情境只更新 mtime(os.utime),不動內容,量的是快取失效後的重算成本。
全部是端對端牆鐘時間(含直譯器啟動)。
"""

from __future__ import annotations

import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

from core import REPO_ROOT, STATE_DIR, estimate_tokens


def _argv() -> list[str]:
    return [sys.executable, *(["-S"] if sys.flags.no_site else []), "-X", "utf8",
            str(Path(__file__).with_name("hx.py")), "fast"]


def _once() -> tuple[float, str]:
    t = time.perf_counter()
    p = subprocess.run(_argv(), cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8")
    return (time.perf_counter() - t) * 1000.0, p.stdout


def _touch(rel: str) -> None:
    p = REPO_ROOT / rel
    st = p.stat()
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))


def _pick(ext: str) -> str:
    for f in ("hooks/secret_guard.py", "hooks/lessons-id-hook.ps1"):
        if f.endswith(ext) and (REPO_ROOT / f).is_file():
            return f
    return next(p.relative_to(REPO_ROOT).as_posix() for p in (REPO_ROOT / "hooks").rglob(f"*{ext}"))


def _stats(xs: list[float]) -> dict[str, float]:
    s = sorted(xs)
    p95 = s[max(0, round(0.95 * len(s)) - 1)]
    return {"p50": round(statistics.median(s)), "p95": round(p95), "max": round(s[-1])}


def bench_fast(n: int) -> int:
    """跑五種情境各 n 次,印 ≤6 行摘要,完整結果寫 .harness/bench.json。"""
    out: dict[str, dict] = {}
    cold = []
    for _ in range(n):
        (STATE_DIR / "cache.json").unlink(missing_ok=True)
        cold.append(_once()[0])
    out["cold"] = _stats(cold)
    _once()
    warm_runs = [_once() for _ in range(n)]
    out["warm"] = _stats([w[0] for w in warm_runs])
    targets = (("edit_py", _pick(".py")), ("edit_ps1", _pick(".ps1")),
               ("edit_settings", "settings.json"))
    for label, target in targets:
        xs = []
        for _ in range(n):
            _touch(target)
            xs.append(_once()[0])
        out[label] = _stats(xs) | {"file": target}
    last = warm_runs[-1][1].strip()
    out["last_output"] = {"lines": len(last.splitlines()), "tokens_est": estimate_tokens(last),
                          "bytes": len(last.encode("utf-8"))}
    out["platform"] = sys.platform
    out["n"] = n
    (STATE_DIR / "bench.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    for k in ("cold", "warm", "edit_py", "edit_ps1", "edit_settings"):
        v = out[k]
        print(f"{k:<14} p50={v['p50']}ms p95={v['p95']}ms max={v['max']}ms")
    lo = out["last_output"]
    print(f"output lines={lo['lines']} tokens~{lo['tokens_est']} n={n} -> .harness/bench.json")
    return 0
