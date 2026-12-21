"""公開 repo 防護：origin 確認為私有才寫正本，公開或判定不了一律只寫副本（vault）。

所有情境都 patch 掉 ``agentlog._http_status``（唯一碰網路的函式），並斷言傳給它的完整 URL，
或斷言它完全沒被呼叫；整支測試不連網。
"""
import json
import os
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

import agentlog
from tests._helpers import (
    cleanup_sandbox,
    copy_fixture_with_cwd_override,
    make_sandbox,
    new_session_id,
    snapshot_tree,
)

GITHUB_REMOTE = "https://github.com/acme/secret-notes.git"
GITHUB_URL = "https://api.github.com/repos/acme/secret-notes"
CACHE_KEY = "github.com/acme/secret-notes"
BRANCH = "feature/guard"
SKIP_PUBLIC_LINE = "- 正本：略過（公開 repo）"


class VisibilityGuardBase(unittest.TestCase):
    """建沙盒、假 repo（可指定 origin）、並提供在行程內跑 Stop 事件的 helper。"""

    def setUp(self) -> None:
        self.sandbox = make_sandbox()
        self.addCleanup(cleanup_sandbox, self.sandbox)

    def make_repo(self, remote_url: str | None, name: str = "guard-repo") -> Path:
        """建假 repo；``remote_url`` 為 None 時 .git/config 不含任何 remote。"""
        repo = self.sandbox.repo(name)
        config_text = "[core]\n\trepositoryformatversion = 0\n"
        if remote_url is not None:
            config_text += f'[remote "origin"]\n\turl = {remote_url}\n'
        (repo / ".git" / "config").write_text(config_text, encoding="utf-8")
        return repo

    def make_transcript(self, repo: Path, session_id: str) -> Path:
        """複製夾具、cwd 覆寫成 repo，並把分支改成真實分支名（原夾具是 HEAD）。"""
        path = copy_fixture_with_cwd_override(
            "f4_away_summary.jsonl",
            self.sandbox.projects_dir / "C--guard",
            repo,
            new_name=f"{session_id}.jsonl",
        )
        text = path.read_text(encoding="utf-8").replace(
            '"gitBranch": "HEAD"', f'"gitBranch": "{BRANCH}"'
        )
        path.write_text(text, encoding="utf-8", newline="\n")
        return path

    def run_main(
        self, repo: Path, session_id: str, *, dry_run: bool = False, **config_overrides: object
    ) -> tuple[int, str, str]:
        """在行程內跑一次 Stop 事件；回傳 (exit code, stdout, stderr)。"""
        config_path = self.sandbox.write_config(**config_overrides)
        transcript = self.sandbox.projects_dir / "C--guard" / f"{session_id}.jsonl"
        if not transcript.exists():
            transcript = self.make_transcript(repo, session_id)
        stdin_path = self.sandbox.write_stdin(
            f"stdin-{session_id}.json",
            session_id=session_id,
            transcript_path=str(transcript),
            cwd=str(repo),
        )
        args = ["--event", "stop", "--config", str(config_path), "--stdin-file", str(stdin_path)]
        if dry_run:
            args.append("--dry-run")
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = agentlog.main(args)
        return rc, out.getvalue(), err.getvalue()

    def primary_files(self, repo: Path) -> list[Path]:
        folder = repo / "agent-logs"
        return sorted(folder.rglob("*.md")) if folder.exists() else []

    def copy_files(self) -> list[Path]:
        return sorted(self.sandbox.vault_copy_dir.rglob("*.md"))

    def cache_path(self) -> Path:
        return self.sandbox.state_dir / "visibility_cache.json"

    def only_copy_text(self) -> str:
        files = self.copy_files()
        self.assertEqual(len(files), 1, f"副本應剛好一份，實際：{files}")
        return files[0].read_text(encoding="utf-8")


class VerdictFlowTests(VisibilityGuardBase):
    def test_a_github_200_skips_primary_and_header_says_public(self) -> None:
        repo = self.make_repo(GITHUB_REMOTE)
        with mock.patch.object(agentlog, "_http_status", return_value=200) as net:
            rc, _, _ = self.run_main(repo, new_session_id(), public_repo_guard=True)
        self.assertEqual(rc, 0)
        net.assert_called_once_with(GITHUB_URL, 3)
        self.assertEqual(self.primary_files(repo), [], "公開 repo 不得有正本")
        self.assertFalse((repo / "agent-logs").exists(), "agent-logs 資料夾本身都不該被建出來")
        self.assertIn(SKIP_PUBLIC_LINE, self.only_copy_text())

    def test_b_github_404_writes_both_with_identical_bytes(self) -> None:
        repo = self.make_repo(GITHUB_REMOTE)
        with mock.patch.object(agentlog, "_http_status", return_value=404) as net:
            self.run_main(repo, new_session_id(), public_repo_guard=True)
        net.assert_called_once_with(GITHUB_URL, 3)
        primary = self.primary_files(repo)
        self.assertEqual(len(primary), 1)
        copies = self.copy_files()
        self.assertEqual(len(copies), 1)
        self.assertEqual(primary[0].read_bytes(), copies[0].read_bytes())
        self.assertNotIn("- 正本：", copies[0].read_text(encoding="utf-8"), "正本有寫時表頭不得多任何新行")

    def test_c_gitlab_nested_group_url_is_encoded(self) -> None:
        cases = {
            "https://gitlab.com/g1/g2/proj.git": (
                "https://gitlab.com/api/v4/projects/g1%2Fg2%2Fproj"
            ),
            "git@gitlab.com:group/sample-project.git": (
                "https://gitlab.com/api/v4/projects/group%2Fsample-project"
            ),
        }
        for remote_url, expected_url in cases.items():
            with self.subTest(remote=remote_url):
                repo = self.make_repo(remote_url, name=f"gl-{abs(hash(remote_url))}")
                with mock.patch.object(agentlog, "_http_status", return_value=404) as net:
                    self.run_main(repo, new_session_id(), public_repo_guard=True)
                net.assert_called_once_with(expected_url, 3)
                self.assertEqual(len(self.primary_files(repo)), 1)

    def test_d_lookup_failures_skip_primary_and_are_not_cached(self) -> None:
        outcomes: list[tuple[str, dict[str, object]]] = [
            ("exception", {"side_effect": OSError("boom")}),
            ("403", {"return_value": 403}),
            ("5xx", {"return_value": 503}),
            ("none", {"return_value": None}),
        ]
        for label, kwargs in outcomes:
            with self.subTest(outcome=label):
                repo = self.make_repo(GITHUB_REMOTE, name=f"fail-{label}")
                with mock.patch.object(agentlog, "_http_status", **kwargs) as net:
                    self.run_main(repo, new_session_id(), public_repo_guard=True)
                net.assert_called_once_with(GITHUB_URL, 3)
                self.assertEqual(self.primary_files(repo), [])
                newest = max(self.copy_files(), key=lambda p: p.stat().st_mtime_ns)
                self.assertIn("- 正本：略過（查詢失敗）", newest.read_text(encoding="utf-8"))
                if self.cache_path().exists():
                    self.assertNotIn(CACHE_KEY, self.cache_path().read_text(encoding="utf-8"))

    def test_e_no_remote_skips_primary_without_network(self) -> None:
        repo = self.make_repo(None)
        with mock.patch.object(agentlog, "_http_status") as net:
            self.run_main(repo, new_session_id(), public_repo_guard=True)
        net.assert_not_called()
        self.assertEqual(self.primary_files(repo), [])
        self.assertIn("- 正本：略過（沒有 remote）", self.only_copy_text())

    def test_f_unsupported_host_skips_primary_without_network(self) -> None:
        repo = self.make_repo("https://git.example.com/acme/repo.git")
        with mock.patch.object(agentlog, "_http_status") as net:
            self.run_main(repo, new_session_id(), public_repo_guard=True)
        net.assert_not_called()
        self.assertEqual(self.primary_files(repo), [])
        self.assertIn("- 正本：略過（不支援的主機）", self.only_copy_text())

    def test_g_allowlist_hit_writes_primary_without_network(self) -> None:
        repo = self.make_repo("https://git.example.com/acme/repo.git")
        with mock.patch.object(agentlog, "_http_status") as net:
            self.run_main(
                repo,
                new_session_id(),
                public_repo_guard=True,
                private_remote_allowlist=["GIT.example.com/acme/"],
            )
        net.assert_not_called()
        self.assertEqual(len(self.primary_files(repo)), 1)
        self.assertEqual(len(self.copy_files()), 1)

    def test_g2_allowlist_miss_does_not_leak_trust_to_other_owner(self) -> None:
        repo = self.make_repo("https://git.example.com/evil/repo.git")
        with mock.patch.object(agentlog, "_http_status") as net:
            self.run_main(
                repo,
                new_session_id(),
                public_repo_guard=True,
                private_remote_allowlist=["git.example.com/acme/", ""],
            )
        net.assert_not_called()
        self.assertEqual(self.primary_files(repo), [], "空字串項目不得變成萬用比對")

    def test_h_guard_off_behaves_like_old_version(self) -> None:
        repo = self.make_repo(None)
        with mock.patch.object(agentlog, "_http_status") as net:
            self.run_main(repo, new_session_id(), public_repo_guard=False)
        net.assert_not_called()
        self.assertEqual(len(self.primary_files(repo)), 1)
        self.assertNotIn("- 正本：", self.only_copy_text())
        self.assertFalse(self.cache_path().exists())


class CacheAndSessionTests(VisibilityGuardBase):
    def test_i_cache_hit_within_validity_then_refresh_after_expiry(self) -> None:
        repo = self.make_repo(GITHUB_REMOTE)
        with mock.patch.object(agentlog, "_http_status", return_value=404) as net:
            self.run_main(repo, new_session_id(), public_repo_guard=True)
        net.assert_called_once_with(GITHUB_URL, 3)
        cache = json.loads(self.cache_path().read_text(encoding="utf-8"))
        self.assertEqual(cache[CACHE_KEY]["verdict"], "private")

        with mock.patch.object(agentlog, "_http_status") as net:
            self.run_main(repo, new_session_id(), public_repo_guard=True)
        net.assert_not_called()
        merged = self.primary_files(repo)
        self.assertEqual(len(merged), 1, "同日同題會合併成同一份正本")
        self.assertEqual(merged[0].read_text(encoding="utf-8").count("<!-- agentlog:begin "), 2)

        cache[CACHE_KEY]["checked_at"] = time.time() - 25 * 3600
        self.cache_path().write_text(json.dumps(cache), encoding="utf-8")
        with mock.patch.object(agentlog, "_http_status", return_value=200) as net:
            self.run_main(repo, new_session_id(), public_repo_guard=True)
        net.assert_called_once_with(GITHUB_URL, 3)
        refreshed = json.loads(self.cache_path().read_text(encoding="utf-8"))
        self.assertEqual(refreshed[CACHE_KEY]["verdict"], "public")

    def test_i2_broken_cache_file_is_treated_as_no_cache(self) -> None:
        repo = self.make_repo(GITHUB_REMOTE)
        self.cache_path().write_text("{not json", encoding="utf-8")
        with mock.patch.object(agentlog, "_http_status", return_value=404) as net:
            self.run_main(repo, new_session_id(), public_repo_guard=True)
        net.assert_called_once_with(GITHUB_URL, 3)
        self.assertEqual(len(self.primary_files(repo)), 1)

    def test_j_second_event_of_same_session_reuses_verdict(self) -> None:
        repo = self.make_repo(GITHUB_REMOTE)
        session_id = new_session_id()
        with mock.patch.object(agentlog, "_http_status", return_value=404) as net:
            self.run_main(repo, session_id, public_repo_guard=True)
        net.assert_called_once_with(GITHUB_URL, 3)
        self.cache_path().unlink()
        for path in self.primary_files(repo) + self.copy_files():
            path.unlink()
        with mock.patch.object(agentlog, "_http_status") as net:
            self.run_main(repo, session_id, public_repo_guard=True)
        net.assert_not_called()
        self.assertEqual(len(self.primary_files(repo)), 1, "第二個事件確實重寫了檔案，且沿用私有判定")
        self.assertFalse(self.cache_path().exists(), "沿用 state 的判定，不該再碰快取")

    def test_j2_session_without_stored_verdict_is_judged_on_next_event(self) -> None:
        repo = self.make_repo(GITHUB_REMOTE)
        session_id = new_session_id()
        with mock.patch.object(agentlog, "_http_status", return_value=404):
            self.run_main(repo, session_id, public_repo_guard=True)
        state_file = self.sandbox.state_dir / f"{session_id}.json"
        state = json.loads(state_file.read_text(encoding="utf-8"))
        self.assertEqual(state["visibility_verdict"], "private")
        for key in ("visibility_verdict", "visibility_reason", "primary_skip_reason"):
            del state[key]
        state_file.write_text(json.dumps(state), encoding="utf-8")
        with mock.patch.object(agentlog, "_http_status", return_value=200) as net:
            self.run_main(repo, session_id, public_repo_guard=True)
        net.assert_not_called()  # 快取還有效，補算時直接用快取
        state = json.loads(state_file.read_text(encoding="utf-8"))
        self.assertEqual(state["visibility_verdict"], "private")

    def test_k_skipped_repo_still_shows_real_branch(self) -> None:
        repo = self.make_repo(GITHUB_REMOTE)
        with mock.patch.object(agentlog, "_http_status", return_value=200) as net:
            self.run_main(repo, new_session_id(), public_repo_guard=True)
        net.assert_called_once_with(GITHUB_URL, 3)
        text = self.only_copy_text()
        self.assertIn(SKIP_PUBLIC_LINE, text)
        self.assertIn(f"branch：{BRANCH}", text)
        self.assertNotIn("branch：無", text)

    def test_k2_previously_written_primary_is_kept_and_warned(self) -> None:
        repo = self.make_repo(GITHUB_REMOTE)
        session_id = new_session_id()
        with mock.patch.object(agentlog, "_http_status", return_value=404):
            self.run_main(repo, session_id, public_repo_guard=True)
        old_primary = self.primary_files(repo)[0]
        old_bytes = old_primary.read_bytes()
        state_file = self.sandbox.state_dir / f"{session_id}.json"
        state = json.loads(state_file.read_text(encoding="utf-8"))
        state["visibility_verdict"], state["visibility_reason"] = "public", "api-public"
        state_file.write_text(json.dumps(state), encoding="utf-8")
        with self.assertLogs("agentlog", level="WARNING") as logs:
            self.run_main(repo, session_id, public_repo_guard=True)
        self.assertTrue(any("不會刪除" in line for line in logs.output))
        self.assertTrue(old_primary.exists(), "舊正本不得被刪除")
        self.assertEqual(old_primary.read_bytes(), old_bytes)


class DryRunAndNoNetworkTests(VisibilityGuardBase):
    def test_l_dry_run_never_writes_cache_but_may_query(self) -> None:
        repo = self.make_repo(GITHUB_REMOTE)
        before = snapshot_tree(self.sandbox.root)
        with mock.patch.object(agentlog, "_http_status", return_value=200) as net:
            rc, out, _ = self.run_main(repo, new_session_id(), dry_run=True, public_repo_guard=True)
        self.assertEqual(rc, 0)
        net.assert_called_once_with(GITHUB_URL, 3)
        self.assertIn(SKIP_PUBLIC_LINE, out)
        self.assertFalse(self.cache_path().exists())
        after = snapshot_tree(self.sandbox.root)
        new_files = set(after) - set(before)
        self.assertTrue(
            all(
                "stdin-" in name or "C--guard" in name or name.endswith(
                    ".json"
                ) for name in new_files
            )
        )
        self.assertEqual(self.primary_files(repo) + self.copy_files(), [])

    def test_l2_dry_run_reads_valid_cache_without_network(self) -> None:
        repo = self.make_repo(GITHUB_REMOTE)
        cache = {CACHE_KEY: {"verdict": "public", "checked_at": time.time()}}
        self.cache_path().write_text(json.dumps(cache), encoding="utf-8")
        with mock.patch.object(agentlog, "_http_status") as net:
            _, out, _ = self.run_main(repo, new_session_id(), dry_run=True, public_repo_guard=True)
        net.assert_not_called()
        self.assertIn(SKIP_PUBLIC_LINE, out)

    def test_l3_dry_run_message_when_nothing_would_be_written(self) -> None:
        repo = self.make_repo(GITHUB_REMOTE)
        with mock.patch.object(agentlog, "_http_status", return_value=200) as net:
            _, out, _ = self.run_main(
                repo, new_session_id(), dry_run=True, public_repo_guard=True, vault_copy_dir=""
            )
        net.assert_called_once_with(GITHUB_URL, 3)
        self.assertIn("公開 repo 防護略過正本（公開 repo）", out)
        self.assertIn("不會產生任何檔案", out)

    def test_m_no_network_env_never_reaches_urlopen(self) -> None:
        repo = self.make_repo(GITHUB_REMOTE)
        with mock.patch.dict(os.environ, {"AGENTLOG_NO_NETWORK": "1"}):
            with mock.patch("urllib.request.urlopen") as urlopen:
                self.run_main(repo, new_session_id(), public_repo_guard=True)
                self.assertIsNone(agentlog._http_status(GITHUB_URL, 3))
        urlopen.assert_not_called()
        self.assertEqual(self.primary_files(repo), [])
        self.assertIn("- 正本：略過（查詢失敗）", self.only_copy_text())

    def test_m2_http_status_maps_responses_when_network_allowed(self) -> None:
        env = {k: v for k, v in os.environ.items() if k != "AGENTLOG_NO_NETWORK"}
        fake_response = mock.MagicMock()
        fake_response.__enter__.return_value.status = 200
        with mock.patch.dict(os.environ, env, clear=True):
            with mock.patch("urllib.request.urlopen", return_value=fake_response) as urlopen:
                self.assertEqual(agentlog._http_status(GITHUB_URL, 3), 200)
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, GITHUB_URL)
        self.assertEqual(request.get_header("User-agent"), "agentlog")
        self.assertEqual(urlopen.call_args.kwargs["timeout"], 3)


class ConfigKeyTests(VisibilityGuardBase):
    def test_defaults_and_invalid_values_fall_back(self) -> None:
        config = agentlog.load_config(str(self.sandbox.write_config()))
        self.assertIs(config.public_repo_guard, False)  # helper 預設關閉
        bad = agentlog.load_config(
            str(
                self.sandbox.write_config(
                    public_repo_guard="yes",
                    private_remote_allowlist="x",
                    visibility_cache_hours=-1,
                    visibility_timeout_seconds=0,
                )
            )
        )
        self.assertIs(bad.public_repo_guard, True)
        self.assertEqual(bad.private_remote_allowlist, [])
        self.assertEqual(bad.visibility_cache_hours, 24)
        self.assertEqual(bad.visibility_timeout_seconds, 3)


if __name__ == "__main__":
    unittest.main()
