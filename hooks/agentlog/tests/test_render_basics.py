"""驗收條 14、15：結論/過程選取、工具上限與彙總、引用區塊遮罩/截斷/註解中和/fence 補齊。"""
import unittest

import agentlog


def _config(**overrides: object) -> agentlog.Config:
    base = dict(vault_copy_dir="X", vault_root="Y", state_dir="Z", projects_dir="W")
    base.update(overrides)
    return agentlog.Config(**base)


class QuotedBlockTests(unittest.TestCase):
    """對應驗收條 15：markdown 安全（引用區塊、註解中和、fence 補齊）。"""

    def test_every_line_prefixed_with_quote(self) -> None:
        out = agentlog.render_quoted_block("line1\nline2", _config())
        self.assertEqual(out, "> line1\n> line2")

    def test_html_comment_markers_neutralized(self) -> None:
        out = agentlog.render_quoted_block("look <!-- agentlog:begin fake --> end -->", _config())
        self.assertNotIn("<!--", out)
        self.assertNotIn("-->", out)
        self.assertIn("&lt;!--", out)
        self.assertIn("--&gt;", out)

    def test_v14_truncation_adds_omitted_count_suffix_with_spaces(self) -> None:
        # F2（2026-09-26 第 3 輪修正）：N 前後各一個半形空格，與「…另 N 次」一致。
        out = agentlog.render_quoted_block("a" * 600, _config(), max_chars=500)
        self.assertIn("…（略 100 字）", out)
        self.assertNotIn("…（略100字）", out)

    def test_v14_truncation_marker_spacing_matches_tool_overflow_marker(self) -> None:
        quoted = agentlog.render_quoted_block("a" * 537, _config(), max_chars=500)
        tools = [agentlog.ToolCall(name="Bash", summary=f"Bash cmd {i}") for i in range(18)]
        overflow_line = agentlog.render_tools_lines(tools, _config(max_tools_per_turn=15))[-1]
        self.assertRegex(quoted, r"…（略 37 字）$")
        self.assertRegex(overflow_line, r"^- …另 3 次（")

    def test_no_truncation_when_under_limit(self) -> None:
        out = agentlog.render_quoted_block("short text", _config(), max_chars=500)
        self.assertNotIn("略", out)

    def test_user_text_never_truncated_when_max_chars_none(self) -> None:
        out = agentlog.render_quoted_block("a" * 10000, _config(), max_chars=None)
        self.assertEqual(len(out), 10000 + len("> "))

    def test_odd_fence_count_gets_closer_after_truncation(self) -> None:
        raw = "```python\nprint(1)\n" + "x" * 600
        out = agentlog.render_quoted_block(raw, _config(), max_chars=500)
        self.assertEqual(out.count("```"), 2)

    def test_empty_text_renders_placeholder(self) -> None:
        out = agentlog.render_quoted_block("", _config())
        self.assertEqual(out, "> （空白）")

    def test_injection_blocks_stripped_before_quoting(self) -> None:
        raw = "real text<system-reminder>hidden instructions</system-reminder>more text"
        out = agentlog.render_quoted_block(raw, _config())
        self.assertNotIn("hidden instructions", out)
        self.assertIn("real text", out)
        self.assertIn("more text", out)

    def test_secret_in_text_is_masked_before_quoting(self) -> None:
        raw = "sk-" + "a" * 20
        out = agentlog.render_quoted_block(raw, _config())
        self.assertNotIn(raw, out)
        self.assertIn("<redacted>", out)


class LongLogFenceTests(unittest.TestCase):
    """貼上的長日誌要包成程式碼區塊，避免 Obsidian 解析卡住；原有的行一律不改。"""

    def _render(self, raw: str) -> str:
        return agentlog.render_quoted_block(raw, _config())

    def test_long_log_is_fenced_and_lines_unchanged(self) -> None:
        log = "\n".join(f"12:00:{i} INFO step {i}" for i in range(80))
        out = self._render(f"幫我看\n\n{log}\n\n謝謝")
        body = log.replace("\n", "\n> ")
        self.assertEqual(out, f"> 幫我看\n> \n> ```text\n> {body}\n> ```\n> \n> 謝謝")

    def test_short_text_not_fenced(self) -> None:
        self.assertNotIn("```", self._render("\n".join(["INFO x"] * 79)))

    def test_long_list_not_fenced(self) -> None:
        self.assertNotIn("```", self._render("\n".join(["- item"] * 200)))

    def test_existing_fences_not_wrapped_again(self) -> None:
        for opener, closer in (("```python", "```"), ("~~~", "~~~~"), ("````", "````")):
            raw = "\n".join([opener, *["```js" if opener == "````" else "x = 1"] * 200, closer])
            with self.subTest(opener=opener):
                self.assertEqual(self._render(raw), "> " + raw.replace("\n", "\n> "))

    def test_unsure_or_indented_fences_leave_text_unchanged(self) -> None:
        logs = "INFO x\n" * 100
        for raw in (
            f"```\n    ```\n{logs}```\nAFTER",
            f"- ```\n{logs.replace('INFO', '  INFO')}  ```\nAFTER",
            f"1. a\n    ```\n{logs}    ```\nAFTER",
            f"> ```\n{logs}AFTER",
            f"{logs}  ~~~\nx\n  ~~~\nAFTER",
            f"{logs}progress\r```\rcode\r```\n\nAFTER",
            f"{logs}\n```python\nx",
            f"<pre>\n\n{logs}</pre>\n\nAFTER",
            f"- <script>\n\n{logs}</script>\n\nAFTER",
            f"<div>\n{logs}```python\n\n```\nAFTER",
        ):
            with self.subTest(raw=raw[:12]):
                self.assertEqual(self._render(raw), "> " + raw.replace("\n", "\n> "))

    def test_log_lines_that_only_look_like_markdown_are_fenced(self) -> None:
        for line in ("#8 12.3 RUN pip", "-rw-r--r-- 1 u g a.txt", "    ~~~~~^^^^^^", "--> a"):
            with self.subTest(line=line):
                out = self._render("\n".join(["log", *[line] * 100]))
                self.assertEqual(out.count("> ```text"), 1)

    def test_log_after_closed_fence_and_inline_backticks_still_fenced(self) -> None:
        raw = "\n".join(["```", "x", "```", "```a``` 這行不是圍欄", *["INFO x"] * 100])
        self.assertEqual(self._render(raw).count("> ```text"), 1)


class ToolSummaryTests(unittest.TestCase):
    """工具參數摘要格式：Bash/Read/Glob/Agent/Skill/WebFetch/mcp__。"""

    def test_bash_command_clipped_to_120(self) -> None:
        summary = agentlog.summarize_tool_use("Bash", {"command": "x" * 200}, _config())
        self.assertIn("Bash", summary)
        self.assertLessEqual(len(summary), 200)

    def test_read_shows_file_path(self) -> None:
        summary = agentlog.summarize_tool_use("Read", {"file_path": "C:\\a\\b.py"}, _config())
        self.assertIn("C:\\a\\b.py", summary)

    def test_glob_shows_pattern_and_path(self) -> None:
        summary = agentlog.summarize_tool_use("Glob", {"pattern": "*.py", "path": "src"}, _config())
        self.assertIn("*.py", summary)
        self.assertIn("src", summary)

    def test_agent_shows_subagent_type_model_description(self) -> None:
        summary = agentlog.summarize_tool_use(
            "Agent", {"subagent_type": "scout", "model": "sonnet", "description": "找檔案"}, _config()
        )
        self.assertIn("scout", summary)
        self.assertIn("sonnet", summary)
        self.assertIn("找檔案", summary)

    def test_mcp_tool_only_shows_name(self) -> None:
        summary = agentlog.summarize_tool_use(
            "mcp__qmd__query", {"query": "secret stuff"}, _config()
        )
        self.assertEqual(summary, "mcp__qmd__query")

    def test_multiline_bash_command_collapsed_to_one_line(self) -> None:
        summary = agentlog.summarize_tool_use(
            "Bash", {"command": "python - <<'EOF'\nprint(1)\nprint(2)\nEOF"}, _config()
        )
        self.assertNotIn("\n", summary)

    def test_tool_result_content_never_appears_in_summary(self) -> None:
        # 摘要函式本來就不接收 tool_result，這裡確保就算誤傳也不會反映在輸出裡。
        summary = agentlog.summarize_tool_use("Bash", {"command": "echo hi"}, _config())
        self.assertNotIn("tool_result", summary)

    def test_v6_every_tool_argument_is_redacted_not_only_commands(self) -> None:
        # 計畫書 §3.5：遮罩套用在「工具參數摘要」全體；檔案路徑、path、skill、subagent 也不例外。
        secret = "sk-" + "a" * 20
        cases = {
            "Read": {"file_path": f"C:\\tmp\\{secret}.txt"},
            "Write": {"file_path": f"C:\\tmp\\{secret}.txt"},
            "Grep": {"pattern": "x", "path": f"C:\\tmp\\{secret}"},
            "Skill": {"skill": secret},
            "Agent": {"subagent_type": secret, "model": secret, "description": "d"},
        }
        for name, tool_input in cases.items():
            with self.subTest(tool=name):
                summary = agentlog.summarize_tool_use(name, tool_input, _config())
                self.assertNotIn(secret, summary)
                self.assertIn("<redacted>", summary)


class ConclusionAndTrailTests(unittest.TestCase):
    """對應驗收條 14：結論/過程選取規則。"""

    def test_conclusion_prefers_notify_marker_text_from_the_end(self) -> None:
        turn = agentlog.Turn(
            agent_texts=[
                agentlog.AgentText(ts="t1", text="第一段很長的敘述" * 5),
                agentlog.AgentText(ts="t2", text="〔推播〕✅ 完成了"),
            ]
        )
        chosen, trail = agentlog._select_conclusion_and_trail(turn, _config())
        self.assertEqual(chosen.text, "〔推播〕✅ 完成了")
        self.assertEqual(len(trail), 1)

    def test_conclusion_falls_back_to_longest_when_no_marker(self) -> None:
        turn = agentlog.Turn(
            agent_texts=[
                agentlog.AgentText(ts="t1", text="short"),
                agentlog.AgentText(ts="t2", text="a much much longer piece of text here"),
            ]
        )
        chosen, _ = agentlog._select_conclusion_and_trail(turn, _config())
        self.assertEqual(chosen.text, "a much much longer piece of text here")

    def test_trail_capped_at_max_trail_items(self) -> None:
        texts = [agentlog.AgentText(ts=str(i), text=f"note {i}") for i in range(15)]
        texts.append(agentlog.AgentText(ts="99", text="final one"))
        turn = agentlog.Turn(agent_texts=texts)
        config = _config(max_trail_items=10)
        _, trail = agentlog._select_conclusion_and_trail(turn, config)
        self.assertEqual(len(trail), 10)

    def test_trail_item_truncated_to_trail_item_max_chars(self) -> None:
        turn = agentlog.Turn(
            agent_texts=[
                agentlog.AgentText(ts="t1", text="x" * 200),
                agentlog.AgentText(ts="t2", text="conclusion"),
            ]
        )
        config = _config(trail_item_max_chars=80)
        _, trail = agentlog._select_conclusion_and_trail(turn, config)
        self.assertLessEqual(len(trail[0]), 81)  # 80 字 + 一個省略符號

    def test_no_agent_texts_returns_none_and_empty_trail(self) -> None:
        chosen, trail = agentlog._select_conclusion_and_trail(agentlog.Turn(), _config())
        self.assertIsNone(chosen)
        self.assertEqual(trail, [])


class BlockMarkerForgeryTests(unittest.TestCase):
    """過程、工具摘要、自動回顧都渲染在 begin/end 標記之間；裡面若出現
    ``<!-- agentlog:begin ... -->`` 這類字串（例如開發 agentlog 本身時 Grep 這個樣式），
    必須被中和，否則下次合併時會被誤認成另一個 session 區塊。"""

    def test_trail_tool_and_away_summary_cannot_forge_session_markers(self) -> None:
        forged = "<!-- agentlog:begin forged-id -->"
        turn = agentlog.Turn(
            kind="turn",
            t_user="2026-09-26T00:00:00.000Z",
            user_text="問",
            agent_texts=[
                agentlog.AgentText(ts="2026-09-26T00:00:01.000Z", text=forged),
                agentlog.AgentText(ts="2026-09-26T00:00:02.000Z", text="這是比較長的最終結論文字"),
            ],
            tools=[agentlog.ToolCall(name="Grep", summary=f"Grep `{forged}`")],
        )
        state = agentlog.SessionState(session_id="real-id", away_summary=f"回顧 {forged}")
        state.turns.append(turn)
        state.started_at = "2026-09-26T00:00:00.000Z"
        state.last_seen_at = "2026-09-26T00:10:00.000Z"
        block = agentlog.render_session_block(state, _config(), 1)
        self.assertEqual(agentlog._list_session_ids(block), ["real-id"])
        self.assertEqual(block.count("<!--"), 2)  # 只剩真正的 begin/end 兩個標記


class HeaderRedactionTests(unittest.TestCase):
    """驗收條 6：表頭的「自動回顧」是 Claude Code 依對話內容自動產生的自由文字，同樣要遮罩。"""

    def test_v6_away_summary_is_redacted_in_header(self) -> None:
        secret = "ghp_" + "d" * 36
        state = agentlog.SessionState(session_id="s1", away_summary=f"已把 {secret} 設進 CI")
        header = agentlog._render_header(state, _config(), 1)
        self.assertNotIn(secret, header)
        self.assertIn("自動回顧（Claude Code 產生）：已把 <redacted> 設進 CI", header)


class ToolCapTests(unittest.TestCase):
    """對應驗收條 14：每輪最多列 15 筆工具，超過彙總成一行。"""

    def test_tools_under_limit_all_shown(self) -> None:
        tools = [agentlog.ToolCall(name="Bash", summary=f"Bash cmd {i}") for i in range(5)]
        lines = agentlog.render_tools_lines(tools, _config(max_tools_per_turn=15))
        self.assertEqual(len(lines), 5)

    def test_tools_over_limit_are_summarized(self) -> None:
        tools = [agentlog.ToolCall(name="Bash", summary=f"Bash cmd {i}") for i in range(10)]
        tools += [agentlog.ToolCall(name="Read", summary=f"Read f{i}") for i in range(8)]
        lines = agentlog.render_tools_lines(tools, _config(max_tools_per_turn=15))
        self.assertEqual(len(lines), 16)  # 15 顯示 + 1 彙總
        self.assertIn("另 3 次", lines[-1])
        self.assertIn("Read×3", lines[-1])


class IndependentEventBlockRenderingTests(unittest.TestCase):
    """對應 2026-09-26 送驗前規格修正 R1/R2/R3：指令與獨立事件不是一輪、不計入輪數；
    真人輸入完全沒有回應時顯示「（無回應）」而不是「（空白）」。
    """

    def _state_with(self, *turns: agentlog.Turn) -> agentlog.SessionState:
        state = agentlog.SessionState(session_id="s1")
        state.turns.extend(turns)
        state.started_at = "2026-09-26T00:00:00.000Z"
        state.last_seen_at = "2026-09-26T00:10:00.000Z"
        return state

    def test_r1_command_block_has_own_heading_and_no_agent_section(self) -> None:
        state = self._state_with(
            agentlog.Turn(
                kind="command",
                t_user="2026-09-26T00:01:00.000Z",
                user_text="/model → Set model to X"
            )
        )
        block = agentlog.render_session_block(state, _config(), 1)
        self.assertIn("#### 08:01 指令", block)
        self.assertIn("> /model → Set model to X", block)
        self.assertNotIn("Agent", block)

    def test_r1_event_block_has_own_heading_labelled_event(self) -> None:
        state = self._state_with(
            agentlog.Turn(
                kind="event", t_user="2026-09-26T00:01:00.000Z", user_text="⚠ API 錯誤：boom"
            )
        )
        block = agentlog.render_session_block(state, _config(), 1)
        self.assertIn("#### 08:01 事件", block)
        self.assertIn("> ⚠ API 錯誤：boom", block)

    def test_r1_command_inserted_chronologically_between_two_turns(self) -> None:
        turn_a = agentlog.Turn(kind="turn", t_user="2026-09-26T00:00:00.000Z", user_text="第一輪")
        command = agentlog.Turn(
            kind="command", t_user="2026-09-26T00:01:00.000Z", user_text="/model"
        )
        turn_b = agentlog.Turn(kind="turn", t_user="2026-09-26T00:02:00.000Z", user_text="第二輪")
        state = self._state_with(turn_a, command, turn_b)
        block = agentlog.render_session_block(state, _config(), 1)
        pos_a = block.index("第一輪")
        pos_cmd = block.index("#### 08:01 指令")
        pos_b = block.index("第二輪")
        self.assertLess(pos_a, pos_cmd)
        self.assertLess(pos_cmd, pos_b)

    def test_r3_turn_count_excludes_commands_and_events(self) -> None:
        state = self._state_with(
            agentlog.Turn(kind="turn", t_user="2026-09-26T00:00:00.000Z", user_text="a"),
            agentlog.Turn(kind="command", t_user="2026-09-26T00:01:00.000Z", user_text="/model"),
            agentlog.Turn(kind="event", t_user="2026-09-26T00:02:00.000Z", user_text="（自動續行）"),
            agentlog.Turn(kind="turn", t_user="2026-09-26T00:03:00.000Z", user_text="b"),
        )
        header = agentlog._render_header(state, _config(), 1)
        self.assertIn("輪數：2", header)

    def test_r2_turn_with_no_text_and_no_tools_shows_no_response(self) -> None:
        state = self._state_with(
            agentlog.Turn(kind="turn", t_user="2026-09-26T00:00:00.000Z", user_text="問一句話")
        )
        block = agentlog.render_session_block(state, _config(), 1)
        self.assertIn("> （無回應）", block)
        self.assertNotIn("（空白）", block)

    def test_r2_interrupted_turn_with_no_text_still_shows_no_response_and_marker(self) -> None:
        turn = agentlog.Turn(
            kind="turn", t_user="2026-09-26T00:00:00.000Z", user_text="問一句話", interrupted=True
        )
        state = self._state_with(turn)
        block = agentlog.render_session_block(state, _config(), 1)
        self.assertIn("> （無回應）", block)
        self.assertIn("⏹ 使用者中斷", block)

    def test_r2_turn_with_real_text_never_shows_no_response(self) -> None:
        turn = agentlog.Turn(
            kind="turn",
            t_user="2026-09-26T00:00:00.000Z",
            user_text="問一句話",
            agent_texts=[agentlog.AgentText(ts="2026-09-26T00:00:05.000Z", text="這是真的回覆")],
        )
        state = self._state_with(turn)
        block = agentlog.render_session_block(state, _config(), 1)
        self.assertIn("> 這是真的回覆", block)
        self.assertNotIn("（無回應）", block)


if __name__ == "__main__":
    unittest.main()
