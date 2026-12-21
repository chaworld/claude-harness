"""hook_map.py 的測試:全用 tmp_path 建暫存樹,不讀寫真實 repo。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import hook_map  # noqa: E402

PY_EXE = r"C:\Python\python.exe"
Capsys = pytest.CaptureFixture[str]
LIST_KEYS = {"event", "matcher", "if", "script", "interpreter", "async", "source"}
AGENT_MD = """---
name: demo
description: 示範
hooks:
  PreToolUse:
    - matcher: "Bash|PowerShell"
      hooks:
        - type: command
          command: "pwsh -NoProfile -File C:/Users/USER/.claude/hooks/demo-guard.ps1"
---
內文
"""


def write_settings(path: Path, hooks: dict[str, object]) -> None:
    """寫一份只含 hooks 與 statusLine 的 settings.json。

    Args:
        path: 檔案路徑。
        hooks: hooks 區塊。
    """
    data = {"hooks": hooks, "statusLine": {"type": "command", "command": "python s.py"}}
    path.write_text(json.dumps(data), encoding="utf-8")


def sample_hooks() -> dict[str, object]:
    """建立涵蓋 args、if、async、無 matcher 的 hooks 區塊。

    Returns:
        hooks 區塊 dict。
    """
    return {
        "PreToolUse": [
            {
                "matcher": "Edit|Write",
                "hooks": [
                    {
                        "type": "command", "command": PY_EXE,
                        "args": ["-X", "utf8", r"C:\x\hooks\guard.py", "--mode", "a"],
                    }
                ],
            }
        ],
        "PostToolUse": [
            {
                "matcher": "Edit",
                "hooks": [
                    {
                        "type": "command", "command": "pwsh",
                        "args": ["-NoProfile", "-File", r"C:\x\hooks\lint.ps1"],
                        "if": "Edit(*a.md)",
                    }
                ],
            }
        ],
        "Stop": [
            {
                "hooks": [
                    {
                        "type": "command", "command": "pwsh",
                        "args": ["-File", "C:/x/hooks/notify.ps1"], "async": True,
                    }
                ]
            }
        ],
    }


@pytest.fixture
def tree(tmp_path: Path) -> dict[str, Path]:
    """建暫存 settings、agents、tests 目錄。

    Args:
        tmp_path: pytest 暫存目錄。

    Returns:
        各路徑的 dict。
    """
    agents = tmp_path / "agents"
    agents.mkdir()
    tests = tmp_path / "tests"
    tests.mkdir()
    settings = tmp_path / "settings.json"
    write_settings(settings, sample_hooks())
    return {
        "settings": settings, "agents": agents, "tests": tests,
        "out": tmp_path / "hook-map.md", "root": tmp_path,
    }


def argv(tree: dict[str, Path], *extra: str) -> list[str]:
    """組出指向暫存樹的命令列參數。

    Args:
        tree: 暫存樹路徑。
        *extra: 額外參數。

    Returns:
        參數清單。
    """
    return [
        *extra, "--settings", str(tree["settings"]), "--agents-dir", str(tree["agents"]),
        "--out", str(tree["out"]), "--tests-dir", str(tree["tests"]),
    ]


def test_list_json_has_all_fields(tree: dict[str, Path], capsys: Capsys) -> None:
    """--list-json 每筆都有七個欄位,statusLine 不列入。"""
    assert hook_map.main(argv(tree, "--list-json")) == 0
    data = json.loads(capsys.readouterr().out)
    assert len(data) == 3
    assert all(set(item) == LIST_KEYS for item in data)
    assert all(item["source"] == "settings" for item in data)


def test_settings_script_from_args_with_backslashes(tree: dict[str, Path]) -> None:
    """腳本取 args 中第一個 .py/.ps1;正斜線轉反斜線;無 matcher、if、async 給 None。"""
    entries = hook_map.collect_hooks(tree["settings"], tree["agents"])
    first, second, third = entries
    assert first["script"] == r"C:\x\hooks\guard.py"
    assert first["interpreter"] == PY_EXE
    assert first["matcher"] == "Edit|Write" and first["if"] is None and first["async"] is None
    assert second["script"] == r"C:\x\hooks\lint.ps1" and second["if"] == "Edit(*a.md)"
    assert third["script"] == r"C:\x\hooks\notify.ps1"
    assert third["matcher"] is None and third["async"] is True


def test_agents_frontmatter_is_parsed(tree: dict[str, Path]) -> None:
    """agents 前言的 command 單一字串被拆出直譯器與腳本。"""
    (tree["agents"] / "demo.md").write_text(AGENT_MD, encoding="utf-8")
    entries = hook_map.collect_hooks(tree["settings"], tree["agents"])
    agent = [e for e in entries if e["source"] != "settings"]
    assert len(agent) == 1
    assert agent[0] == {
        "event": "PreToolUse", "matcher": "Bash|PowerShell", "if": None,
        "script": r"C:\Users\USER\.claude\hooks\demo-guard.ps1",
        "interpreter": "pwsh", "async": None, "source": "agents/demo.md",
    }


def test_agent_without_hooks_or_frontmatter_gives_nothing() -> None:
    """沒有前言或前言沒有 hooks 時回傳空清單。"""
    assert hook_map.parse_agent_hooks("# 標題\n內文", "a.md") == []
    assert hook_map.parse_agent_hooks("---\nname: x\n---\n內文", "a.md") == []


def test_write_then_check_is_consistent(tree: dict[str, Path], capsys: Capsys) -> None:
    """--write 後 --check 一致(exit 0),檔頭第一行固定,測試欄找得到對應測試。"""
    (tree["tests"] / "test-guard.ps1").write_text("", encoding="utf-8")
    (tree["tests"] / "test_lint.py").write_text("", encoding="utf-8")
    assert hook_map.main(argv(tree, "--write")) == 0
    lines = tree["out"].read_text(encoding="utf-8").split("\n")
    assert lines[0] == (
        "本檔由 scripts\\hook_map.py 產生,不要手改;"
        "改掛載請改 settings.json 或 agents 前言後重新產生。"
    )
    text = "\n".join(lines)
    assert "test-guard.ps1" in text and "test_lint.py" in text
    assert "Edit\\|Write" in text
    capsys.readouterr()
    assert hook_map.main(argv(tree, "--check")) == 0


def test_check_detects_mismatch_and_prints_fix(
    tree: dict[str, Path], capsys: Capsys
) -> None:
    """settings 改了沒重產生 → --check exit 1 並印出 --write 指令;缺檔也算。"""
    assert hook_map.main(argv(tree, "--check")) == 1
    assert hook_map.main(argv(tree, "--write")) == 0
    hooks = sample_hooks()
    hooks["Stop"] = []
    write_settings(tree["settings"], hooks)
    capsys.readouterr()
    assert hook_map.main(argv(tree, "--check")) == 1
    out = capsys.readouterr().out
    assert "-X utf8" in out and "hook_map.py --write" in out and out.count("跑 ") == 1


def test_bad_settings_returns_2(tree: dict[str, Path]) -> None:
    """settings 讀不到或不是 JSON → exit 2。"""
    tree["settings"].write_text("{壞掉", encoding="utf-8")
    assert hook_map.main(argv(tree, "--list-json")) == 2
    tree["settings"].unlink()
    assert hook_map.main(argv(tree, "--list-json")) == 2
