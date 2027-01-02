"""transcript_rules.py 的測試:每條規則都植入一筆違規與一筆合規,確認前者抓到、後者不誤報。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import health_check
import transcript_rules as tr

LONG = "字" * 61


def stamp(second: int) -> str:
    """產生測試用的時間。"""
    return f"2099-01-01T00:{second // 60:02d}:{second % 60:02d}.000Z"


def say(text: str, second: int = 0) -> dict:
    """一則助理文字。"""
    return {"type": "assistant", "timestamp": stamp(second),
            "message": {"content": [{"type": "text", "text": text}]}}


def use(name: str, second: int = 0, **inp: object) -> dict:
    """一次工具呼叫。"""
    return {"type": "assistant", "timestamp": stamp(second),
            "message": {"content": [{"type": "tool_use", "id": f"t{second}", "name": name,
                                     "input": inp}]}}


def write(path: Path, rows: list[dict]) -> None:
    """寫一份 jsonl。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")


def hits(tmp_path: Path, rows: list[dict]) -> set[str]:
    """掃一份主對話,回傳被判違規的規則。"""
    write(tmp_path / "proj" / "s.jsonl", rows)
    return {r for r, found in tr.scan(str(tmp_path), 0).hits.items() if found}


def agent(tmp_path: Path, kind: str, rows: list[dict], name: str = "a") -> None:
    """放一份子代理紀錄。"""
    base = tmp_path / "proj" / "s" / "subagents"
    write(base / f"agent-{name}.jsonl", rows)
    (base / f"agent-{name}.meta.json").write_text(json.dumps({"agentType": kind}), "utf-8")


def edit(second: int, path: str = r"D:\proj\a.py") -> dict:
    """桌面版對話在專案裡改檔。"""
    return {**use("Edit", second, file_path=path), "cwd": "D:/proj", "entrypoint": "claude-desktop"}


def result(text: str, second: int = 1) -> dict:
    """一則工具結果。"""
    block = {"type": "tool_result", "tool_use_id": "x", "content": text}
    return {"type": "user", "timestamp": stamp(second), "message": {"content": [block]}}


CARD = say("【計畫】報表頁加匯出")
TASK = {"type": "user", "origin": {"kind": "human"}, "timestamp": stamp(0),
        "message": {"content": "幫我在報表頁加一個匯出 CSV 的按鈕,要能打開"}}
CRASH = result("Traceback (most recent call last):\n  x\nValueError: y")


def report(text: str) -> list[dict]:
    """用交回工具送出的回報。"""
    return [use("SubagentHandback", 1, message=text)]


BAD = [
    ("tilde", [use("Bash", command="ls ~/x")]),
    ("tilde", [say("檔案在 ~/x.md")]),
    ("verifier-model", [CARD, use("Agent", subagent_type="verifier", model="opus",
                                 prompt="第 1 次嘗試\n驗收條件")]),
    ("marker-long", [say(f"好了\n〔推播〕✅ {LONG}")]),
    ("marker-place", [say("〔推播〕✅ 好了\n\n後面還有字")]),
    ("webfetch", [use("WebFetch", url="https://example.com")]),
    ("attempt", [CARD, use("Agent", subagent_type="implementer", prompt="修 a.py,驗收:測試過")]),
    ("same-prompt", [CARD, *(use("Agent", s, subagent_type="scout", prompt="第 1 次嘗試\n找 x")
                             for s in (1, 2))]),
    ("plan-card", [TASK, use("Agent", subagent_type="verifier", prompt="第 1 次嘗試\n驗收")]),
    ("plan-card", [TASK, use("Write", 2, file_path="D:/proj/a.py")]),
    ("plan-card", [TASK, CARD, use("Write", 2, file_path="D:/proj/a.py"), TASK,
                   use("Write", 4, file_path="D:/proj/b.py")]),
    ("order-parts", [CARD, use("Agent", subagent_type="implementer", prompt="第 1 次嘗試\n修 a")]),
    ("attempt", [CARD, use("Agent", subagent_type="agy", prompt="修 a.py,驗收:測試過")]),
    ("order-parts", [CARD, use("Agent", subagent_type="agy", prompt="第 1 次嘗試\n修 a")]),
    ("session-check", [edit(1)]),
    ("hx-first", [CRASH, use("Grep", 2, pattern="x")]),
    ("hx-first", [CRASH, use("Bash", 2, command="cd D:/p && grep -rn x .")]),
    ("hx-first", [result("ModuleNotFoundError: No module named 'x'"), use("Glob", 2, pattern="x")]),
    ("hx-first", [result("Exit code 1\nFAILED a.py::test_x"), use("Glob", 2, pattern="x")]),
    ("ci-watch", [use("Bash", command="gh pr checks 5 --watch | head -20")]),
    ("ruff-fix", [use("Bash", command="ruff check --fix a.py")]),
    ("wsl-var", [use("Bash", command="wsl -- bash -c 'echo $HOME'")]),
]
GOOD = [
    [TASK, use("Agent", subagent_type="scout", prompt="第 1 次嘗試\n找 x")],
    [use("Bash", command="ssh host 'ls ~/x'")],
    [use("Bash", command="echo 約 ~50%")],
    [say("指令寫成 `~/x` 是錯的,約 ~3 個")],
    [CARD, use("Agent", subagent_type="verifier", model="sonnet", prompt="第 1 次嘗試\n驗收")],
    [CARD, use("Agent", subagent_type="verifier", prompt="第 2 次嘗試\n驗收")],
    [use("mcp__x__list_sessions", 1), edit(2)],
    [edit(1, r"C:\tmp\a.py")],
    [CRASH, use("Bash", 2, command="hx.cmd test"), use("Grep", 3, pattern="x")],
    [use("Bash", command="gh pr checks 5 --watch"),
     use("Bash", command="gh pr checks 5 | head -3")],
    [use("Bash", command="ruff check --fix --unfixable RUF100 a.py")],
    [use("Bash", command="wsl -- bash -c 'ls /tmp'")],
    [say(f"好了\n〔推播〕✅ {LONG[:60]}")],
    [use("Bash", 1, command="firecrawl scrape https://example.com"),
     use("WebFetch", 2, url="https://example.com")],
    [use("Agent", subagent_type="Explore", prompt="找 x")],
    [CARD, *(use("Agent", s, subagent_type="scout", prompt=f"第 {s} 次嘗試\n找 x")
             for s in (1, 2))],
]


@pytest.mark.parametrize(("rule", "rows"), BAD)
def test_catches_violation(tmp_path: Path, rule: str, rows: list[dict]) -> None:
    """植入的違規只觸發它自己那一條。"""
    assert hits(tmp_path, rows) == {rule}


@pytest.mark.parametrize("rows", GOOD)
def test_accepts_valid(tmp_path: Path, rows: list[dict]) -> None:
    """合規的寫法不可以誤報。"""
    assert hits(tmp_path, rows) == set()


@pytest.mark.parametrize(("kind", "text", "rule"), [
    ("scout", "\n".join(["行"] * 29 + ["未完成:無", "範圍外:無"]), "report-lines"),
    ("implementer", "已實作\n未完成:無\n範圍外發現:無", "report-tail"),
    ("verifier", "看起來沒問題", "verdict-line"),
    ("verifier", "\n".join(["VERDICT: PASS(1/1)"] + ["行"] * 45), "report-lines"),
])
def test_report_violation(tmp_path: Path, kind: str, text: str, rule: str) -> None:
    """回報格式的違規。"""
    agent(tmp_path, kind, report(text))
    assert {r for r, f in tr.scan(str(tmp_path), 0).hits.items() if f} == {rule}


@pytest.mark.parametrize(("kind", "text"), [
    ("scout", "\n".join(["行"] * 28 + ["未完成:無", "範圍外:無"])),
    ("implementer", "已實作\n設計決策:無\n未完成:無\n範圍外發現:無"),
    ("verifier", "**VERDICT: PASS(1/1)**"),
    ("Explore", "\n".join(["行"] * 99)),
])
def test_report_valid(tmp_path: Path, kind: str, text: str) -> None:
    """合規或不歸我們管的回報不誤報。"""
    agent(tmp_path, kind, report(text))
    assert not tr.scan(str(tmp_path), 0).hits


def test_interrupted_agent_is_not_a_report(tmp_path: Path) -> None:
    """沒有交回的子代理只有中途的話,不檢查格式。"""
    agent(tmp_path, "verifier", [say("Now B3, B4.")])
    assert tr.scan(str(tmp_path), 0).checked["verdict-line"] == 0


@pytest.mark.parametrize(("starts", "bad"), [
    ([0, 1, 2, 3], True), ([0, 1, 2], False), ([0, 1, 2, 30], False)])
def test_parallel(tmp_path: Path, starts: list[int], bad: bool) -> None:
    """四個重疊才算超過;前面的已經結束就不算。"""
    for index, start in enumerate(starts):
        agent(tmp_path, "Explore", [say("a", start), say("b", start + 10)], f"n{index}")
    assert bool(tr.scan(str(tmp_path), 0).hits.get("parallel")) is bad


def test_exit_code_and_cutoff(tmp_path: Path) -> None:
    """有違規回 1;期間外的紀錄不看。"""
    write(tmp_path / "proj" / "s.jsonl", [use("Bash", command="ls ~/x")])
    assert tr.main(["--projects-dir", str(tmp_path), "--show", "0"]) == 1
    old = use("Bash", command="ls ~/x") | {"timestamp": "2020-01-01T00:00:00.000Z"}
    write(tmp_path / "proj" / "s.jsonl", [old])
    assert tr.main(["--projects-dir", str(tmp_path), "--show", "0"]) == 0


def test_health_report_section(tmp_path: Path) -> None:
    """每週健檢要跑到三支檢查;有一支壞掉也要寫明,不能整份停掉。"""
    write(tmp_path / "p" / "proj" / "s.jsonl", [use("Bash", command="ls ~/x")])
    real = Path(tr.__file__).resolve().parents[1]
    text = "\n".join(health_check.rule_checks(str(real.parent), str(tmp_path / "p"), str(real)))
    assert "總大小" in text and "必要檔案" in text and " 1 / 1 " in text and "沒有跑成" not in text
    broken = "\n".join(health_check.rule_checks(str(tmp_path), str(tmp_path), str(tmp_path)))
    assert broken.count("沒有跑成") == 3


def test_health_report_marks_half_finished_check(tmp_path: Path) -> None:
    """檢查印了幾行才壞掉,報告要寫沒有跑成,不能看起來只是比較短。"""
    (tmp_path / "health").mkdir()
    crash = "print('OK 前半')\nraise TypeError('壞掉')\n"
    for name in ("rule_text_lint.py", "monthly_audit.py", "health/transcript_rules.py"):
        (tmp_path / name).write_text(crash, encoding="utf-8")
    text = "\n".join(health_check.rule_checks(str(tmp_path), str(tmp_path), str(tmp_path)))
    assert text.count("OK 前半") == text.count("沒有跑成") == 3
