"""驗收條 29（F4，2026-09-26 第 3 輪修正）：``--dry-run`` 零寫入。

stop、session_end、session_start、sweep 四種事件乾跑時都不得建立 state、log 檔、鎖、
``.installed``，也不得派生任何子行程（分離的 sweep、git 提醒都算）；沙盒目錄在乾跑前後
的檔案清單必須完全相同。
"""
import shutil
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from unittest import mock

import agentlog
from tests._helpers import (
    cleanup_sandbox,
    copy_fixture_with_cwd_override,
    make_sandbox,
    new_session_id,
    snapshot_tree,
)


class DryRunZeroWriteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sandbox = make_sandbox()
        self.addCleanup(cleanup_sandbox, self.sandbox)
        self.repo = self.sandbox.repo("dry-zero-repo")
        self.session_id = new_session_id()
        alias_dir = self.sandbox.projects_dir / "C--dry-alias"
        self.transcript = copy_fixture_with_cwd_override(
            "f4_away_summary.jsonl", alias_dir, self.repo, new_name=f"{self.session_id}.jsonl"
        )
        self.config_path = self.sandbox.write_config()
        self.stdin_path = self.sandbox.write_stdin(
            "stdin.json",
            session_id=self.session_id,
            transcript_path=str(self.transcript),
            cwd=str(self.repo),
            reason="clear",
        )
        # 全新安裝的樣子：state_dir 根本還不存在，乾跑也不可以把它建出來。
        shutil.rmtree(self.sandbox.state_dir)

    def _dry_run(self, *event_args: str) -> tuple[int, str, str]:
        """乾跑一次 main()；Popen/run 一律換成 mock，任何子行程派生都會被抓到。"""
        before = snapshot_tree(self.sandbox.root)
        out, err = StringIO(), StringIO()
        with mock.patch("subprocess.Popen") as popen, mock.patch("subprocess.run") as run:
            with redirect_stdout(out), redirect_stderr(err):
                rc = agentlog.main([*event_args, *self._common_args(), "--dry-run"])
        self.assertEqual(rc, 0)
        self.assertFalse(popen.called, "乾跑不得派生子行程（Popen）")
        self.assertFalse(run.called, "乾跑不得派生子行程（subprocess.run，例如 git 提醒）")
        self.assertEqual(snapshot_tree(self.sandbox.root), before, "沙盒目錄在乾跑前後必須完全相同")
        self.assertFalse(self.sandbox.state_dir.exists(), "乾跑不得建立 state_dir")
        return rc, out.getvalue(), err.getvalue()

    def _common_args(self) -> list[str]:
        return ["--config", str(self.config_path), "--stdin-file", str(self.stdin_path)]

    def test_c29_stop_dry_run_prints_preview_and_writes_nothing(self) -> None:
        _, out, _ = self._dry_run("--event", "stop")
        self.assertIn("### [決策紀錄]", out)

    def test_c29_session_end_dry_run_prints_preview_and_writes_nothing(self) -> None:
        _, out, _ = self._dry_run("--event", "session_end")
        self.assertIn("### [決策紀錄]", out)

    def test_c29_session_start_dry_run_runs_sweep_inline_without_spawning(self) -> None:
        # 不帶 --no-detach（正式 hook 的呼叫方式）：乾跑時也不能派生分離的 sweep 子行程，
        # 而是在前景乾跑 sweep；--since 讓 sweep 真的去渲染這份 transcript。
        _, out, _ = self._dry_run("--event", "session_start", "--since", "2000-01-01")
        self.assertIn("### [決策紀錄]", out)

    def test_c29_session_start_dry_run_without_installed_marker(self) -> None:
        _, _, err = self._dry_run("--event", "session_start")
        self.assertIn(".installed", err)

    def test_c29_sweep_dry_run_with_since_renders_preview(self) -> None:
        _, out, _ = self._dry_run("--event", "sweep", "--no-detach", "--since", "2000-01-01")
        self.assertIn("### [決策紀錄]", out)

    def test_c29_sweep_dry_run_without_installed_marker_does_not_create_it(self) -> None:
        _, _, err = self._dry_run("--event", "sweep")
        self.assertIn(".installed", err)

    def test_c29_dry_run_logs_only_to_stderr(self) -> None:
        # 讓 transcript 路徑不存在，逼出一條 WARNING：乾跑時它只能出現在 stderr。
        self.stdin_path = self.sandbox.write_stdin(
            "stdin-missing.json",
            session_id=new_session_id(),
            transcript_path=str(self.sandbox.root / "missing.jsonl"),
            cwd=str(self.repo),
        )
        _, _, err = self._dry_run("--event", "stop")
        self.assertIn("WARNING", err)

    def test_c29_existing_state_dir_is_left_byte_for_byte_identical(self) -> None:
        # 已經裝好（state_dir 有 .installed 與既有 state）時，乾跑同樣一個位元組都不能動。
        rc = agentlog.main(["--event", "stop", *self._common_args()])
        self.assertEqual(rc, 0)
        self.assertTrue((self.sandbox.state_dir / f"{self.session_id}.json").exists())
        for event_args in (
            ("--event", "stop"),
            ("--event", "session_end"),
            ("--event", "session_start", "--since", "2000-01-01"),
            ("--event", "sweep", "--since", "2000-01-01"),
        ):
            with self.subTest(event=event_args[1]):
                before = snapshot_tree(self.sandbox.root)
                with mock.patch("subprocess.Popen") as popen, mock.patch("subprocess.run") as run:
                    with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                        rc = agentlog.main([*event_args, *self._common_args(), "--dry-run"])
                self.assertEqual(rc, 0)
                self.assertFalse(popen.called)
                self.assertFalse(run.called)
                self.assertEqual(snapshot_tree(self.sandbox.root), before)


if __name__ == "__main__":
    unittest.main()
