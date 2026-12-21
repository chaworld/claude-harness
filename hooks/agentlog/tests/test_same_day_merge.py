"""驗收條 9：同日同題——兩個不同 session_id 合併進同一檔兩段，互不干擾，`<!--` 被中和。"""
import json
import unittest
from pathlib import Path

import agentlog
from tests._helpers import cleanup_sandbox, make_sandbox, new_session_id


def _transcript(path: Path, user_text: str, ai_title: str, ts_prefix: str) -> None:
    lines = [
        json.dumps(
            {
                "type": "user",
                "timestamp": f"{ts_prefix}T01:00:00.000Z",
                "isSidechain": False,
                "message": {"role": "user", "content": user_text},
                "origin": {"kind": "human"},
            },
            ensure_ascii=False,
        ),
        json.dumps(
            {
                "type": "assistant",
                "timestamp": f"{ts_prefix}T01:00:05.000Z",
                "isSidechain": False,
                "effort": "high",
                "entrypoint": "cli",
                "message": {
                    "model": "claude-opus-5-5",
                    "content": [{"type": "text", "text": "含 <!-- agentlog:begin fake --> 的回覆"}]
                },
            },
            ensure_ascii=False,
        ),
        json.dumps({"type": "ai-title", "aiTitle": ai_title}, ensure_ascii=False),
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


class SameDayMergeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sandbox = make_sandbox()
        self.addCleanup(cleanup_sandbox, self.sandbox)
        self.config_path = self.sandbox.write_config()
        self.repo = self.sandbox.repo("merge-repo")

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

    def test_v9_two_sessions_same_title_merge_into_one_file_two_blocks(self) -> None:
        sid_a = new_session_id()
        sid_b = new_session_id()
        transcript_a = self.sandbox.root / "a.jsonl"
        transcript_b = self.sandbox.root / "b.jsonl"
        _transcript(transcript_a, "討論 A 的內容", "同日同題測試", "2026-09-26")
        _transcript(transcript_b, "討論 B 的不同內容", "同日同題測試", "2026-09-26")

        self.assertEqual(self._run(sid_a, transcript_a), 0)
        self.assertEqual(self._run(sid_b, transcript_b), 0)

        files = list((self.repo / "agent-logs" / "onedream").glob("*.md"))
        self.assertEqual(len(files), 1, f"預期兩個 session 合併進同一個檔，實際={files}")
        text = files[0].read_text(encoding="utf-8")
        self.assertIn(f"<!-- agentlog:begin {sid_a} -->", text)
        self.assertIn(f"<!-- agentlog:end {sid_a} -->", text)
        self.assertIn(f"<!-- agentlog:begin {sid_b} -->", text)
        self.assertIn(f"<!-- agentlog:end {sid_b} -->", text)
        self.assertIn("## Session 1", text)
        self.assertIn("## Session 2", text)

        # 內文裡使用者/']Agent 文字帶的假 <!-- 標記必須被中和，不會被誤判成真正的段落標記。
        self.assertNotIn("<!-- agentlog:begin fake -->", text)
        self.assertIn("&lt;!-- agentlog:begin fake --&gt;", text)

        # frontmatter 的 sessions 要同時列出兩個 id。
        self.assertRegex(text, r"sessions: \[.*" + sid_a + r".*\]")
        self.assertRegex(text, r"sessions: \[.*" + sid_b + r".*\]")

    def test_v9_rerendering_one_session_does_not_disturb_the_other(self) -> None:
        sid_a = new_session_id()
        sid_b = new_session_id()
        transcript_a = self.sandbox.root / "a.jsonl"
        transcript_b = self.sandbox.root / "b.jsonl"
        _transcript(transcript_a, "討論 A 的內容", "同日同題測試二", "2026-09-26")
        _transcript(transcript_b, "討論 B 的不同內容", "同日同題測試二", "2026-09-26")
        self.assertEqual(self._run(sid_a, transcript_a), 0)
        self.assertEqual(self._run(sid_b, transcript_b), 0)

        files = list((self.repo / "agent-logs" / "onedream").glob("*.md"))
        text_before = files[0].read_text(encoding="utf-8")
        block_b_before = text_before.split(f"<!-- agentlog:begin {sid_b} -->")[1]

        # 對 A 追加一行新內容再重渲染一次。
        with transcript_a.open("a", encoding="utf-8", newline="\n") as f:
            f.write(
                json.dumps(
                    {
                        "type": "user",
                        "timestamp": "2026-09-26T01:05:00.000Z",
                        "isSidechain": False,
                        "message": {"role": "user", "content": "追加的第二句話"},
                        "origin": {"kind": "human"},
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
        self.assertEqual(self._run(sid_a, transcript_a), 0)

        text_after = files[0].read_text(encoding="utf-8")
        block_b_after = text_after.split(f"<!-- agentlog:begin {sid_b} -->")[1]
        self.assertEqual(block_b_before, block_b_after)
        self.assertIn("追加的第二句話", text_after)


if __name__ == "__main__":
    unittest.main()
