"""驗收條 2、11：真人判定（origin.kind 與舊格式啟發式）、事件（中斷／自動續行／context 壓縮／系統事件）。"""
import unittest

import agentlog


def _config() -> agentlog.Config:
    return agentlog.Config(vault_copy_dir="X", vault_root="Y", state_dir="Z", projects_dir="W")


def _state() -> agentlog.SessionState:
    return agentlog.SessionState(session_id="s1")


class HumanDetectionTests(unittest.TestCase):
    """對應驗收條 2：真人段落恰好是 origin.kind=="human" 的那些行。"""

    def test_v2_origin_human_starts_new_turn(self) -> None:
        state = _state()
        obj = {
            "type": "user",
            "timestamp": "2026-09-26T08:00:00.000Z",
            "message": {"role": "user", "content": "hello world"},
            "origin": {"kind": "human"},
        }
        agentlog._apply_line(obj, state, _config())
        self.assertEqual(len(state.turns), 1)
        self.assertEqual(state.turns[0].user_text, "hello world")
        self.assertEqual(state.started_at, "2026-09-26T08:00:00.000Z")

    def test_v2_origin_peer_is_ignored(self) -> None:
        state = _state()
        obj = {
            "type": "user",
            "timestamp": "2026-09-26T08:00:00.000Z",
            "message": {
                "role": "user",
                "content": (
                    "Another Claude session sent a message:\n<agent-message>hi</agent-message>"
                ),
            },
            "origin": {"kind": "peer"},
            "isMeta": True,
        }
        agentlog._apply_line(obj, state, _config())
        self.assertEqual(len(state.turns), 0)

    def test_v2_origin_task_notification_is_ignored(self) -> None:
        state = _state()
        obj = {
            "type": "user",
            "timestamp": "2026-09-26T08:00:00.000Z",
            "message": {
                "role": "user",
                "content": "<task-notification>\n<task-id>x</task-id>\n</task-notification>"
            },
            "origin": {"kind": "task-notification"},
        }
        agentlog._apply_line(obj, state, _config())
        self.assertEqual(len(state.turns), 0)

    def test_v2_tool_result_row_never_becomes_human_even_without_origin(self) -> None:
        state = _state()
        obj = {
            "type": "user",
            "timestamp": "2026-09-26T08:00:00.000Z",
            "message": {
                "role": "user",
                "content": [
                    {"type": "tool_result", "tool_use_id": "t1", "content": "some tool output"}
                ],
            },
        }
        agentlog._apply_line(obj, state, _config())
        self.assertEqual(len(state.turns), 0)

    def test_v2_local_command_caveat_is_ignored(self) -> None:
        state = _state()
        obj = {
            "type": "user",
            "timestamp": "2026-09-26T08:00:00.000Z",
            "message": {
                "role": "user",
                "content": "<local-command-caveat>Caveat: ...</local-command-caveat>"
            },
        }
        agentlog._apply_line(obj, state, _config())
        self.assertEqual(len(state.turns), 0)

    def test_v2_slash_command_and_stdout_pairing(self) -> None:
        # R1（2026-09-26 送驗前規格修正）：指令不是一輪，是獨立的 "command" 區塊。
        state = _state()
        cmd = {
            "type": "user",
            "timestamp": "2026-09-26T08:00:00.000Z",
            "message": {
                "role": "user",
                "content": (
                    "<command-name>/model</command-name>\n"
                    "            <command-message>model</command-message>\n"
                    "            <command-args></command-args>"
                ),
            },
        }
        stdout = {
            "type": "user",
            "timestamp": "2026-09-26T08:00:01.000Z",
            "message": {
                "role": "user",
                "content": "<local-command-stdout>Set model to `Fable 5.1`</local-command-stdout>",
            },
        }
        agentlog._apply_line(cmd, state, _config())
        agentlog._apply_line(stdout, state, _config())
        self.assertEqual(len(state.turns), 1)
        self.assertEqual(state.turns[0].kind, "command")
        self.assertNotIn("（指令）", state.turns[0].user_text)
        self.assertIn("/model", state.turns[0].user_text)
        self.assertIn("Set model to `Fable 5.1`", state.turns[0].user_text)

    def test_v2_slash_command_stdout_strips_ansi_escape_codes(self) -> None:
        state = _state()
        cmd = {
            "type": "user",
            "timestamp": "2026-09-26T08:00:00.000Z",
            "message": {
                "role": "user",
                "content": (
                    "<command-name>/config</command-name>\n"
                    "<command-message>config</command-message>\n"
                    "<command-args></command-args>"
                ),
            },
        }
        stdout = {
            "type": "user",
            "timestamp": "2026-09-26T08:00:01.000Z",
            "message": {
                "role": "user",
                "content": (
                    "<local-command-stdout>Set output style to "
                    "\x1b[1mTable First\x1b[22m</local-command-stdout>"
                ),
            },
        }
        agentlog._apply_line(cmd, state, _config())
        agentlog._apply_line(stdout, state, _config())
        self.assertNotIn("\x1b", state.turns[0].user_text)
        self.assertIn("Set output style to Table First", state.turns[0].user_text)

    def test_v2_slash_command_with_args(self) -> None:
        state = _state()
        cmd = {
            "type": "user",
            "timestamp": "2026-09-26T08:00:00.000Z",
            "message": {
                "role": "user",
                "content": (
                    "<command-name>/effort</command-name>\n"
                    "<command-message>effort</command-message>\n"
                    "<command-args>max</command-args>"
                ),
            },
        }
        agentlog._apply_line(cmd, state, _config())
        self.assertEqual(state.turns[0].kind, "command")
        self.assertEqual(state.turns[0].user_text, "/effort max")


class OldFormatFallbackTests(unittest.TestCase):
    """對應驗收條 2 補充：沒有 origin 欄位的舊格式，退回啟發式判定。"""

    def test_string_content_without_origin_is_human(self) -> None:
        state = _state()
        obj = {
            "type": "user",
            "timestamp": "2026-09-26T08:00:00.000Z",
            "message": {"role": "user", "content": "plain string, no origin field"},
        }
        agentlog._apply_line(obj, state, _config())
        self.assertEqual(len(state.turns), 1)

    def test_array_with_text_no_tool_result_without_origin_is_human(self) -> None:
        state = _state()
        obj = {
            "type": "user",
            "timestamp": "2026-09-26T08:00:00.000Z",
            "message": {"role": "user", "content": [{"type": "text", "text": "hi there"}]},
        }
        agentlog._apply_line(obj, state, _config())
        self.assertEqual(len(state.turns), 1)
        self.assertEqual(state.turns[0].user_text, "hi there")

    def test_ismeta_true_without_origin_is_skipped(self) -> None:
        state = _state()
        obj = {
            "type": "user",
            "timestamp": "2026-09-26T08:00:00.000Z",
            "message": {"role": "user", "content": "should be skipped"},
            "isMeta": True,
        }
        agentlog._apply_line(obj, state, _config())
        self.assertEqual(len(state.turns), 0)

    def test_another_session_prefix_without_origin_is_skipped(self) -> None:
        state = _state()
        obj = {
            "type": "user",
            "timestamp": "2026-09-26T08:00:00.000Z",
            "message": {"role": "user", "content": "Another Claude session sent a message:\nhello"},
        }
        agentlog._apply_line(obj, state, _config())
        self.assertEqual(len(state.turns), 0)


class InterruptAndEventTests(unittest.TestCase):
    """對應驗收條 11：⏹ 使用者中斷／（自動續行）／（context 壓縮）／系統事件。"""

    def test_v11_interrupted_plain(self) -> None:
        state = _state()
        state.turns.append(agentlog.Turn(t_user="t0", user_text="do something"))
        obj = {
            "type": "user",
            "timestamp": "2026-09-26T08:00:01.000Z",
            "message": {
                "role": "user",
                "content": [{"type": "text", "text": "[Request interrupted by user]"}]
            },
        }
        agentlog._apply_line(obj, state, _config())
        self.assertTrue(state.turns[-1].interrupted)

    def test_v11_interrupted_for_tool_use_variant(self) -> None:
        state = _state()
        state.turns.append(agentlog.Turn(t_user="t0", user_text="do something"))
        obj = {
            "type": "user",
            "timestamp": "2026-09-26T08:00:01.000Z",
            "message": {
                "role": "user",
                "content": [{"type": "text", "text": "[Request interrupted by user for tool use]"}],
            },
        }
        agentlog._apply_line(obj, state, _config())
        self.assertTrue(state.turns[-1].interrupted)

    def test_v11_auto_continuation_event_not_new_turn(self) -> None:
        # R1：自動續行是不屬於任何真人輸入的獨立事件區塊，不計入輪數（R3）。
        state = _state()
        state.turns.append(agentlog.Turn(t_user="t0", user_text="do something"))
        obj = {
            "type": "user",
            "timestamp": "2026-09-26T08:00:01.000Z",
            "message": {"role": "user", "content": "continuing"},
            "origin": {"kind": "auto-continuation"},
        }
        agentlog._apply_line(obj, state, _config())
        self.assertEqual(len(state.turns), 2)
        self.assertEqual(state.turns[-1].kind, "event")
        self.assertEqual(state.turns[-1].user_text, "（自動續行）")
        self.assertEqual(sum(1 for t in state.turns if t.kind == "turn"), 1)  # R3：輪數只算真人輸入

    def test_v11_compact_summary_event_and_not_human(self) -> None:
        state = _state()
        state.turns.append(agentlog.Turn(t_user="t0", user_text="do something"))
        obj = {
            "type": "user",
            "timestamp": "2026-09-26T08:00:01.000Z",
            "message": {"role": "user", "content": "summary text"},
            "isCompactSummary": True,
        }
        agentlog._apply_line(obj, state, _config())
        self.assertEqual(len(state.turns), 2)
        self.assertEqual(state.turns[-1].kind, "event")
        self.assertEqual(state.turns[-1].user_text, "（context 壓縮）")
        self.assertEqual(sum(1 for t in state.turns if t.kind == "turn"), 1)

    def test_v11_api_error_event(self) -> None:
        state = _state()
        state.turns.append(agentlog.Turn(t_user="t0", user_text="x"))
        obj = {
            "type": "system",
            "subtype": "api_error",
            "timestamp": "2026-09-26T08:00:02.000Z",
            "error": {
                "message": "Connection error.", "formatted": "Connection dropped (ECONNRESET)"
            },
        }
        agentlog._apply_line(obj, state, _config())
        self.assertEqual(state.turns[-1].kind, "event")
        self.assertIn("⚠ API 錯誤：Connection dropped (ECONNRESET)", state.turns[-1].user_text)
        self.assertEqual(sum(1 for t in state.turns if t.kind == "turn"), 1)

    def test_v11_informational_event(self) -> None:
        state = _state()
        state.turns.append(agentlog.Turn(t_user="t0", user_text="x"))
        obj = {
            "type": "system",
            "subtype": "informational",
            "timestamp": "2026-09-26T08:00:02.000Z",
            "content": "Usage limit reached",
        }
        agentlog._apply_line(obj, state, _config())
        self.assertEqual(state.turns[-1].kind, "event")
        self.assertIn("ℹ Usage limit reached", state.turns[-1].user_text)

    def test_v11_away_summary_strips_suffix(self) -> None:
        state = _state()
        obj = {
            "type": "system",
            "subtype": "away_summary",
            "content": "工作已完成，下一步等你決定。 (disable recaps in /config)",
        }
        agentlog._apply_line(obj, state, _config())
        self.assertEqual(state.away_summary, "工作已完成，下一步等你決定。")

    def test_v11_turn_duration_accumulates(self) -> None:
        state = _state()
        agentlog._apply_line(
            {"type": "system", "subtype": "turn_duration", "durationMs": 1000}, state, _config()
        )
        agentlog._apply_line(
            {"type": "system", "subtype": "turn_duration", "durationMs": 2500}, state, _config()
        )
        self.assertEqual(state.turn_duration_ms_total, 3500)

    def test_v11_stop_hook_summary_is_ignored(self) -> None:
        state = _state()
        state.turns.append(agentlog.Turn(t_user="t0", user_text="x"))
        obj = {"type": "system", "subtype": "stop_hook_summary", "hookCount": 2}
        agentlog._apply_line(obj, state, _config())
        self.assertEqual(len(state.turns), 1)  # 沒有新增任何獨立事件區塊

    def test_sidechain_lines_are_skipped_entirely(self) -> None:
        state = _state()
        obj = {
            "type": "user",
            "isSidechain": True,
            "timestamp": "2026-09-26T08:00:00.000Z",
            "message": {"role": "user", "content": "hi"},
            "origin": {"kind": "human"},
        }
        agentlog._apply_line(obj, state, _config())
        self.assertEqual(len(state.turns), 0)


class TitleAndPermissionCollectionTests(unittest.TestCase):
    """ai-title 與 permission-mode 蒐集。"""

    def test_ai_title_keeps_latest_value(self) -> None:
        state = _state()
        agentlog._apply_line({"type": "ai-title", "aiTitle": "第一版標題"}, state, _config())
        agentlog._apply_line({"type": "ai-title", "aiTitle": "最新版標題"}, state, _config())
        self.assertEqual(state.last_ai_title, "最新版標題")

    def test_permission_mode_row_collected(self) -> None:
        state = _state()
        agentlog._apply_line(
            {"type": "permission-mode", "permissionMode": "auto"}, state, _config()
        )
        self.assertIn("auto", state.permission_modes)

    def test_deferred_and_misc_types_are_skipped(self) -> None:
        state = _state()
        for t in (
            "last-prompt",
            "mode",
            "attachment",
            "file-history-snapshot",
            "atis-latch",
            "queue-operation",
            "cost-state"
        ):
            agentlog._apply_line({"type": t}, state, _config())
        self.assertEqual(len(state.turns), 0)
        self.assertEqual(state.models, [])


if __name__ == "__main__":
    unittest.main()
