"""端到端：F2（含使用者中斷標記與 away_summary 的真實 transcript）與 golden 檔逐字比對。"""
import unittest

import agentlog
from tests._helpers import GOLDEN_DIR, cleanup_sandbox, copy_fixture_with_cwd_override, make_sandbox

F2_SESSION_ID = "4ca1ee43-adb8-4f8a-bca8-1db186df758e"


class F2GoldenTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sandbox = make_sandbox()
        self.addCleanup(cleanup_sandbox, self.sandbox)
        self.config_path = self.sandbox.write_config()
        self.repo = self.sandbox.repo("repo")
        # R6：路由錨點採信 transcript 自己的 cwd，夾具原始 cwd 是這台機器真的存在的
        # D:\iron-people（還真的是個 git repo！），一定要覆寫成沙盒路徑才能用。
        self.transcript = copy_fixture_with_cwd_override(
            "f2_interrupt.jsonl", self.sandbox.root, self.repo
        )
        stdin_path = self.sandbox.write_stdin(
            "stdin.json", session_id=F2_SESSION_ID, transcript_path=str(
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
        golden = (GOLDEN_DIR / "f2_interrupt.golden.md").read_text(encoding="utf-8")
        self.assertEqual(self.normalized, golden)

    def test_v11_interrupt_marker_present(self) -> None:
        self.assertIn("⏹ 使用者中斷", self.doc)

    def test_v11_away_summary_in_header_without_disable_suffix(self) -> None:
        self.assertIn("自動回顧（Claude Code 產生）", self.doc)
        self.assertNotIn("(disable recaps in /config)", self.doc)

    def test_notify_marker_from_untruncated_text_drives_outcome(self) -> None:
        # 結論在畫面上被截到 500 字，但〔推播〕標記在原文更後面，結局仍要抓得到。
        self.assertIn("結局：✅", self.doc)


if __name__ == "__main__":
    unittest.main()
