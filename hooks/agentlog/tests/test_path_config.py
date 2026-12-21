"""驗收條 28（F3，2026-09-26 第 3 輪修正）：路徑型設定。

- ``vault_copy_dir`` 設成空字串：完全不寫副本，行程目前工作目錄也不能冒出任何檔案。
- ``vault_root``、``vault_copy_dir``（非空時）、``state_dir``、``projects_dir`` 任一為相對
  路徑（含空字串）：整個事件安全放棄——exit 0、stderr 有 ERROR、不寫任何檔案。
"""
import json
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

import agentlog
from tests._helpers import Sandbox, cleanup_sandbox, make_sandbox, new_session_id, snapshot_tree

_PATH_KEYS = ("vault_root", "vault_copy_dir", "state_dir", "projects_dir")
_EVENTS = ("stop", "session_end", "session_start", "sweep")


def _write_transcript(path: Path, cwd: Path, text: str = "路徑型設定測試") -> Path:
    line = json.dumps(
        {
            "type": "user",
            "timestamp": "2026-09-26T03:00:00.000Z",
            "isSidechain": False,
            "cwd": str(cwd),
            "message": {"role": "user", "content": text},
            "origin": {"kind": "human"},
        },
        ensure_ascii=False,
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(line + "\n", encoding="utf-8", newline="\n")
    return path


def _run_main_in(proc_cwd: Path, argv: list[str]) -> tuple[int, str]:
    """把行程目前工作目錄切到 proc_cwd 再呼叫 main()，回傳 (exit code, stderr 內容)。"""
    original = os.getcwd()
    err = StringIO()
    os.chdir(proc_cwd)
    try:
        with redirect_stdout(StringIO()), redirect_stderr(err):
            rc = agentlog.main(argv)
    finally:
        os.chdir(original)
    return rc, err.getvalue()


class EmptyVaultCopyDirTests(unittest.TestCase):
    """vault_copy_dir 為空字串 = 關閉副本（README「設定鍵」）。"""

    def setUp(self) -> None:
        self.sandbox = make_sandbox()
        self.addCleanup(cleanup_sandbox, self.sandbox)
        self.proc_cwd = self.sandbox.root / "process-cwd"
        self.proc_cwd.mkdir()
        self.config_path = self.sandbox.write_config(vault_copy_dir="")

    def _stop(self, cwd: Path) -> str:
        sid = new_session_id()
        transcript = _write_transcript(self.sandbox.root / f"{sid}.jsonl", cwd)
        stdin_path = self.sandbox.write_stdin(
            "stdin.json", session_id=sid, transcript_path=str(transcript), cwd=str(cwd)
        )
        config = str(self.config_path)
        argv = ["--event", "stop", "--config", config, "--stdin-file", str(stdin_path)]
        rc, _ = _run_main_in(self.proc_cwd, argv)
        self.assertEqual(rc, 0)
        return sid

    def test_c28_repo_session_writes_primary_only_and_nothing_in_process_cwd(self) -> None:
        repo = self.sandbox.repo("copyless-repo")
        sid = self._stop(repo)
        self.assertEqual(len(list((repo / "agent-logs" / "onedream").glob("*.md"))), 1)
        self.assertEqual(list(self.sandbox.vault_root.rglob("*.md")), [])
        self.assertEqual(list(self.proc_cwd.iterdir()), [])
        state = agentlog.load_state(sid, agentlog.load_config(str(self.config_path)))
        self.assertEqual(state.copy_path, "")

    def test_c28_non_repo_session_writes_no_markdown_anywhere(self) -> None:
        plain = self.sandbox.root / "plain-folder"
        plain.mkdir()
        self._stop(plain)
        self.assertEqual(list(self.sandbox.root.rglob("*.md")), [])
        self.assertEqual(list(self.proc_cwd.iterdir()), [])

    def test_c28_routing_and_copy_path_disabled_when_vault_copy_dir_empty(self) -> None:
        config = agentlog.load_config(str(self.config_path))
        repo = self.sandbox.repo("routing-repo")
        for anchor in (None, self.sandbox.vault_root, repo, self.sandbox.root):
            with self.subTest(anchor=str(anchor)):
                routing = agentlog.resolve_routing(anchor, config)
                self.assertFalse(routing.write_copy)
                self.assertIsNone(agentlog.build_copy_path(routing, "2026-09-26x.md", config))
        self.assertTrue(agentlog.resolve_routing(repo, config).write_primary)


class RelativePathConfigTests(unittest.TestCase):
    """任一路徑型設定為相對路徑時，整個事件安全放棄。"""

    def _prepare(self, **overrides: object) -> tuple[Sandbox, Path, list[str]]:
        sandbox = make_sandbox()
        self.addCleanup(cleanup_sandbox, sandbox)
        repo = sandbox.repo("rel-repo")
        sid = new_session_id()
        transcript = _write_transcript(sandbox.projects_dir / "C--alias" / f"{sid}.jsonl", repo)
        config_path = sandbox.write_config(**overrides)
        stdin_path = sandbox.write_stdin(
            "stdin.json",
            session_id=sid,
            transcript_path=str(transcript),
            cwd=str(repo),
            reason="other",
        )
        proc_cwd = sandbox.root / "process-cwd"
        proc_cwd.mkdir()
        return sandbox, proc_cwd, ["--config", str(config_path), "--stdin-file", str(stdin_path)]

    def test_c28_each_relative_path_key_aborts_every_event_without_writing(self) -> None:
        for key in _PATH_KEYS:
            for event in _EVENTS:
                with self.subTest(key=key, event=event):
                    sandbox, proc_cwd, common = self._prepare(**{key: f"relative-{key}"})
                    before = snapshot_tree(sandbox.root)
                    argv = ["--event", event, *common, "--since", "2000-01-01"]
                    with mock.patch("subprocess.Popen") as popen:
                        with mock.patch("subprocess.run") as run:
                            rc, err = _run_main_in(proc_cwd, argv)
                    self.assertEqual(rc, 0)
                    self.assertEqual(snapshot_tree(sandbox.root), before, "沙盒（含行程目前目錄）不該有任何變化")
                    self.assertIn("ERROR", err)
                    self.assertIn(key, err)
                    self.assertFalse(popen.called)
                    self.assertFalse(run.called)

    def test_c28_empty_string_is_relative_for_every_key_except_vault_copy_dir(self) -> None:
        for key in ("vault_root", "state_dir", "projects_dir"):
            with self.subTest(key=key):
                sandbox, proc_cwd, common = self._prepare(**{key: ""})
                before = snapshot_tree(sandbox.root)
                rc, err = _run_main_in(proc_cwd, ["--event", "stop", *common])
                self.assertEqual(rc, 0)
                self.assertEqual(snapshot_tree(sandbox.root), before)
                self.assertIn("ERROR", err)

    def test_c28_validate_path_config_flags_only_relative_values(self) -> None:
        base = {
            "vault_copy_dir": r"C:\v",
            "vault_root": r"C:\r",
            "state_dir": r"C:\s",
            "projects_dir": r"C:\p",
        }
        validate = agentlog.validate_path_config
        self.assertEqual(validate(agentlog.Config(**base)), [])
        self.assertEqual(validate(agentlog.Config(**{**base, "vault_copy_dir": ""})), [])
        for bad in ("state", ".", "", r"\no-drive", "C:drive-relative", "~/x"):
            with self.subTest(value=bad):
                problems = validate(agentlog.Config(**{**base, "state_dir": bad}))
                self.assertEqual(len(problems), 1)
                self.assertTrue(problems[0].startswith("state_dir="))

    def test_c28_guard_write_path_rejects_relative_paths_even_without_sandbox(self) -> None:
        old = os.environ.pop("AGENTLOG_SANDBOX", None)
        try:
            self.assertFalse(agentlog.guard_write_path(Path("relative") / "x.md"))
            self.assertFalse(agentlog.guard_write_path(Path("")))
        finally:
            if old is not None:
                os.environ["AGENTLOG_SANDBOX"] = old


if __name__ == "__main__":
    unittest.main()
