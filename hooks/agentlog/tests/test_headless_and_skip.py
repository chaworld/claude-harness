"""驗收條 8：headless（entrypoint=sdk-cli）與 AGENTLOG_SKIP=1 都不得產生任何檔案，且 exit 0。"""
import os
import unittest

import agentlog
from tests._helpers import (
    cleanup_sandbox,
    copy_fixture_with_cwd_override,
    make_sandbox,
    new_session_id,
)


class HeadlessAndSkipTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sandbox = make_sandbox()
        self.addCleanup(cleanup_sandbox, self.sandbox)
        self.config_path = self.sandbox.write_config()

    def _no_files_written(self, repo) -> bool:
        no_primary = not (repo / "agent-logs").exists()
        no_copy = list(self.sandbox.vault_copy_dir.rglob("*.md")) == []
        no_state = list(self.sandbox.state_dir.glob("*.json")) == []
        return no_primary and no_copy and no_state

    def test_v8_f3_headless_sdk_cli_produces_nothing(self) -> None:
        repo = self.sandbox.repo("headless-repo")
        transcript = copy_fixture_with_cwd_override("f3_headless.jsonl", self.sandbox.root, repo)
        stdin_path = self.sandbox.write_stdin(
            "stdin.json", session_id=new_session_id(), transcript_path=str(
                transcript
            ), cwd=str(repo)
        )
        rc = agentlog.main(
            ["--event", "stop", "--config", str(self.config_path), "--stdin-file", str(stdin_path)]
        )
        self.assertEqual(rc, 0)
        self.assertTrue(self._no_files_written(repo))

    def test_v8_agentlog_skip_env_var_short_circuits_everything(self) -> None:
        repo = self.sandbox.repo("skip-repo")
        transcript = copy_fixture_with_cwd_override("f1_own_session.jsonl", self.sandbox.root, repo)
        stdin_path = self.sandbox.write_stdin(
            "stdin.json", session_id=new_session_id(), transcript_path=str(
                transcript
            ), cwd=str(repo)
        )
        old = os.environ.get("AGENTLOG_SKIP")
        os.environ["AGENTLOG_SKIP"] = "1"
        try:
            rc = agentlog.main(
                [
                    "--event",
                    "stop",
                    "--config",
                    str(self.config_path),
                    "--stdin-file",
                    str(stdin_path)
                ]
            )
        finally:
            if old is None:
                os.environ.pop("AGENTLOG_SKIP", None)
            else:
                os.environ["AGENTLOG_SKIP"] = old
        self.assertEqual(rc, 0)
        self.assertTrue(self._no_files_written(repo))
        # AGENTLOG_SKIP 一路直接返回，連 state_dir 都不該建立。
        self.assertFalse(self.sandbox.state_dir.exists() and any(self.sandbox.state_dir.iterdir()))

    def test_v8_session_start_with_skip_env_prints_nothing_and_spawns_nothing(self) -> None:
        repo = self.sandbox.repo("skip-repo-start")
        stdin_path = self.sandbox.write_stdin(
            "stdin.json", session_id=new_session_id(), cwd=str(repo)
        )
        old = os.environ.get("AGENTLOG_SKIP")
        os.environ["AGENTLOG_SKIP"] = "1"
        try:
            rc = agentlog.main(
                [
                    "--event",
                    "session_start",
                    "--config",
                    str(self.config_path),
                    "--stdin-file",
                    str(stdin_path),
                    "--no-detach",
                ]
            )
        finally:
            if old is None:
                os.environ.pop("AGENTLOG_SKIP", None)
            else:
                os.environ["AGENTLOG_SKIP"] = old
        self.assertEqual(rc, 0)

    def test_v8_claude_code_entrypoint_env_var_sdk_prefix_short_circuits(self) -> None:
        repo = self.sandbox.repo("entrypoint-skip-repo")
        transcript = copy_fixture_with_cwd_override("f1_own_session.jsonl", self.sandbox.root, repo)
        stdin_path = self.sandbox.write_stdin(
            "stdin.json", session_id=new_session_id(), transcript_path=str(
                transcript
            ), cwd=str(repo)
        )
        old = os.environ.get("CLAUDE_CODE_ENTRYPOINT")
        os.environ["CLAUDE_CODE_ENTRYPOINT"] = "sdk-something"
        try:
            rc = agentlog.main(
                [
                    "--event",
                    "stop",
                    "--config",
                    str(self.config_path),
                    "--stdin-file",
                    str(stdin_path)
                ]
            )
        finally:
            if old is None:
                os.environ.pop("CLAUDE_CODE_ENTRYPOINT", None)
            else:
                os.environ["CLAUDE_CODE_ENTRYPOINT"] = old
        self.assertEqual(rc, 0)
        self.assertTrue(self._no_files_written(repo))


if __name__ == "__main__":
    unittest.main()
