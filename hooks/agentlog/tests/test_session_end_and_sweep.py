"""驗收條 12：SessionEnd 結局、sweep 標記未收尾、sweep 的 .installed 門檻與 --since 回補。"""
import json
import os
import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from unittest import mock

import agentlog
from tests._helpers import cleanup_sandbox, make_sandbox, new_session_id


def _simple_transcript(path: Path, text: str, ts: str) -> None:
    line = json.dumps(
        {
            "type": "user",
            "timestamp": ts,
            "isSidechain": False,
            "message": {"role": "user", "content": text},
            "origin": {"kind": "human"},
        },
        ensure_ascii=False,
    )
    path.write_text(line + "\n", encoding="utf-8", newline="\n")


class SessionEndOutcomeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sandbox = make_sandbox()
        self.addCleanup(cleanup_sandbox, self.sandbox)
        self.config_path = self.sandbox.write_config()
        self.repo = self.sandbox.repo("end-repo")

    def test_v12_session_end_reason_updates_outcome(self) -> None:
        sid = new_session_id()
        transcript = self.sandbox.root / "t.jsonl"
        _simple_transcript(transcript, "測試 session_end", "2026-09-26T04:00:00.000Z")
        stdin_stop = self.sandbox.write_stdin(
            "stop.json", session_id=sid, transcript_path=str(transcript), cwd=str(self.repo)
        )
        self.assertEqual(
            agentlog.main(
                [
                    "--event",
                    "stop",
                    "--config",
                    str(self.config_path),
                    "--stdin-file",
                    str(stdin_stop)
                ]
            ),
            0,
        )
        stdin_end = self.sandbox.write_stdin(
            "end.json",
            session_id=sid,
            transcript_path=str(transcript),
            cwd=str(self.repo),
            reason="prompt_input_exit",
        )
        self.assertEqual(
            agentlog.main(
                [
                    "--event",
                    "session_end",
                    "--config",
                    str(self.config_path),
                    "--stdin-file",
                    str(stdin_end)
                ]
            ),
            0,
        )
        doc = list(
            (self.repo / "agent-logs" / "onedream").glob("*.md")
        )[0].read_text(encoding="utf-8")
        self.assertIn("結局：結束（prompt_input_exit）", doc)
        state = agentlog.load_state(sid, agentlog.load_config(str(self.config_path)))
        self.assertTrue(state.ended)


class SweepStaleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sandbox = make_sandbox()
        self.addCleanup(cleanup_sandbox, self.sandbox)
        self.repo = self.sandbox.repo("sweep-stale-repo")
        # sweep 掃的是 projects_dir\<alias>\<session_id>.jsonl 這種佈局。
        self.alias_dir = self.sandbox.projects_dir / "C--fake-alias"
        self.alias_dir.mkdir(parents=True, exist_ok=True)

    def test_v12_sweep_marks_stale_session_as_unfinished(self) -> None:
        sid = new_session_id()
        transcript = self.alias_dir / f"{sid}.jsonl"
        _simple_transcript(transcript, "這是一個會變成未收尾的 session", "2026-09-26T05:00:00.000Z")
        config_path = self.sandbox.write_config(stale_minutes=10)

        stdin_stop = self.sandbox.write_stdin(
            "stop.json", session_id=sid, transcript_path=str(transcript), cwd=str(self.repo)
        )
        self.assertEqual(
            agentlog.main(
                ["--event", "stop", "--config", str(config_path), "--stdin-file", str(stdin_stop)]
            ), 0
        )

        # 把 last_seen_at 往前調 1 小時，模擬「transcript 早就沒動了」。
        state_path = self.sandbox.state_dir / f"{sid}.json"
        state_data = json.loads(state_path.read_text(encoding="utf-8"))
        one_hour_ago = agentlog._now_iso()
        one_hour_ago_dt = agentlog._parse_iso(
            one_hour_ago
        ) - __import__("datetime").timedelta(hours=1)
        state_data["last_seen_at"] = one_hour_ago_dt.isoformat()
        state_path.write_text(json.dumps(state_data, ensure_ascii=False), encoding="utf-8")

        self.assertEqual(
            agentlog.main(["--event", "sweep", "--config", str(config_path), "--no-detach"]), 0
        )

        doc = list(
            (self.repo / "agent-logs" / "onedream").glob("*.md")
        )[0].read_text(encoding="utf-8")
        self.assertIn("結局：⏹ 未收尾", doc)


class SweepInstalledGateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sandbox = make_sandbox()
        self.addCleanup(cleanup_sandbox, self.sandbox)
        self.config_path = self.sandbox.write_config()
        self.alias_dir = self.sandbox.projects_dir / "C--fake-alias"
        self.alias_dir.mkdir(parents=True, exist_ok=True)
        self.repo = self.sandbox.repo("sweep-gate-repo")

    def test_v12_first_ever_sweep_creates_marker_and_backfills_nothing(self) -> None:
        sid = new_session_id()
        transcript = self.alias_dir / f"{sid}.jsonl"
        _simple_transcript(transcript, "這行早於 .installed 標記", "2020-01-01T00:00:00.000Z")

        self.assertFalse((self.sandbox.state_dir / ".installed").exists())
        self.assertEqual(
            agentlog.main(["--event", "sweep", "--config", str(self.config_path), "--no-detach"]), 0
        )
        self.assertTrue((self.sandbox.state_dir / ".installed").exists())
        self.assertFalse((self.sandbox.state_dir / f"{sid}.json").exists())

    def test_v12_since_flag_overrides_installed_gate_and_backfills(self) -> None:
        sid = new_session_id()
        transcript = self.alias_dir / f"{sid}.jsonl"
        _simple_transcript(
            transcript, "這行雖然早於 .installed 但用 --since 回補", "2020-01-01T00:00:00.000Z"
        )
        # 先跑一次沒有 --since 的 sweep，只是要建立 .installed（時間點是「現在」）。
        agentlog.main(["--event", "sweep", "--config", str(self.config_path), "--no-detach"])
        self.assertTrue((self.sandbox.state_dir / ".installed").exists())
        self.assertFalse((self.sandbox.state_dir / f"{sid}.json").exists())

        rc = agentlog.main(
            [
                "--event",
                "sweep",
                "--config",
                str(self.config_path),
                "--no-detach",
                "--since",
                "2019-01-01",
            ]
        )
        self.assertEqual(rc, 0)
        self.assertTrue((self.sandbox.state_dir / f"{sid}.json").exists())
        # cwd 不在這個假 repo
        self.assertEqual(len(list((self.repo / "agent-logs" / "onedream").glob("*.md"))), 0)
        self.assertTrue(list(self.sandbox.vault_copy_dir.rglob("*.md")))


class SweepAnchorTests(unittest.TestCase):
    """驗收條 30（F5，2026-09-26 第 3 輪修正）：sweep 的路由錨點一律是 transcript 第一筆
    cwd；完全沒有 cwd 時錨點是 None（R9：只寫副本、project=_no-repo），絕不拿 projects_dir
    或任何其他目錄代替——正式設定下 projects_dir 位在 C:\\Users\\USER\\.claude 這個 git repo 裡。
    """

    def setUp(self) -> None:
        self.sandbox = make_sandbox()
        self.addCleanup(cleanup_sandbox, self.sandbox)
        # 重現正式環境的形狀：projects_dir 位於一個（假的）git repo 之內。
        self.fake_dot_claude = self.sandbox.root / "fake-dot-claude"
        git_dir = self.fake_dot_claude / ".git"
        git_dir.mkdir(parents=True)
        (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        self.projects_dir = self.fake_dot_claude / "projects"
        self.alias_dir = self.projects_dir / "C--Users-fake"
        self.alias_dir.mkdir(parents=True)
        self.config_path = self.sandbox.write_config(projects_dir=str(self.projects_dir))
        self.session_id = new_session_id()
        self.transcript = self.alias_dir / f"{self.session_id}.jsonl"
        # 刻意不帶任何 cwd 欄位。
        _simple_transcript(self.transcript, "這份 transcript 完全沒有 cwd", "2026-09-26T07:00:00.000Z")

    def _assert_copy_only_no_repo(self) -> None:
        self.assertEqual(
            list(self.fake_dot_claude.rglob("agent-logs")), [], "假 .claude repo 底下不得出現 agent-logs"
        )
        copies = list(self.sandbox.vault_copy_dir.rglob("*.md"))
        self.assertEqual(len(copies), 1)
        self.assertEqual(copies[0].parent.name, "_no-repo")
        text = copies[0].read_text(encoding="utf-8")
        self.assertIn("project: _no-repo", text)
        self.assertIn("repo_root: none", text)
        state = agentlog.load_state(self.session_id, agentlog.load_config(str(self.config_path)))
        self.assertEqual(state.routing_anchor_cwd, "")
        self.assertEqual(state.log_path, "")

    def test_c30_sweep_on_transcript_without_cwd_writes_copy_only_as_no_repo(self) -> None:
        original = os.getcwd()
        os.chdir(self.fake_dot_claude)  # 行程目前目錄也放在假 repo 裡，雙重確認沒有退回任何目錄
        try:
            with redirect_stderr(StringIO()):
                rc = agentlog.main(
                    [
                        "--event",
                        "sweep",
                        "--config",
                        str(self.config_path),
                        "--no-detach",
                        "--since",
                        "2000-01-01"
                    ]
                )
        finally:
            os.chdir(original)
        self.assertEqual(rc, 0)
        self._assert_copy_only_no_repo()

    def test_c30_session_start_hook_path_gives_the_same_result(self) -> None:
        stdin_path = self.sandbox.write_stdin(
            "start.json", session_id=new_session_id(), source="startup"
        )
        rc = agentlog.main(
            [
                "--event",
                "session_start",
                "--config",
                str(self.config_path),
                "--stdin-file",
                str(stdin_path),
                "--no-detach",
                "--since",
                "2000-01-01",
            ]
        )
        self.assertEqual(rc, 0)
        self._assert_copy_only_no_repo()

    def test_c30_sweep_passes_none_not_projects_dir_as_event_cwd(self) -> None:
        with mock.patch.object(agentlog, "_process_session_event", return_value=0) as process:
            with redirect_stderr(StringIO()):
                agentlog.main(
                    [
                        "--event",
                        "sweep",
                        "--config",
                        str(self.config_path),
                        "--no-detach",
                        "--since",
                        "2000-01-01"
                    ]
                )
        self.assertEqual(process.call_count, 1)
        self.assertIsNone(process.call_args.kwargs["cwd"])

    def test_c30_sweep_uses_first_transcript_cwd_as_anchor_when_present(self) -> None:
        repo = self.sandbox.repo("anchored-repo")
        sid = new_session_id()
        line = json.dumps(
            {
                "type": "user",
                "timestamp": "2026-09-26T07:00:00.000Z",
                "isSidechain": False,
                "cwd": str(repo),
                "message": {"role": "user", "content": "有 cwd 的 transcript"},
                "origin": {"kind": "human"},
            },
            ensure_ascii=False,
        )
        (self.alias_dir / f"{sid}.jsonl").write_text(line + "\n", encoding="utf-8", newline="\n")
        with redirect_stderr(StringIO()):
            rc = agentlog.main(
                [
                    "--event",
                    "sweep",
                    "--config",
                    str(self.config_path),
                    "--no-detach",
                    "--since",
                    "2000-01-01"
                ]
            )
        self.assertEqual(rc, 0)
        self.assertEqual(len(list((repo / "agent-logs" / "onedream").glob("*.md"))), 1)
        self.assertEqual(list(self.fake_dot_claude.rglob("agent-logs")), [])


if __name__ == "__main__":
    unittest.main()
