"""hx prove 測試:在假 repo 實際跑「改前失敗、改後通過」的證明。"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

import pytest
from test_hx import _hx, _make_repo

import prove

BUGGY = "def add(a, b):\n    return a - b\n"
FIXED = "def add(a, b):\n    return a + b\n"
TEST = ("import sys, pathlib\n"
        "sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))\n"
        "import calc\n{body}\n")
CMD = ("prove", "--", sys.executable, "tests/test_calc.py")


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                          cwd=repo, capture_output=True, text=True, check=True).stdout


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    """有一支算錯的 calc.py、而且已經 commit 的假 repo。"""
    root = _make_repo(tmp_path)
    (root / "tests").mkdir(exist_ok=True)
    (root / "calc.py").write_text(BUGGY, encoding="utf-8")
    if not (root / ".git").exists():
        _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "base")
    return root


def _write_test(repo: Path, body: str) -> None:
    (repo / "tests/test_calc.py").write_text(TEST.format(body=body), encoding="utf-8")


def test_real_fix_is_proved_with_untracked_test(repo: Path) -> None:
    _write_test(repo, "assert calc.add(1, 2) == 3, 'sum'")
    (repo / "calc.py").write_text(FIXED, encoding="utf-8")
    before = _git(repo, "status", "--porcelain")
    p = _hx(repo, *CMD)
    assert p.returncode == 0, p.stdout + p.stderr
    assert p.stdout.startswith("OK prove") and "sum" in p.stdout
    assert _git(repo, "status", "--porcelain") == before
    assert len(_git(repo, "worktree", "list").strip().splitlines()) == 1


def test_test_that_passes_on_old_code_is_rejected(repo: Path) -> None:
    _write_test(repo, "assert calc.add(0, 0) == 0")
    (repo / "calc.py").write_text(FIXED, encoding="utf-8")
    p = _hx(repo, *CMD)
    assert p.returncode == 1 and "證明不了" in p.stdout, p.stdout + p.stderr


def test_fix_that_still_fails_is_rejected(repo: Path) -> None:
    _write_test(repo, "assert calc.add(1, 2) == 4")
    (repo / "calc.py").write_text(FIXED, encoding="utf-8")
    p = _hx(repo, *CMD)
    assert p.returncode == 1 and "改之後仍然失敗" in p.stdout, p.stdout + p.stderr


@pytest.mark.parametrize("body", [
    "import no_such_package_xyz",
    "sys.exit('python.exe: No module named somepkg')",
    "sys.exit('無法辨識 nocmd 字詞是否為 Cmdlet 的名稱')",
])
def test_failure_in_both_versions_is_not_evidence(repo: Path, body: str) -> None:
    _write_test(repo, body)
    (repo / "calc.py").write_text(FIXED, encoding="utf-8")
    p = _hx(repo, *CMD)
    assert p.returncode == 1 and "改之後仍然失敗" in p.stdout, p.stdout + p.stderr


def test_missing_command_is_not_evidence(repo: Path) -> None:
    (repo / "calc.py").write_text(FIXED, encoding="utf-8")
    p = _hx(repo, "prove", "--", "no_such_command_xyz")
    assert p.returncode == 1 and "cannot start" in p.stdout, p.stdout + p.stderr


def test_ignored_file_missing_from_clean_copy_is_not_evidence(repo: Path) -> None:
    """忽略檔(node_modules、.venv 這類)只在工作目錄有,舊版因此失敗時不能算證據。"""
    (repo / ".gitignore").write_text("deps/\n", encoding="utf-8")
    _git(repo, "add", ".gitignore")
    _git(repo, "commit", "-qm", "ignore")
    (repo / "deps").mkdir()
    _write_test(repo, "sys.exit(0 if pathlib.Path('deps').is_dir() else '不是內部或外部命令')")
    (repo / "calc.py").write_text(FIXED, encoding="utf-8")
    p = _hx(repo, *CMD)
    assert p.returncode == 1 and "沒進 git" in p.stdout, p.stdout + p.stderr


@pytest.mark.parametrize("command", [
    ["hooks/../verify_add.py"], ["-mverify_add"], ["-c", "import verify_add"],
])
def test_new_script_is_judged_by_running_it_on_old_code(repo: Path, command: list[str]) -> None:
    """檔名看不出是測試的新腳本,不管用什麼寫法呼叫,都不能因為舊版少了它就算證據。"""
    (repo / "calc.py").write_text(FIXED, encoding="utf-8")
    script = repo / "verify_add.py"
    for body, code in (("assert calc.add(0, 0) == 0", 1), ("assert calc.add(1, 2) == 3, 'sum'", 0)):
        script.write_text("import calc\n" + body, encoding="utf-8")
        p = _hx(repo, "prove", "--", sys.executable, *command)
        assert p.returncode == code, p.stdout + p.stderr
        assert ("證明不了" if code else "sum") in p.stdout and "只證明新檔案" not in p.stdout


@pytest.mark.parametrize("body", [
    "import extra\nassert extra.OK",
    "from pkg import extra",
    "assert pathlib.Path('extra.py').exists(), 'Cannot find module extra'",
])
def test_new_module_with_its_test_is_weak_evidence(repo: Path, body: str) -> None:
    """替新模組寫的測試算通過,但要註明;同時改了不相干的檔也一樣。"""
    (repo / "tests/test_extra.py").write_text(TEST.format(body=body), encoding="utf-8")
    (repo / "extra.py").write_text("OK = True\n", encoding="utf-8")
    (repo / "pkg").mkdir()
    (repo / "pkg/extra.py").write_text("", encoding="utf-8")
    (repo / "hooks/util.py").write_text("X = 1\n", encoding="utf-8")
    p = _hx(repo, "prove", "--", sys.executable, "tests/test_extra.py")
    assert p.returncode == 0 and "只證明新檔案存在" in p.stdout, p.stdout + p.stderr


def test_fix_made_only_of_new_files_needs_a_test_file(repo: Path) -> None:
    """只靠新增檔案修好時,要講清楚為什麼不算;照訊息補測試檔後就成立。"""
    (repo / "extra.py").write_text("OK = True\n", encoding="utf-8")
    p = _hx(repo, "prove", "--", sys.executable, "-c", "import extra")
    assert p.returncode == 1 and "分不出新檔案是測試還是修正" in p.stdout, p.stdout + p.stderr
    assert "改之前的程式也會通過" not in p.stdout
    (repo / "tests/test_extra.py").write_text(TEST.format(body="import extra"), encoding="utf-8")
    p = _hx(repo, "prove", "--", sys.executable, "tests/test_extra.py")
    assert p.returncode == 0 and "只證明新檔案存在" in p.stdout, p.stdout + p.stderr


def test_renamed_file_counts_as_new_and_deleted(repo: Path) -> None:
    _git(repo, "mv", "calc.py", "calc2.py")
    (repo / "tests/test_calc.py").write_text(
        "import pathlib\nassert not pathlib.Path('calc.py').exists(), 'old name'", encoding="utf-8")
    p = _hx(repo, *CMD)
    assert p.returncode == 0 and "old name" in p.stdout, p.stdout + p.stderr


def test_staged_change_and_unicode_file_name(repo: Path) -> None:
    """只在暫存區的修改、檔名有中文和空白,都要疊得到。"""
    (repo / "資料 夾").mkdir()
    (repo / "資料 夾/數值 表.txt").write_text("3", encoding="utf-8")
    _write_test(repo, "f = pathlib.Path('資料 夾/數值 表.txt')\nassert f.exists(), 'no table'")
    _git(repo, "add", "-A")
    before = _git(repo, "status", "--porcelain")
    p = _hx(repo, *CMD)
    assert p.returncode == 0 and "no table" in p.stdout, p.stdout + p.stderr
    assert _git(repo, "status", "--porcelain") == before


def test_no_tests_collected_is_not_evidence(repo: Path) -> None:
    _write_test(repo, "sys.exit(calc.add(1, 2) != 3 and 'NO TESTS RAN')")
    (repo / "calc.py").write_text(FIXED, encoding="utf-8")
    p = _hx(repo, *CMD)
    assert p.returncode == 1 and "沒有跑到任何測試" in p.stdout, p.stdout + p.stderr


def test_deleted_file_is_part_of_the_change(repo: Path) -> None:
    _write_test(repo, "assert not pathlib.Path('hooks/user.py').exists(), 'still here'")
    (repo / "hooks/user.py").unlink()
    p = _hx(repo, *CMD)
    assert p.returncode == 0 and "still here" in p.stdout, p.stdout + p.stderr


def test_timeout_also_ends_grandchildren(tmp_path: Path) -> None:
    log = tmp_path / "ticks"
    child = ("import time\nfor _ in range(150):\n"
             f"    open({str(log)!r}, 'a').write('x'); time.sleep(0.1)")
    parent = f"import subprocess, sys; subprocess.run([sys.executable, '-c', {child!r}])"
    code, out = prove._run([sys.executable, "-c", parent], tmp_path, 5)
    assert code == 124 and "TIMEOUT" in out
    size = log.stat().st_size
    time.sleep(1.5)
    assert log.stat().st_size == size


def test_new_module_missing_in_head_counts_as_evidence(repo: Path) -> None:
    _write_test(repo, "import extra\nassert extra.OK")
    (repo / "extra.py").write_text("OK = True\n", encoding="utf-8")
    assert _hx(repo, *CMD).returncode == 0


def test_cp950_output_is_readable(repo: Path) -> None:
    _write_test(repo, "sys.stdout.buffer.write('失敗原因'.encode('cp950'))\n"
                      "sys.exit(calc.add(1, 2) != 3)")
    (repo / "calc.py").write_text(FIXED, encoding="utf-8")
    p = _hx(repo, *CMD)
    assert p.returncode == 0 and "失敗原因" in p.stdout, p.stdout + p.stderr


def test_nothing_but_tests_changed(repo: Path) -> None:
    _write_test(repo, "assert calc.add(1, 2) == 3")
    p = _hx(repo, *CMD)
    assert p.returncode == 1 and "沒有改到測試以外" in p.stdout, p.stdout + p.stderr


def test_absolute_path_in_command_points_to_old_version(repo: Path) -> None:
    _write_test(repo, "assert calc.add(0, 0) == 0")
    (repo / "calc.py").write_text(FIXED, encoding="utf-8")
    cmd = ("prove", "--", sys.executable, str(repo / "tests/test_calc.py"))
    p = _hx(repo, *cmd)
    assert "證明不了" in p.stdout, p.stdout + p.stderr
    _write_test(repo, "assert calc.add(1, 2) == 3")
    assert _hx(repo, *cmd).returncode == 0
