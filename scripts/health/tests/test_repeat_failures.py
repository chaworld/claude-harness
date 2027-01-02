"""repeat_failures.py 測試:用暫存目錄的假對話紀錄。"""
import datetime
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import repeat_failures as rf

CP950 = ("Exit code 1\nTraceback (most recent call last):\n  File \"<string>\", line {n}\n"
         "UnicodeEncodeError: 'cp950' codec can't encode character '\\uf0d8' in position {n}: "
         "illegal multibyte sequence")


def stamp(days_ago: float) -> str:
    """幾天前的 UTC 時間字串。"""
    now = datetime.datetime.now(datetime.timezone.utc)
    return (now - datetime.timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def call(uid: str, session: str, error: str, ts: str, cmd: str = "python x.py",
         is_error: bool = True) -> list[dict]:
    """一次指令呼叫與它的結果,共兩筆紀錄。"""
    return [
        {"sessionId": session, "timestamp": ts, "message": {"content": [
            {"type": "tool_use", "id": uid, "name": "Bash", "input": {"command": cmd}}]}},
        {"sessionId": session, "timestamp": ts, "message": {"content": [
            {"type": "tool_result", "tool_use_id": uid, "is_error": is_error, "content": error}]}}]


class TestRepeats(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def write(self, name: str, rows: list[dict]) -> None:
        with open(os.path.join(self.tmp, name), "w", encoding="utf-8", newline="\n") as f:
            f.writelines(json.dumps(r) + "\n" for r in rows)

    def test_same_error_in_two_sessions_is_listed_once(self) -> None:
        self.write("a.jsonl", call("1", "A", CP950.format(n=5), stamp(2)))
        self.write("b.jsonl", call("2", "B", CP950.format(n=1629), stamp(1), "python -I y.py"))
        rows = rf.repeats(self.tmp, 7)
        self.assertEqual([(r["sessions"], r["count"], r["session"]) for r in rows],
                         [(2, 2, "B")])

    def test_one_session_or_old_or_success_is_not_listed(self) -> None:
        self.write("a.jsonl", call("1", "A", CP950.format(n=1), stamp(2))
                   + call("2", "A", CP950.format(n=2), stamp(1)))
        self.write("b.jsonl", call("3", "B", CP950.format(n=3), stamp(40)))
        self.write("c.jsonl", call("4", "C", CP950.format(n=4), stamp(1), is_error=False))
        self.assertEqual(rf.repeats(self.tmp, 7), [])

    def test_only_failed_shell_calls_count(self) -> None:
        for name in ("A", "B"):
            other = call("1", name, CP950.format(n=1), stamp(1), f"read {name}")
            other[0]["message"]["content"][0]["name"] = "Read"
            good = call("2", name, CP950.format(n=1), stamp(1), f"ok {name}", is_error=False)
            bad = call("3", name, "Error: boom", stamp(1), f"bad {name}")
            # 成功與失敗的結果放在同一筆紀錄
            good[1]["message"]["content"] += bad.pop()["message"]["content"]
            self.write(f"{name}.jsonl", other + bad + good)
        self.assertEqual([r["error"] for r in rf.repeats(self.tmp, 7)], ["error …"])

    def test_forked_transcript_is_counted_once(self) -> None:
        rows = call("1", "A", CP950.format(n=1), stamp(1))
        copy = [dict(r, sessionId="B") for r in rows]
        self.write("a.jsonl", rows)
        self.write("b.jsonl", copy)
        self.assertEqual(rf.repeats(self.tmp, 7), [])

    def test_guard_blocks_and_test_failures_have_no_fingerprint(self) -> None:
        for text in ("PreToolUse:Bash hook error: BLOCKED by secret-guard: cannot",
                     "Exit code 1\nE   assert 1 == 2\nFAILED t.py::x\n1 failed in 0.1s",
                     "Exit code 1\n0", "Total Copied Skipped Mismatch FAILED Extras"):
            self.assertEqual(rf.fingerprint(text), "", text)

    def test_fingerprint_ignores_paths_and_numbers(self) -> None:
        one = rf.fingerprint("ls: cannot access '/c/a/b1.txt': No such file or directory")
        two = rf.fingerprint("ls: cannot access 'D:\\z\\q.md': No such file or directory")
        self.assertEqual(one, two)
        self.assertTrue(one)

    def test_nothing_from_the_command_or_message_leaks(self) -> None:
        """密碼不管怎麼寫,都不能出現在回傳值或報告表格。"""
        value = "hunterzqx"
        messages = (
            f"CalledProcessError: Command '['curl', '--user', 'bob:{value}']' returned non-zero",
            f"Error: Command failed: mysql -u root -p{value} db",
            f"bash: line 1: {value}: command not found",
            f"Error: Incorrect API key provided: {value}",
            f"Error: Cookie session={value}; expired", f"KeyError: '{value}'",
            f"fatal: Authentication failed for 'https://bob:{value}@host.invalid/x'",
            f"Error: error_{value} error-{value} {value}error {value.upper()}Error 無法{value}",
            f"{value}Error: failed", f"Error: password={value}",
        )
        for number, text in enumerate(messages):
            with self.subTest(text):
                for name in ("A", "B"):
                    self.write(f"{name}.jsonl", call(str(number), name, text, stamp(1),
                                                     f"run --password {value} {name}"))
                rows = rf.repeats(self.tmp, 7)
                self.assertEqual(len(rows), 1)
                shown = (str(rows) + "\n".join(rf.table(rows, 5))).lower()
                self.assertNotIn(value[:6], shown)

    def test_label_keeps_what_is_needed_to_recognise_the_error(self) -> None:
        for text, want in (
            (CP950.format(n=5), "unicodeencodeerror … codec can't encode character … in position "
                                "illegal multibyte sequence"),
            ("ls: cannot access '/a/b': No such file or directory",
             "ls cannot access … no such file or directory"),
            ("ls: 無法存取 '/a/b': 沒有此一檔案或目錄", "ls 無法存取 … 沒有此一檔案或目錄"),
            ("Error: foo bar baz", "error …"),
        ):
            self.assertEqual(rf.label(rf.fingerprint(text)), want)


if __name__ == "__main__":
    unittest.main()
