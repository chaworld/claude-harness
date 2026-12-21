"""端到端：F5（含 api_error 的真實 transcript；原始 entrypoint 是 sdk-cli，夾具已патched 成 cli）。"""
import unittest

import agentlog
from tests._helpers import cleanup_sandbox, copy_fixture_with_cwd_override, make_sandbox

F5_SESSION_ID = "1925ed24-b173-4b0f-8574-3ce7c53aa5ce"


class F5ApiErrorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sandbox = make_sandbox()
        self.addCleanup(cleanup_sandbox, self.sandbox)
        self.config_path = self.sandbox.write_config()
        self.repo = self.sandbox.repo("repo")
        # R6：夾具原始 cwd 是這台機器真的存在的 D:\onedream（使用者的 vault git repo！），
        # 一定要覆寫成沙盒路徑，否則會把測試檔案寫進真實 vault repo。
        self.transcript = copy_fixture_with_cwd_override(
            "f5_api_error.jsonl", self.sandbox.root, self.repo
        )
        stdin_path = self.sandbox.write_stdin(
            "stdin.json", session_id=F5_SESSION_ID, transcript_path=str(
                self.transcript
            ), cwd=str(self.repo)
        )
        self.rc = agentlog.main(
            ["--event", "stop", "--config", str(self.config_path), "--stdin-file", str(stdin_path)]
        )
        primary_candidates = list((self.repo / "agent-logs" / "onedream").glob("*.md"))
        self.primary_candidates = primary_candidates
        self.doc = primary_candidates[0].read_text(encoding="utf-8") if primary_candidates else ""

    def test_v11_patched_entrypoint_is_not_treated_as_headless(self) -> None:
        # 夾具已把 entrypoint 由 sdk-cli 改成 cli，所以這個 session 應該正常產生檔案。
        self.assertEqual(self.rc, 0)
        self.assertEqual(len(self.primary_candidates), 1)
        self.assertIn("介面：cli", self.doc)

    def test_v11_api_error_event_rendered(self) -> None:
        self.assertIn("⚠ API 錯誤：", self.doc)
        # 兩種真實錯誤訊息其中一種應該出現（依 error.formatted 優先）。
        self.assertTrue(
            "Connection dropped (ECONNRESET)" in self.doc
            or "Can't reach the API server" in self.doc
        )

    def test_tool_result_content_never_leaks(self) -> None:
        # tool_result 區塊的原始內容已在夾具階段換成 "<trimmed>"；不論如何都不該以
        # tool_use_id 這種只會出現在 tool_result 附近的鍵名洩漏到渲染輸出。
        self.assertNotIn("tool_use_id", self.doc)


if __name__ == "__main__":
    unittest.main()
