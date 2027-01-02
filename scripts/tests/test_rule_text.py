"""rule_text_lint.py 與 monthly_audit.py 的測試:在暫存資料夾植入違規,確認抓得到。"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import monthly_audit as audit
import rule_text_lint as lint

SENTENCE = "派工單的第一行一定要寫清楚這是第幾次嘗試,而且要附上一次失敗的完整原始輸出內容,不可以只寫摘要。"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """一個全部合規的假 .claude。"""
    for name in audit.REQUIRED:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"# {name}\n", encoding="utf-8")
    (tmp_path / "harness/41-lessons.md").write_text("## L300 | x\n", encoding="utf-8")
    (tmp_path / "settings.json").write_text(json.dumps(
        {"effortLevel": "xhigh", "enabledPlugins": {"github@x": False}}), encoding="utf-8")
    health = tmp_path / "scripts/health"
    health.mkdir(parents=True)
    (health / "thresholds.json").write_text('{"lessons_lines": 300}', encoding="utf-8")
    return tmp_path


def problems(root: Path) -> list[str]:
    """跑規則檔檢查,只要違規清單。"""
    return lint.lint(str(root))[0]


def test_lint_clean(root: Path) -> None:
    """合規的檔沒有違規。"""
    assert problems(root) == []


@pytest.mark.parametrize(("line", "word"), [
    ("必要時加測試", "模糊用語"), ("見 L999", "L999 不存在")])
def test_lint_catches_line(root: Path, line: str, word: str) -> None:
    """模糊用語與失效編號都要附檔案行號。"""
    (root / "harness/10-dispatch.md").write_text(f"# t\n{line}\n", encoding="utf-8")
    found = problems(root)
    assert len(found) == 1 and word in found[0]
    assert found[0].startswith("harness/10-dispatch.md:2 ")


@pytest.mark.parametrize("line", ["禁止「必要時」", "禁止 `盡量`", "見 L300", "編號 L4、L2、XL999"])
def test_lint_accepts_line(root: Path, line: str) -> None:
    """舉例用的引號、存在的編號、層級代號不算違規。"""
    (root / "harness/10-dispatch.md").write_text(line + "\n", encoding="utf-8")
    assert problems(root) == []


def test_lint_duplicate(root: Path) -> None:
    """同一長句寫在兩個檔要抓;同一檔裡重複不管。"""
    (root / "CLAUDE.md").write_text(f"1. {SENTENCE}\n- {SENTENCE}\n", encoding="utf-8")
    assert problems(root) == []
    (root / "harness/10-dispatch.md").write_text(f"- {SENTENCE}\n", encoding="utf-8")
    assert len(problems(root)) == 1 and "一字不差" in problems(root)[0]


def test_lint_size_ratchet(root: Path) -> None:
    """變大要擋,變小放行。"""
    assert lint.main(["--root", str(root), "--update-baseline"]) == 0
    assert lint.main(["--root", str(root)]) == 0
    path = root / "harness/10-dispatch.md"
    path.write_text(path.read_text("utf-8") + "多一行\n", encoding="utf-8")
    assert lint.main(["--root", str(root)]) == 1
    path.write_text("", encoding="utf-8")
    assert lint.main(["--root", str(root)]) == 0


def test_audit_clean(root: Path) -> None:
    """合規時每一項都沒有問題。"""
    for check in (audit.check_files, audit.check_skills, audit.check_settings,
                  audit.check_lessons):
        assert check(str(root)) == []


def test_audit_files(root: Path) -> None:
    """缺必要檔、CLAUDE.md 指到不存在的檔都要抓。"""
    (root / "agents/scout.md").unlink()
    (root / "CLAUDE.md").write_text(r"見 harness\77-none.md", encoding="utf-8")
    found = " ".join(audit.check_files(str(root)))
    assert "agents/scout.md" in found and "77-none.md" in found


@pytest.mark.parametrize(("change", "word"), [
    ({"model": "haiku"}, "model"), ({"effortLevel": "low"}, "effortLevel"),
    ({"enabledPlugins": {"github@x": True}}, "github")])
def test_audit_settings(root: Path, change: dict, word: str) -> None:
    """設定偏離快照要抓。"""
    path = root / "settings.json"
    path.write_text(json.dumps(json.loads(path.read_text("utf-8")) | change), encoding="utf-8")
    found = audit.check_settings(str(root))
    assert len(found) == 1 and word in found[0]


def test_audit_skills_and_lessons(root: Path) -> None:
    """skill 太多、踩坑紀錄太長。"""
    for index in range(audit.MAX_SKILLS):
        (root / f"skills/s{index}").mkdir()
    (root / "harness/41-lessons.md").write_text("x\n" * 301, encoding="utf-8")
    assert audit.check_skills(str(root)) and audit.check_lessons(str(root))


def test_audit_junctions(root: Path) -> None:
    """一般資料夾不算連結;真的連結才過。"""
    base = root / "projects"
    target = root / "vault"
    target.mkdir()
    for name in audit.JUNCTIONS:
        (base / name).mkdir(parents=True)
        subprocess.run(["cmd", "/c", "mklink", "/J", str(base / name / "memory"), str(target)],
                       check=True, capture_output=True)
    assert audit.check_junctions(str(root)) == []
    (base / "C--" / "memory").rmdir()
    (base / "C--" / "memory").mkdir()
    assert len(audit.check_junctions(str(root))) == 1


def test_audit_hook_map_and_exit(root: Path) -> None:
    """對照表檢查失敗要反映在結束碼。"""
    (root / "scripts/hook_map.py").write_text("import sys; sys.exit(1)\n", encoding="utf-8")
    assert audit.check_hook_map(str(root))
    assert audit.main(["--root", str(root)]) == 1


def test_audit_survives_broken_item(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """設定檔內容不是物件時,只有那一項不過,後面的照樣要檢查。"""
    (root / "settings.json").write_text("[]", encoding="utf-8")
    assert audit.main(["--root", str(root)]) == 1
    out = capsys.readouterr().out
    assert "檢查本身失敗" in out and "踩坑紀錄長度" in out and "每月檢查:" in out
