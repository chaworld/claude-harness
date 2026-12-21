"""check_residue.py 的測試:五類各至少 1 命中、1 放行、1 允許清單;全用 tmp_path 建暫存樹。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import check_residue  # noqa: E402

PY_EXE = r"C:\Python\python.exe"
Capsys = pytest.CaptureFixture[str]


def put(root: Path, rel: str, text: str = "") -> Path:
    """在暫存樹建檔(含上層目錄)。

    Args:
        root: 暫存樹根目錄。
        rel: 相對路徑。
        text: 檔案內容。

    Returns:
        建好的檔案路徑。
    """
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def mount(root: Path, *scripts: str) -> None:
    """寫 settings.json,每個腳本掛成一個 Stop hook。

    Args:
        root: 暫存樹根目錄。
        *scripts: 相對 root 的腳本路徑。
    """
    hooks = [
        {"type": "command", "command": PY_EXE, "args": ["-X", "utf8", str(root / s)]}
        for s in scripts
    ]
    put(root, "settings.json", json.dumps({"hooks": {"Stop": [{"hooks": hooks}]}}))


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """乾淨的暫存樹:空 settings,空 quality.json。

    Args:
        tmp_path: pytest 暫存目錄。

    Returns:
        根目錄。
    """
    mount(tmp_path)
    put(tmp_path, ".claude/quality.json", "{}")
    return tmp_path


def run(root: Path, capsys: Capsys) -> tuple[int, list[str]]:
    """執行檢查並回傳 exit code 與輸出行。

    Args:
        root: 暫存樹根目錄。
        capsys: pytest 輸出擷取。

    Returns:
        (exit code, 違規行清單;不含最後的統計行)。
    """
    code = check_residue.main(["--root", str(root)])
    lines = capsys.readouterr().out.strip().splitlines()
    return code, lines[:-1]


def allow(root: Path, check: str, path: str, reason: str = "測試") -> None:
    """寫允許清單。

    Args:
        root: 暫存樹根目錄。
        check: 類別鍵。
        path: 允許的路徑樣式。
        reason: 理由。
    """
    put(root, "scripts/check_residue.allow.json",
        json.dumps([{"check": check, "path": path, "reason": reason}]))


def test_clean_tree_passes(root: Path, capsys: Capsys) -> None:
    """沒有任何問題 → exit 0、無違規行。"""
    assert run(root, capsys) == (0, [])


# --- residue-file ---
@pytest.mark.parametrize("name", ["a.bak", "x.draft.md", "y.candidate.json", "z.corrupt-1"])
def test_residue_file_hits(root: Path, capsys: Capsys, name: str) -> None:
    """四種殘檔記號都被抓,輸出含類別、路徑與修法。"""
    put(root, f"scripts/{name}")
    code, lines = run(root, capsys)
    assert code == 1 and len(lines) == 1
    assert lines[0].startswith(f"residue-file scripts/{name} ") and "修法:" in lines[0]


def test_residue_file_passes_and_respects_scope(root: Path, capsys: Capsys) -> None:
    """正常檔名、排除範圍內的殘檔、掃描範圍外的殘檔都不報。"""
    put(root, "scripts/normal.py")
    put(root, "scripts/gemini-yt/profile/a.bak")
    put(root, "skills/synced/a.bak")
    put(root, "skills/firecrawl-x/a.bak")
    put(root, "scripts/__pycache__/a.bak")
    put(root, "backups/old/a.bak")
    assert run(root, capsys) == (0, [])


def test_residue_file_allowed(root: Path, capsys: Capsys) -> None:
    """根目錄殘檔被允許清單的萬用字元涵蓋 → 放行;不涵蓋的照報。"""
    put(root, "settings.json.bak-2026-12-02")
    put(root, "other.bak")
    allow(root, "residue-file", "settings.json.bak-2026-12-02*")
    code, lines = run(root, capsys)
    assert code == 1 and len(lines) == 1 and "other.bak" in lines[0]


# --- stale-ref ---
def test_stale_ref_missing_file_and_line_overflow(root: Path, capsys: Capsys) -> None:
    """引用不存在的檔、行號超過行數、絕對路徑引用不存在,三種都報。"""
    put(root, "harness/real.md", "一\n二\n")
    put(root, "harness/10-rules.md", "見 harness\\gone.md 與 `harness/real.md:9`\n"
        "絕對 C:\\Users\\USER\\.claude\\scripts\\nope.py\n")
    code, lines = run(root, capsys)
    assert code == 1 and len(lines) == 3
    assert all(line.startswith("stale-ref harness/10-rules.md:") for line in lines)
    assert any("gone.md 不存在" in line for line in lines)
    assert any("超過該檔行數 2" in line for line in lines)
    assert any("scripts/nope.py 不存在" in line for line in lines)


def test_stale_ref_passes(root: Path, capsys: Capsys) -> None:
    """存在的檔、行號在範圍內、樣式或範例、不可解析成 repo 路徑、lessons 檔、都不報。"""
    put(root, "harness/real.md", "一\n二\n三\n")
    put(root, "harness/10-rules.md",
        "`harness/real.md:3` `harness/real.md:1-2` harness\\*.md scripts\\<name>.py "
        "docs\\{a,b}.md D:\\other\\scripts\\x.py 檔案 foo.md:99 "
        "harness/CLAUDE.md/settings\n")
    put(root, "harness/41-lessons.md", "harness\\gone.md\n")
    put(root, "notes/readme.md", "harness\\gone.md\n")
    assert run(root, capsys) == (0, [])


def test_stale_ref_name_enumeration_is_skipped(root: Path, capsys: Capsys) -> None:
    """`harness/CLAUDE.md` 這種「目錄/根目錄檔」的名詞列舉不報;根目錄沒有的同名檔照報。"""
    put(root, "CLAUDE.md", "改 harness/CLAUDE.md 之前\n")
    assert run(root, capsys) == (0, [])
    put(root, "harness/10-x.md", "見 harness/other.md 之前\n")
    code, lines = run(root, capsys)
    assert code == 1 and len(lines) == 1 and "harness/other.md" in lines[0]


def test_stale_ref_fullwidth_sample_and_allowed(root: Path, capsys: Capsys) -> None:
    """全形標點緊接的引用照樣判斷;允許清單用規則檔路徑放行。"""
    put(root, "CLAUDE.md", "參考\uff08harness\\gone.md\uff09\u3002\n")
    code, lines = run(root, capsys)
    assert code == 1 and lines[0].startswith("stale-ref CLAUDE.md:1 ")
    allow(root, "stale-ref", "CLAUDE.md")
    assert run(root, capsys) == (0, [])


# --- unmounted-hook ---
def test_unmounted_hook_hit_and_pass(root: Path, capsys: Capsys) -> None:
    """hooks 頂層未掛載的 .py/.ps1 被抓;已掛載、子資料夾、其他副檔名不報。"""
    put(root, "hooks/a.py")
    put(root, "hooks/b.ps1")
    put(root, "hooks/sub/c.py")
    put(root, "hooks/d.json")
    mount(root, "hooks/a.py")
    code, lines = run(root, capsys)
    assert code == 1 and len(lines) == 1
    assert lines[0].startswith("unmounted-hook hooks/b.ps1 ")


def test_unmounted_hook_allowed(root: Path, capsys: Capsys) -> None:
    """允許清單涵蓋 → 放行。"""
    put(root, "hooks/claim-guard.ps1")
    allow(root, "unmounted-hook", "hooks/claim-guard.ps1")
    assert run(root, capsys) == (0, [])


# --- mount-outside-hooks ---
def test_mount_outside_hooks_hit(root: Path, capsys: Capsys) -> None:
    """掛載的腳本在 scripts\\ 底下 → 報;repo 外的腳本也報;agents 前言的掛載同樣算。"""
    put(root, "scripts/g.py")
    put(root, "agents/v.md", "---\nname: v\nhooks:\n  PreToolUse:\n    - matcher: \"Bash\"\n"
        "      hooks:\n        - type: command\n"
        "          command: \"pwsh -NoProfile -File C:/elsewhere/w.ps1\"\n---\n")
    mount(root, "scripts/g.py")
    code, lines = run(root, capsys)
    assert code == 1
    assert any(line.startswith("mount-outside-hooks scripts/g.py ") for line in lines)
    assert any(line.startswith("mount-outside-hooks C:/elsewhere/w.ps1 ") for line in lines)
    assert any("agents/v.md" in line for line in lines)


def test_mount_outside_hooks_pass_and_allowed(root: Path, capsys: Capsys) -> None:
    """掛在 hooks\\ 底下(含子資料夾)不報;statusLine 不算;允許清單可放行。"""
    put(root, "hooks/a.py")
    put(root, "hooks/memory/m.py")
    put(root, "settings.json", json.dumps({
        "hooks": {"Stop": [{"hooks": [
            {"type": "command", "command": PY_EXE, "args": [str(root / "hooks/a.py")]},
            {"type": "command", "command": PY_EXE, "args": [str(root / "hooks/memory/m.py")]},
        ]}]},
        "statusLine": {"type": "command", "command": "python " + str(root / "statusline.py")},
    }))
    assert run(root, capsys) == (0, [])
    mount(root, "hooks/a.py", "scripts/old.py")
    allow(root, "mount-outside-hooks", "scripts/old.py")
    assert run(root, capsys) == (0, [])


# --- test-not-gated ---
def quality(root: Path, **commands: object) -> None:
    """寫 quality.json。

    Args:
        root: 暫存樹根目錄。
        **commands: 條目名稱與值。
    """
    put(root, ".claude/quality.json", json.dumps(commands))


@pytest.mark.parametrize("rel", [
    "scripts/tests/test-a.ps1", "scripts/tests/b.tests.ps1", "hooks/tests/c-test.ps1",
    "hooks/tests/d-tests.ps1", "scripts/tests/test_e.py",
])
def test_test_not_gated_hits(root: Path, capsys: Capsys, rel: str) -> None:
    """五種測試檔名樣式沒進關卡 → 報。"""
    put(root, rel)
    code, lines = run(root, capsys)
    assert code == 1 and lines[0].startswith(f"test-not-gated {rel} ")


def test_test_not_gated_passes_by_name_dir_or_run_all(
    root: Path, capsys: Capsys
) -> None:
    """command 含檔名、含所在目錄路徑、含同目錄 run_all.py 都算進關卡;fixtures 與非測試檔不報。"""
    put(root, "scripts/tests/test-a.ps1")
    put(root, "scripts/health/tests/test_h.py")
    put(root, "hooks/agentlog/tests/test_x.py")
    put(root, "hooks/tests/fixtures/test-fixture.ps1")
    put(root, "scripts/tests/helper.ps1")
    d = str(root).replace("/", "\\")
    quality(
        root,
        a=f"pwsh -File {d}\\scripts\\tests\\test-a.ps1",
        b={"command": f"{PY_EXE} -m pytest {d}\\scripts\\health\\tests -q"},
        c={"command": f"{PY_EXE} {d}\\hooks\\agentlog\\tests\\run_all.py", "when": ["x"]},
    )
    assert run(root, capsys) == (0, [])


def test_test_not_gated_dir_prefix_is_not_enough(
    root: Path, capsys: Capsys
) -> None:
    """command 只含較長的子路徑或名稱相近的檔,不算涵蓋。"""
    put(root, "scripts/tests/test-a.ps1")
    put(root, "scripts/tests/test-ab.ps1")
    d = str(root).replace("/", "\\")
    quality(root, a=f"pwsh -File {d}\\scripts\\tests\\test-ab.ps1")
    code, lines = run(root, capsys)
    assert code == 1 and len(lines) == 1 and "test-a.ps1" in lines[0]


def test_test_not_gated_allowed(root: Path, capsys: Capsys) -> None:
    """允許清單涵蓋 → 放行。"""
    put(root, "hooks/tests/test-old.ps1")
    allow(root, "test-not-gated", "hooks/tests/test-old.*")
    assert run(root, capsys) == (0, [])


# --- 允許清單與輸出 ---
def test_allow_entry_without_reason_is_rejected(root: Path, capsys: Capsys) -> None:
    """允許清單缺 reason → exit 2;check 不是已知類別也一樣。"""
    allow(root, "residue-file", "x*", reason="")
    assert check_residue.main(["--root", str(root)]) == 2
    allow(root, "no-such-check", "x*")
    assert check_residue.main(["--root", str(root)]) == 2
    assert "殘留檢查無法執行" in capsys.readouterr().out


def test_one_line_per_violation_and_summary(root: Path, capsys: Capsys) -> None:
    """每筆違規一行,類別順序固定,最後一行是統計。"""
    put(root, "hooks/u.py")
    put(root, "scripts/x.bak")
    code = check_residue.main(["--root", str(root)])
    lines = capsys.readouterr().out.strip().splitlines()
    assert code == 1 and len(lines) == 3
    assert lines[0].startswith("residue-file ") and lines[1].startswith("unmounted-hook ")
    assert lines[2].startswith("殘留檢查:違規 2 筆")
