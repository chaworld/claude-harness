"""端到端：F4（含 away_summary 與帶 ANSI 逃逸碼的 /config stdout）與 golden 檔逐字比對。"""
import unittest

import agentlog
from tests._helpers import GOLDEN_DIR, cleanup_sandbox, copy_fixture_with_cwd_override, make_sandbox

F4_SESSION_ID = "04bb5bdd-e4af-4148-8778-4494db32c6e3"


class F4GoldenTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sandbox = make_sandbox()
        self.addCleanup(cleanup_sandbox, self.sandbox)
        self.config_path = self.sandbox.write_config()
        self.repo = self.sandbox.repo("repo")
        # R6：路由錨點採信 transcript 自己的 cwd，一律覆寫成沙盒路徑（見 _helpers.py 警告）。
        self.transcript = copy_fixture_with_cwd_override(
            "f4_away_summary.jsonl", self.sandbox.root, self.repo
        )
        stdin_path = self.sandbox.write_stdin(
            "stdin.json", session_id=F4_SESSION_ID, transcript_path=str(
                self.transcript
            ), cwd=str(self.repo)
        )
        rc = agentlog.main(
            ["--event", "stop", "--config", str(self.config_path), "--stdin-file", str(stdin_path)]
        )
        self.assertEqual(rc, 0)
        primary_candidates = list((self.repo / "agent-logs" / "onedream").glob("*.md"))
        self.assertEqual(len(primary_candidates), 1)
        self.doc = primary_candidates[0].read_text(encoding="utf-8")
        self.normalized = self.doc.replace(str(self.repo), "{REPO_ROOT}")

    def test_v1_matches_golden_exactly(self) -> None:
        golden = (GOLDEN_DIR / "f4_away_summary.golden.md").read_text(encoding="utf-8")
        self.assertEqual(self.normalized, golden)

    def test_v11_away_summary_header_field(self) -> None:
        self.assertIn("自動回顧（Claude Code 產生）：目標是追查 harness 修正提案的進度", self.doc)
        self.assertNotIn("disable recaps", self.doc)

    def test_ansi_escape_codes_never_leak_into_output(self) -> None:
        self.assertNotIn("\x1b", self.doc)
        self.assertIn("Set output style to Table First", self.doc)

    def test_tool_overflow_summary_present(self) -> None:
        self.assertIn("…另 6 次（Bash×6）", self.doc)


if __name__ == "__main__":
    unittest.main()
