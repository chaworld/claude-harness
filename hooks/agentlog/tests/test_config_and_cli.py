"""驗收條 17、19：可測試性（--config／環境變數／--stdin-file／--transcript／--dry-run）與隔離。"""
import json
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

import agentlog
from tests._helpers import (
    cleanup_sandbox,
    copy_fixture_with_cwd_override,
    make_sandbox,
    new_session_id,
    snapshot_tree,
)


class ConfigLoadingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sandbox = make_sandbox()
        self.addCleanup(cleanup_sandbox, self.sandbox)

    def test_config_overrides_merge_over_defaults(self) -> None:
        path = self.sandbox.write_config(assistant_max_chars=42)
        config = agentlog.load_config(str(path))
        self.assertEqual(config.assistant_max_chars, 42)
        self.assertEqual(config.title_max_chars, 40)  # 沒覆寫的鍵維持內建預設

    def test_unknown_keys_in_config_file_are_ignored(self) -> None:
        path = self.sandbox.write_config(**{"some_future_key": "value"})
        config = agentlog.load_config(str(path))
        self.assertFalse(hasattr(config, "some_future_key"))

    def test_bad_json_config_raises_agentlogconfigerror(self) -> None:
        path = self.sandbox.root / "bad_config.json"
        path.write_text("{not valid json", encoding="utf-8")
        with self.assertRaises(agentlog.AgentLogConfigError):
            agentlog.load_config(str(path))

    def test_env_var_agentlog_config_is_honored(self) -> None:
        path = self.sandbox.write_config(assistant_max_chars=99)
        old = os.environ.get("AGENTLOG_CONFIG")
        os.environ["AGENTLOG_CONFIG"] = str(path)
        try:
            config = agentlog.load_config(None)
            self.assertEqual(config.assistant_max_chars, 99)
        finally:
            if old is None:
                os.environ.pop("AGENTLOG_CONFIG", None)
            else:
                os.environ["AGENTLOG_CONFIG"] = old

    def test_main_does_not_crash_when_explicit_config_json_is_broken(self) -> None:
        path = self.sandbox.root / "broken.json"
        path.write_text("{not json at all", encoding="utf-8")
        stdin_path = self.sandbox.write_stdin(
            "stdin.json", session_id="x", transcript_path="", cwd=str(self.sandbox.root)
        )
        # 明確指定的 --config 壞掉時，main() 必須安全放棄（exit 0），而且絕對不能
        # 偷偷改用內建的正式 state_dir 預設值去寫檔（那會漏到這台機器的真實路徑）。
        rc = agentlog.main(
            ["--event", "stop", "--config", str(path), "--stdin-file", str(stdin_path)]
        )
        self.assertEqual(rc, 0)
        self.assertEqual(list(self.sandbox.state_dir.glob("*")), [])

    def test_c28_explicit_config_that_does_not_exist_raises_instead_of_using_defaults(self) -> None:
        # 明確指定的設定檔不存在時，絕不能默默改用內建的正式路徑預設值（真實 state_dir）。
        missing = self.sandbox.root / "no-such-config.json"
        with self.assertRaises(agentlog.AgentLogConfigError):
            agentlog.load_config(str(missing))
        old = os.environ.get("AGENTLOG_CONFIG")
        os.environ["AGENTLOG_CONFIG"] = str(missing)
        try:
            with self.assertRaises(agentlog.AgentLogConfigError):
                agentlog.load_config(None)
        finally:
            if old is None:
                os.environ.pop("AGENTLOG_CONFIG", None)
            else:
                os.environ["AGENTLOG_CONFIG"] = old

    def test_c28_main_aborts_when_explicit_config_is_missing(self) -> None:
        missing = self.sandbox.root / "no-such-config.json"
        stdin_path = self.sandbox.write_stdin(
            "stdin.json", session_id="x", transcript_path="", cwd=str(self.sandbox.root)
        )
        before = snapshot_tree(self.sandbox.root)
        argv = ["--event", "stop", "--config", str(missing), "--stdin-file", str(stdin_path)]
        with redirect_stderr(StringIO()) as err:
            rc = agentlog.main(argv)
        self.assertEqual(rc, 0)
        self.assertIn("不存在", err.getvalue())
        self.assertEqual(snapshot_tree(self.sandbox.root), before)


class DefaultStateDirTests(unittest.TestCase):
    """G1（2026-09-26 第 3 輪追加）：正式預設 state_dir 必須在任何 git repo 之外。

    C:\\Users\\USER\\.claude 是 git repo，而且 .gitignore 白名單放行 /hooks；state 若放在
    hooks\\agentlog 底下，使用者一旦 ``git add hooks`` 就會把 state 與 log 收進版控。
    """

    def test_g1_default_state_dir_is_outside_every_git_repo(self) -> None:
        default = str(agentlog._DEFAULT_CONFIG["state_dir"])
        self.assertEqual(default, r"C:\Users\USER\AppData\Local\agentlog\state")
        self.assertIsNone(agentlog.find_git_root(Path(default)))

    def test_g1_shipped_agentlog_json_uses_the_same_state_dir(self) -> None:
        shipped_path = Path(agentlog.__file__).resolve().with_name("agentlog.json")
        shipped = json.loads(shipped_path.read_text(encoding="utf-8"))
        self.assertEqual(shipped["state_dir"], agentlog._DEFAULT_CONFIG["state_dir"])


class DryRunIsolationTests(unittest.TestCase):
    """對應驗收條 17：--dry-run 完全不寫任何檔案。"""

    def setUp(self) -> None:
        self.sandbox = make_sandbox()
        self.addCleanup(cleanup_sandbox, self.sandbox)

    def test_dry_run_prints_markdown_and_writes_nothing(self) -> None:
        repo = self.sandbox.repo("dry-repo")
        # R6：即使是 --dry-run（本來就不寫檔，路由計算安全），仍統一覆寫 cwd 保持一致。
        transcript = copy_fixture_with_cwd_override("f1_own_session.jsonl", self.sandbox.root, repo)
        config_path = self.sandbox.write_config()
        stdin_path = self.sandbox.write_stdin(
            "stdin.json",
            session_id=new_session_id(),
            transcript_path=str(transcript),
            cwd=str(repo),
        )
        buf = StringIO()
        with redirect_stdout(buf):
            rc = agentlog.main(
                [
                    "--event",
                    "stop",
                    "--config",
                    str(config_path),
                    "--stdin-file",
                    str(stdin_path),
                    "--dry-run"
                ]
            )
        self.assertEqual(rc, 0)
        output = buf.getvalue()
        self.assertIn("agent-log", output)
        self.assertIn("### [決策紀錄]", output)
        # 不應該產生任何正本／副本／state 檔。
        self.assertFalse((repo / "agent-logs").exists())
        self.assertEqual(list(self.sandbox.vault_copy_dir.rglob("*.md")), [])
        self.assertEqual(list(self.sandbox.state_dir.glob("*.json")), [])
        self.assertFalse((self.sandbox.state_dir / ".installed").exists())

    def test_dry_run_preview_also_resolves_git_remote(self) -> None:
        # --dry-run 是完整預覽，remote 這種欄位也該跟正式寫檔的結果一致，不能漏算。
        repo = self.sandbox.repo("dry-remote-repo")
        empty_transcript = self.sandbox.root / "empty2.jsonl"
        empty_transcript.write_text("", encoding="utf-8")
        config_path = self.sandbox.write_config()
        stdin_path = self.sandbox.write_stdin(
            "stdin2.json",
            session_id=new_session_id(),
            transcript_path=str(empty_transcript),
            cwd=str(repo),
        )
        buf = StringIO()
        with redirect_stdout(buf):
            rc = agentlog.main(
                [
                    "--event",
                    "stop",
                    "--config",
                    str(config_path),
                    "--stdin-file",
                    str(stdin_path),
                    "--dry-run"
                ]
            )
        self.assertEqual(rc, 0)
        self.assertIn("remote: example.com/nobody/repo", buf.getvalue())

    def test_dry_run_with_exclude_prefix_prints_notice_only(self) -> None:
        repo = self.sandbox.repo("excluded-repo")
        config_path = self.sandbox.write_config(exclude_cwd_prefixes=[str(repo)])
        empty_transcript = self.sandbox.root / "empty.jsonl"
        empty_transcript.write_text("", encoding="utf-8")
        stdin_path = self.sandbox.write_stdin(
            "stdin.json",
            session_id=new_session_id(),
            transcript_path=str(empty_transcript),
            cwd=str(repo),
        )
        buf = StringIO()
        with redirect_stdout(buf):
            rc = agentlog.main(
                [
                    "--event",
                    "stop",
                    "--config",
                    str(config_path),
                    "--stdin-file",
                    str(stdin_path),
                    "--dry-run"
                ]
            )
        self.assertEqual(rc, 0)
        self.assertIn("不會產生任何檔案", buf.getvalue())


class ManualRenderModeTests(unittest.TestCase):
    """對應驗收條 19：--transcript/--cwd/--session-id 手動渲染模式。"""

    def setUp(self) -> None:
        self.sandbox = make_sandbox()
        self.addCleanup(cleanup_sandbox, self.sandbox)

    def test_manual_render_without_hook_stdin(self) -> None:
        repo = self.sandbox.repo("manual-repo")
        # R6：夾具的真實 cwd 一定要覆寫掉，否則會用夾具原本機器的路徑當路由錨點。
        transcript = copy_fixture_with_cwd_override(
            "f4_away_summary.jsonl", self.sandbox.root, repo
        )
        config_path = self.sandbox.write_config()
        rc = agentlog.main(
            [
                "--transcript",
                str(transcript),
                "--cwd",
                str(repo),
                "--session-id",
                new_session_id(),
                "--config",
                str(config_path),
            ]
        )
        self.assertEqual(rc, 0)
        produced = list((repo / "agent-logs" / "onedream").glob("*.md"))
        self.assertEqual(len(produced), 1)

    def test_manual_render_missing_cwd_or_session_id_returns_nonzero(self) -> None:
        transcript = self.sandbox.root / "x.jsonl"
        transcript.write_text("", encoding="utf-8")
        config_path = self.sandbox.write_config()
        rc = agentlog.main(["--transcript", str(transcript), "--config", str(config_path)])
        self.assertNotEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
