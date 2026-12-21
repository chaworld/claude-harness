"""G2、G3（2026-09-26 第 3 輪追加）：state 與 agentlog.log 都不得保存未遮罩的原文。

- G2：使用者文字、Agent 文字、過程、工具參數摘要、自動回顧、事件文字在寫進 state 之前
  就先遮罩；注入 12 種假值後，state 的 json 檔裡每一種原值的計數都要是 0。
- G3：agentlog.log 只准記 session_id、路徑、計數、錯誤類型；觸發 WARNING 與 ERROR 路徑
  （壞 JSON 行、解析例外、頂層例外、壞 stdin、壞的自訂遮罩樣式）後，log 裡原值的計數
  同樣是 0。
"""
import json
import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from unittest import mock

import agentlog
from tests._helpers import (
    FAKE_SECRET_BLOB,
    FAKE_SECRET_VALUES,
    cleanup_sandbox,
    copy_fixture_with_cwd_override,
    make_sandbox,
    new_session_id,
)

_BLOB = FAKE_SECRET_BLOB


def _line(obj: dict[str, object]) -> str:
    return json.dumps(obj, ensure_ascii=False)


def _user(cwd: Path, ts: str, content: str, human: bool = True) -> dict[str, object]:
    obj: dict[str, object] = {
        "type": "user",
        "timestamp": ts,
        "cwd": str(cwd),
        "isSidechain": False,
        "message": {"role": "user", "content": content},
    }
    if human:
        obj["origin"] = {"kind": "human"}
    return obj


def _system(cwd: Path, ts: str, subtype: str, **fields: object) -> dict[str, object]:
    return {"type": "system", "subtype": subtype, "timestamp": ts, "cwd": str(cwd), **fields}


def _every_ingestion_point_transcript(path: Path, cwd: Path) -> None:
    """寫一份 transcript，把假值塞進每一個會被存進 state 的內容欄位。"""
    tool_uses = [
        {"type": "tool_use", "name": "Bash", "input": {"command": f"echo {_BLOB}"}},
        {
            "type": "tool_use",
            "name": "Agent",
            "input": {"subagent_type": FAKE_SECRET_VALUES["sk_openai"], "description": _BLOB},
        },
        {"type": "tool_use", "name": "Read", "input": {"file_path": f"C:\\tmp\\{_BLOB}"}},
    ]
    assistant = {
        "type": "assistant",
        "timestamp": "2026-09-26T09:00:05.000Z",
        "cwd": str(cwd),
        "isSidechain": False,
        "message": {
            "model": "claude-test",
            "content": [{"type": "text", "text": f"回覆 {_BLOB}"}, *tool_uses],
        },
    }
    command = f"<command-name>/model</command-name>\n<command-args>{_BLOB}</command-args>"
    lines = [
        _user(cwd, "2026-09-26T09:00:00.000Z", f"第一句 {_BLOB}"),
        assistant,
        {"type": "ai-title", "aiTitle": f"標題 {_BLOB}"},
        _system(
            cwd,
            "2026-09-26T09:01:00.000Z",
            "away_summary",
            content=f"回顧 {_BLOB} (disable recaps in /config)",
        ),
        _system(cwd, "2026-09-26T09:02:00.000Z", "api_error", error={"formatted": f"錯誤 {_BLOB}"}),
        _system(cwd, "2026-09-26T09:03:00.000Z", "informational", content=_BLOB),
        _user(cwd, "2026-09-26T09:04:00.000Z", command, human=False),
        _user(
            cwd,
            "2026-09-26T09:04:01.000Z",
            f"<local-command-stdout>{_BLOB}</local-command-stdout>",
            human=False,
        ),
        _user(cwd, "2026-09-26T09:05:00.000Z", f"第二句（還沒有回覆）{_BLOB}"),
    ]
    path.write_text("\n".join(_line(o) for o in lines) + "\n", encoding="utf-8", newline="\n")


class StateRedactionTests(unittest.TestCase):
    """G2：state json 裡不得有任何未遮罩的原值。"""

    def setUp(self) -> None:
        self.sandbox = make_sandbox()
        self.addCleanup(cleanup_sandbox, self.sandbox)
        self.config_path = self.sandbox.write_config()
        self.repo = self.sandbox.repo("state-privacy-repo")

    def _run(self, event: str, session_id: str, transcript: Path, **extra: object) -> None:
        stdin_path = self.sandbox.write_stdin(
            f"{event}.json",
            session_id=session_id,
            transcript_path=str(transcript),
            cwd=str(self.repo),
            **extra,
        )
        config = str(self.config_path)
        argv = ["--event", event, "--config", config, "--stdin-file", str(stdin_path)]
        self.assertEqual(agentlog.main(argv), 0)

    def _assert_no_raw_value(self, text: str, where: str) -> None:
        for key, value in FAKE_SECRET_VALUES.items():
            with self.subTest(where=where, kind=key):
                self.assertEqual(text.count(value), 0, f"{where} 不該含 {key} 的原值")

    def test_g2_every_ingestion_point_is_redacted_before_it_reaches_state(self) -> None:
        sid = new_session_id()
        transcript = self.sandbox.root / "every-point.jsonl"
        _every_ingestion_point_transcript(transcript, self.repo)
        self._run("stop", sid, transcript, last_assistant_message=f"暫代結論 {_BLOB}")
        self._run("session_end", sid, transcript, reason="other")

        state_text = (self.sandbox.state_dir / f"{sid}.json").read_text(encoding="utf-8")
        self._assert_no_raw_value(state_text, "state json")
        # 確認假值真的走過每個入庫欄位（被遮成佔位字，而不是根本沒被存進來）。
        state = json.loads(state_text)
        self.assertIn("<redacted>", state["away_summary"])
        self.assertIn("<redacted>", state["last_ai_title"])
        kinds = [t["kind"] for t in state["turns"]]
        self.assertEqual(kinds.count("turn"), 2)
        self.assertIn("command", kinds)
        self.assertGreaterEqual(kinds.count("event"), 2)
        self.assertIn("<redacted>", state["turns"][-1]["provisional_text"])
        documents = [*self.repo.rglob("*.md"), *self.sandbox.vault_copy_dir.rglob("*.md")]
        self.assertEqual(len(documents), 2)
        for document in documents:
            self._assert_no_raw_value(document.read_text(encoding="utf-8"), document.name)
        log_text = (self.sandbox.state_dir / "agentlog.log").read_text(encoding="utf-8")
        self._assert_no_raw_value(log_text, "log")

    def test_g2_real_f1_transcript_with_injected_secrets_leaves_no_raw_value_in_state(self) -> None:
        source = copy_fixture_with_cwd_override(
            "f1_own_session.jsonl", self.sandbox.root, self.repo, new_name="_f1_src.jsonl"
        )
        injected_human = injected_bash = False
        out_lines: list[str] = []
        with source.open("r", encoding="utf-8") as f:
            for raw in f:
                if not raw.strip():
                    continue
                obj = json.loads(raw)
                message = obj.get("message")
                content = message.get("content") if isinstance(message, dict) else None
                origin = obj.get("origin")
                is_human = isinstance(origin, dict) and origin.get("kind") == "human"
                if not injected_human and is_human and isinstance(content, str):
                    message["content"] = f"{content} {_BLOB}"
                    injected_human = True
                is_assistant = obj.get("type") == "assistant"
                if not injected_bash and is_assistant and isinstance(content, list):
                    for block in content:
                        if isinstance(block, dict) and block.get("name") == "Bash":
                            command = block["input"].get("command", "")
                            block["input"]["command"] = f"{command} # {_BLOB}"
                            injected_bash = True
                            break
                out_lines.append(_line(obj))
        self.assertTrue(injected_human and injected_bash)
        transcript = self.sandbox.root / "f1_with_secrets.jsonl"
        transcript.write_text("\n".join(out_lines) + "\n", encoding="utf-8", newline="\n")
        sid = new_session_id()
        self._run("stop", sid, transcript)
        state_text = (self.sandbox.state_dir / f"{sid}.json").read_text(encoding="utf-8")
        self._assert_no_raw_value(state_text, "state json")


class LogPrivacyTests(unittest.TestCase):
    """G3：agentlog.log 只准記 session_id、路徑、計數、錯誤類型，絕不帶內容。"""

    def setUp(self) -> None:
        self.sandbox = make_sandbox()
        self.addCleanup(cleanup_sandbox, self.sandbox)
        self.repo = self.sandbox.repo("log-privacy-repo")
        self.log_path = self.sandbox.state_dir / "agentlog.log"

    def _stdin(self, transcript: Path) -> Path:
        return self.sandbox.write_stdin(
            "stdin.json",
            session_id=new_session_id(),
            transcript_path=str(transcript),
            cwd=str(self.repo),
        )

    def _main(self, config_path: Path, stdin_path: Path) -> int:
        argv = ["--event", "stop", "--config", str(config_path), "--stdin-file", str(stdin_path)]
        with redirect_stderr(StringIO()):
            return agentlog.main(argv)

    def test_g3_warning_and_error_paths_never_log_content(self) -> None:
        config_path = self.sandbox.write_config()
        transcript = self.sandbox.root / "bad-lines.jsonl"
        good_user = _user(self.repo, "2026-09-26T09:00:00.000Z", f"正常一句 {_BLOB}")
        system_line = _system(self.repo, "2026-09-26T09:00:01.000Z", "informational", content=_BLOB)
        bad_json = '{"type": "user", "message": {"content": "' + _BLOB + '"'  # 故意缺右括號
        transcript.write_text(
            "\n".join([_line(good_user), bad_json, _line(system_line)]) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        # WARNING 路徑一：壞 JSON 行；二：單行解析例外，而且例外訊息本身就夾帶假值。
        with mock.patch.object(agentlog, "_apply_system_line", side_effect=KeyError(_BLOB)):
            self.assertEqual(self._main(config_path, self._stdin(transcript)), 0)
        # ERROR 路徑：頂層防護網接到的未預期例外，訊息同樣夾帶假值。
        with mock.patch.object(agentlog, "_resolve_outcome", side_effect=RuntimeError(_BLOB)):
            self.assertEqual(self._main(config_path, self._stdin(transcript)), 0)
        # WARNING 路徑三：stdin 不是 JSON（內容就是假值）。
        not_json = self.sandbox.root / "not-json.txt"
        not_json.write_text(f"{_BLOB} {{{{", encoding="utf-8")
        self.assertEqual(self._main(config_path, not_json), 0)
        # WARNING 路徑四：自訂遮罩樣式本身不合法（樣式裡含假值）。
        bad_pattern_config = self.sandbox.write_config(
            extra_redact_patterns=[FAKE_SECRET_VALUES["sk_openai"] + "("]
        )
        self.assertEqual(self._main(bad_pattern_config, self._stdin(transcript)), 0)

        log_text = self.log_path.read_text(encoding="utf-8")
        for marker in ("WARNING", "ERROR", "KeyError", "RuntimeError", "JSONDecodeError"):
            self.assertIn(marker, log_text)
        self.assertIn("extra_redact_patterns", log_text)
        for key, value in FAKE_SECRET_VALUES.items():
            with self.subTest(kind=key):
                self.assertEqual(log_text.count(value), 0, f"log 不該含 {key} 的原值")


if __name__ == "__main__":
    unittest.main()
