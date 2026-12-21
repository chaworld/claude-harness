"""B1、B2（2026-09-27 上線後真實資料修正）：``!`` 終端指令區塊與收緊真人判定。

- B1：``<bash-input>`` 行渲染成獨立的「#### HH:MM 終端指令」區塊（第一行 ``> $ 指令``，
  緊接著的 bash-stdout／bash-stderr 合併成第二行 ``> → 輸出``，空輸出寫「（無輸出）」），
  不接 Agent 區塊、不計入輪數；孤立的 bash 輸出記成「終端輸出」事件。
- B2(a)：session 出現過帶 origin 的 user 行之後，沒有 origin 的 user 行一律不是真人。
- B2(b)：還沒出現 origin 的舊格式，以系統標籤開頭的內容不是真人，普通文字仍是真人。
"""
import json
import re
import unittest

import agentlog
from tests._helpers import (
    FAKE_SECRET_VALUES,
    GOLDEN_DIR,
    FIXTURES_DIR,
    cleanup_sandbox,
    copy_fixture_with_cwd_override,
    make_sandbox,
    new_session_id,
)

F6_SESSION_ID = "38c350b1-4460-4d98-aa85-fea5b11ca01c"
_TERMINAL_HEADING_RE = re.compile(r"^#### \d\d:\d\d 終端指令$", re.MULTILINE)


def _config() -> agentlog.Config:
    return agentlog.Config(vault_copy_dir="X", vault_root="Y", state_dir="Z", projects_dir="W")


def _user(content: object, origin: str | None = None, ts: str = "2026-09-27T01:00:00.000Z") -> dict:
    obj: dict[str, object] = {
        "type": "user",
        "timestamp": ts,
        "isSidechain": False,
        "message": {"role": "user", "content": content},
    }
    if origin is not None:
        obj["origin"] = {"kind": origin}
    return obj


def _apply(state: agentlog.SessionState, *objs: dict) -> None:
    for obj in objs:
        agentlog._apply_line(obj, state, _config())


def _kinds(state: agentlog.SessionState) -> list[str]:
    return [t.kind for t in state.turns]


class F6GoldenTests(unittest.TestCase):
    """B1、B2：f6 取自真實 transcript 23:50–00:02（兩組 ``!`` 終端指令），與 golden 逐字比對。"""

    def setUp(self) -> None:
        self.sandbox = make_sandbox()
        self.addCleanup(cleanup_sandbox, self.sandbox)
        self.repo = self.sandbox.repo("repo")  # 名稱需與 golden 的 project: repo 對齊
        transcript = copy_fixture_with_cwd_override(
            "f6_bash_mode.jsonl", self.sandbox.root, self.repo
        )
        stdin = self.sandbox.write_stdin(
            "stdin.json",
            session_id=F6_SESSION_ID,
            transcript_path=str(transcript),
            cwd=str(self.repo),
        )
        config = str(self.sandbox.write_config())
        rc = agentlog.main(["--event", "stop", "--config", config, "--stdin-file", str(stdin)])
        self.assertEqual(rc, 0)
        docs = list((self.repo / "agent-logs" / "onedream").glob("*.md"))
        self.assertEqual(len(docs), 1)
        self.doc = docs[0].read_text(encoding="utf-8")

    def test_b1_matches_golden_exactly(self) -> None:
        golden = (GOLDEN_DIR / "f6_bash_mode.golden.md").read_text(encoding="utf-8")
        self.assertEqual(self.doc.replace(str(self.repo), "{REPO_ROOT}"), golden)

    def test_b1_exactly_two_terminal_blocks_in_expected_format(self) -> None:
        self.assertEqual(len(_TERMINAL_HEADING_RE.findall(self.doc)), 2)
        self.assertIn(
            "終端指令\n> $ New-Item C:\\Users\\USER\\.claude\\harness\\.unlock\n"
            "> → /usr/bin/bash: line 1: New-Item: command not found",
            self.doc,
        )
        self.assertIn("終端指令\n> $ touch C:/Users/USER/.claude/harness/.unlock\n> → （無輸出）", self.doc)

    def test_b1_no_bash_tags_anywhere_in_user_blocks(self) -> None:
        self.assertNotIn("<bash-", self.doc)
        for block in re.split(r"^#### ", self.doc, flags=re.MULTILINE)[1:]:
            if block.split("\n", 1)[0].endswith("使用者"):
                self.assertNotIn("bash-", block)

    def test_b2_turn_count_only_counts_origin_human_lines(self) -> None:
        lines = (FIXTURES_DIR / "f6_bash_mode.jsonl").read_text(encoding="utf-8").splitlines()
        humans = sum(
            1
            for obj in map(json.loads, lines)
            if obj.get("type") == "user" and (obj.get("origin") or {}).get("kind") == "human"
        )
        self.assertEqual(humans, 2)
        self.assertIn(f"輪數：{humans}", self.doc)


class BashRowTests(unittest.TestCase):
    """B1：終端指令與輸出的配對、遮罩、截斷與孤立輸出。"""

    def test_b1_input_and_output_pair_into_one_terminal_block(self) -> None:
        state = agentlog.SessionState(session_id="bash-rows-test")
        _apply(
            state,
            _user("正常問題", origin="human"),
            _user("<bash-input>git status</bash-input>"),
            _user("<bash-stdout>On branch main</bash-stdout><bash-stderr>warn: x</bash-stderr>"),
        )
        self.assertEqual(_kinds(state), ["turn", "bash"])
        self.assertEqual(state.turns[1].user_text, "$ git status\n→ On branch main\nwarn: x")
        block = agentlog.render_session_block(state, _config(), 1)
        self.assertIn("終端指令\n> $ git status\n> → On branch main\n> warn: x", block)
        self.assertIn("輪數：1", agentlog._render_header(state, _config(), 1))

    def test_b1_command_and_output_are_redacted_before_truncation(self) -> None:
        secret = FAKE_SECRET_VALUES["ghp"]
        state = agentlog.SessionState(session_id="bash-rows-test")
        long_output = "x" * 190 + secret
        _apply(
            state,
            _user(f"<bash-input>echo {secret}</bash-input>"),
            _user(f"<bash-stdout>{long_output}</bash-stdout><bash-stderr></bash-stderr>"),
        )
        text = state.turns[0].user_text
        self.assertNotIn(secret, text)
        self.assertNotIn("ghp_", text)
        self.assertTrue(text.startswith("$ echo <redacted>\n→ "))

    def test_b1_empty_or_placeholder_output_renders_no_output(self) -> None:
        for stdout in ("", "(Bash completed with no output)"):
            with self.subTest(stdout=stdout):
                state = agentlog.SessionState(session_id="bash-rows-test")
                _apply(
                    state,
                    _user("<bash-input>touch a</bash-input>"),
                    _user(f"<bash-stdout>{stdout}</bash-stdout><bash-stderr></bash-stderr>"),
                )
                self.assertEqual(state.turns[0].user_text, "$ touch a\n→ （無輸出）")

    def test_b1_orphan_output_becomes_terminal_output_event(self) -> None:
        state = agentlog.SessionState(session_id="bash-rows-test")
        _apply(
            state,
            _user("<bash-input>ls</bash-input>"),
            _user("中間插進來的真人輸入", origin="human"),
            _user("<bash-stdout>file.txt</bash-stdout><bash-stderr></bash-stderr>"),
        )
        self.assertEqual(_kinds(state), ["bash", "turn", "event"])
        self.assertEqual(state.turns[0].user_text, "$ ls")
        self.assertEqual(state.turns[2].user_text, "終端輸出 → file.txt")


class HumanDetectionTighteningTests(unittest.TestCase):
    """B2：收緊「沒有 origin 的 user 行」的真人判定。"""

    def test_b2a_plain_text_without_origin_after_an_origin_line_is_not_human(self) -> None:
        state = agentlog.SessionState(session_id="b2a-test-session")
        _apply(state, _user("真人訊息", origin="human"), _user("系統塞進來的純文字，沒有 origin"))
        self.assertTrue(state.seen_origin)
        self.assertEqual(_kinds(state), ["turn"])

    def test_b2a_seen_origin_flag_survives_incremental_runs(self) -> None:
        sandbox = make_sandbox()
        self.addCleanup(cleanup_sandbox, sandbox)
        repo = sandbox.repo("b2a-repo")
        sid = new_session_id()
        transcript = sandbox.root / "b2a.jsonl"
        first = {**_user("第一句真人訊息", origin="human"), "cwd": str(repo)}
        first_line = json.dumps(first, ensure_ascii=False) + "\n"
        transcript.write_text(first_line, encoding="utf-8", newline="\n")
        config = str(sandbox.write_config())
        stdin = sandbox.write_stdin(
            "stdin.json", session_id=sid, transcript_path=str(transcript), cwd=str(repo)
        )
        argv = ["--event", "stop", "--config", config, "--stdin-file", str(stdin)]
        self.assertEqual(agentlog.main(argv), 0)
        second = {**_user("下一批才出現、沒有 origin 的純文字", ts="2026-09-27T01:05:00.000Z"), "cwd": str(repo)}
        with transcript.open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(second, ensure_ascii=False) + "\n")
        self.assertEqual(agentlog.main(argv), 0)
        state = agentlog.load_state(sid, agentlog.load_config(config))
        self.assertTrue(state.seen_origin)
        self.assertEqual(_kinds(state), ["turn"])
        doc = next((repo / "agent-logs" / "onedream").glob("*.md")).read_text(encoding="utf-8")
        self.assertNotIn("下一批才出現", doc)

    def test_b2b_old_format_system_prefixes_are_not_human(self) -> None:
        for prefix in agentlog._NON_HUMAN_PREFIXES:
            for as_blocks in (False, True):
                with self.subTest(prefix=prefix, as_blocks=as_blocks):
                    text = f"  {prefix} 後面的文字"
                    content = [{"type": "text", "text": text}] if as_blocks else text
                    state = agentlog.SessionState(session_id="b2b-test-session")
                    _apply(state, _user(content))
                    self.assertFalse(state.seen_origin)
                    self.assertNotIn("turn", _kinds(state))

    def test_b2b_old_format_plain_text_is_still_human(self) -> None:
        for content in ("普通的一句話", [{"type": "text", "text": "陣列形式的普通一句話"}]):
            with self.subTest(content=content):
                state = agentlog.SessionState(session_id="b2b-test-session")
                _apply(state, _user(content))
                self.assertEqual(_kinds(state), ["turn"])


if __name__ == "__main__":
    unittest.main()
