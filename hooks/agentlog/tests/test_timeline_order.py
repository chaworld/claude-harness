"""B4（2026-09-27）：事件區塊可帶 Agent 回覆，整份紀錄的區塊順序與 transcript 時間順序一致。

- 獨立區塊（終端指令、終端輸出、slash 指令、API 錯誤等）之後、下一則真人輸入之前的
  assistant 文字與工具呼叫，歸到最近的那個區塊，渲染成緊接在它後面的「#### HH:MM Agent」。
- 區塊之後沒有 assistant 輸出就不接 Agent 區塊；真人輪之後到第一個事件區塊之前沒有輸出，
  該真人輪顯示「（無回應）」；輪數仍只算真人輸入（R3）。
- F1、F2、F4、F5、F6 渲染結果的所有 ``#### HH:MM`` 標題，依完整時間戳判斷不得遞減。
"""
import re
import unittest

import agentlog
from tests._helpers import cleanup_sandbox, copy_fixture_with_cwd_override, make_sandbox

_HEADING_RE = re.compile(r"^#### (\S+) (.+)$", re.MULTILINE)
_FIXTURES = {
    "f1_own_session.jsonl": "38c350b1-4460-4d98-aa85-fea5b11ca01c",
    "f2_interrupt.jsonl": "4ca1ee43-adb8-4f8a-bca8-1db186df758e",
    "f4_away_summary.jsonl": "04bb5bdd-e4af-4148-8778-4494db32c6e3",
    "f5_api_error.jsonl": "1925ed24-b173-4b0f-8574-3ce7c53aa5ce",
    "f6_bash_mode.jsonl": "38c350b1-4460-4d98-aa85-fea5b11ca01c",
}


def _config() -> agentlog.Config:
    return agentlog.Config(vault_copy_dir="X", vault_root="Y", state_dir="Z", projects_dir="W")


def _expected_headings(
    state: agentlog.SessionState, config: agentlog.Config
) -> list[tuple[str, str]]:
    """依渲染順序列出每個 ``####`` 標題對應的（完整時間戳, 標題名稱）。"""
    items: list[tuple[str, str]] = []
    for turn in state.turns:
        items.append((turn.t_user, agentlog._INDEPENDENT_BLOCK_HEADINGS.get(turn.kind, "使用者")))
        if turn.kind == "turn" or agentlog._has_agent_output(turn):
            chosen, _ = agentlog._select_conclusion_and_trail(turn, config)
            items.append((chosen.ts if chosen else turn.t_user, "Agent"))
    return items


def _render(fixture: str, session_id: str) -> tuple[str, agentlog.SessionState, agentlog.Config]:
    """在全新沙盒裡跑一次 stop，回傳（渲染出的文件, 最終 state, 設定）。"""
    sandbox = make_sandbox()
    try:
        repo = sandbox.repo("repo")
        transcript = copy_fixture_with_cwd_override(fixture, sandbox.root, repo)
        stdin = sandbox.write_stdin(
            "stdin.json", session_id=session_id, transcript_path=str(transcript), cwd=str(repo)
        )
        config_path = str(sandbox.write_config())
        rc = agentlog.main(["--event", "stop", "--config", config_path, "--stdin-file", str(stdin)])
        assert rc == 0, fixture
        doc = next((repo / "agent-logs" / "onedream").glob("*.md")).read_text(encoding="utf-8")
        config = agentlog.load_config(config_path)
        state = agentlog.load_state(session_id, config)
        return doc, state, config
    finally:
        cleanup_sandbox(sandbox)


class FixtureTimelineTests(unittest.TestCase):
    """B4：真實夾具渲染結果的標題時間（依完整時間戳）不遞減，而且與 state 一一對應。"""

    def test_b4_heading_times_never_decrease_in_any_fixture(self) -> None:
        for fixture, session_id in _FIXTURES.items():
            with self.subTest(fixture=fixture):
                doc, state, config = _render(fixture, session_id)
                expected = _expected_headings(state, config)
                actual = _HEADING_RE.findall(doc)
                self.assertEqual(len(actual), len(expected))
                for (ts, label), (hhmm, rendered_label) in zip(expected, actual):
                    self.assertEqual(rendered_label, label)
                    self.assertEqual(hhmm, agentlog._format_hhmm(ts, config.utc_offset_hours))
                stamps = [agentlog._parse_iso(ts) for ts, _ in expected]
                known = [s for s in stamps if s is not None]
                self.assertEqual(known, sorted(known), "標題時間依完整時間戳不得遞減")

    def test_b4_f6_block_order_follows_the_transcript(self) -> None:
        doc, _, _ = _render("f6_bash_mode.jsonl", _FIXTURES["f6_bash_mode.jsonl"])
        self.assertEqual(
            [f"{hhmm} {label}" for hhmm, label in _HEADING_RE.findall(doc)],
            [
                "23:57 使用者",
                "23:57 Agent",
                "23:58 終端指令",
                "23:58 Agent",
                "23:59 終端指令",
                "23:59 Agent",
                "00:01 使用者",
                "00:02 Agent",
            ],
        )
        self.assertIn("#### 23:57 Agent\n> （無回應）", doc)
        self.assertIn("輪數：2", doc)


def _user(content: str, ts: str, human: bool = False) -> dict:
    obj: dict[str, object] = {
        "type": "user",
        "timestamp": ts,
        "isSidechain": False,
        "message": {"role": "user", "content": content},
    }
    if human:
        obj["origin"] = {"kind": "human"}
    return obj


def _assistant(text: str, ts: str) -> dict:
    return {
        "type": "assistant",
        "timestamp": ts,
        "isSidechain": False,
        "message": {"model": "claude-test", "content": [{"type": "text", "text": text}]},
    }


def _bash_output(stdout: str, ts: str) -> dict:
    return _user(f"<bash-stdout>{stdout}</bash-stdout><bash-stderr></bash-stderr>", ts)


def _build(*objs: dict) -> agentlog.SessionState:
    state = agentlog.SessionState(session_id="b4-unit-session")
    for obj in objs:
        agentlog._apply_line(obj, state, _config())
    return state


def _headings(state: agentlog.SessionState) -> list[str]:
    block = agentlog.render_session_block(state, _config(), 1)
    return [label for _, label in _HEADING_RE.findall(block)]


class EventAgentBlockTests(unittest.TestCase):
    """B4：assistant 輸出歸到最近的區塊；沒有輸出的事件不接 Agent 區塊。"""

    def test_b4_reply_after_slash_command_gets_its_own_agent_block(self) -> None:
        state = _build(
            _user("問題一", "2026-09-27T01:00:00.000Z", human=True),
            _assistant("回答一", "2026-09-27T01:00:05.000Z"),
            _user("<command-name>/model</command-name>", "2026-09-27T01:01:00.000Z"),
            _assistant("收到 model 變更", "2026-09-27T01:01:05.000Z"),
            _user("問題二", "2026-09-27T01:02:00.000Z", human=True),
            _assistant("回答二", "2026-09-27T01:02:05.000Z"),
        )
        self.assertEqual(_headings(state), ["使用者", "Agent", "指令", "Agent", "使用者", "Agent"])
        self.assertEqual([t.text for t in state.turns[1].agent_texts], ["收到 model 變更"])
        self.assertIn("輪數：2", agentlog._render_header(state, _config(), 1))

    def test_b4_event_without_any_reply_has_no_agent_block(self) -> None:
        state = _build(
            _user("問題一", "2026-09-27T01:00:00.000Z", human=True),
            _assistant("回答一", "2026-09-27T01:00:05.000Z"),
            _user("<command-name>/effort</command-name>", "2026-09-27T01:01:00.000Z"),
            _user("問題二", "2026-09-27T01:02:00.000Z", human=True),
        )
        self.assertEqual(_headings(state), ["使用者", "Agent", "指令", "使用者", "Agent"])

    def test_b4_human_turn_with_no_reply_before_the_event_shows_no_response(self) -> None:
        state = _build(
            _user("幫我建檔", "2026-09-27T01:00:00.000Z", human=True),
            _user("<bash-input>touch a</bash-input>", "2026-09-27T01:00:10.000Z"),
            _bash_output("", "2026-09-27T01:00:11.000Z"),
            _assistant("建好了", "2026-09-27T01:00:20.000Z"),
        )
        block = agentlog.render_session_block(state, _config(), 1)
        self.assertEqual(_headings(state), ["使用者", "Agent", "終端指令", "Agent"])
        self.assertIn("使用者\n> 幫我建檔\n\n#### 09:00 Agent\n> （無回應）", block)

    def test_b4_api_error_retry_reply_stays_after_the_error_event(self) -> None:
        api_error = {
            "type": "system",
            "subtype": "api_error",
            "timestamp": "2026-09-27T01:00:10.000Z",
            "error": {"formatted": "Connection dropped"},
        }
        state = _build(
            _user("問題", "2026-09-27T01:00:00.000Z", human=True),
            api_error,
            _assistant("重試後的回答", "2026-09-27T01:00:30.000Z"),
        )
        self.assertEqual(_headings(state), ["使用者", "Agent", "事件", "Agent"])

    def test_b4_provisional_reply_goes_to_the_last_block(self) -> None:
        state = _build(
            _user("問題", "2026-09-27T01:00:00.000Z", human=True),
            _user("<bash-input>ls</bash-input>", "2026-09-27T01:00:10.000Z"),
            _bash_output("a.txt", "2026-09-27T01:00:11.000Z"),
        )
        agentlog._apply_provisional(state, "暫代的回答", _config())
        self.assertEqual(state.turns[-1].provisional_text, "暫代的回答")
        self.assertEqual(_headings(state), ["使用者", "Agent", "終端指令", "Agent"])

    def test_b4_outcome_comes_from_the_latest_agent_block(self) -> None:
        state = _build(
            _user("問題", "2026-09-27T01:00:00.000Z", human=True),
            _assistant("先說明一下", "2026-09-27T01:00:05.000Z"),
            _user("<bash-input>make</bash-input>", "2026-09-27T01:01:00.000Z"),
            _bash_output("ok", "2026-09-27T01:01:01.000Z"),
            _assistant("建置完成\n〔推播〕✅ 建置完成", "2026-09-27T01:01:10.000Z"),
            _user("<command-name>/config</command-name>", "2026-09-27T01:02:00.000Z"),
        )
        agentlog._resolve_outcome(state, _config(), "stop")
        self.assertEqual(state.outcome, "✅ 建置完成")


if __name__ == "__main__":
    unittest.main()
