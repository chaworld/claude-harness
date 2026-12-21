"""驗收條 18：品質——py_compile、型別提示與 docstring、無裸 except、無 TODO/FIXME、無偵錯用 print。"""
import ast
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

AGENTLOG_PATH = Path(__file__).resolve().parent.parent / "agentlog.py"
CHCP950_SCRIPT_PATH = Path(__file__).resolve().parent / "e2e_chcp950.ps1"
RUN_ALL_PATH = Path(__file__).resolve().parent / "run_all.py"

# 這幾個是刻意面向使用者/操作者的合法輸出管道（git 提醒、--dry-run 預覽、CLI 用法錯誤），
# 不是遺留的偵錯用 print。
_ALLOWED_PRINT_FUNCS = {"_print_git_reminder", "_print_dry_run_preview"}


class PyCompileTests(unittest.TestCase):
    def test_v18_py_compile_succeeds(self) -> None:
        # G4：bytecode 寫到暫存目錄，不在 hooks\agentlog 底下留 __pycache__。
        with tempfile.TemporaryDirectory() as tmp:
            cfile = Path(tmp) / "agentlog.pyc"
            code = (
                "import py_compile, sys; "
                "py_compile.compile(sys.argv[1], cfile=sys.argv[2], doraise=True)"
            )
            result = subprocess.run(
                [sys.executable, "-X", "utf8", "-c", code, str(AGENTLOG_PATH), str(cfile)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(cfile.exists())


class NoBytecodeTests(unittest.TestCase):
    """G4（2026-09-26 第 3 輪追加）：跑測試不得在 hooks\\agentlog 底下產生 __pycache__。"""

    def test_g4_run_all_disables_bytecode_for_itself_and_children(self) -> None:
        source = RUN_ALL_PATH.read_text(encoding="utf-8")
        self.assertIn("sys.dont_write_bytecode = True", source)
        self.assertRegex(source, r'env\["PYTHONDONTWRITEBYTECODE"\]\s*=\s*"1"')

    def test_g4_chcp950_script_disables_bytecode_for_its_child(self) -> None:
        source = CHCP950_SCRIPT_PATH.read_text(encoding="utf-8")
        self.assertRegex(source, r"EnvironmentVariables\['PYTHONDONTWRITEBYTECODE'\]\s*=\s*'1'")


class StaticQualityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.source = AGENTLOG_PATH.read_text(encoding="utf-8")
        self.tree = ast.parse(self.source, filename=str(AGENTLOG_PATH))

    def test_v18_no_todo_or_fixme_markers(self) -> None:
        for marker in ("TODO", "FIXME"):
            self.assertNotIn(marker, self.source, f"不該留下 {marker} 標記")

    def test_v18_no_bare_except(self) -> None:
        bad_lines = []
        for node in ast.walk(self.tree):
            if isinstance(node, ast.ExceptHandler) and node.type is None:
                bad_lines.append(node.lineno)
        self.assertEqual(bad_lines, [], f"發現裸 except，行號={bad_lines}")

    def test_v18_public_functions_have_docstrings(self) -> None:
        missing = []
        for node in self.tree.body:
            if isinstance(
                node, (ast.FunctionDef, ast.AsyncFunctionDef)
            ) and not node.name.startswith("_"):
                if ast.get_docstring(node) is None:
                    missing.append(node.name)
        self.assertEqual(missing, [], f"這些公開函式缺 docstring：{missing}")

    def test_v18_public_functions_have_full_type_hints(self) -> None:
        problems = []
        for node in self.tree.body:
            if isinstance(
                node, (ast.FunctionDef, ast.AsyncFunctionDef)
            ) and not node.name.startswith("_"):
                args = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
                for arg in args:
                    if arg.arg in ("self", "cls"):
                        continue
                    if arg.annotation is None:
                        problems.append(f"{node.name}({arg.arg})")
                if node.returns is None:
                    problems.append(f"{node.name}-> 回傳型別")
        self.assertEqual(problems, [], f"這些公開函式缺型別提示：{problems}")

    def test_v18_dataclasses_have_docstrings(self) -> None:
        missing = []
        for node in self.tree.body:
            if isinstance(node, ast.ClassDef):
                if ast.get_docstring(node) is None:
                    missing.append(node.name)
        self.assertEqual(missing, [], f"這些類別缺 docstring：{missing}")

    def test_v18_module_has_docstring(self) -> None:
        self.assertIsNotNone(ast.get_docstring(self.tree))

    def test_v18_no_stray_debug_prints(self) -> None:
        """print() 只能出現在白名單函式內（git 提醒／dry-run 預覽／main 的 CLI 用法訊息）。"""
        offenders = []
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Call) and isinstance(
                node.func, ast.Name
            ) and node.func.id == "print":
                enclosing = _enclosing_function_name(self.tree, node)
                if enclosing not in _ALLOWED_PRINT_FUNCS:
                    offenders.append((enclosing, node.lineno))
        self.assertEqual(offenders, [], f"白名單以外出現 print()：{offenders}")

    def test_v18_uses_stdlib_logging_not_print_for_diagnostics(self) -> None:
        self.assertIn("import logging", self.source)
        self.assertIn("RotatingFileHandler", self.source)


class Chcp950ScriptCleanupTests(unittest.TestCase):
    """驗收條 32（F7，2026-09-26 第 3 輪修正）：e2e_chcp950.ps1 的沙箱清理一定要在 finally 裡，
    否則中途丟例外就會跳過清理、把沙箱留在 %TEMP%。"""

    def setUp(self) -> None:
        self.source = CHCP950_SCRIPT_PATH.read_text(encoding="utf-8")

    def test_c32_sandbox_removal_lives_in_finally_block(self) -> None:
        match = re.search(r"^\s*finally\s*\{", self.source, re.MULTILINE)
        self.assertIsNotNone(match, "e2e_chcp950.ps1 應該要有 finally 區塊")
        finally_body = _brace_block(self.source, match.end() - 1)
        self.assertRegex(finally_body, r"Remove-Item\s+-LiteralPath\s+\$sandboxRoot")
        before_finally = self.source[: match.start()]
        self.assertNotRegex(
            before_finally,
            r"Remove-Item\s+-LiteralPath\s+\$sandboxRoot",
            "try 區塊裡不該再有沙箱清理（例外時會被跳過）",
        )

    def test_c32_sandbox_variable_initialised_before_try(self) -> None:
        # finally 裡要能安全判斷 $sandboxRoot 是否已建立，所以 try 之前就要先給初值。
        try_pos = re.search(r"^\s*try\s*\{", self.source, re.MULTILINE).start()
        self.assertRegex(self.source[:try_pos], r"\$sandboxRoot\s*=\s*\$null")


def _brace_block(text: str, open_index: int) -> str:
    """回傳 text 中從 open_index（必須是 ``{``）開始、括號配對到的區塊內文。"""
    depth = 0
    for i in range(open_index, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return text[open_index + 1 : i]
    raise AssertionError("括號不成對")


def _enclosing_function_name(tree: ast.AST, target: ast.AST) -> str | None:
    """找出 target 節點所在的最近一層函式名稱（給白名單檢查用）。"""
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for child in ast.walk(node):
                if child is target:
                    return node.name
    return None


if __name__ == "__main__":
    unittest.main()
