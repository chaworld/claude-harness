"""驗收條 5：增量 offset——分批餵行結果需與一次跑完整檔 byte 相同；尾行無換行不推進。"""
import hashlib
import json
import unittest
from pathlib import Path

import agentlog
from tests._helpers import cleanup_sandbox, make_sandbox, new_session_id


def _line(t: str, ts: str, text: str) -> str:
    # 刻意不帶 cwd 欄位：這些合成測試資料只關心 offset／輪次邏輯，R6 的路由錨點
    # 會在 transcript 沒有 cwd 時，正確退回這次事件呼叫端提供的 cwd（見 _run_stop）。
    obj = {
        "type": "user" if t == "user" else "assistant",
        "timestamp": ts,
        "isSidechain": False,
        "version": "2.1.283",
        "gitBranch": "main",
    }
    if t == "user":
        obj["message"] = {"role": "user", "content": text}
        obj["origin"] = {"kind": "human"}
    else:
        obj["message"] = {"model": "claude-opus-5-5", "content": [{"type": "text", "text": text}]}
        obj["effort"] = "high"
        obj["entrypoint"] = "cli"
    return json.dumps(obj, ensure_ascii=False)


def _build_lines() -> list[str]:
    lines = []
    for i in range(6):
        lines.append(_line("user", f"2026-09-26T08:0{i}:00.000Z", f"使用者第 {i} 句話"))
        lines.append(_line("assistant", f"2026-09-26T08:0{i}:05.000Z", f"Agent 回覆第 {i} 次"))
    return lines


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class IncrementalOffsetTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sandbox = make_sandbox()
        self.addCleanup(cleanup_sandbox, self.sandbox)
        self.config_path = self.sandbox.write_config()
        self.lines = _build_lines()

    def _run_stop(self, session_id: str, transcript_path: Path, repo: Path) -> int:
        stdin_path = self.sandbox.write_stdin(
            f"stdin-{session_id}.json",
            session_id=session_id,
            transcript_path=str(transcript_path),
            cwd=str(repo),
        )
        return agentlog.main(
            ["--event", "stop", "--config", str(self.config_path), "--stdin-file", str(stdin_path)]
        )

    def _primary_path(self, repo: Path) -> Path:
        candidates = list((repo / "agent-logs" / "onedream").glob("*.md"))
        self.assertEqual(len(candidates), 1, f"預期恰好 1 個正本檔，實際={candidates}")
        return candidates[0]

    def test_v5_split_feed_matches_single_shot(self) -> None:
        # 用兩個各自獨立的沙盒（各自的 state_dir），但假 repo 都叫 "repo"，
        # 這樣兩邊算出的 project 名稱一致，扣掉絕對路徑前綴後兩份文件應逐字相同。
        sandbox_a = make_sandbox()
        self.addCleanup(cleanup_sandbox, sandbox_a)
        sandbox_b = make_sandbox()
        self.addCleanup(cleanup_sandbox, sandbox_b)
        config_a = sandbox_a.write_config()
        config_b = sandbox_b.write_config()

        def run(config_path: Path, session_id: str, transcript_path: Path, repo: Path) -> int:
            stdin_path = transcript_path.with_suffix(".stdin.json")
            stdin_path.write_text(
                json.dumps(
                    {
                        "session_id": session_id,
                        "transcript_path": str(transcript_path),
                        "cwd": str(repo)
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            return agentlog.main(
                ["--event", "stop", "--config", str(config_path), "--stdin-file", str(stdin_path)]
            )

        # 一次跑完整檔。
        repo_a = sandbox_a.repo("repo")
        transcript_a = sandbox_a.root / "full.jsonl"
        transcript_a.write_text("\n".join(self.lines) + "\n", encoding="utf-8", newline="\n")
        sid = new_session_id()
        self.assertEqual(run(config_a, sid, transcript_a, repo_a), 0)
        full_doc = self._primary_path(repo_a).read_text(encoding="utf-8")

        # 分兩批餵同一個 session_id：先一半，再補齊剩下的行。
        repo_b = sandbox_b.repo("repo")
        transcript_b = sandbox_b.root / "split.jsonl"
        half = len(self.lines) // 2
        transcript_b.write_text("\n".join(self.lines[:half]) + "\n", encoding="utf-8", newline="\n")
        self.assertEqual(run(config_b, sid, transcript_b, repo_b), 0)
        with transcript_b.open("a", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(self.lines[half:]) + "\n")
        self.assertEqual(run(config_b, sid, transcript_b, repo_b), 0)
        split_doc = self._primary_path(repo_b).read_text(encoding="utf-8")

        # 兩邊假 repo 只有暫存目錄前綴不同（都叫 "repo"），去掉各自的絕對路徑前綴後應逐字相同。
        self.assertEqual(
            full_doc.replace(str(repo_a), "REPO"), split_doc.replace(str(repo_b), "REPO")
        )

    def test_v5_third_run_with_no_new_lines_keeps_hash_unchanged(self) -> None:
        repo = self.sandbox.repo("repo-idem")
        transcript = self.sandbox.root / "idem.jsonl"
        transcript.write_text("\n".join(self.lines) + "\n", encoding="utf-8", newline="\n")
        sid = new_session_id()
        self.assertEqual(self._run_stop(sid, transcript, repo), 0)
        path = self._primary_path(repo)
        hash1 = _sha256(path)
        self.assertEqual(self._run_stop(sid, transcript, repo), 0)
        hash2 = _sha256(path)
        self.assertEqual(hash1, hash2)

    def test_v5_trailing_line_without_newline_is_not_consumed(self) -> None:
        repo = self.sandbox.repo("repo-partial")
        transcript = self.sandbox.root / "partial.jsonl"
        # 前兩行完整、第三行沒有結尾換行（模擬寫到一半）。
        content = "\n".join(self.lines[:2]) + "\n" + self.lines[2]
        transcript.write_text(content, encoding="utf-8", newline="\n")
        sid = new_session_id()
        self.assertEqual(self._run_stop(sid, transcript, repo), 0)
        state = agentlog.load_state(sid, agentlog.load_config(str(self.config_path)))
        self.assertIsNotNone(state)
        expected_offset = len(("\n".join(self.lines[:2]) + "\n").encode("utf-8"))
        self.assertEqual(state.offset, expected_offset)
        self.assertEqual(len(state.turns), 1)  # 只有第一組 user+assistant 中的 user 起了一輪

        # 補上換行與後續內容，offset 應該推進並處理到第三行。
        with transcript.open("a", encoding="utf-8", newline="\n") as f:
            f.write("\n")
        self.assertEqual(self._run_stop(sid, transcript, repo), 0)
        state2 = agentlog.load_state(sid, agentlog.load_config(str(self.config_path)))
        self.assertEqual(state2.offset, len(content.encode("utf-8")) + 1)
        self.assertEqual(len(state2.turns), 2)

    def test_bad_json_line_is_skipped_but_offset_advances_past_it(self) -> None:
        repo = self.sandbox.repo("repo-badjson")
        transcript = self.sandbox.root / "bad.jsonl"
        lines = [self.lines[0], "{this is not valid json", self.lines[1]]
        transcript.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
        sid = new_session_id()
        self.assertEqual(self._run_stop(sid, transcript, repo), 0)
        state = agentlog.load_state(sid, agentlog.load_config(str(self.config_path)))
        self.assertEqual(state.offset, len(("\n".join(lines) + "\n").encode("utf-8")))
        self.assertEqual(len(state.turns), 1)


class ProvisionalConclusionTests(unittest.TestCase):
    """對應驗收條 14：Stop 的 last_assistant_message 暫代與取代（Stop 競態）。"""

    def setUp(self) -> None:
        self.sandbox = make_sandbox()
        self.addCleanup(cleanup_sandbox, self.sandbox)
        self.config_path = self.sandbox.write_config()
        self.repo = self.sandbox.repo("provisional-repo")
        self.sid = new_session_id()
        self.transcript = self.sandbox.root / "provisional.jsonl"

    def _run_stop(self, last_assistant_message: str = "") -> int:
        payload: dict[str, object] = {
            "session_id": self.sid,
            "transcript_path": str(self.transcript),
            "cwd": str(self.repo),
        }
        if last_assistant_message:
            payload["last_assistant_message"] = last_assistant_message
        stdin_path = self.sandbox.root / "stop.json"
        stdin_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return agentlog.main(
            ["--event", "stop", "--config", str(self.config_path), "--stdin-file", str(stdin_path)]
        )

    def _doc(self) -> str:
        files = list((self.repo / "agent-logs" / "onedream").glob("*.md"))
        self.assertEqual(len(files), 1)
        return files[0].read_text(encoding="utf-8")

    def test_v14_uses_stdin_reply_when_transcript_has_no_assistant_text_yet(self) -> None:
        # transcript 目前只有真人那一句，assistant 的正式回覆還沒寫進 transcript。
        self.transcript.write_text(
            _line(
                "user", "2026-09-26T09:00:00.000Z", "先問一句話"
            ) + "\n", encoding="utf-8", newline="\n"
        )
        self.assertEqual(self._run_stop(last_assistant_message="（暫代）這是 stdin 給的暫時回覆"), 0)
        doc = self._doc()
        self.assertIn("（暫代）這是 stdin 給的暫時回覆", doc)

        state = agentlog.load_state(self.sid, agentlog.load_config(str(self.config_path)))
        self.assertEqual(state.turns[-1].provisional_text, "（暫代）這是 stdin 給的暫時回覆")
        self.assertEqual(state.turns[-1].agent_texts, [])

    def test_v14_real_transcript_text_replaces_the_provisional_one(self) -> None:
        self.transcript.write_text(
            _line(
                "user", "2026-09-26T09:00:00.000Z", "先問一句話"
            ) + "\n", encoding="utf-8", newline="\n"
        )
        self.assertEqual(self._run_stop(last_assistant_message="（暫代）先頂著"), 0)
        self.assertIn("（暫代）先頂著", self._doc())

        # transcript 補上正式的 assistant 回覆之後再跑一次 Stop：暫代文字應該被取代掉。
        with self.transcript.open("a", encoding="utf-8", newline="\n") as f:
            f.write(_line("assistant", "2026-09-26T09:00:05.000Z", "這是正式的完整回覆") + "\n")
        self.assertEqual(self._run_stop(), 0)
        doc = self._doc()
        self.assertIn("這是正式的完整回覆", doc)
        self.assertNotIn("（暫代）先頂著", doc)

        state = agentlog.load_state(self.sid, agentlog.load_config(str(self.config_path)))
        self.assertIsNone(state.turns[-1].provisional_text)


if __name__ == "__main__":
    unittest.main()
