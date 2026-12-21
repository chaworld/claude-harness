"""驗收條 16：效能——把 F1 放大成 ≥5 MB 的 transcript，`--event stop` 首次全檔處理在 3 秒內完成。"""
import time
import unittest
from pathlib import Path

import agentlog
from tests._helpers import (
    cleanup_sandbox,
    copy_fixture_with_cwd_override,
    make_sandbox,
    new_session_id,
)

_TARGET_BYTES = 5 * 1024 * 1024


def _build_oversized_transcript(dest: Path, sandbox_root: Path, repo: Path) -> int:
    """把 F1 內容（cwd 已覆寫成沙盒路徑，見 R6 的隔離警告）重複貼上直到 >= 5 MB。

    Returns:
        最終檔案大小（bytes）。
    """
    sanitized = copy_fixture_with_cwd_override(
        "f1_own_session.jsonl", sandbox_root, repo, new_name="_perf_base.jsonl"
    )
    source_bytes = sanitized.read_bytes()
    if not source_bytes.endswith(b"\n"):
        source_bytes += b"\n"
    repeats = (_TARGET_BYTES // len(source_bytes)) + 1
    with dest.open("wb") as f:
        for _ in range(repeats):
            f.write(source_bytes)
    return dest.stat().st_size


class PerformanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sandbox = make_sandbox()
        self.addCleanup(cleanup_sandbox, self.sandbox)

    def test_v16_five_megabyte_transcript_processed_within_3_seconds(self) -> None:
        repo = self.sandbox.repo("perf-repo")
        transcript = self.sandbox.root / "big.jsonl"
        size = _build_oversized_transcript(transcript, self.sandbox.root, repo)
        self.assertGreaterEqual(size, _TARGET_BYTES, "測試前提：檔案要真的 >= 5 MB")

        config_path = self.sandbox.write_config()
        stdin_path = self.sandbox.write_stdin(
            "stdin.json",
            session_id=new_session_id(),
            transcript_path=str(transcript),
            cwd=str(repo),
        )

        start = time.perf_counter()
        rc = agentlog.main(
            ["--event", "stop", "--config", str(config_path), "--stdin-file", str(stdin_path)]
        )
        elapsed = time.perf_counter() - start

        print(f"[performance] 5MB+ transcript ({size} bytes) 首次全檔處理耗時 {elapsed:.3f} 秒")
        self.assertEqual(rc, 0)
        self.assertLess(elapsed, 3.0, f"預期 3 秒內完成，實際 {elapsed:.3f} 秒")


if __name__ == "__main__":
    unittest.main()
