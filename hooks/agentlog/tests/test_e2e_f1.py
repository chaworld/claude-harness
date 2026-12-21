"""端到端：F1（本 session 快照，含 /model /effort、pasted_content、peer、task-notification、
Agent 派工、fable→opus 模型切換）與 golden 檔逐字比對；另涵蓋驗收條 3、4、6、7。"""
import json
import unittest
from pathlib import Path

import agentlog
from tests._helpers import (
    FAKE_SECRET_BLOB,
    FAKE_SECRET_VALUES,
    GOLDEN_DIR,
    cleanup_sandbox,
    copy_fixture_with_cwd_override,
    make_sandbox,
)

F1_SESSION_ID = "38c350b1-4460-4d98-aa85-fea5b11ca01c"


class F1GoldenTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sandbox = make_sandbox()
        self.addCleanup(cleanup_sandbox, self.sandbox)
        self.config_path = self.sandbox.write_config()
        self.repo = self.sandbox.repo("repo")  # 名稱需與 golden 檔的 project: repo 對齊
        # R6：夾具原始 cwd 是這台機器的 C:\Users\USER（剛好等於 Path.home()），一定要
        # 覆寫成沙盒路徑，否則路由錨點會變成使用者家目錄、整個測試就對不上了。
        self.transcript = copy_fixture_with_cwd_override(
            "f1_own_session.jsonl", self.sandbox.root, self.repo
        )
        stdin_path = self.sandbox.write_stdin(
            "stdin.json", session_id=F1_SESSION_ID, transcript_path=str(
                self.transcript
            ), cwd=str(self.repo)
        )
        rc = agentlog.main(
            ["--event", "stop", "--config", str(self.config_path), "--stdin-file", str(stdin_path)]
        )
        self.assertEqual(rc, 0)
        primary_candidates = list((self.repo / "agent-logs" / "onedream").glob("*.md"))
        self.assertEqual(len(primary_candidates), 1)
        self.primary_path = primary_candidates[0]
        self.doc = self.primary_path.read_text(encoding="utf-8")
        self.normalized = self.doc.replace(str(self.repo), "{REPO_ROOT}")

    def test_v1_matches_golden_exactly(self) -> None:
        golden = (GOLDEN_DIR / "f1_own_session.golden.md").read_text(encoding="utf-8")
        self.assertEqual(self.normalized, golden)

    def test_v2_no_peer_or_task_notification_or_tool_result_leaked(self) -> None:
        for forbidden in (
            "Another Claude session sent a message",
            "<task-notification>",
            "tool_use_id",
            "<local-command-caveat>",
        ):
            self.assertNotIn(forbidden, self.doc)

    def test_r1_slash_commands_rendered_as_independent_command_blocks(self) -> None:
        # R1（2026-09-26 送驗前規格修正）：指令是獨立的「#### HH:MM 指令」區塊，不再有
        # 「（指令）」前綴，也不再接一個空的 Agent 區塊。
        self.assertIn("#### 16:14 指令", self.doc)
        self.assertIn("> /model → Set model to `Fable 5.1`", self.doc)
        self.assertIn("> /effort → Set effort level to max", self.doc)
        self.assertNotIn("（指令）", self.doc)

    def test_r2_no_blank_placeholder_anywhere(self) -> None:
        self.assertNotIn("（空白）", self.doc)

    def test_v3_header_lists_both_models_and_effort_and_entrypoint_and_permission_mode(
        self
    ) -> None:
        self.assertIn("claude-fable-5-1", self.doc)
        self.assertIn("claude-opus-5-5", self.doc)
        self.assertIn("- effort：max", self.doc)
        self.assertIn("- 介面：cli", self.doc)
        self.assertIn("- 權限模式：auto", self.doc)

    def test_v4_filename_uses_ai_title_and_first_message_date(self) -> None:
        self.assertTrue(self.primary_path.name.startswith("2026-09-26"))
        self.assertIn("Harness更新評估與日誌hook規劃", self.primary_path.name)
        self.assertTrue(self.primary_path.name.endswith(".md"))

    def test_v7_copy_is_byte_identical_and_has_project_and_index_false(self) -> None:
        copies = list(self.sandbox.vault_copy_dir.rglob("*.md"))
        self.assertEqual(len(copies), 1)
        copy_text = copies[0].read_text(encoding="utf-8")
        self.assertEqual(copy_text, self.doc)
        self.assertIn("project: repo", copy_text)
        self.assertIn("index: false", copy_text)


class F1RedactionOnRealDataTests(unittest.TestCase):
    """對應驗收條 6：把假 token 注入真實（大且雜亂的）F1 內容，確認全部被遮罩。"""

    def setUp(self) -> None:
        self.sandbox = make_sandbox()
        self.addCleanup(cleanup_sandbox, self.sandbox)
        self.config_path = self.sandbox.write_config()
        self.repo = self.sandbox.repo("secret-repo")

    def test_v6_fake_secrets_injected_into_real_transcript_are_all_masked(self) -> None:
        src_path = Path(self.sandbox.root) / "f1_with_secrets.jsonl"
        # R6：這裡手動改寫每一行時，順便把 cwd 一併覆寫成沙盒路徑（見 _helpers.py 警告：
        # 夾具原始 cwd 是這台機器的真實家目錄）。
        original = copy_fixture_with_cwd_override(
            "f1_own_session.jsonl", self.sandbox.root, self.repo, new_name="_f1_source.jsonl"
        )

        fake_values = {
            "sk_openai": "sk-" + "a" * 20,
            "ghp": "ghp_" + "b" * 36,
            "github_pat": "github_pat_" + "c" * 30,
            "xoxb": "xoxb-1111111111-abcdefghijk",
            "akia": "AKIA" + "Q" * 16,
            "jwt": (
                "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"
                ".eyJzdWIiOiIxMjM0NTY3ODkwIiwibmFtZSI6IkpvaG4gRG9lIn0"
                ".SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
            ),
            "bearer": "Bearer " + "z" * 40,
            "webhook": "https://discord.com/api/webhooks/123456789012345678/fakeWebhookSecretPart",
            "email": "someone@example.com",
        }
        secrets_blob = " ".join(fake_values.values())
        injected_human = False
        injected_bash = False
        out_lines: list[str] = []
        with original.open("r", encoding="utf-8") as f:
            for raw in f:
                raw = raw.rstrip("\n")
                if not raw.strip():
                    continue
                obj = json.loads(raw)
                # 在第一則真人訊息（origin.kind == human）文字裡塞進所有假密鑰。
                if (
                    not injected_human
                    and obj.get("type") == "user"
                    and isinstance(obj.get("origin"), dict)
                    and obj["origin"].get("kind") == "human"
                    and isinstance(obj.get("message", {}).get("content"), str)
                ):
                    obj["message"]["content"] = obj["message"]["content"] + " " + secrets_blob
                    injected_human = True
                # 在第一個 Bash tool_use 的 command 參數裡也塞一個假 token。
                if not injected_bash and obj.get("type") == "assistant":
                    content = obj.get("message", {}).get("content")
                    if isinstance(content, list):
                        for block in content:
                            if isinstance(
                                block, dict
                            ) and block.get("type") == "tool_use" and block.get("name") == "Bash":
                                inp = block.get("input")
                                if isinstance(inp, dict) and "command" in inp:
                                    inp["command"] = str(
                                        inp["command"]
                                    ) + " # " + fake_values["bearer"]
                                    injected_bash = True
                                    break
                out_lines.append(json.dumps(obj, ensure_ascii=False))
        self.assertTrue(injected_human, "應該要找到至少一則真人訊息可以注入")
        self.assertTrue(injected_bash, "應該要找到至少一個 Bash tool_use 可以注入")
        src_path.write_text("\n".join(out_lines) + "\n", encoding="utf-8", newline="\n")
        src = src_path

        stdin_path = self.sandbox.write_stdin(
            "stdin.json", session_id="secret-test-session", transcript_path=str(src), cwd=str(
                self.repo
            )
        )
        rc = agentlog.main(
            ["--event", "stop", "--config", str(self.config_path), "--stdin-file", str(stdin_path)]
        )
        self.assertEqual(rc, 0)
        doc = list(
            (self.repo / "agent-logs" / "onedream").glob("*.md")
        )[0].read_text(encoding="utf-8")

        for key, value in fake_values.items():
            self.assertEqual(doc.count(value), 0, f"{key} 的原始值不該出現在輸出裡")
        self.assertIn("<redacted>", doc)
        self.assertIn("<webhook-redacted>", doc)
        self.assertIn("<email>", doc)


class F1FirstPromptTitleRedactionTests(unittest.TestCase):
    """驗收條 6（F1，2026-09-26 第 3 輪 #6 復現）：F1 刪光 ai-title 列後標題改取首句；
    首句開頭的密鑰不得出現在檔名、frontmatter 的 title:、H1 任何一處（正本與副本皆同）。"""

    def setUp(self) -> None:
        self.sandbox = make_sandbox()
        self.addCleanup(cleanup_sandbox, self.sandbox)
        self.config_path = self.sandbox.write_config()
        self.repo = self.sandbox.repo("title-secret-repo")

    def _transcript_without_ai_title(self, prefix: str) -> Path:
        """複製 F1（cwd 覆寫成沙盒 repo）、刪掉所有 ai-title 列，並在第一則真人訊息前面加上 prefix。"""
        source = copy_fixture_with_cwd_override(
            "f1_own_session.jsonl", self.sandbox.root, self.repo, new_name="_f1_src.jsonl"
        )
        removed_ai_titles = 0
        injected = False
        out_lines: list[str] = []
        with source.open("r", encoding="utf-8") as f:
            for raw in f:
                raw = raw.rstrip("\n")
                if not raw.strip():
                    continue
                obj = json.loads(raw)
                if obj.get("type") == "ai-title":
                    removed_ai_titles += 1
                    continue
                if (
                    not injected
                    and obj.get("type") == "user"
                    and isinstance(obj.get("origin"), dict)
                    and obj["origin"].get("kind") == "human"
                    and isinstance(obj.get("message", {}).get("content"), str)
                ):
                    obj["message"]["content"] = prefix + obj["message"]["content"]
                    injected = True
                out_lines.append(json.dumps(obj, ensure_ascii=False))
        self.assertGreater(removed_ai_titles, 0, "F1 應該要有 ai-title 列可以刪")
        self.assertTrue(injected, "應該要找到第一則真人訊息可以注入")
        dest = self.sandbox.root / "f1_no_ai_title.jsonl"
        dest.write_text("\n".join(out_lines) + "\n", encoding="utf-8", newline="\n")
        return dest

    def _render(self, transcript: Path) -> tuple[Path, str, Path, str]:
        stdin_path = self.sandbox.write_stdin(
            "stdin.json",
            session_id=F1_SESSION_ID,
            transcript_path=str(transcript),
            cwd=str(self.repo),
        )
        config = str(self.config_path)
        rc = agentlog.main(["--event", "stop", "--config", config, "--stdin-file", str(stdin_path)])
        self.assertEqual(rc, 0)
        primaries = list((self.repo / "agent-logs" / "onedream").glob("*.md"))
        copies = list(self.sandbox.vault_copy_dir.rglob("*.md"))
        self.assertEqual(len(primaries), 1)
        self.assertEqual(len(copies), 1)
        return (
            primaries[0],
            primaries[0].read_text(encoding="utf-8"),
            copies[0],
            copies[0].read_text(encoding="utf-8"),
        )

    def test_v6_sk_key_glued_to_first_prompt_absent_from_filename_title_and_h1(self) -> None:
        secret = "sk-" + "a" * 20
        primary, doc, copy, copy_doc = self._render(self._transcript_without_ai_title(secret))
        lines = doc.splitlines()
        title_line = next(line for line in lines if line.startswith("title: "))
        h1_line = next(line for line in lines if line.startswith("# "))
        self.assertNotIn(secret, primary.name)
        self.assertNotIn(secret, copy.name)
        self.assertNotIn(secret, title_line)
        self.assertNotIn(secret, h1_line)
        self.assertEqual(doc.count(secret), 0)
        self.assertEqual(copy_doc.count(secret), 0)
        # 標題確實走的是首句路徑（遮罩後的佔位字清洗成 redacted），不是 ai-title。
        self.assertIn("redacted", title_line)

    def test_v6_every_fake_secret_kind_in_first_prompt_title_path_counts_zero(self) -> None:
        transcript = self._transcript_without_ai_title(FAKE_SECRET_BLOB + " ")
        primary, doc, copy, copy_doc = self._render(transcript)
        for key, value in FAKE_SECRET_VALUES.items():
            with self.subTest(kind=key):
                self.assertEqual(doc.count(value), 0, f"{key} 的原始值不該出現在正本")
                self.assertEqual(copy_doc.count(value), 0, f"{key} 的原始值不該出現在副本")
                self.assertNotIn(value, primary.name)
                self.assertNotIn(value, copy.name)


if __name__ == "__main__":
    unittest.main()
