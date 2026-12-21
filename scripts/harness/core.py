"""hx 共用核心:問題物件、檔案探索、快取、輸出預算渲染。

設計約束(對應 KPI):
    - 成功只印一行 ``OK <tier> <ms>ms``。
    - 失敗最多 15 行、估算 250 tokens 以內;每筆都帶 ``path:line``。
    - 完整細節一律落檔到 ``.harness/``,終端機只放索引。
"""

from __future__ import annotations

import fnmatch
import json
import logging
import os
import re
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

HARNESS_DIR: Path = Path(__file__).resolve().parent
HOME_ROOT: Path = HARNESS_DIR.parents[1]  # hx 所在的 harness repo
# HX_ROOT(由 hx.py --root 設定)指向別的專案時,掃那個專案;設定檔改讀 <root>/.claude/hx.json,沒有就用內建預設。
REPO_ROOT: Path = Path(os.environ.get("HX_ROOT") or HOME_ROOT).resolve()
STATE_DIR: Path = REPO_ROOT / ".harness"
CONFIG_PATH: Path = (HARNESS_DIR / "config.json" if REPO_ROOT == HOME_ROOT.resolve()
                     else REPO_ROOT / ".claude" / "hx.json")
FOREIGN_DEFAULTS: dict = {
    "include": ["*"],
    "exclude": ["node_modules/*", "*/node_modules/*", ".venv/*", "venv/*", "*/__pycache__/*",
                "dist/*", "build/*",
                ".git/*", "*.min.js", "*.lock", "*/fixtures/*", ".harness/*"],
    "hookmap": False, "residue": False, "host_roots": [], "py_paths": ["src", "."],
}

LOG: logging.Logger = logging.getLogger("hx")
LISTING: dict[str, str] = {"hash": ""}  # discover_files 填入:完整檔案清單(含範圍外)的雜湊

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*(?:\x07|\x1b\\)|\r(?!\n)")


@dataclass
class Issue:
    """單一發現。

    Attributes:
        check: 檢查代號,例如 ``PY-UNDEF``。
        path: 相對於 repo 根目錄、正斜線的路徑。
        line: 1 起算的行號;0 表示整檔。
        msg: 一行說明,盡量短(英文較省 token)。
        severity: ``E``(錯誤,會讓結束碼非 0)或 ``W``(警告)。
    """

    check: str
    path: str
    line: int
    msg: str
    severity: str = "E"

    def key(self) -> str:
        """回傳不含行號的指紋,供基線(ratchet)比對。"""
        return f"{self.check}|{self.path}|{self.msg}"


@dataclass
class Result:
    """一次 tier 執行的彙總。"""

    tier: str
    issues: list[Issue] = field(default_factory=list)
    timings: dict[str, float] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


def setup_logging() -> None:
    """設定雙通道 logging:檔案收 DEBUG,stderr 只收 CRITICAL(避免吵到終端機)。"""
    STATE_DIR.mkdir(exist_ok=True)
    gi = STATE_DIR / ".gitignore"
    if not gi.exists():
        gi.write_text("*\n", encoding="utf-8")  # 狀態目錄自我忽略,任何專案都不會誤 commit
    if LOG.handlers:
        return
    LOG.setLevel(logging.DEBUG)
    fh = logging.FileHandler(STATE_DIR / "hx.log", encoding="utf-8")
    fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    sh = logging.StreamHandler(sys.stderr)
    sh.setLevel(logging.CRITICAL)
    LOG.addHandler(fh)
    LOG.addHandler(sh)


def load_config() -> dict:
    """讀設定檔。

    外部專案沒有 ``.claude/hx.json`` 就用 ``FOREIGN_DEFAULTS``;設定檔存在但壞掉一律報錯,
    不悄悄退回預設(曾因此誤掃整個 repo)。

    Raises:
        ValueError: 設定檔不是合法 JSON。
    """
    try:
        text = CONFIG_PATH.read_text(encoding="utf-8-sig")
    except OSError:
        return dict(FOREIGN_DEFAULTS) if REPO_ROOT != HOME_ROOT.resolve() else {}
    try:
        cfg = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{rel(CONFIG_PATH)}:{exc.lineno} invalid JSON: {exc.msg}") from exc
    if REPO_ROOT != HOME_ROOT.resolve():
        cfg = {**FOREIGN_DEFAULTS, **cfg}
    return cfg


def rel(path: Path | str) -> str:
    """把路徑轉成相對 repo 根目錄的正斜線字串;在根目錄外就原樣回傳。"""
    p = Path(path)
    try:
        return p.resolve().relative_to(REPO_ROOT).as_posix()
    except (ValueError, OSError):
        return str(path).replace("\\", "/")


def _match_any(relpath: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatchcase(relpath, pat) for pat in patterns)


def discover_files(cfg: dict) -> list[str]:
    """列出掃描範圍內的檔案(相對路徑)。

    優先用 ``git ls-files -co --exclude-standard``(尊重 .gitignore、一次呼叫);
    不是 git repo 時退回目錄走訪。

    Args:
        cfg: 設定檔內容,使用 ``include``、``exclude``。

    Returns:
        排序後的相對路徑清單。
    """
    include: list[str] = cfg.get("include", ["**"])
    exclude: list[str] = cfg.get("exclude", [])
    files: list[str] = []
    try:
        out = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "-c", "core.quotepath=false", "ls-files", "-z", "-co",
             "--exclude-standard"],
            capture_output=True, timeout=10, check=True,
        ).stdout.decode("utf-8", "replace")
        files = [f for f in out.split("\0") if f]
    except (OSError, subprocess.SubprocessError) as exc:
        LOG.info("git ls-files 失敗,改走訪目錄:%s", exc)
        for dirpath, dirnames, filenames in os.walk(REPO_ROOT):
            dirnames[:] = [d for d in dirnames
                           if d not in {".git", ".harness", "__pycache__", "node_modules"}]
            for fn in filenames:
                files.append(Path(dirpath, fn).relative_to(REPO_ROOT).as_posix())
    import hashlib
    LISTING["hash"] = hashlib.sha1("\0".join(sorted(files)).encode("utf-8")).hexdigest()
    # 契約檔可能被白名單式 .gitignore 擋掉(正本的 /* 規則會擋 .claude/quality.json、.claude/launch.json),
    # 存在就強制納入,否則 QUALITY-*、PORT-CONFLICT 在正本上會靜默失效。
    force_default = [".claude/quality.json", ".claude/launch.json", "settings.json"]
    for forced in cfg.get("force_include", force_default):
        if forced not in files and os.path.isfile(os.path.join(REPO_ROOT, forced)):
            files.append(forced)
    picked = [f for f in files if _match_any(f, include) and not _match_any(f, exclude)]
    return sorted(set(picked))


class Cache:
    """以 (mtime_ns, size) 為鍵的每檔分析快取,存在 ``.harness/cache.json``。"""

    VERSION = 3

    def __init__(self, name: str = "cache") -> None:
        self.path = STATE_DIR / f"{name}.json"
        self.data: dict[str, dict] = {}
        self.dirty = False
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if raw.get("v") == self.VERSION:
                self.data = raw.get("files", {})
        except (OSError, json.JSONDecodeError):
            self.data = {}

    _stamps: dict[str, list[int] | None] = {}

    @classmethod
    def stamp(cls, relpath: str) -> list[int] | None:
        """回傳檔案指紋(同一行程內只 stat 一次);檔案不存在回傳 None。"""
        if relpath in cls._stamps:
            return cls._stamps[relpath]
        try:
            st = os.stat(os.path.join(REPO_ROOT, relpath))
            val: list[int] | None = [st.st_mtime_ns, st.st_size]
        except OSError:
            val = None
        cls._stamps[relpath] = val
        return val

    def fingerprint(self, files: list[str], *extra: str) -> str:
        """範圍內所有檔案指紋 + 完整清單雜湊 + 額外字串 → 一個雜湊(供整體結果記憶)。"""
        import hashlib
        h = hashlib.sha1(LISTING["hash"].encode())
        for f in files:
            h.update(f"{f}|{self.stamp(f)}\n".encode("utf-8"))
        for e in extra:
            h.update(e.encode("utf-8"))
        return h.hexdigest()

    def memo_get(self, key: str, fp: str) -> list | None:
        """整體結果記憶:指紋相同才回傳。"""
        ent = self.data.get(f"memo:{key}")
        return ent["d"] if ent and ent.get("fp") == fp else None

    def memo_put(self, key: str, fp: str, payload: list) -> None:
        """寫入整體結果記憶。"""
        self.data[f"memo:{key}"] = {"fp": fp, "d": payload}
        self.dirty = True

    def get(self, relpath: str, kind: str) -> dict | None:
        """命中且指紋相同才回傳快取內容。"""
        ent = self.data.get(f"{kind}:{relpath}")
        if ent and ent.get("s") == self.stamp(relpath):
            return ent.get("d")
        return None

    def put(self, relpath: str, kind: str, payload: dict) -> None:
        """寫入一筆快取。"""
        self.data[f"{kind}:{relpath}"] = {"s": self.stamp(relpath), "d": payload}
        self.dirty = True

    def save(self) -> None:
        """有變動才落檔。"""
        if not self.dirty:
            return
        STATE_DIR.mkdir(exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"v": self.VERSION, "files": self.data}, ensure_ascii=False),
                       encoding="utf-8")
        os.replace(tmp, self.path)


def estimate_tokens(text: str) -> int:
    """保守估算 token 數:ASCII 每 3.5 字元 1 token,非 ASCII 每字元 1 token。"""
    ascii_n = sum(1 for ch in text if ord(ch) < 128)
    return int(ascii_n / 3.5 + (len(text) - ascii_n) + 0.999)


def read_line(relpath: str, line: int, width: int = 90) -> str:
    """讀出單一行程式碼做為最小上下文切片(去頭尾空白、截斷)。"""
    if line <= 0:
        return ""
    try:
        with open(REPO_ROOT / relpath, encoding="utf-8", errors="replace") as fh:
            for i, text in enumerate(fh, 1):
                if i == line:
                    s = text.strip()
                    return s if len(s) <= width else s[: width - 1] + "~"
    except OSError:
        return ""
    return ""


def load_baseline() -> set[str]:
    """讀基線指紋(已知既有問題,只回報新增的)。"""
    try:
        return set(json.loads((HARNESS_DIR / "baseline.json").read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError):
        return set()


def render(res: Result, elapsed_ms: float, budget_lines: int = 15, budget_tokens: int = 250,
           snippets: int = 3) -> tuple[str, int]:
    """把結果渲染成符合預算的終端輸出。

    Args:
        res: 彙總結果。
        elapsed_ms: 總耗時。
        budget_lines: 最多行數。
        budget_tokens: 最多估算 token 數。
        snippets: 前幾筆錯誤附一行程式碼切片。

    Returns:
        (輸出文字, 結束碼)。
    """
    errs = [i for i in res.issues if i.severity == "E"]
    warns = [i for i in res.issues if i.severity != "E"]
    full = STATE_DIR / "last.json"
    STATE_DIR.mkdir(exist_ok=True)
    full.write_text(json.dumps({"tier": res.tier, "ms": round(elapsed_ms), "timings": res.timings,
                                "notes": res.notes, "issues": [asdict(i) for i in res.issues]},
                               ensure_ascii=False, indent=1), encoding="utf-8")
    if not errs:
        tail = f" ({len(warns)}w)" if warns else ""
        return f"OK {res.tier} {elapsed_ms:.0f}ms{tail}", 0

    ordered = errs + warns
    head = f"FAIL {res.tier} {elapsed_ms:.0f}ms {len(errs)}E {len(warns)}W"
    lines = [head]
    footer_reserve = 1
    shown = 0
    for idx, iss in enumerate(ordered):
        loc = f"{iss.path}:{iss.line}" if iss.line else iss.path
        entry = [f"{iss.severity} {loc} {iss.check} {iss.msg}"]
        if idx < snippets and iss.line:
            snip = read_line(iss.path, iss.line)
            if snip:
                entry.append(f"  {iss.line}| {snip}")
        cand = lines + entry
        if (len(cand) + footer_reserve > budget_lines
                or estimate_tokens("\n".join(cand)) > budget_tokens - 15):
            if len(entry) == 2:
                cand = lines + entry[:1]
                if (len(cand) + footer_reserve <= budget_lines
                        and estimate_tokens("\n".join(cand)) <= budget_tokens - 15):
                    lines = cand
                    shown += 1
                    continue
            break
        lines = cand
        shown += 1
    rest = len(ordered) - shown
    if rest:
        lines.append(f"+{rest} more -> .harness/last.json")
    return "\n".join(lines), 1


def now_ms() -> float:
    """單調時鐘毫秒。"""
    return time.perf_counter() * 1000.0
