"""hook 延遲量測:依 settings.json 與 agents 前言的掛載,替每個 hook 合成事件 payload,
重複執行 N 次量 p50/p95,並算出「每次工具呼叫」的同步 hook 鏈總延遲。

另做兩件事:
    1. 靜態稽核:hook 腳本的遞移匯入是否全為標準庫/專案內模組(是 → 可安全加 ``-S`` 省掉 site 啟動成本)。
    2. ``-S`` A/B:同一 payload 下比較加不加 ``-S`` 的耗時,並確認結束碼與 stdout 完全一致。

警告:hook 可能有副作用(寫 log、發推播)。只在隔離環境(容器)執行;async 與推播類 hook 預設略過。
"""

from __future__ import annotations

import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from core import REPO_ROOT

SKIP_SUBSTR = ("notify-phone",)  # 會對外送訊息
TOOL_INPUT = {
    "Bash": {"command": "echo hi", "description": "echo"},
    "PowerShell": {"command": "Write-Output hi", "description": "echo"},
    "Edit": {"file_path": "/tmp/hb/x.txt", "old_string": "a", "new_string": "b"},
    "Write": {"file_path": "/tmp/hb/x.txt", "content": "hello\n"},
    "Read": {"file_path": "/tmp/hb/x.txt"},
    "Grep": {"pattern": "foo", "path": "/tmp/hb"},
    "Agent": {"subagent_type": "scout", "description": "find", "prompt": "find foo"},
    "Task": {"subagent_type": "scout", "description": "find", "prompt": "find foo"},
    "NotebookEdit": {"notebook_path": "/tmp/hb/x.ipynb", "new_source": "1"},
}


def _payload(event: str, matcher: str, tmp: Path) -> dict:
    transcript = tmp / "transcript.jsonl"
    if not transcript.exists():
        lines = [
            {"type": "user", "message": {"role": "user", "content": "測試一下"}, "uuid": "u1"},
            {"type": "assistant",
             "message": {"role": "assistant", "content": [{"type": "text", "text": "OK 完成"}]},
             "uuid": "a1"},
        ]
        transcript.write_text(
            "\n".join(json.dumps(x, ensure_ascii=False) for x in lines) + "\n", encoding="utf-8")
    base = {"session_id": "hb-0000", "transcript_path": str(transcript), "cwd": str(tmp),
            "hook_event_name": event, "permission_mode": "default"}
    tool = (matcher or "Bash").split("|")[0].strip() or "Bash"
    if tool not in TOOL_INPUT:
        tool = "Bash" if event in ("PreToolUse", "PostToolUse") else tool
    if event in ("PreToolUse", "PostToolUse", "PermissionRequest"):
        base.update(tool_name=tool, tool_input=TOOL_INPUT.get(tool, {}))
        if event == "PostToolUse":
            base["tool_response"] = {"stdout": "hi", "stderr": "", "success": True}
    elif event == "UserPromptSubmit":
        base["prompt"] = "幫我看一下這個錯誤"
    elif event in ("Stop", "SubagentStop", "StopFailure"):
        base.update(stop_hook_active=False, last_assistant_message="OK 完成")
    elif event == "SessionStart":
        base["source"] = (matcher or "startup").split("|")[0]
    elif event == "SubagentStart":
        base.update(agent_type="scout", agent_id="ag1")
    elif event == "Notification":
        base.update(message="needs permission", notification_type="permission_prompt")
    elif event == "SessionEnd":
        base["reason"] = "other"
    return base


def _argv(cmd: str, cfg: dict, no_site: bool = False) -> list[str]:
    from hx import _portable  # 共用路徑轉換
    argv = _portable(cmd, cfg)
    if no_site and argv and argv[0] == sys.executable and "-S" not in argv[1:3]:
        argv = [argv[0], "-S", *argv[1:]]
    return argv


def _run(
    argv: list[str], payload: bytes, tmp: Path, env: dict, n: int
) -> tuple[list[float], list[int], bytes, bytes]:
    times, rcs = [], []
    so = se = b""
    for _ in range(n):
        t = time.perf_counter()
        try:
            p = subprocess.run(argv, input=payload, capture_output=True, cwd=tmp, env=env,
                               timeout=30)
            rc, so, se = p.returncode, p.stdout, p.stderr
        except subprocess.TimeoutExpired:
            rc, so, se = 124, b"", b"timeout"
        except OSError as exc:
            rc, so, se = 127, b"", str(exc).encode()
        times.append((time.perf_counter() - t) * 1000.0)
        rcs.append(rc)
    times.sort()
    return times, rcs, so, se


def _stat(times: list[float]) -> dict[str, float]:
    p95 = times[max(0, round(0.95 * len(times)) - 1)]
    return {"p50": round(statistics.median(times), 1), "p95": round(p95, 1)}


def stdlib_only(script: str, pysum: dict[str, dict], cfg: dict) -> bool | None:
    """腳本的遞移匯入是否全為標準庫或專案內模組;不是 .py 回傳 None。"""
    if not script.endswith(".py") or script not in pysum:
        return None
    import pyscan
    seen, stack = set(), [script]
    while stack:
        f = stack.pop()
        if f in seen:
            continue
        seen.add(f)
        for mod, _names, _line, level, _guarded, _top in pysum.get(f, {}).get("imports", []):
            tgt = pyscan._resolve_module(mod, level, f, set(pysum), cfg.get("py_paths", []))
            if tgt:
                stack.append(tgt)
            elif level == 0 and mod.split(".")[0] not in pyscan.STDLIB:
                return False
    return True


def measure(mount: dict, cfg: dict, n: int, tmp: Path, ab: bool) -> dict:
    """單一 hook 執行 n 次並回傳統計;ab=True 時另跑 -S 版本比較。"""
    payload = json.dumps(_payload(mount["event"], mount["matcher"], tmp),
                         ensure_ascii=False).encode("utf-8")
    env = dict(os.environ, HOME=str(tmp / "home"), USERPROFILE=str(tmp / "home"),
               CLAUDE_PROJECT_DIR=str(tmp), AGENTLOG_SANDBOX="1", PYTHONUTF8="1")
    (tmp / "home").mkdir(exist_ok=True)
    times, rcs, so, se = _run(_argv(mount["cmd"], cfg), payload, tmp, env, n)
    row = {"event": mount["event"], "matcher": mount["matcher"], "if": mount.get("if"),
           "script": (mount.get("scripts") or ["?"])[0], "src": mount["src"], **_stat(times),
           "rc": sorted(set(rcs)), "out_bytes": len(so) + len(se),
           "err": ((se or so).decode("utf-8", "replace").strip().splitlines()[-1][:120]
                   if rcs[-1] not in (0, 2) and (se or so) else "")}
    if ab and row["script"].endswith(".py"):
        t2, r2, so2, _ = _run(_argv(mount["cmd"], cfg, no_site=True), payload, tmp, env, n)
        row["S"] = {**_stat(t2), "rc": sorted(set(r2)), "same_stdout": so2 == so,
                    "same_rc": sorted(set(r2)) == row["rc"]}
    return row


def main(cfg: dict, n: int, out: str, ab: bool = True) -> int:
    """量測全部同步 hook,印出 ≤15 行摘要,完整結果寫 JSON。"""
    import cfgscan
    import pyscan
    from core import Cache, discover_files
    cache = Cache()
    files = discover_files(cfg)
    _, parsed = cfgscan.check_json(files, cache)
    parsed["settings.json"] = json.loads(
        (REPO_ROOT / "settings.json").read_text(encoding="utf-8-sig"))
    mounts, _ = cfgscan.collect_hook_mounts(parsed, cfg)
    pysum = pyscan.scan(files, cache)
    tmp = Path(tempfile.mkdtemp(prefix="hb-"))
    # 直譯器裸啟動成本(扣掉它就是 hook 自己的工作量)
    bare = {k: _stat(_run(a, b"", tmp, dict(os.environ), n)[0]) for k, a in
            (("python", [sys.executable, "-c", "pass"]),
             ("python-S", [sys.executable, "-S", "-c", "pass"]),
             ("pwsh", ["pwsh", "-NoProfile", "-NonInteractive", "-Command", "1"]))}
    rows, skipped = [], []
    t0 = time.perf_counter()
    for m in mounts:
        if m["async"] or any(s in m["cmd"] for s in SKIP_SUBSTR):
            skipped.append(f"{m['event']}:{(m.get('scripts') or ['?'])[0]}")
            continue
        r = measure(m, cfg, n, tmp, ab)
        r["stdlib_only"] = stdlib_only(r["script"], pysum, cfg)
        rows.append(r)
    chains = {}
    for ev, tool in [("PreToolUse", "Bash"), ("PreToolUse", "Edit"), ("PreToolUse", "Agent"),
                     ("PostToolUse", "Bash"),
                     ("PostToolUse", "Edit"), ("PostToolUse", "Read"),
                     ("UserPromptSubmit", ""), ("Stop", ""),
                     ("SessionStart", "startup"), ("SubagentStart", "")]:
        hit = [r for r in rows if r["event"] == ev and r["src"] == "settings.json" and not r["if"]
               and (not r["matcher"] or not tool or re.fullmatch(r["matcher"], tool))]
        chains[f"{ev}:{tool or '*'}"] = {
            "n": len(hit), "serial_p50": round(sum(r["p50"] for r in hit)),
            "max_p50": round(max((r["p50"] for r in hit), default=0)),
            "serial_p50_S": round(sum(r.get("S", {}).get("p50", r["p50"])
                                      if r.get("stdlib_only") else r["p50"] for r in hit))}
    result = {"n": n, "platform": sys.platform, "python": sys.version.split()[0],
              "bare": bare, "rows": rows,
              "chains": chains, "skipped": skipped, "wall_s": round(time.perf_counter() - t0, 1)}
    path = Path(out) if out else REPO_ROOT / ".harness" / "hooks-bench.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    lines = [f"HOOKS n={n} {len(rows)} measured {len(skipped)} skipped; "
             f"bare py={bare['python']['p50']} "
             f"py-S={bare['python-S']['p50']} pwsh={bare['pwsh']['p50']}ms -> {path.name}"]
    for k, c in chains.items():
        if c["n"]:
            lines.append(f"chain {k}: {c['n']} hooks serial~{c['serial_p50']}ms "
                         f"(-S {c['serial_p50_S']}) parallel~{c['max_p50']}ms")
    for r in sorted(rows, key=lambda r: -r["p50"])[: 15 - len(lines)]:
        lines.append(f"{r['p50']:.0f}ms {r['event']} {Path(r['script']).name} "
                     f"rc={r['rc']}{' if' if r['if'] else ''}")
    print("\n".join(lines[:15]))
    return 0
