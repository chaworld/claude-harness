"""harness 程式碼缺陷量測與棘輪檢查(只用標準庫)。

設計文件:docs\\designs\\2026-12-12-harness-defect-10x.md 的「quality_metrics.py 規格」。

用法:
    python -X utf8 quality_metrics.py                     # 印各類數量
    python -X utf8 quality_metrics.py --check             # 任一類超過基準就回 1
    python -X utf8 quality_metrics.py --update-baseline   # 每類都沒變多才寫入基準
    python -X utf8 quality_metrics.py --json out.json     # 另存逐檔明細

回傳碼:0 通過;1 超過基準或拒寫基準;2 基準檔不存在或格式錯誤。
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from pathlib import Path

DEFAULT_ROOT: Path = Path(__file__).resolve().parent.parent
DEFAULT_BASELINE_NAME: str = "quality-baseline.json"
MAX_LINE: int = 100
SCOPES: tuple[str, ...] = ("hooks", "scripts")
SKIP_PARTS: frozenset[str] = frozenset({"__pycache__", ".trash", "fixtures", "node_modules"})
CATEGORIES: tuple[str, ...] = (
    "A1_syntax",
    "A2_bare_except",
    "A3_except_pass",
    "A4_unused_import",
    "A5_mutable_default",
    "B1_annotation",
    "B2_docstring",
    "B3_line_length",
    "B4_todo",
)
# 標記字拆開組合,避免這一行被自己量到
TODO_MARKS: tuple[str, ...] = ("TO" + "DO", "FIX" + "ME", "X" + "XX")
TODO_RX: re.Pattern[str] = re.compile(r"#.*\b(" + "|".join(TODO_MARKS) + r")\b")
# except 那行寫了「# noqa: ... -- 原因」才算交代過為什麼吞例外;`--` 後面要有字
REASON_RX: re.Pattern[str] = re.compile(r"#\s*noqa:[^\n]*--\s*\S")

Findings = dict[str, list[str]]


def py_files(root: Path) -> list[Path]:
    """列出量測範圍內的 .py 檔。

    Args:
        root: harness 根目錄。

    Returns:
        依路徑排序的檔案清單。
    """
    found: list[Path] = []
    for scope in SCOPES:
        base = root / scope
        if not base.is_dir():
            continue
        for path in base.rglob("*.py"):
            if not SKIP_PARTS.intersection(path.relative_to(root).parts):
                found.append(path)
    return sorted(found)


def _is_test_file(path: Path) -> bool:
    """測試檔的函式名稱就是說明,B1、B2 不算。"""
    return "tests" in path.parts or path.name.startswith("test")


def _unused_imports(tree: ast.Module, src: str) -> list[str]:
    """回傳模組層 import 了卻沒用到的名稱。

    名稱出現在字串裡(例如 __all__ 或動態取用)或該行有 noqa 時不算,避免誤報。
    """
    imported: dict[str, int] = {}
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module == "__future__":
            continue
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                imported[(alias.asname or alias.name).split(".")[0]] = node.lineno
    used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    lines = src.splitlines()
    return [
        f"{name}@{lineno}"
        for name, lineno in imported.items()
        if name not in used
        and "noqa" not in lines[lineno - 1]
        and f"'{name}'" not in src
        and f'"{name}"' not in src
    ]


def analyze_source(src: str, is_test: bool = False) -> Findings:
    """量一段原始碼的缺陷。

    Args:
        src: Python 原始碼。
        is_test: 是否為測試檔(測試檔不量 B1、B2)。

    Returns:
        {類別代碼: [位置描述]},只含有出現的類別。
    """
    found: Findings = {}

    def add(code: str, where: str) -> None:
        """記一筆缺陷。"""
        found.setdefault(code, []).append(where)

    lines = src.splitlines()
    for lineno, line in enumerate(lines, 1):
        if len(line) > MAX_LINE:
            add("B3_line_length", str(lineno))
        if TODO_RX.search(line):
            add("B4_todo", str(lineno))
    try:
        tree = ast.parse(src)
    except SyntaxError as exc:
        add("A1_syntax", str(exc.lineno))
        return found
    if not is_test and not ast.get_docstring(tree):
        add("B2_docstring", "module")
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler):
            if node.type is None:
                add("A2_bare_except", str(node.lineno))
            only_pass = len(node.body) == 1 and isinstance(node.body[0], ast.Pass)
            if only_pass and not REASON_RX.search(lines[node.lineno - 1]):
                add("A3_except_pass", str(node.lineno))
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for default in node.args.defaults + node.args.kw_defaults:
                if isinstance(default, (ast.List, ast.Dict, ast.Set)):
                    add("A5_mutable_default", f"{node.name}@{node.lineno}")
            if node.name.startswith("_") or is_test:
                continue
            args = [
                a for a in node.args.args + node.args.kwonlyargs if a.arg not in ("self", "cls")
            ]
            if node.returns is None or any(a.annotation is None for a in args):
                add("B1_annotation", f"{node.name}@{node.lineno}")
            if not ast.get_docstring(node):
                add("B2_docstring", f"{node.name}@{node.lineno}")
    for name in _unused_imports(tree, src):
        add("A4_unused_import", name)
    return found


def measure(root: Path) -> tuple[dict[str, int], dict[str, Findings]]:
    """量整個範圍。

    Args:
        root: harness 根目錄。

    Returns:
        (每類總數,九類齊全), (逐檔明細,只含有缺陷的檔)。
    """
    totals = dict.fromkeys(CATEGORIES, 0)
    per_file: dict[str, Findings] = {}
    for path in py_files(root):
        src = path.read_text(encoding="utf-8", errors="replace")
        res = analyze_source(src, _is_test_file(path.relative_to(root)))
        if res:
            per_file[str(path.relative_to(root))] = res
        for code, items in res.items():
            totals[code] += len(items)
    return totals, per_file


def load_baseline(path: Path) -> dict[str, int] | None:
    """讀基準檔;不存在或格式錯誤回 None(原因印到 stderr)。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        print(f"找不到基準檔:{path}", file=sys.stderr)
        return None
    except (OSError, ValueError) as exc:
        print(f"基準檔讀取失敗:{path}:{exc}", file=sys.stderr)
        return None
    if not isinstance(data, dict) or not all(isinstance(v, int) for v in data.values()):
        print(f"基準檔格式錯誤(要是「類別: 整數」):{path}", file=sys.stderr)
        return None
    return {code: data.get(code, 0) for code in CATEGORIES}


def report(totals: dict[str, int], baseline: dict[str, int] | None) -> None:
    """印每類數量與合計。"""
    for code in CATEGORIES:
        suffix = f" (基準 {baseline[code]})" if baseline is not None else ""
        print(f"{code}: {totals[code]}{suffix}")
    a = sum(v for k, v in totals.items() if k.startswith("A"))
    b = sum(v for k, v in totals.items() if k.startswith("B"))
    print(f"合計 {a + b};A 級 {a};B 級 {b}")


def exceeded(totals: dict[str, int], baseline: dict[str, int]) -> list[str]:
    """回傳超過基準的類別描述。"""
    return [f"{c} {totals[c]} > {baseline[c]}" for c in CATEGORIES if totals[c] > baseline[c]]


def main(argv: list[str] | None = None) -> int:
    """進入點。

    Args:
        argv: 命令列參數(測試用);None 表示讀 sys.argv。

    Returns:
        回傳碼,見模組說明。
    """
    parser = argparse.ArgumentParser(description="harness 程式碼缺陷量測")
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--baseline", type=Path, default=None)
    parser.add_argument("--json", type=Path, default=None)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--update-baseline", action="store_true")
    args = parser.parse_args(argv)
    baseline_path: Path = args.baseline or args.root / "scripts" / DEFAULT_BASELINE_NAME

    totals, per_file = measure(args.root)
    if args.json:
        payload = {"totals": totals, "per_file": per_file}
        args.json.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")

    if args.check:
        baseline = load_baseline(baseline_path)
        if baseline is None:
            return 2
        report(totals, baseline)
        over = exceeded(totals, baseline)
        for item in over:
            print(f"超過基準: {item}")
        return 1 if over else 0

    if args.update_baseline:
        if baseline_path.exists():
            old = load_baseline(baseline_path)
            if old is None:
                return 2
            over = exceeded(totals, old)
            if over:
                for item in over:
                    print(f"變多了,不寫入基準: {item}")
                return 1
        text = json.dumps(totals, ensure_ascii=False, indent=1) + "\n"
        baseline_path.write_text(text, encoding="utf-8", newline="\n")
        report(totals, None)
        print(f"已寫入基準:{baseline_path}")
        return 0

    report(totals, None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
