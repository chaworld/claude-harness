"""hx prove:證明測試真的測得到這次修改(改前要失敗、改後要通過)。

做法:在 HEAD 開暫時的 worktree 跑同一個指令。
1. 舊版疊上改過的測試檔與所有新檔案,必須失敗。疊新檔案是因為 HEAD 裡沒有它們,
   少了檔案當然會失敗,證明不了什麼。如果因此通過,而且這次也改了測試檔,就只疊測試檔再跑
   一次,失敗才算成立,並註明只證明新檔案存在。沒改測試檔時分不出新檔案是測試還是修正,不算成立。
2. 舊版疊上全部修改,必須通過。兩邊環境相同,唯一差別是這次的修改,所以缺套件、缺指令、
   缺 node_modules 這類失敗會兩邊都出現,不會被當成證據。
不解析指令與錯誤訊息的寫法,因為寫法列不完。
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import gate
from core import REPO_ROOT

TEST_FILE = re.compile(
    r"(?i)(^|/)(tests?|__tests__|spec|testdata|fixtures)/|(^|/)(test[_-][^/]*|conftest\.py)$"
    r"|[._-](test|tests|spec)\.\w+$")
NO_TESTS = re.compile(r"(?i)no tests ran|no tests? (?:found|collected)")


def _git(*args: str) -> str:
    p = subprocess.run(["git", "-C", str(REPO_ROOT), "-c", "core.quotepath=false",
                        "-c", "core.longpaths=true", *args],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if p.returncode != 0:
        raise RuntimeError(f"git {args[0]}: {p.stderr.strip()[:200]}")
    return p.stdout


def changed_files() -> tuple[list[str], list[str], list[str]]:
    """相對 HEAD 改過的檔案,分成(測試檔, 其他新檔案, 其他改過或刪除的檔案)。"""
    changed = set(_git("diff", "--name-only", "--no-renames", "-z", "HEAD").split("\0"))
    new = set(_git("diff", "--name-only", "--diff-filter=A", "--no-renames", "-z",
                   "HEAD").split("\0"))
    new |= set(_git("ls-files", "-o", "--exclude-standard", "-z").split("\0"))
    files = sorted((changed | new) - {""})
    tests = [f for f in files if TEST_FILE.search(f)]
    rest = [f for f in files if f not in tests]
    return tests, [f for f in rest if f in new], [f for f in rest if f not in new]


def _decode(data: bytes) -> str:
    """先當 UTF-8 解;不行就用 cp950(PowerShell 在繁中 Windows 的預設輸出)。"""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp950", "replace")


def _kill_tree(p: subprocess.Popen) -> None:
    """結束自己啟動的行程與它的子孫;只砍直接子行程的話,孫行程會繼續占著暫存目錄。"""
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)
    p.kill()
    p.wait()


def _run(argv: list[str], cwd: Path, timeout: int) -> tuple[int, str]:
    env = dict(os.environ, NO_COLOR="1", PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    # 輸出寫檔而不是接管線:管線要等所有孫行程都關閉才讀得完,逾時會失效
    with tempfile.TemporaryFile() as out:
        try:
            p = subprocess.Popen(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=out,
                                 stderr=subprocess.STDOUT, env=env)
        except OSError as exc:
            return 127, f"cannot start: {exc}"
        note = ""
        try:
            code = p.wait(timeout)
        except subprocess.TimeoutExpired:
            _kill_tree(p)
            code, note = 124, f"\nTIMEOUT after {timeout}s"
        out.seek(0)
        return code, _decode(out.read()) + note


def _retarget(arg: str, tree: Path) -> str:
    """指令參數裡指向 repo 的絕對路徑改指到暫時的 worktree。"""
    for root in {str(REPO_ROOT), REPO_ROOT.as_posix()}:
        arg = re.sub(re.escape(root) + r"(?=[\\/]|$)", lambda _: str(tree), arg, flags=re.I)
    return arg


def _run_on_head(argv: list[str], overlay: list[str], timeout: int) -> tuple[int, str]:
    """在 HEAD 的乾淨副本疊上 overlay 這些檔案後跑指令;輸出裡的副本路徑改成相對路徑。"""
    base = Path(tempfile.mkdtemp(prefix="hx-prove-"))
    tree = base / "head"
    try:
        _git("worktree", "add", "--detach", "-q", str(tree), "HEAD")
        for name in overlay:
            src, dst = REPO_ROOT / name, tree / name
            if src.is_file():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, dst)
            elif dst.is_file():
                dst.unlink()
        code, out = _run([_retarget(a, tree) for a in argv], tree, timeout)
    finally:
        subprocess.run(["git", "-C", str(REPO_ROOT), "worktree", "remove", "--force", str(tree)],
                       capture_output=True)
        shutil.rmtree(base, ignore_errors=True)
    for prefix in (str(tree), tree.as_posix()):
        out = out.replace(prefix + "\\", "").replace(prefix + "/", "")
    return code, out


def prove(argv: list[str], timeout: int, host_roots: list[str]) -> tuple[int, list[str]]:
    """執行證明。

    Args:
        argv: 測試指令。
        timeout: 每一次執行的逾時秒數。
        host_roots: 壓縮輸出時要轉成相對路徑的主機根目錄。

    Returns:
        (結束碼, 要印的行)。0 = 證明成立;1 = 不成立。
    """
    tests, new, modified = changed_files()
    if not new and not modified:
        return 1, ["FAIL prove: 相對 HEAD 沒有改到測試以外的檔案,沒有東西可以證明"
                   "(已經 commit 的話,先用 git stash 或在 commit 前跑)"]
    old_rc, old_out = _run_on_head(argv, tests + new, timeout)
    note = []
    if old_rc == 0 and tests and new:
        # 新檔案放進舊版就通過:有測試檔時,可能是替新模組寫測試,看少了新檔案會不會失敗
        old_rc, old_out = _run_on_head(argv, tests, timeout)
        note = ["  注意:舊版只是少了這次的新檔案,這只證明新檔案存在,不證明對既有檔案的修改"]
    if old_rc == 0:
        why = "改之前的程式也會通過,這個測試證明不了你的修改"
        if new and not tests:
            why = ("舊版加上新檔案就通過,分不出新檔案是測試還是修正,證明不了你的修改"
                   "(新檔案是修正的話,補一個測試檔再跑)")
        return 1, [f"FAIL prove: {why}",
                   f"  疊上去的檔案:{', '.join((tests + new)[:5]) or '無'}"]
    none = NO_TESTS.search(old_out)
    if none:
        return 1, [f"FAIL prove: 改之前的版本沒有跑到任何測試({none.group(0)}),不能當證據"]
    new_rc, new_out = _run_on_head(argv, tests + new + modified, timeout)
    if new_rc != 0:
        if _run(argv, REPO_ROOT, timeout)[0] == 0:
            why = "FAIL prove: 只有在工作目錄才會通過,乾淨副本缺少沒進 git 的檔案或套件,無法證明"
        else:
            why = f"FAIL prove: 改之後仍然失敗 rc={new_rc}"
        return 1, [why, *gate.compress(new_out, host_roots, 10)]
    return 0, [f"OK prove: 改前失敗 rc={old_rc}、改後通過;改前的失敗訊息(請確認就是要修的問題):",
               *gate.compress(old_out, host_roots, 4), *note]
