"""hx — 確定性驗證與診斷入口(唯一合法的初始排查入口)。

用法(在 repo 根目錄;Windows 用 python.exe 完整路徑亦可):
    python scripts/harness/hx.py fast            靜態+契約檢查(目標 <500ms)
    python scripts/harness/hx.py test [-k 名稱]   跑品質契約的測試,輸出經閘道壓縮
    python scripts/harness/hx.py full            fast + test + 執行期環境檢查
    python scripts/harness/hx.py run -- <指令>   任意指令經輸出閘道
    python scripts/harness/hx.py prove -- <指令> 證明測試測得到這次修改(改前失敗、改後通過)
    python scripts/harness/hx.py where <符號>    符號 -> path:line + 切片(不用 grep)
    python scripts/harness/hx.py slice <path:line> [-n 3]
    python scripts/harness/hx.py show [N]        列出上次結果第 N 筆之後的問題(每次 ≤15 行)
    python scripts/harness/hx.py baseline        把目前問題記為基線(之後只報新增)
    python scripts/harness/hx.py init-contracts  由現況產生 env/ports 契約檔
    python scripts/harness/hx.py bench [-n 5]    量測 fast 冷/熱耗時
    python scripts/harness/hx.py hooks-bench     量測每個 hook 的延遲(只在隔離環境跑)

輸出契約:成功 1 行;失敗 ≤15 行、≤250 tokens,每筆 path:line;完整結果在 .harness/last.json。
結束碼:0 通過、1 有錯誤、2 hx 本身無法執行。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

_T0 = time.perf_counter() * 1000.0
sys.path.insert(0, str(Path(__file__).resolve().parent))
# --root <專案> 必須在匯入 core 之前生效(core 在匯入時決定 REPO_ROOT)
if "--root" in sys.argv:
    _k = sys.argv.index("--root")
    if _k + 1 < len(sys.argv):
        os.environ["HX_ROOT"] = str(Path(sys.argv[_k + 1]).resolve())
        del sys.argv[_k:_k + 2]

from core import (HARNESS_DIR, LOG, REPO_ROOT, STATE_DIR, Cache, Issue, Result,  # noqa: E402
                  discover_files, estimate_tokens, load_baseline, load_config, now_ms, read_line,
                  render, setup_logging)


def _load_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {}


def run_fast(cfg: dict, runtime_env: bool = False, only_files: list[str] | None = None,
             no_cache: bool = False) -> Result:
    """執行 fast tier 的全部靜態檢查。

    Args:
        cfg: 設定。
        runtime_env: 是否加查執行期環境(必填環境變數是否存在)。
        only_files: 只回報這些檔案的問題。
        no_cache: 不讀快取(full tier 用,權威結果)。
    """
    import cfgscan
    import pyscan

    res = Result("fast")
    cache = Cache()
    if no_cache:
        cache.data = {}
    t = now_ms()
    files = discover_files(cfg)
    res.timings["discover"] = now_ms() - t

    # 舊檢查(hook 對照表、殘留)只依賴「檔名清單 + 少數規則檔內容」:指紋沒變就沿用上次結果;
    # 變了就重跑(legacy_mode=inproc 行程內,預設;=proc 另起 -S 子行程平行跑,
    # 實測 Windows 上子行程啟動成本高於省下的時間,所以預設 inproc)。
    # 被 .gitignore 擋掉的殘留檔(*.bak)不在清單內,由 test tier 的「殘留檢查」不帶快取把關。
    t = now_ms()
    rule_inputs = [
        f for f in files
        if f in ("settings.json", "CLAUDE.md", ".claude/quality.json", "harness/hook-map.md")
        or f.startswith(("agents/", "scripts/check_residue", "scripts/hook_map"))
        or (f.startswith("harness/") and f[8:9].isdigit())
    ]
    fp = cache.fingerprint(
        rule_inputs, sys.platform,
        json.dumps([cfg.get("hookmap", True), cfg.get("residue", True)]),
    )
    legacy_hit = None if no_cache else cache.memo_get("legacy", fp)
    legacy_on = cfg.get("hookmap", True) or cfg.get("residue", True)
    legacy_proc = None
    if legacy_hit is None and legacy_on and cfg.get("legacy_mode", "inproc") == "proc":
        legacy_proc = subprocess.Popen(
            [sys.executable, "-S", "-X", "utf8", str(Path(__file__).resolve()), "_legacy"],
            cwd=REPO_ROOT, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
    res.timings["legacy-spawn"] = now_ms() - t

    t = now_ms()
    pysum = pyscan.scan(files, cache)
    py_issues, _graph = pyscan.check(pysum, cfg)
    res.issues += py_issues
    res.timings["python"] = now_ms() - t

    t = now_ms()
    json_issues, parsed = cfgscan.check_json(files, cache)
    res.issues += json_issues
    mounts, hook_issues = cfgscan.collect_hook_mounts(parsed, cfg)
    res.issues += hook_issues
    res.issues += cfgscan.check_hook_contract(mounts, pysum)
    qfp = cache.fingerprint([".claude/quality.json"])  # 依賴:契約檔內容 + 完整檔名清單
    qhit = None if no_cache else cache.memo_get("quality", qfp)
    if qhit is None:
        qgot = cfgscan.check_quality(parsed, files, cfg)
        cache.memo_put("quality", qfp, [[i.check, i.path, i.line, i.msg, i.severity] for i in qgot])
    else:
        qgot = [Issue(*x) for x in qhit]
    res.issues += qgot
    res.timings["config"] = now_ms() - t

    t = now_ms()
    env_reg = _load_json(HARNESS_DIR / "contracts" / "env.json")
    res.issues += cfgscan.check_env(cfgscan.collect_env(files, pysum, cache), env_reg, runtime_env)
    port_reg = _load_json(HARNESS_DIR / "contracts" / "ports.json")
    res.issues += cfgscan.check_ports(cfgscan.collect_ports(files, cache, cfg), port_reg, files)
    res.timings["contracts"] = now_ms() - t

    t = now_ms()
    res.issues += cfgscan.check_eol(files, cache, cfg)
    res.timings["eol"] = now_ms() - t

    t = now_ms()
    if legacy_proc is not None:
        try:
            out, _ = legacy_proc.communicate(timeout=60)
            got = [Issue(*x) for x in json.loads(out.decode("utf-8") or "[]")]
        except (subprocess.SubprocessError, ValueError, TypeError) as exc:
            got = [Issue("LEGACY", "scripts/harness/hx.py", 0,
                         f"legacy worker failed: {exc}"[:110])]
        cache.memo_put("legacy", fp, [[i.check, i.path, i.line, i.msg, i.severity] for i in got])
        res.issues += got
    elif legacy_hit is not None:
        res.issues += [Issue(*x) for x in legacy_hit]
        res.notes.append("legacy: memo")
    elif legacy_on:
        got = cfgscan.run_legacy(cfg)
        cache.memo_put("legacy", fp, [[i.check, i.path, i.line, i.msg, i.severity] for i in got])
        res.issues += got
    res.timings["legacy-wait"] = now_ms() - t

    t = now_ms()
    if no_cache or cfg.get("ps1_parser", "lex") == "pwsh":
        res.issues += cfgscan.check_ps1(files, cache, res.notes)
    else:
        res.issues += cfgscan.check_ps1_lex(files, cache)
    res.timings["ps1"] = now_ms() - t

    cache.save()
    base = load_baseline()
    res.issues = [i for i in res.issues if i.key() not in base]
    if only_files:
        wanted = {f.replace("\\", "/") for f in only_files}
        res.issues = [i for i in res.issues if i.path in wanted]
    res.issues.sort(key=lambda i: (i.severity != "E", i.check, i.path, i.line))
    return res


# ------------------------------------------------------------------ test tier
def _portable(cmd: str, cfg: dict) -> list[str]:
    """把品質契約裡寫死的主機路徑轉成目前環境可執行的參數列。"""
    toks = [t.strip("\"'") for t in cmd.split()]
    out: list[str] = []
    for i, t in enumerate(toks):
        low = t.lower().replace("\\", "/")
        if i == 0 and (low.endswith("python.exe") or low in ("python", "python3", "py")):
            out.append(sys.executable)
            continue
        for root in cfg.get("host_roots", []):
            r = root.lower().replace("\\", "/").rstrip("/")
            if low.startswith(r):
                t = str(REPO_ROOT / t.replace("\\", "/")[len(r):].lstrip("/"))
                break
        else:
            if "," in t and cfg.get("host_roots"):
                parts = []
                for piece in t.split(","):
                    pl = piece.lower().replace("\\", "/")
                    for root in cfg["host_roots"]:
                        r = root.lower().replace("\\", "/").rstrip("/")
                        if pl.startswith(r):
                            piece = str(REPO_ROOT / piece.replace("\\", "/")[len(r):].lstrip("/"))
                            break
                    parts.append(piece)
                t = ",".join(parts)
        out.append(t)
    if any(x.endswith("pytest") for x in out) or ("-m" in out and "pytest" in out):
        for extra in ("--tb=short", "-rfE", "--color=no"):
            if extra.split("=")[0] not in " ".join(out):
                out.append(extra)
    return out


def _slug(name: str) -> str:
    return re.sub(r"[^\w.-]+", "_", name, flags=re.UNICODE)[:60]


def _run_one(
    name: str, argv: list[str], timeout: int, host_roots: list[str], tag: str = ""
) -> dict:
    import gate
    runs = STATE_DIR / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    t = now_ms()
    env = dict(os.environ, NO_COLOR="1", PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    try:
        p = subprocess.run(argv, cwd=REPO_ROOT, capture_output=True, timeout=timeout, env=env)
        rc = p.returncode
        raw = p.stdout.decode("utf-8", "replace") + "\n" + p.stderr.decode("utf-8", "replace")
    except subprocess.TimeoutExpired as exc:
        rc = 124
        raw = (exc.stdout or b"").decode("utf-8", "replace") + f"\nTIMEOUT after {timeout}s"
    except OSError as exc:
        rc = 127
        raw = f"cannot start: {exc}"
    ms = now_ms() - t
    log = runs / f"{tag or _slug(name)}.log"
    log.write_text(f"$ {' '.join(argv)}\nrc={rc} ms={ms:.0f}\n\n{raw}", encoding="utf-8")
    key = gate.compress(raw, host_roots, 6) if rc != 0 else []
    return {
        "name": name, "rc": rc, "ms": ms, "key": key,
        "log": log.relative_to(REPO_ROOT).as_posix(), "argv": argv,
    }


def _fallback_location(argv: list[str], key: list[str]) -> tuple[str, int] | None:
    """輸出沒有 path:line 時的確定性退路:指向測試腳本本身,並在腳本內找失敗訊息片段所在行。

    測試常印「[案例名] FAIL ...」這類自由文字;案例名多半就寫在腳本裡,由 hx 代替 agent 做這次搜尋。
    """
    script = next(
        (a for a in argv[1:] if a.lower().endswith((".ps1", ".py")) and Path(a).is_file()),
        None,
    )
    if not script:
        return None
    try:
        relp = Path(script).resolve().relative_to(REPO_ROOT).as_posix()
        lines = Path(script).read_text(encoding="utf-8-sig", errors="replace").splitlines()
    except (OSError, ValueError):
        return None
    for k in key:
        # 取訊息裡最長的一段「非路徑、非數字」片段去比對
        frags = sorted((f.strip() for f in re.split(r"[:\[\]()'\"|]| - ", k) if len(f.strip()) >= 6
                        and not re.search(r"[/\\]|\d{3,}", f)), key=len, reverse=True)
        for frag in frags[:3]:
            for i, ln in enumerate(lines, 1):
                if frag in ln:
                    return relp, i
    return relp, 0


def run_test(cfg: dict, only: str | None) -> Result:
    """平行執行品質契約中的每條檢查,輸出經閘道壓縮。"""
    import gate
    res = Result("test")
    q = _load_json(REPO_ROOT / ".claude" / "quality.json")
    skip = set(cfg.get("test_skip", []))
    serial = set(cfg.get("test_serial", []))
    jobs = []
    for name, val in q.items():
        cmd = val if isinstance(val, str) else (val or {}).get("command", "")
        if not cmd or name in skip or (only and only not in name):
            continue
        jobs.append((f"{len(jobs) + 1:02d}", name, _portable(cmd, cfg)))
    hr = cfg.get("host_roots", [])
    timeout = int(cfg.get("test_timeout_s", 180))
    par = [j for j in jobs if j[1] not in serial]
    ser = [j for j in jobs if j[1] in serial]
    # 最慢的先跑,縮短平行的總牆鐘時間(上次耗時記在 .harness/test-times.json)
    hist = _load_json(STATE_DIR / "test-times.json")
    par.sort(key=lambda j: -hist.get(j[1], 0))
    with ThreadPoolExecutor(max_workers=int(cfg.get("test_workers", 6))) as ex:
        outs = list(ex.map(lambda j: _run_one(j[1], j[2], timeout, hr, j[0]), par))
    outs += [_run_one(n, a, timeout, hr, tag) for tag, n, a in ser]
    hist.update({o["name"]: round(o["ms"]) for o in outs})
    (STATE_DIR / "test-times.json").write_text(
        json.dumps(hist, ensure_ascii=False), encoding="utf-8"
    )
    for o in outs:
        res.timings[o["name"]] = o["ms"]
        if o["rc"] == 0:
            continue
        located = [gate.locate(k) for k in o["key"]]
        loc = next((x for x in located if x), None)
        if loc is None:
            loc = _fallback_location(o["argv"], o["key"])
        first = next((k for k in o["key"] if not gate.locate(k)), o["key"][0] if o["key"] else "")
        tag = Path(o["log"]).stem
        if loc:
            msg = f"[{o['name']}] rc={o['rc']} {first.strip()[:80]} (runs/{tag}.log)"
            res.issues.append(Issue("TEST", loc[0], loc[1], msg))
        else:
            res.issues.append(
                Issue("TEST", o["log"], 0, f"[{o['name']}] rc={o['rc']} {first.strip()[:90]}")
            )
    res.notes.append(f"{len(outs)} checks, {sum(1 for o in outs if o['rc'] == 0)} pass")
    if not outs:
        res.issues.append(Issue("TEST-EMPTY", ".claude/quality.json", 0,
                                "no test checks found (empty or unreadable contract)"))
    return res


# ------------------------------------------------------------------ symbol index
def build_index(cfg: dict) -> dict[str, list[list]]:
    """符號索引:Python def/class、PowerShell function、Markdown 標題 → [path, line, kind]。"""
    import pyscan
    cache = Cache()
    files = discover_files(cfg)
    idx: dict[str, list[list]] = {}
    for f, s in pyscan.scan(files, cache).items():
        for name, d in s.get("defs", {}).items():
            idx.setdefault(name, []).append([f, d["line"], d["kind"]])
    fn_re = re.compile(r"^\s*function\s+([\w-]+)", re.IGNORECASE)
    hd_re = re.compile(r"^(#{1,4})\s+(.+?)\s*$")
    for f in files:
        low = f.lower()
        if not low.endswith((".ps1", ".md")):
            continue
        hit = cache.get(f, "sym")
        if hit is None:
            syms = []
            try:
                with open(REPO_ROOT / f, encoding="utf-8-sig", errors="replace") as fh:
                    for i, ln in enumerate(fh, 1):
                        m = fn_re.match(ln) if low.endswith(".ps1") else hd_re.match(ln)
                        if m:
                            syms.append([
                                m.group(1) if low.endswith(".ps1") else m.group(2), i,
                                "function" if low.endswith(".ps1") else "h" + str(len(m.group(1))),
                            ])
            except OSError:
                continue
            hit = {"s": syms}
            cache.put(f, "sym", hit)
        for name, line, kind in hit["s"]:
            idx.setdefault(name, []).append([f, line, kind])
    cache.save()
    (STATE_DIR / "symbols.json").write_text(json.dumps(idx, ensure_ascii=False), encoding="utf-8")
    return idx


def cmd_where(cfg: dict, symbol: str, ctx: int) -> int:
    """印出符號定義位置與前後 ctx 行;找不到回傳 1。"""
    idx = build_index(cfg)
    hits = idx.get(symbol) or [h for k, v in idx.items() if symbol.lower() in k.lower() for h in v]
    if not hits:
        print(f"NOTFOUND {symbol}")
        return 1
    lines: list[str] = []
    for f, line, kind in hits[:4]:
        lines.append(f"{f}:{line} {kind}")
        if len(hits) <= 2:
            lines += _slice(f, line, ctx)
    if len(hits) > 4:
        lines.append(f"+{len(hits) - 4} more (refine name)")
    print("\n".join(lines[:15]))
    return 0


def _slice(f: str, line: int, n: int) -> list[str]:
    out = []
    try:
        with open(REPO_ROOT / f, encoding="utf-8-sig", errors="replace") as fh:
            for i, ln in enumerate(fh, 1):
                if line - n <= i <= line + n:
                    s = ln.rstrip()
                    out.append(f"{i:>5}| {s[:110]}")
                elif i > line + n:
                    break
    except OSError as exc:
        out.append(f"unreadable: {exc}")
    return out


# ------------------------------------------------------------------ main
def _emit(res: Result, cfg: dict) -> int:
    b = cfg.get("budget", {})
    text, code = render(res, now_ms() - _T0, b.get("lines", 15), b.get("tokens", 250))
    print(text)
    LOG.info("%s exit=%s lines=%s tokens~%s timings=%s", res.tier, code, text.count("\n") + 1,
             estimate_tokens(text), {k: round(v) for k, v in res.timings.items()})
    return code


def main(argv: list[str] | None = None) -> int:
    """命令列進入點。"""
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError) as e:
        LOG.debug("stdout reconfigure skipped: %s", e)
    setup_logging()
    try:
        cfg = load_config()
    except ValueError as exc:
        print(f"HXERR {exc}")
        return 2
    ap = argparse.ArgumentParser(prog="hx", add_help=True)
    sub = ap.add_subparsers(dest="cmd", required=True)
    pf = sub.add_parser("fast")
    pf.add_argument("--files", nargs="*")
    pt = sub.add_parser("test")
    pt.add_argument("-k", dest="only")
    sub.add_parser("full")
    pr = sub.add_parser("run")
    pr.add_argument("rest", nargs=argparse.REMAINDER)
    pv = sub.add_parser("prove")
    pv.add_argument("rest", nargs=argparse.REMAINDER)
    pw = sub.add_parser("where")
    pw.add_argument("symbol")
    pw.add_argument("-n", type=int, default=2)
    ps = sub.add_parser("slice")
    ps.add_argument("loc")
    ps.add_argument("-n", type=int, default=3)
    psh = sub.add_parser("show")
    psh.add_argument("start", nargs="?", type=int, default=0)
    sub.add_parser("baseline")
    sub.add_parser("_legacy")
    sub.add_parser("init-contracts")
    pb = sub.add_parser("bench")
    pb.add_argument("-n", type=int, default=5)
    ph = sub.add_parser("hooks-bench")
    ph.add_argument("-n", type=int, default=5)
    ph.add_argument("--out", default="")
    a = ap.parse_args(argv)

    try:
        if a.cmd == "_legacy":  # 內部用:fast 平行子行程
            import cfgscan
            got = cfgscan.run_legacy(cfg)
            print(json.dumps(
                [[i.check, i.path, i.line, i.msg, i.severity] for i in got], ensure_ascii=False
            ))
            return 0
        if a.cmd == "fast":
            return _emit(run_fast(cfg, only_files=a.files), cfg)
        if a.cmd == "test":
            return _emit(run_test(cfg, a.only), cfg)
        if a.cmd == "full":
            r1 = run_fast(cfg, runtime_env=True, no_cache=True)
            r2 = run_test(cfg, None)
            r = Result("full", r1.issues + r2.issues,
                       {**r1.timings, **r2.timings}, r1.notes + r2.notes)
            return _emit(r, cfg)
        if a.cmd == "run":
            rest = a.rest[1:] if a.rest[:1] == ["--"] else a.rest
            if not rest:
                print("usage: hx run -- <cmd ...>")
                return 2
            o = _run_one("run", rest, int(cfg.get("test_timeout_s", 180)),
                         cfg.get("host_roots", []))
            if o["rc"] == 0:
                print(f"OK run {now_ms() - _T0:.0f}ms")
                return 0
            body = [f"FAIL run rc={o['rc']} {o['ms']:.0f}ms log {o['log']}"] + o["key"][:13]
            print("\n".join(body))
            return 1
        if a.cmd == "prove":
            import prove
            rest = a.rest[1:] if a.rest[:1] == ["--"] else a.rest
            if not rest:
                print("usage: hx prove -- <test cmd ...>")
                return 2
            code, out = prove.prove(rest, int(cfg.get("test_timeout_s", 180)),
                                    cfg.get("host_roots", []))
            print("\n".join(out[:15]))
            return code
        if a.cmd == "where":
            return cmd_where(cfg, a.symbol, a.n)
        if a.cmd == "slice":
            m = re.match(r"^(.*):(\d+)$", a.loc)
            if not m:
                print("usage: hx slice path:line")
                return 2
            print("\n".join(_slice(m.group(1), int(m.group(2)), min(a.n, 7))))
            return 0
        if a.cmd == "show":
            data = _load_json(STATE_DIR / "last.json")
            iss = data.get("issues", [])[a.start:a.start + 14]
            for i in iss:
                print(f"{i['severity']} {i['path']}:{i['line']} {i['check']} {i['msg']}"[:160])
            rest = len(data.get("issues", [])) - a.start - len(iss)
            if rest > 0:
                print(f"+{rest} more -> hx show {a.start + len(iss)}")
            return 0
        if a.cmd == "baseline":
            cfg2 = dict(cfg)
            (HARNESS_DIR / "baseline.json").write_text("[]", encoding="utf-8")
            r = run_fast(cfg2)
            keys = sorted({i.key() for i in r.issues})
            (HARNESS_DIR / "baseline.json").write_text(
                json.dumps(keys, ensure_ascii=False, indent=0), encoding="utf-8"
            )
            print(f"OK baseline {len(keys)} known issues")
            return 0
        if a.cmd == "init-contracts":
            import cfgscan
            import pyscan
            cache = Cache()
            files = discover_files(cfg)
            pysum = pyscan.scan(files, cache)
            cdir = HARNESS_DIR / "contracts"
            cdir.mkdir(exist_ok=True)
            env_old = _load_json(cdir / "env.json")
            env_reg = cfgscan.build_env_registry(cfgscan.collect_env(files, pysum, cache), env_old)
            (cdir / "env.json").write_text(
                json.dumps(env_reg, ensure_ascii=False, indent=1), encoding="utf-8"
            )
            port_old = _load_json(cdir / "ports.json")
            ports = dict(port_old.get("ports", {}))
            for p, f, line in cfgscan.collect_ports(files, cache, cfg):
                ports.setdefault(str(p), f"{f}:{line}")
            (cdir / "ports.json").write_text(
                json.dumps(
                    {"_doc": "port -> owner; 新埠要先登錄",
                     "ports": dict(sorted(ports.items(), key=lambda kv: int(kv[0])))},
                    ensure_ascii=False, indent=1,
                ),
                encoding="utf-8",
            )
            cache.save()
            print(f"OK contracts env={len(env_reg['vars'])} ports={len(ports)}")
            return 0
        if a.cmd == "bench":
            import bench
            return bench.bench_fast(a.n)
        if a.cmd == "hooks-bench":
            import hookbench
            return hookbench.main(cfg, a.n, a.out)
    except Exception as exc:  # noqa: BLE001 — 入口最後防線:hx 自己壞掉也只印 2 行
        LOG.exception("hx crashed")
        tb = exc.__traceback__
        while tb and tb.tb_next:
            tb = tb.tb_next
        where = f"{Path(tb.tb_frame.f_code.co_filename).name}:{tb.tb_lineno}" if tb else "?"
        print(f"HXERR {where} {exc.__class__.__name__}: {str(exc)[:120]}\nlog: .harness/hx.log")
        return 2
    return 2


if __name__ == "__main__":
    sys.exit(main())
