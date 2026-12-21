"""設定與契約掃描:JSON 語法、hook 掛載 schema、hook 輸出契約、品質契約、環境變數、埠號、
hook 對照表漂移、殘留檢查(行程內呼叫)、換行混用、PowerShell 語法(快取後才呼叫 pwsh)。
"""

from __future__ import annotations

import importlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from core import LOG, REPO_ROOT, Cache, Issue

KNOWN_EVENTS: frozenset[str] = frozenset({
    "PreToolUse", "PostToolUse", "PostToolUseFailure", "Notification", "UserPromptSubmit", "Stop",
    "StopFailure", "SubagentStart", "SubagentStop", "PreCompact", "SessionStart", "SessionEnd",
    "PermissionRequest",
})
PERMISSION_DECISIONS: frozenset[str] = frozenset({"allow", "deny", "ask"})
_EXE_OK: dict[str, bool] = {}  # 直譯器存在性(Windows 的 shutil.which 每次 ~13ms,只查一次)
SCRIPT_RE = re.compile(r"""["']?([^"'\s]+\.(?:py|ps1))["']?""", re.IGNORECASE)
PS_ENV_RE = re.compile(r"\$env:([A-Za-z_][A-Za-z0-9_]*)(?!\s*=[^=])")
PS_GETENV_RE = re.compile(r"GetEnvironmentVariable\(\s*['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]")
PORT_RES = [
    re.compile(
        r"(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\]|10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+)"
        r":(\d{2,5})\b"
    ),
    re.compile(r"\"port\"\s*:\s*(\d{2,5})\b"),
    re.compile(r"--port[ =](\d{2,5})\b"),
]


def host_to_repo(path: str, cfg: dict) -> str | None:
    """把主機上的絕對路徑(Windows 或 POSIX)轉成 repo 相對路徑;不在 repo 內回傳 None。"""
    p = path.replace("\\", "/")
    for root in cfg.get("host_roots", []) + [REPO_ROOT.as_posix()]:
        r = root.replace("\\", "/").rstrip("/") + "/"
        if p.lower().startswith(r.lower()):
            return p[len(r):]
    return None


def _line_of(text: str, needle: str) -> int:
    idx = text.find(needle)
    return text.count("\n", 0, idx) + 1 if idx >= 0 else 0


# ---------------------------------------------------------------- JSON
def check_json(files: list[str], cache: Cache) -> tuple[list[Issue], dict[str, object]]:
    """所有 .json 檔的語法檢查;回傳 (問題, 已解析內容)。"""
    issues: list[Issue] = []
    parsed: dict[str, object] = {}
    for f in files:
        if not f.endswith(".json"):
            continue
        hit = cache.get(f, "json")
        if hit is not None and "err" in hit:
            issues.append(Issue("JSON-SYNTAX", f, hit["err"][0], hit["err"][1]))
            continue
        if (f not in ("settings.json", ".claude/quality.json")
                and not f.startswith("scripts/harness/") and hit is not None):
            continue
        try:
            parsed[f] = json.loads((REPO_ROOT / f).read_text(encoding="utf-8-sig"))
            cache.put(f, "json", {})
        except json.JSONDecodeError as exc:
            cache.put(f, "json", {"err": [exc.lineno, f"{exc.msg} (col {exc.colno})"]})
            issues.append(Issue("JSON-SYNTAX", f, exc.lineno, f"{exc.msg} (col {exc.colno})"))
        except (OSError, UnicodeDecodeError) as exc:
            issues.append(Issue("JSON-SYNTAX", f, 0, f"unreadable: {exc.__class__.__name__}"))
    return issues, parsed


# ---------------------------------------------------------------- hooks
def collect_hook_mounts(parsed: dict[str, object], cfg: dict) -> tuple[list[dict], list[Issue]]:
    """解析 settings.json 與 agents/*.md 前言的 hook 掛載並做 schema 檢查。"""
    issues: list[Issue] = []
    mounts: list[dict] = []
    settings = parsed.get("settings.json")
    try:
        raw = (REPO_ROOT / "settings.json").read_text(encoding="utf-8-sig")
    except OSError:
        raw = ""
    if isinstance(settings, dict):
        hooks = settings.get("hooks", {})
        if not isinstance(hooks, dict):
            issues.append(Issue("HOOK-SCHEMA", "settings.json", _line_of(raw, '"hooks"'),
                                "hooks must be an object"))
            hooks = {}
        for event, groups in hooks.items():
            ev_line = _line_of(raw, f'"{event}"')
            if event not in KNOWN_EVENTS:
                issues.append(Issue("HOOK-SCHEMA", "settings.json", ev_line,
                                    f"unknown hook event '{event}'", "W"))
            if not isinstance(groups, list):
                issues.append(Issue("HOOK-SCHEMA", "settings.json", ev_line,
                                    f"{event}: must be a list"))
                continue
            for g in groups:
                matcher = g.get("matcher", "") if isinstance(g, dict) else ""
                if matcher and matcher != "*":
                    try:
                        re.compile(matcher)
                    except re.error as exc:
                        issues.append(Issue("HOOK-SCHEMA", "settings.json",
                                            _line_of(raw, json.dumps(matcher)[1:-1]),
                                            f"bad matcher regex: {exc}"))
                for h in (g.get("hooks", []) if isinstance(g, dict) else []):
                    cmd = h.get("command", "")
                    line = _line_of(raw, json.dumps(cmd, ensure_ascii=False)[1:-1][:60]) or ev_line
                    if h.get("type") != "command":
                        if h.get("type") not in ("prompt", "agent", "http"):
                            issues.append(Issue("HOOK-SCHEMA", "settings.json", line,
                                                f"{event}: bad hook type {h.get('type')!r}"))
                        continue
                    to = h.get("timeout")
                    if to is not None and (not isinstance(to, (int, float)) or to <= 0):
                        issues.append(Issue("HOOK-SCHEMA", "settings.json", line,
                                            f"{event}: timeout must be >0"))
                    args = h.get("args")
                    full = (" ".join([cmd] + [str(a) for a in args])
                            if isinstance(args, list) else cmd)
                    mounts.append({"event": event, "matcher": matcher, "cmd": full, "line": line,
                                   "src": "settings.json", "async": bool(h.get("async")),
                                   "timeout": to, "if": h.get("if")})
    agents_dir = REPO_ROOT / "agents"
    if agents_dir.is_dir():
        for md in sorted(agents_dir.glob("*.md")):
            text = md.read_text(encoding="utf-8-sig", errors="replace")
            if not text.startswith("---"):
                continue
            front = text.split("---", 2)[1] if text.count("---") >= 2 else ""
            event = None
            for i, ln in enumerate(front.splitlines(), 2):
                m = re.match(r"^\s{2}(\w+):\s*$", ln)
                if m:
                    event = m.group(1)
                    continue
                m = re.match(r"^\s*(?:-\s+)?command:\s*(.*?)\s*$", ln)
                if m and event:
                    cmd = m.group(1).strip("\"'")
                    mounts.append({"event": event, "matcher": "", "cmd": cmd, "line": i,
                                   "src": f"agents/{md.name}", "async": False,
                                   "timeout": None, "if": None})
    # 腳本存在性
    for m in mounts:
        scripts = SCRIPT_RE.findall(m["cmd"])
        m["scripts"] = []
        for s in scripts:
            r = host_to_repo(s, cfg)
            if r is None:
                if not os.path.isabs(s) and not re.match(r"^[A-Za-z]:", s):
                    r = s.replace("\\", "/")
                else:
                    issues.append(Issue("HOOK-SCRIPT", m["src"], m["line"],
                                        f"script outside repo: {s}", "W"))
                    continue
            m["scripts"].append(r)
            if not (REPO_ROOT / r).is_file():
                issues.append(Issue("HOOK-SCRIPT", m["src"], m["line"],
                                    f"{m['event']}: missing script {r}"))
        exe = m["cmd"].split()[0].strip("\"'") if m["cmd"].split() else ""
        if exe and (os.name == "nt" or not re.match(r"^[A-Za-z]:", exe)):
            if exe not in _EXE_OK:
                _EXE_OK[exe] = bool(Path(exe).is_file() or shutil.which(exe))
            if not _EXE_OK[exe]:
                issues.append(Issue("HOOK-INTERP", m["src"], m["line"],
                                    f"interpreter not found: {exe}"))
    return mounts, issues


def check_hook_contract(mounts: list[dict], pysum: dict[str, dict]) -> list[Issue]:
    """hook 腳本輸出的 hookEventName / permissionDecision 必須與它被掛的事件一致。"""
    events_of: dict[str, set[str]] = {}
    for m in mounts:
        for s in m.get("scripts", []):
            events_of.setdefault(s, set()).add(m["event"])
    issues: list[Issue] = []
    for script, events in events_of.items():
        s = pysum.get(script)
        if not s or "syntax" in s:
            continue
        for key, val, line in s.get("hook", []):
            if key == "hookEventName" and val not in events:
                issues.append(Issue("HOOK-CONTRACT", script, line,
                                    f"emits hookEventName '{val}' but mounted on "
                                    f"{','.join(sorted(events))}"))
            if key == "permissionDecision" and val not in PERMISSION_DECISIONS:
                issues.append(Issue("HOOK-CONTRACT", script, line,
                                    f"invalid permissionDecision '{val}'"))
    return issues


# ---------------------------------------------------------------- quality.json
def check_quality(parsed: dict[str, object], files: list[str], cfg: dict) -> list[Issue]:
    """品質契約:指令引用的腳本要存在、when 樣式至少命中一個檔。"""
    q = parsed.get(".claude/quality.json")
    if not isinstance(q, dict):
        return []
    raw = (REPO_ROOT / ".claude/quality.json").read_text(encoding="utf-8-sig")
    issues: list[Issue] = []
    import fnmatch
    lower_files = [f.lower() for f in files]
    for name, val in q.items():
        cmd = val if isinstance(val, str) else (val or {}).get("command", "")
        whens = [] if isinstance(val, str) else (val or {}).get("when", []) or []
        line = _line_of(raw, json.dumps(name, ensure_ascii=False)[1:-1])
        for s in SCRIPT_RE.findall(cmd):
            r = host_to_repo(s, cfg)
            if r and not (REPO_ROOT / r).exists():
                issues.append(Issue("QUALITY-REF", ".claude/quality.json", line,
                                    f"'{name}': missing {r}"))
        for pat in whens:
            p = pat.replace("\\", "/").lower()
            if p.endswith(".unlock"):
                continue
            if not any(fnmatch.fnmatchcase(f, p) for f in lower_files):
                issues.append(Issue("QUALITY-WHEN", ".claude/quality.json", line,
                                    f"'{name}': when '{pat}' matches nothing", "W"))
    return issues


# ---------------------------------------------------------------- env
def collect_env(
    files: list[str], pysum: dict[str, dict], cache: Cache
) -> list[tuple[str, str, int, bool]]:
    """收集所有環境變數讀取點:(變數, 檔案, 行, 有預設值)。"""
    out: list[tuple[str, str, int, bool]] = []
    for f, s in pysum.items():
        for name, line, has_def in s.get("env", []):
            out.append((name, f, line, has_def))
    for f in files:
        if not f.lower().endswith((".ps1", ".psm1")):
            continue
        hit = cache.get(f, "psenv")
        if hit is None:
            try:
                text = (REPO_ROOT / f).read_text(encoding="utf-8-sig", errors="replace")
            except OSError:
                continue
            found = []
            for i, ln in enumerate(text.splitlines(), 1):
                if ln.lstrip().startswith("#"):
                    continue
                for rx in (PS_ENV_RE, PS_GETENV_RE):
                    for m in rx.finditer(ln):
                        found.append([m.group(1), i])
            hit = {"env": found}
            cache.put(f, "psenv", hit)
        for name, line in hit["env"]:
            out.append((name, f, line, True))
    return out


def check_env(
    reads: list[tuple[str, str, int, bool]], registry: dict, runtime: bool
) -> list[Issue]:
    """環境變數契約:讀到未登錄的變數 = 漂移(錯誤);runtime 模式再查必填變數是否存在。"""
    issues: list[Issue] = []
    declared = {k.upper(): v for k, v in registry.get("vars", {}).items()}
    seen: set[str] = set()
    for name, f, line, has_def in reads:
        key = name.upper()
        if key not in declared and key not in seen:
            seen.add(key)
            issues.append(Issue("ENV-UNDECLARED", f, line,
                                f"env '{name}' not in contracts/env.json"))
    if runtime:
        for name, meta in declared.items():
            if (meta.get("required") and meta.get("source") == "user"
                    and name not in {k.upper() for k in os.environ}):
                issues.append(Issue("ENV-MISSING", "scripts/harness/contracts/env.json", 0,
                                    f"required env '{name}' unset"))
    return issues


def build_env_registry(reads: list[tuple[str, str, int, bool]], old: dict) -> dict:
    """從現況產生環境變數登錄檔(保留既有手動註記)。"""
    system = {"HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "PATH", "TEMP", "TMP",
              "PROGRAMFILES",
              "SYSTEMROOT", "COMPUTERNAME", "USERNAME", "PATHEXT", "COMSPEC", "WINDIR",
              "PSMODULEPATH",
              "PROGRAMDATA", "PROCESSOR_ARCHITECTURE", "OS", "PWD", "SHELL", "TERM", "LANG"}
    vars_: dict[str, dict] = {}
    for name, f, line, has_def in reads:
        key = name.upper()
        ent = vars_.setdefault(key, dict(old.get("vars", {}).get(key, {})))
        if "source" not in ent:
            ent["source"] = ("claude-code" if key.startswith("CLAUDE") else
                             "system" if key in system or key.startswith(("PYTHON", "PROCESSOR"))
                             else "user")
        ent["required"] = bool(ent.get("required")) or not has_def
        ent.setdefault("first", f"{f}:{line}")
    return {"_doc": "hx 環境變數契約;新變數要先登錄。source: claude-code|system|user",
            "vars": dict(sorted(vars_.items()))}


# ---------------------------------------------------------------- ports
def collect_ports(files: list[str], cache: Cache, cfg: dict) -> list[tuple[int, str, int]]:
    """收集設定與程式碼中的埠號宣告。"""
    out: list[tuple[int, str, int]] = []
    exts = tuple(cfg.get("port_scan_ext",
                         [".py", ".ps1", ".json", ".yml", ".yaml", ".toml", ".env", ".sh"]))
    for f in files:
        if not f.lower().endswith(exts):
            continue
        hit = cache.get(f, "port")
        if hit is None:
            try:
                text = (REPO_ROOT / f).read_text(encoding="utf-8-sig", errors="replace")
            except OSError:
                continue
            found = []
            for i, ln in enumerate(text.splitlines(), 1):
                for rx in PORT_RES:
                    for m in rx.finditer(ln):
                        p = int(m.group(1))
                        if 1 <= p <= 65535:
                            found.append([p, i])
            hit = {"p": found}
            cache.put(f, "port", hit)
        for p, line in hit["p"]:
            out.append((p, f, line))
    return out


def check_ports(found: list[tuple[int, str, int]], registry: dict, files: list[str]) -> list[Issue]:
    """埠號契約:未登錄埠 = 警告;同一個 launch/compose 檔內同埠綁兩次 = 錯誤;登錄檔內同埠兩個擁有者 = 錯誤。"""
    issues: list[Issue] = []
    declared = {int(k): v for k, v in registry.get("ports", {}).items()}
    warned: set[int] = set()
    for p, f, line in found:
        if p not in declared and p not in warned:
            warned.add(p)
            issues.append(Issue("PORT-UNDECLARED", f, line,
                                f"port {p} not in contracts/ports.json", "W"))
    for f in files:
        if f.endswith("launch.json"):
            try:
                data = json.loads((REPO_ROOT / f).read_text(encoding="utf-8-sig"))
            except (OSError, json.JSONDecodeError):
                continue
            seen: dict[int, str] = {}
            for c in data.get("configurations", []):
                port = c.get("port")
                if isinstance(port, int):
                    if port in seen:
                        issues.append(Issue("PORT-CONFLICT", f, 0,
                                            f"port {port}: {seen[port]} vs {c.get('name')}"))
                    seen[port] = str(c.get("name"))
    return issues


# ---------------------------------------------------------------- hook-map / residue (行程內)
def _import_scripts_module(name: str):
    sdir = str(REPO_ROOT / "scripts")
    if sdir not in sys.path:
        sys.path.insert(0, sdir)
    return importlib.import_module(name)


def check_hookmap() -> list[Issue]:
    """hook 對照表(harness/hook-map.md)與 settings/agents 不一致即報。"""
    try:
        hm = _import_scripts_module("hook_map")
        entries = hm.collect_hooks(REPO_ROOT / "settings.json", REPO_ROOT / "agents")
        expected = hm.render_markdown(entries, REPO_ROOT / "hooks" / "tests")
        current = ((REPO_ROOT / "harness/hook-map.md").read_text(encoding="utf-8-sig")
                   .replace("\r\n", "\n"))
    except (OSError, ValueError, ImportError, AttributeError) as exc:
        return [Issue("HOOKMAP", "scripts/hook_map.py", 0,
                      f"cannot run: {exc.__class__.__name__}: {exc}"[:120])]
    if current == expected:
        return []
    exp_l, cur_l = expected.splitlines(), current.splitlines()
    line = next((i + 1 for i, (a, b) in enumerate(zip(exp_l, cur_l)) if a != b),
                min(len(exp_l), len(cur_l)) + 1)
    return [Issue("HOOKMAP-DRIFT", "harness/hook-map.md", line,
                  "stale; run: python scripts/hook_map.py --write")]


def run_legacy(cfg: dict) -> list[Issue]:
    """依設定跑 hook 對照表與殘留檢查;殘留檢查內部會走訪目錄兩次,這裡把走訪結果記憶起來。"""
    got: list[Issue] = []
    if cfg.get("hookmap", True):
        got += check_hookmap()
    if cfg.get("residue", True):
        try:
            cr = _import_scripts_module("check_residue")
            if not getattr(cr.iter_scan_files, "_hx_memo", False):
                orig = cr.iter_scan_files
                memo: dict[str, list] = {}

                def iter_scan_files(root: Path) -> list[Path]:
                    """同一個根目錄只走訪一次,之後回傳快取的檔案清單。"""
                    k = str(root)
                    if k not in memo:
                        memo[k] = orig(root)
                    return list(memo[k])

                iter_scan_files._hx_memo = True  # type: ignore[attr-defined]
                cr.iter_scan_files = iter_scan_files
        except (ImportError, AttributeError) as e:
            LOG.debug("check_residue memo patch skipped: %s", e)
        got += check_residue()
    return got


def check_residue() -> list[Issue]:
    """沿用既有 check_residue.run_checks(行程內呼叫,省一次直譯器啟動)。"""
    try:
        cr = _import_scripts_module("check_residue")
        kept, _ = cr.run_checks(REPO_ROOT, REPO_ROOT / "settings.json", REPO_ROOT / "agents",
                                REPO_ROOT / ".claude/quality.json",
                                REPO_ROOT / "scripts/check_residue.allow.json")
    except (OSError, ValueError, ImportError, AttributeError) as exc:
        return [Issue("RESIDUE", "scripts/check_residue.py", 0, f"cannot run: {exc}"[:120])]
    out = []
    for v in kept:
        m = re.match(r"^(.*?)(?::(\d+))?$", v.path)
        out.append(Issue(f"RESIDUE-{v.category}".upper()[:24], m.group(1),
                         int(m.group(2) or 0), v.detail[:100]))
    return out


# ---------------------------------------------------------------- EOL
def check_eol(files: list[str], cache: Cache, cfg: dict) -> list[Issue]:
    """同一檔混用 CRLF 與裸 LF。"""
    issues: list[Issue] = []
    exts = tuple(cfg.get("text_ext",
                         [".py", ".ps1", ".md", ".json", ".txt", ".sh", ".toml", ".yml", ".yaml"]))
    for f in files:
        if not f.lower().endswith(exts):
            continue
        hit = cache.get(f, "eol")
        if hit is None:
            try:
                b = (REPO_ROOT / f).read_bytes()
            except OSError:
                continue
            crlf = b.count(b"\r\n")
            lf = b.count(b"\n") - crlf
            line = 0
            if crlf and lf:
                first_crlf = b.find(b"\r\n")
                first_lf = next((i for i in range(len(b))
                                 if b[i] == 10 and (i == 0 or b[i - 1] != 13)), 0)
                minority = first_lf if crlf >= lf else first_crlf
                line = b.count(b"\n", 0, minority) + 1
            hit = {"mixed": bool(crlf and lf), "line": line, "crlf": crlf, "lf": lf}
            cache.put(f, "eol", hit)
        if hit["mixed"]:
            issues.append(Issue("EOL-MIXED", f, hit["line"],
                                f"mixed EOL crlf={hit['crlf']} lf={hit['lf']}"))
    return issues


# ---------------------------------------------------------------- PowerShell 語法(快取)
PS_PARSER = (
    r"""
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
$i=-1
foreach ($f in [Console]::In.ReadToEnd() -split "`n") { $f=$f.Trim();"""
    r""" if (-not $f) { continue }; $i++
  $t=$null; $e=$null
  try { [void][System.Management.Automation.Language.Parser]::ParseFile($f,[ref]$t,[ref]$e) }"""
    r""" catch { "$i`t0`tunreadable"; continue }
  foreach ($x in @($e | Select-Object -First 2)) {"""
    r""" "$i`t$($x.Extent.StartLineNumber)`t$($x.Message)" } }
""")


def check_ps1_lex(files: list[str], cache: Cache) -> list[Issue]:
    """PowerShell 結構檢查(純 Python,fast tier 預設)。"""
    import pslex
    issues: list[Issue] = []
    for f in files:
        if not f.lower().endswith(".ps1"):
            continue
        hit = cache.get(f, "ps1lex")
        if hit is None:
            try:
                r = pslex.check((REPO_ROOT / f).read_text(encoding="utf-8-sig", errors="replace"))
            except OSError:
                continue
            hit = {"err": list(r) if r else None}
            cache.put(f, "ps1lex", hit)
        if hit["err"]:
            issues.append(Issue("PS1-STRUCT", f, hit["err"][0], hit["err"][1]))
    return issues


def check_ps1(files: list[str], cache: Cache, notes: list[str]) -> list[Issue]:
    """PowerShell 語法(pwsh 權威解析):只把快取沒命中的檔交給一個 pwsh 行程解析。"""
    ps = [f for f in files if f.lower().endswith(".ps1")]
    issues: list[Issue] = []
    todo = []
    for f in ps:
        hit = cache.get(f, "ps1")
        if hit is None:
            todo.append(f)
        else:
            for line, msg in hit.get("err", []):
                issues.append(Issue("PS1-SYNTAX", f, line, msg[:100]))
    if not todo:
        return issues
    exe = shutil.which("pwsh")
    if not exe:
        notes.append(f"pwsh missing; {len(todo)} .ps1 unchecked")
        return issues
    try:
        proc = subprocess.run([exe, "-NoProfile", "-NonInteractive", "-Command", PS_PARSER],
                              input="\n".join(str(REPO_ROOT / f) for f in todo),
                              capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:
        notes.append(f"pwsh parse failed: {exc}")
        return issues
    errs: dict[str, list] = {f: [] for f in todo}
    for ln in (proc.stdout or "").splitlines():
        parts = ln.split("\t")
        if len(parts) >= 3 and parts[0].isdigit() and int(parts[0]) < len(todo):
            # pwsh 回傳輸入順序的索引,避免 8.3 短檔名/大小寫造成路徑比對失敗
            errs[todo[int(parts[0])]].append([int(parts[1] or 0), parts[2]])
    notes.append(f"pwsh parsed {len(todo)} file(s)")
    for f in todo:
        cache.put(f, "ps1", {"err": errs.get(f, [])})
        for line, msg in errs.get(f, []):
            issues.append(Issue("PS1-SYNTAX", f, line, msg[:100]))
    LOG.debug("pwsh rc=%s stderr=%s", proc.returncode, proc.stderr[-500:])
    return issues
