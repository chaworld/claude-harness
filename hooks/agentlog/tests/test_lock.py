"""驗收條 13、17（部分）：全域鎖——新鮮鎖逾時放棄、殘留舊鎖清除後正常執行。"""
import os
import time
import unittest

import agentlog
from tests._helpers import cleanup_sandbox, make_sandbox


class LockTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sandbox = make_sandbox()
        self.addCleanup(cleanup_sandbox, self.sandbox)

    def test_acquire_and_release_roundtrip(self) -> None:
        lock_path = self.sandbox.state_dir / ".lock"
        self.assertTrue(agentlog.acquire_lock(lock_path, timeout_seconds=1, stale_seconds=60))
        self.assertTrue(lock_path.exists())
        agentlog.release_lock(lock_path)
        self.assertFalse(lock_path.exists())

    def test_v13_fresh_lock_causes_timeout_false(self) -> None:
        lock_path = self.sandbox.state_dir / ".lock"
        lock_path.write_text(str(os.getpid()), encoding="utf-8")  # 模擬別的行程剛拿到鎖
        start = time.monotonic()
        got = agentlog.acquire_lock(lock_path, timeout_seconds=0.5, stale_seconds=60)
        elapsed = time.monotonic() - start
        self.assertFalse(got)
        self.assertGreaterEqual(elapsed, 0.4)

    def test_v13_stale_lock_is_cleared_and_acquired_quickly(self) -> None:
        lock_path = self.sandbox.state_dir / ".lock"
        lock_path.write_text(str(os.getpid()), encoding="utf-8")
        old_time = time.time() - 120  # 120 秒前：超過 stale_seconds=60，視為殘留
        os.utime(lock_path, (old_time, old_time))
        start = time.monotonic()
        got = agentlog.acquire_lock(lock_path, timeout_seconds=5, stale_seconds=60)
        elapsed = time.monotonic() - start
        self.assertTrue(got)
        self.assertLess(elapsed, 2.0)

    def test_v13_main_returns_0_and_warns_when_lock_held(self) -> None:
        lock_path = self.sandbox.state_dir / ".lock"
        lock_path.write_text(str(os.getpid()), encoding="utf-8")
        config_path = self.sandbox.write_config(lock_timeout_seconds=0.3, stale_lock_seconds=60)
        stdin_path = self.sandbox.write_stdin(
            "stdin.json",
            session_id="lock-test",
            transcript_path=str(self.sandbox.root / "nonexistent.jsonl"),
            cwd=str(self.sandbox.root),
        )
        rc = agentlog.main(
            ["--event", "stop", "--config", str(config_path), "--stdin-file", str(stdin_path)]
        )
        self.assertEqual(rc, 0)
        log_text = (self.sandbox.state_dir / "agentlog.log").read_text(encoding="utf-8")
        self.assertIn("WARNING", log_text)
        # 拿不到鎖就應該直接返回，不該留下任何 session state 檔。
        self.assertFalse((self.sandbox.state_dir / "lock-test.json").exists())


if __name__ == "__main__":
    unittest.main()
