"""quality_metrics.py 的測試:九類缺陷各一正一反,以及 --check、--update-baseline 的回傳碼。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import quality_metrics as qm  # noqa: E402

DOC = '"""模組說明。"""\n'


def codes(src: str, is_test: bool = False) -> dict[str, int]:
    return {k: len(v) for k, v in qm.analyze_source(src, is_test).items()}


def test_a1_syntax() -> None:
    assert codes("def f(:\n").get("A1_syntax") == 1
    assert "A1_syntax" not in codes(DOC + "x = 1\n")


def test_a2_bare_except() -> None:
    assert codes(DOC + "try:\n    x = 1\nexcept:\n    x = 2\n").get("A2_bare_except") == 1
    assert "A2_bare_except" not in codes(DOC + "try:\n    x = 1\nexcept ValueError:\n    x = 2\n")


def test_a3_except_pass_without_reason() -> None:
    assert codes(DOC + "try:\n    x = 1\nexcept OSError:\n    pass\n").get("A3_except_pass") == 1


def test_a3_reason_exempts() -> None:
    src = DOC + "try:\n    x = 1\nexcept OSError:  # noqa: BLE001 -- 程序已消失\n    pass\n"
    assert "A3_except_pass" not in codes(src)


def test_a3_empty_reason_counts() -> None:
    src = DOC + "try:\n    x = 1\nexcept OSError:  # noqa: BLE001 --\n    pass\n"
    assert codes(src).get("A3_except_pass") == 1


def test_a3_non_pass_body_ok() -> None:
    assert "A3_except_pass" not in codes(DOC + "try:\n    x = 1\nexcept OSError:\n    x = 2\n")


def test_a4_unused_import() -> None:
    assert codes(DOC + "import os\n").get("A4_unused_import") == 1
    assert "A4_unused_import" not in codes(DOC + "import os\nprint(os.sep)\n")


def test_a5_mutable_default() -> None:
    src = DOC + 'def f(x: list = []) -> None:\n    """說明。"""\n'
    assert codes(src).get("A5_mutable_default") == 1
    src_ok = DOC + 'def f(x: list | None = None) -> None:\n    """說明。"""\n'
    assert "A5_mutable_default" not in codes(src_ok)


def test_b1_annotation() -> None:
    assert codes(DOC + 'def f(x):\n    """說明。"""\n').get("B1_annotation") == 1
    assert "B1_annotation" not in codes(DOC + 'def f(x: int) -> int:\n    """說明。"""\n')


def test_b1_b2_skip_private_and_tests() -> None:
    assert codes(DOC + "def _f(x):\n    return x\n") == {}
    assert codes("def f(x):\n    return x\n", is_test=True) == {}


def test_b2_docstring() -> None:
    assert codes("x = 1\n").get("B2_docstring") == 1
    assert codes(DOC + "def f() -> None:\n    return None\n").get("B2_docstring") == 1
    assert "B2_docstring" not in codes(DOC + 'def f() -> None:\n    """說明。"""\n')


def test_b3_line_length() -> None:
    assert codes(DOC + "x = '" + "a" * 100 + "'\n").get("B3_line_length") == 1
    assert "B3_line_length" not in codes(DOC + "x = '" + "a" * 90 + "'\n")


def test_b4_todo() -> None:
    assert codes(DOC + "x = 1  # " + qm.TODO_MARKS[0] + " 之後再改\n").get("B4_todo") == 1
    assert "B4_todo" not in codes(DOC + "x = 1  # 說明\n")


def _make_root(tmp_path: Path, src: str) -> Path:
    (tmp_path / "hooks").mkdir()
    (tmp_path / "scripts").mkdir()
    (tmp_path / "hooks" / "h.py").write_text(src, encoding="utf-8")
    return tmp_path


def _run(root: Path, *flags: str) -> int:
    return qm.main(["--root", str(root), *flags])


def test_check_missing_baseline_returns_2(tmp_path: Path) -> None:
    root = _make_root(tmp_path, DOC)
    assert _run(root, "--check") == 2


def test_check_bad_json_returns_2(tmp_path: Path) -> None:
    root = _make_root(tmp_path, DOC)
    (root / "scripts" / "quality-baseline.json").write_text("{bad", encoding="utf-8")
    assert _run(root, "--check") == 2


def test_check_pass_and_fail(tmp_path: Path) -> None:
    root = _make_root(tmp_path, DOC)
    assert _run(root, "--update-baseline") == 0
    assert _run(root, "--check") == 0
    (root / "hooks" / "h.py").write_text(DOC + "x = '" + "a" * 120 + "'\n", encoding="utf-8")
    assert _run(root, "--check") == 1


def test_missing_key_counts_as_zero(tmp_path: Path) -> None:
    root = _make_root(tmp_path, DOC + "import os\n")
    (root / "scripts" / "quality-baseline.json").write_text("{}", encoding="utf-8")
    assert _run(root, "--check") == 1


def test_update_baseline_refuses_increase(tmp_path: Path) -> None:
    root = _make_root(tmp_path, DOC)
    assert _run(root, "--update-baseline") == 0
    base = root / "scripts" / "quality-baseline.json"
    before = base.read_text(encoding="utf-8")
    (root / "hooks" / "h.py").write_text(DOC + "import os\n", encoding="utf-8")
    assert _run(root, "--update-baseline") == 1
    assert base.read_text(encoding="utf-8") == before


def test_update_baseline_lowers(tmp_path: Path) -> None:
    root = _make_root(tmp_path, DOC + "import os\n")
    assert _run(root, "--update-baseline") == 0
    (root / "hooks" / "h.py").write_text(DOC, encoding="utf-8")
    assert _run(root, "--update-baseline") == 0
    data = json.loads((root / "scripts" / "quality-baseline.json").read_text(encoding="utf-8"))
    assert data["A4_unused_import"] == 0 and set(data) == set(qm.CATEGORIES)
