"""plan_card_hook.py 的測試:用真的行程餵 stdin,檢查會不會提醒。"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "plan_card_hook.py"
TASK = "幫我在報表頁加一個匯出 CSV 的按鈕,下載後要能打開"
TARGET = r"D:\proj\app.py"


def human(text: str) -> dict:
    """使用者親自輸入的訊息。"""
    return {"type": "user", "origin": {"kind": "human"}, "message": {"content": text}}


def say(text: str) -> dict:
    """模型的文字回覆。"""
    return {"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}}


def edit(path: str = TARGET, use_id: str = "old") -> dict:
    """模型的一次改檔。"""
    return {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "name": "Edit", "id": use_id, "input": {"file_path": path}}]}}


def run(tmp_path: Path, rows: list[dict], **event: object) -> str:
    """跑一次 hook,回傳提醒文字;沒提醒回空字串。"""
    log = tmp_path / "t.jsonl"
    log.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")
    payload = {"tool_name": "Edit", "tool_use_id": "now", "transcript_path": str(log),
               "tool_input": {"file_path": TARGET}, **event}
    done = subprocess.run([sys.executable, "-S", "-X", "utf8", str(HOOK)], capture_output=True,
                          input=json.dumps(payload).encode(), timeout=20, check=False)
    assert done.returncode == 0 and not done.stderr
    if not done.stdout:
        return ""
    return json.loads(done.stdout)["hookSpecificOutput"]["additionalContext"]


NOTICE = {"type": "user", "origin": {"kind": "task-notification"},
          "message": {"content": "背景工作跑完了,這是系統自動送出的通知訊息"}}
REMIND = {
    "沒出卡": [human(TASK)],
    "這次改檔已寫進紀錄": [human(TASK), edit(use_id="now")],
    "上一件工作的卡不算": [human(TASK), say("【計畫】匯出"), edit(), human("另外把登入頁的錯誤訊息全部改成中文")],
    "短訊息往前找到沒出卡的工作": [human(TASK), say("好"), human("繼續")],
    "先改暫存檔不算動工": [human(TASK), edit(r"C:\Users\USER\AppData\Local\Temp\a.py")],
    "只提到計畫兩個字": [human(TASK), say("我的計畫是先看檔案")],
}
SILENT = {
    "出過卡": [human(TASK), say("【計畫】匯出 CSV\n做完你會看到:按鈕")],
    "一行小修": [human(TASK), say("【計畫】改字 → 看畫面")],
    "有版本號": [human(TASK), say("【計畫 v2】匯出")],
    "舊格式": [human(TASK), say("【派工計畫 v1】F8")],
    "同一件工作提醒過了": [human(TASK), edit()],
    "短訊息延續有卡的工作": [human(TASK), say("【計畫】匯出"), human("繼續")],
    "系統通知不算新工作": [human(TASK), say("【計畫】匯出"), NOTICE],
    "沒有使用者訊息": [say("開工")],
}


@pytest.mark.parametrize("rows", REMIND.values(), ids=REMIND.keys())
def test_reminds(tmp_path: Path, rows: list[dict]) -> None:
    """該提醒的情況。"""
    assert "計畫卡" in run(tmp_path, rows)


@pytest.mark.parametrize("rows", SILENT.values(), ids=SILENT.keys())
def test_silent(tmp_path: Path, rows: list[dict]) -> None:
    """不該提醒的情況。"""
    assert run(tmp_path, rows) == ""


@pytest.mark.parametrize("event", [
    {"agent_id": "a1"},
    {"tool_name": "Bash"},
    {"transcript_path": r"C:\no\such.jsonl"},
    {"tool_input": {"file_path": r"D:\onedream\30-39 Resources\Claude Memory\a.md"}},
    {"tool_input": {"file_path": "C:/Users/USER/.claude/progress/x.md"}},
    {"tool_input": None},
])
def test_skips(tmp_path: Path, event: dict) -> None:
    """子代理、別的工具、讀不到紀錄、記憶與進度檔都不提醒。"""
    assert run(tmp_path, [human(TASK)], **event) == ""


def test_bad_input_is_ignored() -> None:
    """stdin 不是 JSON 時放行。"""
    done = subprocess.run([sys.executable, str(HOOK)], input=b"xx",
                          capture_output=True, check=False)
    assert (done.returncode, done.stdout) == (0, b"")


def test_only_reads_tail(tmp_path: Path) -> None:
    """紀錄很大、使用者訊息落在讀取範圍外時不提醒,也不報錯。"""
    assert run(tmp_path, [human(TASK), say("x" * 9_000_000)]) == ""
