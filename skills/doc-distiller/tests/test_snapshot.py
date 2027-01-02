"""snapshot.py 的 CLI 黑箱測試。

涵蓋範圍：take 產生的快照 JSON 結構與雜湊值、目錄不存在時 exit 2；diff 在內容相同、
有新增／刪除／修改、--allow 全部或部分涵蓋變更時的輸出與 exit code，以及快照格式
錯誤時 exit 2。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from pathlib import Path

import pytest

from conftest import CliResult


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    """建立一個小型目錄樹：a.txt 的內容是 alpha，sub/b.txt 的內容是 beta。

    Args:
        tmp_path: pytest 提供的本測試暫存目錄。

    Returns:
        目錄樹的根目錄 ``<tmp_path>/tree``。
    """
    root = tmp_path / "tree"
    (root / "sub").mkdir(parents=True)
    (root / "a.txt").write_text("alpha", encoding="utf-8")
    (root / "sub" / "b.txt").write_text("beta", encoding="utf-8")
    return root


def take(run_cli: Callable[..., CliResult], root: Path, out: Path) -> None:
    """對目錄執行 ``snapshot take`` 寫出快照檔，並要求必須成功。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        root: 要拍快照的目錄。
        out: 快照 JSON 的輸出路徑。

    Raises:
        AssertionError: snapshot take 沒有以 exit 0 結束時。
    """
    assert run_cli("snapshot", "take", str(root), str(out)).code == 0


def test_take_json_structure(run_cli: Callable[..., CliResult], tree: Path, tmp_path: Path) -> None:
    """take 成功時輸出 ``OK files=2 out=<路徑>``，快照 JSON 只有 root 與 files 兩個欄位。

    root 是目錄的絕對路徑；files 以正斜線相對路徑為鍵，值與測試自己用 hashlib 算出的
    sha256 相同。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        tree: 含 a.txt 與 sub/b.txt 的測試目錄。
        tmp_path: pytest 提供的暫存目錄，存放快照檔 snap.json。
    """
    out = tmp_path / "snap.json"
    result = run_cli("snapshot", "take", str(tree), str(out))
    assert result.code == 0
    assert result.lines == [f"OK files=2 out={out}"]
    data = json.loads(out.read_text(encoding="utf-8"))
    assert sorted(data) == ["files", "root"]
    assert data["root"] == str(tree.resolve())
    assert data["files"] == {
        "a.txt": hashlib.sha256(b"alpha").hexdigest(),
        "sub/b.txt": hashlib.sha256(b"beta").hexdigest(),
    }


def test_take_missing_dir_exits_2(run_cli: Callable[..., CliResult], tmp_path: Path) -> None:
    """要拍快照的目錄不存在時，snapshot take 以 exit 2 結束。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        tmp_path: pytest 提供的暫存目錄，用來組出不存在的目錄 none。
    """
    assert run_cli("snapshot", "take", str(tmp_path / "none"), str(tmp_path / "o.json")).code == 2


def test_diff_identical_exits_0(
    run_cli: Callable[..., CliResult],
    tree: Path,
    tmp_path: Path,
) -> None:
    """同一個目錄在沒有任何變動下拍兩次快照，diff 沒有輸出且 exit 0。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        tree: 含 a.txt 與 sub/b.txt 的測試目錄。
        tmp_path: pytest 提供的暫存目錄，存放兩份快照檔。
    """
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    take(run_cli, tree, a)
    take(run_cli, tree, b)
    result = run_cli("snapshot", "diff", str(a), str(b))
    assert result.code == 0
    assert result.lines == []


def test_diff_added_removed_changed(
    run_cli: Callable[..., CliResult],
    tree: Path,
    tmp_path: Path,
) -> None:
    """修改 a.txt、刪除 sub/b.txt、新增 new.txt 後比對，三種變更都要列出且 exit 1。

    輸出依路徑排序：``CHANGED a.txt``、``ADDED new.txt``、``REMOVED sub/b.txt``。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        tree: 含 a.txt 與 sub/b.txt 的測試目錄。
        tmp_path: pytest 提供的暫存目錄，存放兩份快照檔。
    """
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    take(run_cli, tree, a)
    (tree / "a.txt").write_text("alpha2", encoding="utf-8")
    (tree / "sub" / "b.txt").unlink()
    (tree / "new.txt").write_text("n", encoding="utf-8")
    take(run_cli, tree, b)
    result = run_cli("snapshot", "diff", str(a), str(b))
    assert result.code == 1
    assert result.lines == ["CHANGED a.txt", "ADDED new.txt", "REMOVED sub/b.txt"]


def test_diff_allow_marks_allowed_and_exits_0(
    run_cli: Callable[..., CliResult],
    tree: Path,
    tmp_path: Path,
) -> None:
    """所有變更都被 --allow 的 glob（a.txt、sub/*）涵蓋時，輸出加上 ALLOWED- 前綴且 exit 0。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        tree: 含 a.txt 與 sub/b.txt 的測試目錄。
        tmp_path: pytest 提供的暫存目錄，存放兩份快照檔。
    """
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    take(run_cli, tree, a)
    (tree / "a.txt").write_text("alpha2", encoding="utf-8")
    (tree / "sub" / "b.txt").unlink()
    take(run_cli, tree, b)
    result = run_cli("snapshot", "diff", str(a), str(b), "--allow", "a.txt", "sub/*")
    assert result.code == 0
    assert result.lines == ["ALLOWED-CHANGED a.txt", "ALLOWED-REMOVED sub/b.txt"]


def test_diff_partial_allow_still_exits_1(
    run_cli: Callable[..., CliResult],
    tree: Path,
    tmp_path: Path,
) -> None:
    """--allow 只涵蓋 a.txt 時，新增的 c.txt 仍是未允許的變更，所以 exit 1。

    輸出依序是 ``ALLOWED-CHANGED a.txt`` 與 ``ADDED c.txt``。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        tree: 含 a.txt 與 sub/b.txt 的測試目錄。
        tmp_path: pytest 提供的暫存目錄，存放兩份快照檔。
    """
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    take(run_cli, tree, a)
    (tree / "a.txt").write_text("alpha2", encoding="utf-8")
    (tree / "c.txt").write_text("c", encoding="utf-8")
    take(run_cli, tree, b)
    result = run_cli("snapshot", "diff", str(a), str(b), "--allow", "a.txt")
    assert result.code == 1
    assert result.lines == ["ALLOWED-CHANGED a.txt", "ADDED c.txt"]


def test_diff_bad_snapshot_exits_2(
    run_cli: Callable[..., CliResult],
    tree: Path,
    tmp_path: Path,
) -> None:
    """其中一份快照是 JSON 陣列、而不是含 files 的物件時，diff 以 exit 2 結束。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        tree: 含 a.txt 與 sub/b.txt 的測試目錄。
        tmp_path: pytest 提供的暫存目錄，存放正常與格式錯誤的快照檔。
    """
    a = tmp_path / "a.json"
    take(run_cli, tree, a)
    bad = tmp_path / "bad.json"
    bad.write_text("[]", encoding="utf-8")
    assert run_cli("snapshot", "diff", str(a), str(bad)).code == 2
