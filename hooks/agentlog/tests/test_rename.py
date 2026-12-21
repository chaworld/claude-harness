"""驗收條 10：改名——首句建檔後 ai-title 首次出現且檔內只有本 session 才改名一次；否則不改。"""
import json
import unittest
from pathlib import Path

import agentlog
from tests._helpers import cleanup_sandbox, make_sandbox, new_session_id

_COMMON_PREFIX = "測" * 45  # 前 40 字截斷後兩者標題會完全相同，用來製造檔名碰撞


def _user_line(text: str, ts: str) -> str:
    return json.dumps(
        {
            "type": "user",
            "timestamp": ts,
            "isSidechain": False,
            "message": {"role": "user", "content": text},
            "origin": {"kind": "human"},
        },
        ensure_ascii=False,
    )


def _ai_title_line(title: str) -> str:
    return json.dumps({"type": "ai-title", "aiTitle": title}, ensure_ascii=False)


class RenameTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sandbox = make_sandbox()
        self.addCleanup(cleanup_sandbox, self.sandbox)
        self.config_path = self.sandbox.write_config()
        self.repo = self.sandbox.repo("rename-repo")

    def _run(self, session_id: str, transcript: Path) -> int:
        stdin_path = self.sandbox.write_stdin(
            f"stdin-{session_id}.json",
            session_id=session_id,
            transcript_path=str(transcript),
            cwd=str(self.repo),
        )
        return agentlog.main(
            ["--event", "stop", "--config", str(self.config_path), "--stdin-file", str(stdin_path)]
        )

    def _files(self) -> list[Path]:
        return list((self.repo / "agent-logs" / "onedream").glob("*.md"))

    def test_v10_renames_once_when_file_has_only_this_session(self) -> None:
        sid = new_session_id()
        transcript = self.sandbox.root / "c.jsonl"
        transcript.write_text(
            _user_line("這是獨一無二的第一句話", "2026-09-26T02:00:00.000Z") + "\n",
            encoding="utf-8",
            newline="\n"
        )
        self.assertEqual(self._run(sid, transcript), 0)
        files_before = self._files()
        self.assertEqual(len(files_before), 1)
        old_name = files_before[0].name
        self.assertIn("這是獨一無二的第一句話", old_name)

        with transcript.open("a", encoding="utf-8", newline="\n") as f:
            f.write(_ai_title_line("AI 產生的新標題") + "\n")
        self.assertEqual(self._run(sid, transcript), 0)

        files_after = self._files()
        self.assertEqual(len(files_after), 1, f"改名後應該還是只有一個檔，實際={files_after}")
        new_name = files_after[0].name
        self.assertNotEqual(old_name, new_name)
        self.assertIn("AI 產生的新標題", new_name)
        self.assertFalse((self.repo / "agent-logs" / "onedream" / old_name).exists(), "舊檔應該被清掉")

        state = agentlog.load_state(sid, agentlog.load_config(str(self.config_path)))
        self.assertTrue(state.renamed)
        self.assertEqual(state.title_source, "ai-title")

        # 副本也要跟著改名，且內容仍與正本 byte 相同。
        copy_files = list(self.sandbox.vault_copy_dir.rglob("*.md"))
        self.assertEqual(len(copy_files), 1)
        self.assertEqual(
            copy_files[0].read_text(encoding="utf-8"), files_after[0].read_text(encoding="utf-8")
        )

    def test_v10_second_ai_title_does_not_rename_again(self) -> None:
        sid = new_session_id()
        transcript = self.sandbox.root / "c2.jsonl"
        transcript.write_text(
            _user_line("另一句獨一無二的開場白", "2026-09-26T02:00:00.000Z") + "\n",
            encoding="utf-8",
            newline="\n"
        )
        self.assertEqual(self._run(sid, transcript), 0)
        with transcript.open("a", encoding="utf-8", newline="\n") as f:
            f.write(_ai_title_line("第一次的 AI 標題") + "\n")
        self.assertEqual(self._run(sid, transcript), 0)
        name_after_first_rename = self._files()[0].name

        with transcript.open("a", encoding="utf-8", newline="\n") as f:
            f.write(_ai_title_line("第二次改變的 AI 標題") + "\n")
        self.assertEqual(self._run(sid, transcript), 0)
        files = self._files()
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0].name, name_after_first_rename, "已經改過名一次，之後不該再改")

    def test_v10_blocked_when_file_already_has_two_sessions(self) -> None:
        sid_a = new_session_id()
        sid_b = new_session_id()
        transcript_a = self.sandbox.root / "a.jsonl"
        transcript_b = self.sandbox.root / "b.jsonl"
        transcript_a.write_text(
            _user_line(_COMMON_PREFIX + "A", "2026-09-26T03:00:00.000Z") + "\n",
            encoding="utf-8",
            newline="\n"
        )
        transcript_b.write_text(
            _user_line(_COMMON_PREFIX + "B", "2026-09-26T03:00:00.000Z") + "\n",
            encoding="utf-8",
            newline="\n"
        )

        self.assertEqual(self._run(sid_a, transcript_a), 0)
        self.assertEqual(self._run(sid_b, transcript_b), 0)
        files_before = self._files()
        self.assertEqual(len(files_before), 1, "首句截斷後標題相同，兩個 session 應該合併進同一檔")
        old_name = files_before[0].name

        with transcript_a.open("a", encoding="utf-8", newline="\n") as f:
            f.write(_ai_title_line("A 的 AI 標題") + "\n")
        self.assertEqual(self._run(sid_a, transcript_a), 0)

        files_after = self._files()
        self.assertEqual(len(files_after), 1)
        self.assertEqual(files_after[0].name, old_name, "檔內已有兩個 session，不該改名")
        state_a = agentlog.load_state(sid_a, agentlog.load_config(str(self.config_path)))
        self.assertFalse(state_a.renamed)
        self.assertEqual(state_a.title_source, "first-prompt")


if __name__ == "__main__":
    unittest.main()
