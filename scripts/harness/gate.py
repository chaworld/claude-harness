"""輸出閘道(Output Gate):把任何指令的 stdout/stderr 清洗成 ``path:line`` 關鍵幀。

處理順序:剝 ANSI → 主機路徑轉 repo 相對路徑 → 依格式抽取
(Python traceback、pytest 失敗、PowerShell 錯誤位置、通用 FAIL/ERROR 行)→ 去重 → 截斷。
"""

from __future__ import annotations

import re

from core import ANSI_RE, REPO_ROOT

PY_FRAME = re.compile(r'^\s*File "([^"]+)", line (\d+), in (\S+)')
PY_EXC = re.compile(
    r"^([A-Za-z_][\w.]*(?:Error|Exception|Exit|Interrupt|Warning|Failure)"
    r"|AssertionError|KeyError|StopIteration)(?::\s*(.*))?$"
)
PYTEST_FAILED = re.compile(r"^(FAILED|ERROR) (\S+?)(?:::(\S+))?(?: - (.*))?$")
PYTEST_LOC = re.compile(r"^(\S+\.py):(\d+): (\w+)")
PS_AT = re.compile(
    r"(?:At |於 )?([A-Za-z]:[\\/][^:]+?\.ps1|/[^:]+?\.ps1|[\w./\\-]+\.ps1)"
    r":(\d+)(?: (?:char|字元):\d+)?"
)
GENERIC = re.compile(
    r"(?i)\b(fail(?:ed|ure)?|error|exception|traceback|assert|panic|fatal)\b"
    r"|不通過|失敗|錯誤|✗|❌"
)
NOISE = re.compile(
    r"(?i)(site-packages|dist-packages|\\lib\\|/lib/python3|<frozen |_pytest[\\/]|pluggy[\\/]"
    r"|^\s*\^+\s*$|^\s*~+\s*$|^=+\s*$|^-+\s*$)"
)
PASS_LINE = re.compile(r"(?i)^\s*(\[?pass(ed)?\]?|ok|✓|通過)\b")


def normalize_paths(text: str, host_roots: list[str]) -> str:
    """把主機根目錄與容器根目錄的絕對路徑都改成 repo 相對路徑。"""
    roots = [r for r in host_roots] + [str(REPO_ROOT), REPO_ROOT.as_posix()]
    for r in sorted(set(roots), key=len, reverse=True):
        for variant in {r, r.replace("\\", "/"), r.replace("/", "\\")}:
            text = re.sub(
                re.escape(variant.rstrip("\\/")) + r"[\\/]", "", text, flags=re.IGNORECASE
            )
    return text


def _inside_repo(path: str) -> bool:
    p = path.replace("\\", "/")
    return not re.match(r"^(?:[A-Za-z]:/|/)", p) and "site-packages" not in p and "<" not in p


def compress(raw: str, host_roots: list[str], max_lines: int = 12) -> list[str]:
    """把一段原始輸出壓成最多 ``max_lines`` 行的關鍵訊息。

    Args:
        raw: 原始 stdout+stderr。
        host_roots: 要轉成相對路徑的主機根目錄。
        max_lines: 輸出上限。

    Returns:
        關鍵行清單(已去重)。
    """
    text = ANSI_RE.sub("", raw)
    text = normalize_paths(text, host_roots)
    lines = [ln.rstrip() for ln in text.splitlines()]
    out: list[str] = []

    # 1) Python traceback:每段只留專案內最後 2 幀 + 例外行
    i = 0
    while i < len(lines):
        if lines[i].startswith("Traceback (most recent call last)"):
            frames: list[str] = []
            j = i + 1
            while j < len(lines) and (lines[j].startswith(" ") or not lines[j].strip()):
                m = PY_FRAME.match(lines[j])
                if m and _inside_repo(m.group(1)):
                    src = lines[j + 1].strip() if j + 1 < len(lines) else ""
                    frames.append(
                        f"{m.group(1).replace(chr(92), '/')}:{m.group(2)} in {m.group(3)}"
                        + (
                            f" | {src[:70]}"
                            if src and not PY_FRAME.match(lines[j + 1])
                            else ""
                        )
                    )
                j += 1
            exc = lines[j].strip() if j < len(lines) else ""
            out.extend(frames[-2:])
            if exc:
                out.append(exc[:160])
            i = j + 1
            continue
        i += 1

    # 2) pytest:失敗位置 + E 行(每個測試最多 2 行 E)
    cur_e = 0
    for ln in lines:
        m = PYTEST_LOC.match(ln.strip())
        if m and _inside_repo(m.group(1)):
            out.append(f"{m.group(1).replace(chr(92), '/')}:{m.group(2)} {m.group(3)}")
            cur_e = 0
            continue
        if ln.startswith("E ") and cur_e < 2:
            out.append("  " + ln[1:].strip()[:150])
            cur_e += 1
            continue
        fm = PYTEST_FAILED.match(ln.strip())
        if fm:
            out.append(
                f"{fm.group(1)} {fm.group(2)}::{fm.group(3) or ''} "
                f"{(fm.group(4) or '')[:100]}".rstrip()
            )

    # 3) PowerShell 位置 + 前一行訊息
    for k, ln in enumerate(lines):
        m = PS_AT.search(ln)
        if m and ("At " in ln or "於 " in ln or ln.strip().startswith(m.group(1))):
            msg = next((lines[x].strip() for x in range(k + 1, min(k + 6, len(lines)))
                        if lines[x].strip().startswith(("|", "+")) is False and lines[x].strip()
                        and not PS_AT.search(lines[x])), "")
            out.append(f"{m.group(1).replace(chr(92), '/')}:{m.group(2)} {msg[:110]}".rstrip())

    # 4) 通用失敗行(前三類都沒抓到東西時)
    if not out:
        for ln in lines:
            s = ln.strip()
            if s and GENERIC.search(s) and not NOISE.search(s) and not PASS_LINE.match(s):
                out.append(s[:160])

    # 5) 都沒有 → 尾巴 3 行
    if not out:
        tail = [ln.strip() for ln in lines if ln.strip() and not NOISE.search(ln)]
        out = [t[:160] for t in tail[-3:]]

    # 去重(保序)+ 重複計數
    seen: dict[str, int] = {}
    order: list[str] = []
    for o in out:
        k = _dkey(o)
        if k in seen:
            seen[k] += 1
        else:
            seen[k] = 1
            order.append(o)
    res = []
    for o in order:
        k = _dkey(o)
        res.append(o + (f" (x{seen[k]})" if seen[k] > 1 else ""))
    return res[:max_lines]


_LOC_PREFIX = re.compile(r"^\s*[\w./\\-]+\.\w+:\d+")


def _dkey(line: str) -> str:
    """去重鍵:有 path:line 前綴的保留位置、只正規化後段;沒有位置的整行數字都正規化(參數化測試的 n=0..29 合併)。"""
    m = _LOC_PREFIX.match(line)
    head, tail = (m.group(0), line[m.end():]) if m else ("", line)
    return head + re.sub(r"\d+", "#", tail)


def locate(line: str) -> tuple[str, int] | None:
    """從一行壓縮輸出抽出第一個 repo 相對的 (path, line);沒有就回傳 None。

    行首優先;行中出現的(例如「stale-ref harness/x.md:60 ...」)也算,但絕對路徑與 0 行號不算。
    """
    for m in re.finditer(
        r"(?<![\w/\\.-])([\w.-]+(?:[/\\][\w.-]+)*"
        r"\.(?:py|ps1|psm1|json|md|ts|tsx|js|toml|ya?ml)):(\d+)",
        line,
    ):
        path, ln = m.group(1).replace("\\", "/"), int(m.group(2))
        if ln <= 0 or VENDOR.search(path) or path.startswith(".."):
            continue
        if 0 < ln <= _line_count(path):  # 檔案必須存在於 repo 內,且行號不超出檔尾
            return path, ln
    return None


VENDOR = re.compile(r"(^|/)(node_modules|site-packages|dist-packages|\.venv|venv|vendor)/")
_LINES: dict[str, int] = {}


def _line_count(path: str) -> int:
    """repo 內檔案的行數;不存在回傳 0(同一行程記憶)。"""
    if path not in _LINES:
        try:
            with open(REPO_ROOT / path, "rb") as fh:
                _LINES[path] = fh.read().count(b"\n") + 1
        except OSError:
            _LINES[path] = 0
    return _LINES[path]
