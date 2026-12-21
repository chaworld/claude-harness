"""H1、H2（2026-09-26 第 3 輪簡化站後追加）：不可信輸入的防護。

- H1：transcript、state 檔、stdin 裡的非物件 JSON 值（``[1]``、``"x"``、``123``）不得中斷
  處理；比照壞行處理——WARNING 只記行號與錯誤類型、略過、繼續。
- H2：session_id 只接受 ``^[0-9A-Za-z][0-9A-Za-z_-]{7,63}$``（涵蓋 UUID），stdin、
  ``--session-id`` 與 transcript 檔名（sweep）三種來源都要驗；不符合時整個事件略過、記 ERROR
  （不記原值）、exit 0，除了 agentlog.log 之外不產生任何檔案。
"""
import json
import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path

import agentlog
from tests._helpers import cleanup_sandbox, make_sandbox, new_session_id, snapshot_tree

# 除了派工單指定的 [1]、"x"、123，另外放兩個獨特標記，用來確認 log 沒有把行內容寫進去。
_JUNK_LINES = ["[1]", '"x"', "123", '["h1-list-marker-7f3a"]', '"h1-string-marker-7f3a"']
_JUNK_MARKERS = ("h1-list-marker-7f3a", "h1-string-marker-7f3a")
_LOG_NAME = str(Path("state") / "agentlog.log")
_SWEEP_SINCE = ["--no-detach", "--since", "2000-01-01"]


def _write_transcript(path: Path, cwd: Path, text: str, junk: list[str] | None = None) -> Path:
    base = {"cwd": str(cwd), "isSidechain": False}
    user = {
        **base,
        "type": "user",
        "timestamp": "2026-09-26T10:00:00.000Z",
        "message": {"role": "user", "content": text},
        "origin": {"kind": "human"},
    }
    assistant = {
        **base,
        "type": "assistant",
        "timestamp": "2026-09-26T10:00:05.000Z",
        "message": {"model": "claude-test", "content": [{"type": "text", "text": f"回覆：{text}"}]},
    }
    lines = [*(junk or []), *(json.dumps(o, ensure_ascii=False) for o in (user, assistant))]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return path


def _main(argv: list[str]) -> int:
    with redirect_stderr(StringIO()):
        return agentlog.main(argv)


class NonObjectJsonLineTests(unittest.TestCase):
    """H1：非物件 JSON 值不得讓 sweep 或 stop 中斷。"""

    def setUp(self) -> None:
        self.sandbox = make_sandbox()
        self.addCleanup(cleanup_sandbox, self.sandbox)
        self.config = str(self.sandbox.write_config())
        self.repo_bad = self.sandbox.repo("h1-bad-repo")
        self.repo_good = self.sandbox.repo("h1-good-repo")
        self.alias = self.sandbox.projects_dir / "C--h1-alias"
        self.log_path = self.sandbox.state_dir / "agentlog.log"

    def _docs(self, repo: Path) -> list[str]:
        docs = (repo / "agent-logs" / "onedream").glob("*.md")
        return [p.read_text(encoding="utf-8") for p in docs]

    def _stop(self, stdin: Path) -> int:
        return _main(["--event", "stop", "--config", self.config, "--stdin-file", str(stdin)])

    def _assert_log_has_warning_without_line_content(self) -> None:
        log_text = self.log_path.read_text(encoding="utf-8")
        self.assertIn("WARNING", log_text)
        for marker in _JUNK_MARKERS:
            self.assertNotIn(marker, log_text)

    def test_h1_sweep_survives_non_object_lines_and_processes_both_transcripts(self) -> None:
        bad_path = self.alias / f"{new_session_id()}.jsonl"
        bad = _write_transcript(bad_path, self.repo_bad, "壞那份的真人訊息", _JUNK_LINES)
        good_path = self.alias / f"{new_session_id()}.jsonl"
        _write_transcript(good_path, self.repo_good, "正常那份的真人訊息")
        self.assertTrue(bad.read_text(encoding="utf-8").startswith("[1]\n"))
        self.assertEqual(_main(["--event", "sweep", "--config", self.config, *_SWEEP_SINCE]), 0)
        bad_docs, good_docs = self._docs(self.repo_bad), self._docs(self.repo_good)
        self.assertEqual(len(bad_docs), 1, "壞那份的其餘行要照常渲染")
        self.assertIn("壞那份的真人訊息", bad_docs[0])
        self.assertEqual(len(good_docs), 1, "正常那份要照常產出紀錄")
        self._assert_log_has_warning_without_line_content()

    def test_h1_stop_on_transcript_with_non_object_lines_renders_the_rest(self) -> None:
        transcript = self.sandbox.root / "bad.jsonl"
        _write_transcript(transcript, self.repo_bad, "stop 也要照常處理", _JUNK_LINES)
        stdin = self.sandbox.write_stdin(
            "stdin.json",
            session_id=new_session_id(),
            transcript_path=str(transcript),
            cwd=str(self.repo_bad),
        )
        self.assertEqual(self._stop(stdin), 0)
        docs = self._docs(self.repo_bad)
        self.assertEqual(len(docs), 1)
        self.assertIn("stop 也要照常處理", docs[0])
        self._assert_log_has_warning_without_line_content()

    def test_h1_non_object_state_file_and_stdin_are_skipped_not_crashed(self) -> None:
        sid = new_session_id()
        (self.sandbox.state_dir / f"{sid}.json").write_text("[1]", encoding="utf-8")
        self.assertIsNone(agentlog.load_state(sid, agentlog.load_config(self.config)))
        transcript = self.sandbox.root / "ok.jsonl"
        _write_transcript(transcript, self.repo_good, "state 壞了也能重建")
        stdin = self.sandbox.write_stdin(
            "stdin.json", session_id=sid, transcript_path=str(transcript), cwd=str(self.repo_good)
        )
        self.assertEqual(self._stop(stdin), 0)
        self.assertIn("state 壞了也能重建", self._docs(self.repo_good)[0])
        not_object = self.sandbox.root / "not-object.json"
        not_object.write_text('["h1-list-marker-7f3a"]', encoding="utf-8")
        self.assertEqual(self._stop(not_object), 0)
        self._assert_log_has_warning_without_line_content()


class SessionIdValidationTests(unittest.TestCase):
    """H2：不合格式的 session_id 一律整個事件略過，只留下 agentlog.log。"""

    BAD_IDS = ("..\\..\\evil", "a/b/c/d/e/f/g/h", "abc-->x<!--", "", "a" * 65)

    def _prepare(self, session_id: str) -> tuple[Path, Path, Path]:
        sandbox = make_sandbox()
        self.addCleanup(cleanup_sandbox, sandbox)
        repo = sandbox.repo("h2-repo")
        transcript = _write_transcript(sandbox.root / "t.jsonl", repo, "H2 測試訊息")
        stdin = sandbox.write_stdin(
            "stdin.json",
            session_id=session_id,
            transcript_path=str(transcript),
            cwd=str(repo),
            reason="other",
        )
        return sandbox.root, sandbox.write_config(), stdin

    def _assert_only_log_created(
        self, root: Path, before: dict[str, tuple[str, int, int]], bad: str
    ) -> None:
        after = snapshot_tree(root)
        self.assertEqual(set(after) - set(before), {_LOG_NAME})
        changed = {k for k in before if before[k] != after.get(k)}
        self.assertLessEqual(changed, {"state"})  # 只有 state 資料夾因為新增 log 而更新 mtime
        self.assertFalse((root / "state" / "..\\..\\evil.json").resolve().exists())
        log_text = (root / "state" / "agentlog.log").read_text(encoding="utf-8")
        self.assertIn("ERROR", log_text)
        if bad:
            self.assertNotIn(bad, log_text)

    def test_h2_invalid_stdin_session_ids_leave_nothing_but_the_log(self) -> None:
        for bad in self.BAD_IDS:
            for event in ("stop", "session_end"):
                with self.subTest(session_id=bad, event=event):
                    root, config, stdin = self._prepare(bad)
                    before = snapshot_tree(root)
                    argv = ["--event", event, "--config", str(config), "--stdin-file", str(stdin)]
                    self.assertEqual(_main(argv), 0)
                    self._assert_only_log_created(root, before, bad)

    def test_h2_invalid_manual_session_id_is_rejected(self) -> None:
        root, config, _ = self._prepare("placeholder-id")
        before = snapshot_tree(root)
        argv = [
            "--transcript",
            str(root / "t.jsonl"),
            "--cwd",
            str(root / "h2-repo"),
            "--session-id",
            "..\\..\\evil",
            "--config",
            str(config),
        ]
        self.assertEqual(_main(argv), 0)
        self._assert_only_log_created(root, before, "..\\..\\evil")

    def test_h2_sweep_skips_invalid_transcript_stem_but_processes_valid_ones(self) -> None:
        sandbox = make_sandbox()
        self.addCleanup(cleanup_sandbox, sandbox)
        repo = sandbox.repo("h2-sweep-repo")
        alias = sandbox.projects_dir / "C--h2-alias"
        good_sid = new_session_id()
        _write_transcript(alias / "bad.stem.name1.jsonl", repo, "檔名不合格式")
        _write_transcript(alias / f"{good_sid}.jsonl", repo, "檔名合格式")
        config = str(sandbox.write_config())
        self.assertEqual(_main(["--event", "sweep", "--config", config, *_SWEEP_SINCE]), 0)
        states = sorted(p.name for p in sandbox.state_dir.glob("*.json"))
        self.assertEqual(states, [f"{good_sid}.json"])
        log_text = (sandbox.state_dir / "agentlog.log").read_text(encoding="utf-8")
        self.assertIn("ERROR", log_text)
        self.assertNotIn("bad.stem.name1", log_text)

    def test_h2_valid_uuid_still_works(self) -> None:
        sid = new_session_id()
        root, config, stdin = self._prepare(sid)
        argv = ["--event", "stop", "--config", str(config), "--stdin-file", str(stdin)]
        self.assertEqual(_main(argv), 0)
        self.assertTrue((root / "state" / f"{sid}.json").exists())
        self.assertEqual(len(list((root / "h2-repo" / "agent-logs" / "onedream").glob("*.md"))), 1)
        self.assertTrue(agentlog._is_valid_session_id(sid))


if __name__ == "__main__":
    unittest.main()
