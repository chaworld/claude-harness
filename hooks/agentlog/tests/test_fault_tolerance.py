"""驗收條 13：容錯——stdin 不是 JSON、transcript 不存在，都要 exit 0、留 log、不留半成品檔。"""
import unittest

import agentlog
from tests._helpers import cleanup_sandbox, make_sandbox, new_session_id


class FaultToleranceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sandbox = make_sandbox()
        self.addCleanup(cleanup_sandbox, self.sandbox)
        self.config_path = self.sandbox.write_config()

    def _log_text(self) -> str:
        log_path = self.sandbox.state_dir / "agentlog.log"
        return log_path.read_text(encoding="utf-8") if log_path.exists() else ""

    def test_v13_stdin_not_json_returns_0_and_warns(self) -> None:
        stdin_path = self.sandbox.root / "not_json.txt"
        stdin_path.write_text("this is not json at all {{{", encoding="utf-8")
        rc = agentlog.main(
            ["--event", "stop", "--config", str(self.config_path), "--stdin-file", str(stdin_path)]
        )
        self.assertEqual(rc, 0)
        self.assertIn("WARNING", self._log_text())
        self.assertEqual(list(self.sandbox.state_dir.glob("*.json")), [])

    def test_v13_empty_stdin_file_returns_0_without_crashing(self) -> None:
        stdin_path = self.sandbox.root / "empty.json"
        stdin_path.write_text("", encoding="utf-8")
        rc = agentlog.main(
            ["--event", "stop", "--config", str(self.config_path), "--stdin-file", str(stdin_path)]
        )
        self.assertEqual(rc, 0)

    def test_v13_nonexistent_transcript_path_returns_0_no_partial_files(self) -> None:
        repo = self.sandbox.repo("fault-repo")
        sid = new_session_id()
        stdin_path = self.sandbox.write_stdin(
            "stdin.json",
            session_id=sid,
            transcript_path=str(self.sandbox.root / "does_not_exist.jsonl"),
            cwd=str(repo),
        )
        rc = agentlog.main(
            ["--event", "stop", "--config", str(self.config_path), "--stdin-file", str(stdin_path)]
        )
        self.assertEqual(rc, 0)
        self.assertIn("WARNING", self._log_text())
        self.assertFalse((repo / "agent-logs").exists())
        self.assertEqual(list(self.sandbox.state_dir.glob(f"{sid}.json")), [])

    def test_v13_session_end_with_nonexistent_transcript_still_exits_0(self) -> None:
        sid = new_session_id()
        stdin_path = self.sandbox.write_stdin(
            "stdin.json",
            session_id=sid,
            transcript_path=str(self.sandbox.root / "gone.jsonl"),
            cwd=str(self.sandbox.root),
            reason="other",
        )
        rc = agentlog.main(
            [
                "--event",
                "session_end",
                "--config",
                str(self.config_path),
                "--stdin-file",
                str(stdin_path)
            ]
        )
        self.assertEqual(rc, 0)

    def test_v13_malformed_json_config_file_does_not_crash_main(self) -> None:
        bad_config = self.sandbox.root / "malformed.json"
        bad_config.write_text("{ 'single': 'quotes are not valid json' }", encoding="utf-8")
        stdin_path = self.sandbox.write_stdin(
            "stdin.json", session_id=new_session_id(), transcript_path="", cwd=str(
                self.sandbox.root
            )
        )
        rc = agentlog.main(
            ["--event", "stop", "--config", str(bad_config), "--stdin-file", str(stdin_path)]
        )
        self.assertEqual(rc, 0)
        # 壞掉的 --config 必須安全放棄，不可以改用內建的正式 state_dir 預設值寫檔。
        self.assertEqual(list(self.sandbox.state_dir.glob("*")), [])

    def test_v13_no_temp_files_left_behind_after_a_normal_write(self) -> None:
        repo = self.sandbox.repo("tmp-check-repo")
        from tests._helpers import copy_fixture_with_cwd_override

        # R6：夾具真實 cwd 一定要覆寫成沙盒路徑，避免寫進夾具原本機器上的真實目錄。
        transcript = copy_fixture_with_cwd_override(
            "f4_away_summary.jsonl", self.sandbox.root, repo
        )
        stdin_path = self.sandbox.write_stdin(
            "stdin.json", session_id=new_session_id(), transcript_path=str(
                transcript
            ), cwd=str(repo)
        )
        rc = agentlog.main(
            ["--event", "stop", "--config", str(self.config_path), "--stdin-file", str(stdin_path)]
        )
        self.assertEqual(rc, 0)
        leftover_tmp = list(repo.rglob("*.tmp*")) + list(
            self.sandbox.vault_copy_dir.rglob("*.tmp*")
        )
        self.assertEqual(leftover_tmp, [])
        self.assertFalse((self.sandbox.state_dir / ".lock").exists())


if __name__ == "__main__":
    unittest.main()
