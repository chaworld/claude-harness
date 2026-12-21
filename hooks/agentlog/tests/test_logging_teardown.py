"""驗收條 31（F6，2026-09-26 第 3 輪修正）：log handler 生命週期。

以前 ``main()`` 結束後 RotatingFileHandler 一直開著；Windows 上開著的檔案刪不掉，測試的
tearDown 又用 ``ignore_errors=True`` 默默失敗，於是 %TEMP% 累積了 567 個只剩
``state\\agentlog.log`` 的殘留目錄。現在 ``main()`` 每次結束（含例外路徑）都要關閉並移除
自己掛上的 handler，而且不能動到別人掛在同一個 logger 上的 handler。
"""
import logging
import os
import shutil
import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from unittest import mock

import agentlog
from tests._helpers import cleanup_sandbox, make_sandbox, new_session_id


def _own_handlers() -> list[logging.Handler]:
    handlers = logging.getLogger("agentlog").handlers
    return [h for h in handlers if (h.get_name() or "").startswith("agentlog-")]


class LoggingTeardownTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sandbox = make_sandbox()
        self.addCleanup(cleanup_sandbox, self.sandbox)
        self.config_path = self.sandbox.write_config()
        # transcript 不存在 → 一定會寫一條 WARNING 進 state\agentlog.log。
        self.stdin_path = self.sandbox.write_stdin(
            "stdin.json",
            session_id=new_session_id(),
            transcript_path=str(self.sandbox.root / "missing.jsonl"),
            cwd=str(self.sandbox.root),
        )
        self.log_path = self.sandbox.state_dir / "agentlog.log"

    def _main(self, config_path: Path | None = None) -> int:
        config = str(config_path or self.config_path)
        stdin_file = str(self.stdin_path)
        return agentlog.main(["--event", "stop", "--config", config, "--stdin-file", stdin_file])

    def test_c31_handlers_closed_and_log_file_deletable_after_normal_run(self) -> None:
        self.assertEqual(self._main(), 0)
        self.assertEqual(_own_handlers(), [])
        self.assertIn("WARNING", self.log_path.read_text(encoding="utf-8"))
        os.remove(self.log_path)  # Windows 上 handle 沒關的話這裡會丟 PermissionError
        self.assertFalse(self.log_path.exists())

    def test_c31_handlers_closed_even_when_the_event_raises(self) -> None:
        with mock.patch.object(agentlog, "_run_stop", side_effect=RuntimeError("boom-for-test")):
            rc = self._main()
        self.assertEqual(rc, 0)
        self.assertEqual(_own_handlers(), [])
        log_text = self.log_path.read_text(encoding="utf-8")
        self.assertIn("未預期例外", log_text)
        self.assertIn("RuntimeError", log_text)
        # G3：例外訊息可能夾帶內容，log 只記錯誤類型與出錯位置。
        self.assertNotIn("boom-for-test", log_text)
        os.remove(self.log_path)
        self.assertFalse(self.log_path.exists())

    def test_c31_whole_sandbox_is_deletable_right_after_main(self) -> None:
        sandbox = make_sandbox()
        self.addCleanup(lambda: sandbox.root.exists() and cleanup_sandbox(sandbox))
        stdin_path = sandbox.write_stdin(
            "stdin.json",
            session_id=new_session_id(),
            transcript_path=str(sandbox.root / "missing.jsonl"),
            cwd=str(sandbox.root),
        )
        config = str(sandbox.write_config())
        rc = agentlog.main(["--event", "stop", "--config", config, "--stdin-file", str(stdin_path)])
        self.assertEqual(rc, 0)
        self.assertTrue((sandbox.state_dir / "agentlog.log").exists())
        # 刻意不用 cleanup_sandbox（它會先替 main() 收 handler），直接刪：main() 沒收好
        # handler 的話，Windows 上這行會丟 PermissionError。
        shutil.rmtree(sandbox.root)
        self.assertFalse(sandbox.root.exists())

    def test_c31_foreign_handlers_on_the_same_logger_are_left_alone(self) -> None:
        with self.assertLogs("agentlog", level="WARNING") as captured:
            self.assertEqual(self._main(), 0)
        self.assertTrue(any("transcript 不存在" in line for line in captured.output))
        self.assertEqual(_own_handlers(), [])

    def test_c31_config_error_path_also_leaves_no_handlers(self) -> None:
        config_path = self.sandbox.write_config(state_dir="relative-state")
        with redirect_stderr(StringIO()) as err:
            rc = self._main(config_path)
        self.assertEqual(rc, 0)
        self.assertIn("ERROR", err.getvalue())
        self.assertEqual(_own_handlers(), [])


if __name__ == "__main__":
    unittest.main()
