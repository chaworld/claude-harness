"""驗收條 7：路由（repo 正本+副本／vault 只副本／無 repo 只副本／exclude 兩者皆無／worktree）。
另涵蓋 2026-09-26 送驗前規格修正 R4（branch 顯示）、R5（非 repo 專案名）、R6（路由錨點固定）。
"""
import json
import unittest
from pathlib import Path

import agentlog
from tests._helpers import cleanup_sandbox, make_sandbox


class RoutingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sandbox = make_sandbox()
        self.addCleanup(cleanup_sandbox, self.sandbox)
        self.config = agentlog.load_config(str(self.sandbox.write_config()))

    def test_v7_cwd_in_repo_writes_both(self) -> None:
        repo = self.sandbox.repo("iron-people")
        routing = agentlog.resolve_routing(repo, self.config)
        self.assertTrue(routing.write_primary)
        self.assertTrue(routing.write_copy)
        self.assertEqual(routing.project, "iron-people")
        self.assertEqual(routing.repo_root, str(repo))

    def test_v7_cwd_in_subdirectory_of_repo_still_found(self) -> None:
        repo = self.sandbox.repo("iron-people")
        sub = repo / "articles"
        sub.mkdir()
        routing = agentlog.resolve_routing(sub, self.config)
        self.assertTrue(routing.write_primary)
        self.assertEqual(routing.project, "iron-people")

    def test_v7_worktree_git_as_file_is_detected_as_repo(self) -> None:
        repo = self.sandbox.repo("wt-repo", worktree=True)
        self.assertTrue((repo / ".git").is_file())
        routing = agentlog.resolve_routing(repo, self.config)
        self.assertTrue(routing.write_primary)
        self.assertEqual(routing.project, "wt-repo")

    def test_v7_cwd_in_vault_root_only_copy_project_onedream_vault(self) -> None:
        routing = agentlog.resolve_routing(self.sandbox.vault_root, self.config)
        self.assertFalse(routing.write_primary)
        self.assertTrue(routing.write_copy)
        self.assertEqual(routing.project, "onedream-vault")

    def test_r5_cwd_not_in_any_repo_uses_last_folder_name_as_project(self) -> None:
        # R5（2026-09-26 送驗前規格修正）：非 repo 目錄改用錨點的最末層資料夾名，
        # 例如 D:\iron-people 得到 iron-people，C:\Users\USER\Desktop 得到 Desktop。
        outside = self.sandbox.root / "just_a_folder"
        outside.mkdir()
        routing = agentlog.resolve_routing(outside, self.config)
        self.assertFalse(routing.write_primary)
        self.assertTrue(routing.write_copy)
        self.assertEqual(routing.project, "just_a_folder")
        self.assertEqual(routing.repo_root, "")

    def test_r5_anchor_equals_home_directory_uses_no_repo(self) -> None:
        # R5：只有錨點等於使用者家目錄或磁碟根目錄時才回退成 _no-repo。
        routing = agentlog.resolve_routing(Path.home(), self.config)
        self.assertFalse(routing.write_primary)
        self.assertTrue(routing.write_copy)
        self.assertEqual(routing.project, "_no-repo")
        self.assertEqual(routing.repo_root, "")

    def test_r5_anchor_equals_drive_root_uses_no_repo(self) -> None:
        drive_root = Path(Path.home().anchor)  # 例如 "C:\\"
        routing = agentlog.resolve_routing(drive_root, self.config)
        self.assertFalse(routing.write_primary)
        self.assertEqual(routing.project, "_no-repo")

    def test_r5_named_non_repo_project_still_writes_only_copy(self) -> None:
        outside = self.sandbox.root / "iron-people"
        outside.mkdir()
        routing = agentlog.resolve_routing(outside, self.config)
        self.assertFalse(routing.write_primary)
        self.assertTrue(routing.write_copy)
        self.assertEqual(routing.project, "iron-people")
        self.assertEqual(routing.repo_root, "")

    def test_v7_exclude_cwd_prefix_writes_nothing(self) -> None:
        repo = self.sandbox.repo("secret-repo")
        config = agentlog.load_config(
            str(self.sandbox.write_config(exclude_cwd_prefixes=[str(repo)]))
        )
        routing = agentlog.resolve_routing(repo, config)
        self.assertFalse(routing.write_primary)
        self.assertFalse(routing.write_copy)

    def test_v7_vault_root_does_not_get_agent_logs_folder(self) -> None:
        # resolve_routing 本身不寫檔，這裡只驗證路由決策不會把正本指到 vault_root 底下。
        routing = agentlog.resolve_routing(self.sandbox.vault_root, self.config)
        self.assertEqual(routing.repo_root, "")

    def test_find_git_root_returns_none_outside_any_repo(self) -> None:
        outside = self.sandbox.root / "no_git_here"
        outside.mkdir()
        self.assertIsNone(agentlog.find_git_root(outside))

    def test_build_primary_and_copy_paths(self) -> None:
        repo = self.sandbox.repo("iron-people")
        routing = agentlog.Routing(
            write_primary=True, write_copy=True, project="iron-people", repo_root=str(repo)
        )
        primary = agentlog.build_primary_path(routing, "2026-09-26test.md", self.config)
        copy = agentlog.build_copy_path(routing, "2026-09-26test.md", self.config)
        self.assertEqual(primary, repo / "agent-logs" / "onedream" / "2026-09-26test.md")
        self.assertEqual(
            copy, Path(self.config.vault_copy_dir) / "iron-people" / "2026-09-26test.md"
        )


class BranchDisplayTests(unittest.TestCase):
    """對應 R4（2026-09-26 送驗前規格修正）：branch 顯示規則。"""

    def _state(self, is_repo: bool, git_branch: str) -> agentlog.SessionState:
        state = agentlog.SessionState(session_id="s1")
        state.is_repo = is_repo
        state.git_branch = git_branch
        return state

    def test_r4_not_repo_always_shows_none_even_if_gitbranch_is_head(self) -> None:
        self.assertEqual(
            agentlog._render_branch(self._state(is_repo=False, git_branch="HEAD")), "無"
        )

    def test_r4_not_repo_shows_none_when_gitbranch_empty(self) -> None:
        self.assertEqual(agentlog._render_branch(self._state(is_repo=False, git_branch="")), "無")

    def test_r4_repo_with_head_shows_detached(self) -> None:
        self.assertEqual(
            agentlog._render_branch(self._state(is_repo=True, git_branch="HEAD")), "HEAD（detached）"
        )

    def test_r4_repo_with_real_branch_shows_as_is(self) -> None:
        self.assertEqual(
            agentlog._render_branch(self._state(is_repo=True, git_branch="main")), "main"
        )


class RoutingAnchorStabilityTests(unittest.TestCase):
    """對應 R6（2026-09-26 送驗前規格修正）：路由錨點固定用 transcript 第一筆帶 cwd 的
    行，不隨之後 hook 呼叫的 stdin cwd 改變。"""

    def setUp(self) -> None:
        self.sandbox = make_sandbox()
        self.addCleanup(cleanup_sandbox, self.sandbox)
        self.config_path = self.sandbox.write_config()

    def _run_stop(self, session_id: str, transcript_path, cwd) -> int:
        stdin_path = self.sandbox.root / f"stdin-{session_id}.json"
        stdin_path.write_text(
            json.dumps(
                {
                    "session_id": session_id,
                    "transcript_path": str(transcript_path),
                    "cwd": str(cwd)
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        return agentlog.main(
            ["--event", "stop", "--config", str(self.config_path), "--stdin-file", str(stdin_path)]
        )

    def test_r6_mid_session_cd_does_not_move_the_file(self) -> None:
        repo_a = self.sandbox.repo("repo-a")
        repo_b = self.sandbox.repo("repo-b")
        session_id = "anchor-test-session"
        transcript = self.sandbox.root / "anchor.jsonl"

        line1 = json.dumps(
            {
                "type": "user",
                "timestamp": "2026-09-26T01:00:00.000Z",
                "isSidechain": False,
                "cwd": str(repo_a),
                "message": {"role": "user", "content": "第一句話，此時 cwd 在 repo_a"},
                "origin": {"kind": "human"},
            },
            ensure_ascii=False,
        )
        transcript.write_text(line1 + "\n", encoding="utf-8", newline="\n")
        self.assertEqual(self._run_stop(session_id, transcript, repo_a), 0)
        files_a = list((repo_a / "agent-logs" / "onedream").glob("*.md"))
        self.assertEqual(len(files_a), 1, "第一次應該落在 repo_a")

        # 使用者在 session 中途 cd 到 repo_b，之後的 hook 呼叫 stdin cwd 也變成 repo_b，
        # 但 transcript 裡第一筆 cwd（錨點）仍然是 repo_a，紀錄不能跳到 repo_b。
        line2 = json.dumps(
            {
                "type": "user",
                "timestamp": "2026-09-26T01:05:00.000Z",
                "isSidechain": False,
                "cwd": str(repo_b),
                "message": {"role": "user", "content": "第二句話，這時已經 cd 到 repo_b 了"},
                "origin": {"kind": "human"},
            },
            ensure_ascii=False,
        )
        with transcript.open("a", encoding="utf-8", newline="\n") as f:
            f.write(line2 + "\n")
        self.assertEqual(self._run_stop(session_id, transcript, repo_b), 0)

        files_a_after = list((repo_a / "agent-logs" / "onedream").glob("*.md"))
        files_b_after = list((repo_b / "agent-logs" / "onedream").glob("*.md"))
        self.assertEqual(len(files_a_after), 1, "紀錄應該仍在 repo_a")
        self.assertEqual(files_b_after, [], "repo_b 不該出現任何正本")
        self.assertIn("第二句話", files_a_after[0].read_text(encoding="utf-8"))

    def test_r6_falls_back_to_stdin_cwd_when_transcript_has_no_cwd(self) -> None:
        repo = self.sandbox.repo("fallback-repo")
        session_id = "anchor-fallback-session"
        transcript = self.sandbox.root / "no_cwd.jsonl"
        line = json.dumps(
            {
                "type": "user",
                "timestamp": "2026-09-26T01:00:00.000Z",
                "isSidechain": False,
                "message": {"role": "user", "content": "這則沒有 cwd 欄位"},
                "origin": {"kind": "human"},
            },
            ensure_ascii=False,
        )
        transcript.write_text(line + "\n", encoding="utf-8", newline="\n")
        self.assertEqual(self._run_stop(session_id, transcript, repo), 0)
        files = list((repo / "agent-logs" / "onedream").glob("*.md"))
        self.assertEqual(len(files), 1, "transcript 沒有 cwd 時應該退回 stdin 的 cwd")


if __name__ == "__main__":
    unittest.main()
