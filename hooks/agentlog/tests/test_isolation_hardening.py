"""2026-09-26 第 2 次隔離修正：R7（.git 有效性）、R8（寫入層沙箱）、R9（空 cwd 不得
猜成行程目前工作目錄）。事故背景見 README「已知限制」與 agentlog.py 的 R7-R9 註解。
"""
import json
import os
import unittest
from pathlib import Path

import agentlog
from tests._helpers import cleanup_sandbox, make_sandbox, new_session_id


class R7GitValidityTests(unittest.TestCase):
    """.git 存在不代表它是有效的 repo 標記；必須有 HEAD（資料夾）或 gitdir:（檔案）。"""

    def setUp(self) -> None:
        self.sandbox = make_sandbox()
        self.addCleanup(cleanup_sandbox, self.sandbox)

    def test_r7_git_dir_without_head_is_not_a_repo(self) -> None:
        # 實測 D:\iron-people\.git 只有一個空的 info 子資料夾、沒有 HEAD。
        repo = self.sandbox.root / "fake-iron-people"
        (repo / ".git" / "info").mkdir(parents=True, exist_ok=True)
        self.assertIsNone(agentlog.find_git_root(repo))

    def test_r7_git_dir_with_head_is_a_valid_repo(self) -> None:
        repo = self.sandbox.root / "real-repo"
        git_dir = repo / ".git"
        git_dir.mkdir(parents=True, exist_ok=True)
        (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        self.assertEqual(agentlog.find_git_root(repo), repo.resolve())

    def test_r7_git_file_without_gitdir_prefix_is_not_a_repo(self) -> None:
        repo = self.sandbox.root / "fake-worktree"
        repo.mkdir(parents=True, exist_ok=True)
        (repo / ".git").write_text("this is not a real gitdir pointer\n", encoding="utf-8")
        self.assertIsNone(agentlog.find_git_root(repo))

    def test_r7_git_file_with_gitdir_prefix_is_a_valid_repo(self) -> None:
        repo = self.sandbox.root / "real-worktree"
        repo.mkdir(parents=True, exist_ok=True)
        real_gitdir = self.sandbox.root / ".real-worktree-gitdir"
        real_gitdir.mkdir(parents=True, exist_ok=True)
        (repo / ".git").write_text(f"gitdir: {real_gitdir}\n", encoding="utf-8")
        self.assertEqual(agentlog.find_git_root(repo), repo.resolve())

    def test_r5_iron_people_shape_falls_back_to_folder_name_project(self) -> None:
        # 端到端重現「D:\iron-people 形狀」：.git 存在但無效 → 不是 repo → R5 用資料夾名。
        repo = self.sandbox.root / "iron-people"
        (repo / ".git" / "info").mkdir(parents=True, exist_ok=True)
        config = agentlog.load_config(str(self.sandbox.write_config()))
        routing = agentlog.resolve_routing(repo, config)
        self.assertFalse(routing.write_primary)
        self.assertTrue(routing.write_copy)
        self.assertEqual(routing.project, "iron-people")
        self.assertEqual(routing.repo_root, "")


class R9EmptyCwdNeverResolvesToProcessCwdTests(unittest.TestCase):
    """R9：空字串／None 的 cwd 一律不得解析成行程目前工作目錄。"""

    def setUp(self) -> None:
        self.sandbox = make_sandbox()
        self.addCleanup(cleanup_sandbox, self.sandbox)

    def test_r9_resolve_routing_with_none_is_no_repo_and_copy_only(self) -> None:
        config = agentlog.load_config(str(self.sandbox.write_config()))
        routing = agentlog.resolve_routing(None, config)
        self.assertFalse(routing.write_primary)
        self.assertTrue(routing.write_copy)
        self.assertEqual(routing.project, "_no-repo")
        self.assertEqual(routing.repo_root, "")

    def test_r9_find_git_root_rejects_relative_paths(self) -> None:
        # 相對路徑（含 "."、""）一律直接回傳 None，不會去 .resolve() 猜行程目前目錄。
        self.assertIsNone(agentlog.find_git_root(Path(".")))
        self.assertIsNone(agentlog.find_git_root(Path("")))
        self.assertIsNone(agentlog.find_git_root(Path("some/relative/path")))

    def test_r9_no_cwd_anywhere_does_not_pollute_process_cwd_repo(self) -> None:
        """2026-09-26 事故重現測試：把行程目前目錄設成一個假 repo，餵一份完全沒有
        cwd 欄位的 transcript 與 stdin，該假 repo 底下絕對不能出現 agent-logs。
        """
        fake_repo = self.sandbox.root / "fake-process-cwd-repo"
        git_dir = fake_repo / ".git"
        git_dir.mkdir(parents=True, exist_ok=True)
        (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")

        transcript = self.sandbox.root / "no_cwd_anywhere.jsonl"
        line = json.dumps(
            {
                "type": "user",
                "timestamp": "2026-09-26T10:00:00.000Z",
                "isSidechain": False,
                "message": {"role": "user", "content": "這個 session 完全沒有任何 cwd 欄位"},
                "origin": {"kind": "human"},
                # 刻意不帶 cwd。
            },
            ensure_ascii=False,
        )
        transcript.write_text(line + "\n", encoding="utf-8", newline="\n")

        stdin_path = self.sandbox.root / "stdin.json"
        stdin_path.write_text(
            json.dumps(
                {
                    "session_id": new_session_id(),
                    "transcript_path": str(transcript),
                    # 刻意不帶 cwd 鍵。
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        config_path = self.sandbox.write_config()

        original_cwd = os.getcwd()
        os.chdir(fake_repo)
        try:
            rc = agentlog.main(
                ["--event", "stop", "--config", str(config_path), "--stdin-file", str(stdin_path)]
            )
        finally:
            os.chdir(original_cwd)

        self.assertEqual(rc, 0)
        self.assertFalse((fake_repo / "agent-logs").exists(), "行程目前工作目錄的假 repo 不該出現 agent-logs")
        # 副本仍應正常產生（project 落成 _no-repo，因為完全沒有 cwd 資訊）。
        copies = list(self.sandbox.vault_copy_dir.rglob("*.md"))
        self.assertEqual(len(copies), 1)
        self.assertIn("project: _no-repo", copies[0].read_text(encoding="utf-8"))


class R8WriteLayerSandboxTests(unittest.TestCase):
    """R8：AGENTLOG_SANDBOX 存在時，任何算出來落在沙箱外的寫入都要被拒絕。"""

    def setUp(self) -> None:
        self.sandbox = make_sandbox()
        self.addCleanup(cleanup_sandbox, self.sandbox)

    def test_r8_guard_write_path_blocks_outside_paths(self) -> None:
        outside = self.sandbox.root.parent / "definitely-outside"
        old = os.environ.get("AGENTLOG_SANDBOX")
        os.environ["AGENTLOG_SANDBOX"] = str(self.sandbox.root)
        try:
            self.assertFalse(agentlog.guard_write_path(outside / "x.md"))
            self.assertTrue(agentlog.guard_write_path(self.sandbox.root / "inside" / "x.md"))
            self.assertTrue(agentlog.guard_write_path(self.sandbox.root))
        finally:
            if old is None:
                os.environ.pop("AGENTLOG_SANDBOX", None)
            else:
                os.environ["AGENTLOG_SANDBOX"] = old

    def test_r8_no_sandbox_env_means_guard_always_passes(self) -> None:
        old = os.environ.pop("AGENTLOG_SANDBOX", None)
        try:
            self.assertTrue(agentlog.guard_write_path(Path(r"C:\some\random\path.md")))
        finally:
            if old is not None:
                os.environ["AGENTLOG_SANDBOX"] = old

    def test_r8_end_to_end_routing_outside_sandbox_writes_nothing_and_logs_error(self) -> None:
        # 沙箱只框住 self.sandbox.root 底下的 state/vault；假 repo 特意建在沙箱之外，
        # 模擬「路由算出來的目標不在沙箱內」的情境（不管是不是因為路由算錯）。
        outside_repo = self.sandbox.root.parent / f"outside-repo-{new_session_id()[:8]}"
        git_dir = outside_repo / ".git"
        git_dir.mkdir(parents=True, exist_ok=True)
        (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        self.addCleanup(lambda: _rmtree_best_effort(outside_repo))

        config_path = self.sandbox.write_config()
        transcript = self.sandbox.root / "t.jsonl"
        transcript.write_text(
            json.dumps(
                {
                    "type": "user",
                    "timestamp": "2026-09-26T10:00:00.000Z",
                    "isSidechain": False,
                    "message": {"role": "user", "content": "沙箱外路由測試"},
                    "origin": {"kind": "human"},
                },
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
            newline="\n",
        )
        stdin_path = self.sandbox.write_stdin(
            "stdin.json",
            session_id=new_session_id(),
            transcript_path=str(transcript),
            cwd=str(outside_repo),
        )

        old = os.environ.get("AGENTLOG_SANDBOX")
        os.environ["AGENTLOG_SANDBOX"] = str(self.sandbox.root)
        try:
            rc = agentlog.main(
                ["--event", "stop", "--config", str(config_path), "--stdin-file", str(stdin_path)]
            )
        finally:
            if old is None:
                os.environ.pop("AGENTLOG_SANDBOX", None)
            else:
                os.environ["AGENTLOG_SANDBOX"] = old

        self.assertEqual(rc, 0)
        self.assertFalse((outside_repo / "agent-logs").exists())
        log_path = self.sandbox.state_dir / "agentlog.log"
        self.assertTrue(log_path.exists())
        log_text = log_path.read_text(encoding="utf-8")
        self.assertIn("ERROR", log_text)
        self.assertIn("R8", log_text)


def _rmtree_best_effort(path: Path) -> None:
    import shutil

    shutil.rmtree(path, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
