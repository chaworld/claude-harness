"""驗收條 4：標題清洗與檔名組裝。"""
import unittest

import agentlog


class TitleCleaningTests(unittest.TestCase):
    """對應驗收條 4：非法字元、超長標題、全空標題。"""

    def test_v4_strips_windows_illegal_chars(self) -> None:
        raw = r'a\b/c:d*e?f"g<h>i|j'
        out = agentlog.clean_title(raw, 40)
        for ch in r'\/:*?"<>|':
            self.assertNotIn(ch, out)

    def test_v4_strips_obsidian_unfriendly_chars(self) -> None:
        raw = "a#b^c[d]e"
        out = agentlog.clean_title(raw, 40)
        for ch in "#^[]":
            self.assertNotIn(ch, out)

    def test_v4_strips_control_chars(self) -> None:
        raw = "a\x00b\x01c"
        out = agentlog.clean_title(raw, 40)
        self.assertEqual(out, "abc")

    def test_v4_collapses_whitespace(self) -> None:
        out = agentlog.clean_title("a   b\tc\nd", 40)
        self.assertEqual(out, "a b c d")

    def test_v4_truncates_to_max_len(self) -> None:
        raw = "測" * 60
        out = agentlog.clean_title(raw, 40)
        self.assertEqual(len(out), 40)

    def test_v4_60_char_sentence_truncated_to_40(self) -> None:
        raw = "這是一句非常長的句子用來測試標題截斷規則是不是真的會在四十個字之後把多餘的部分全部切掉不留" * 2
        out = agentlog.clean_title(raw, 40)
        self.assertLessEqual(len(out), 40)

    def test_v4_empty_after_cleaning_falls_back_to_session(self) -> None:
        out = agentlog.clean_title(r'\/:*?"<>|', 40)
        self.assertEqual(out, "session")

    def test_v4_strips_trailing_dots_and_spaces(self) -> None:
        out = agentlog.clean_title("hello. . ", 40)
        self.assertFalse(out.endswith("."))
        self.assertFalse(out.endswith(" "))

    def test_build_filename_no_space_between_date_and_title(self) -> None:
        name = agentlog.build_filename("2026-09-26", "我的標題")
        self.assertEqual(name, "2026-09-26我的標題.md")

    def test_v4_full_filename_is_legal_and_bounded(self) -> None:
        raw = 'a\\b/c:d*e?f"g<h>i|j#k^l[m]n' + "測" * 60
        cleaned = agentlog.clean_title(raw, 40)
        name = agentlog.build_filename("2026-09-26", cleaned)
        illegal = set('\\/:*?"<>|#^[]') | {chr(c) for c in range(0x20)}
        title_part = name[len("2026-09-26") : -len(".md")]
        self.assertLessEqual(len(title_part), 40)
        self.assertFalse(set(title_part) & illegal)


class TitleRedactionTests(unittest.TestCase):
    """驗收條 4、6（F1，2026-09-26 第 3 輪修正）：任何來源的標題（ai-title 或首句）都要先
    經 redact_text 再做檔名清洗；標題會同時進檔名、frontmatter title、H1 三處。"""

    def setUp(self) -> None:
        self.config = agentlog.Config(
            vault_copy_dir="X", vault_root="Y", state_dir="Z", projects_dir="W"
        )

    def _state_with_first_prompt(self, text: str) -> agentlog.SessionState:
        state = agentlog.SessionState(session_id="title-redaction")
        state.turns.append(
            agentlog.Turn(kind="turn", t_user="2026-09-26T01:00:00.000Z", user_text=text)
        )
        return state

    def test_v6_first_prompt_title_is_redacted_before_cleaning(self) -> None:
        secret = "sk-" + "a" * 20
        state = self._state_with_first_prompt(secret + "幫我看一下部署腳本")
        agentlog._resolve_title(state, self.config)
        self.assertEqual(state.title_source, "first-prompt")
        self.assertNotIn(secret, state.title)
        self.assertIn("redacted", state.title)

    def test_v6_ai_title_is_redacted_before_cleaning(self) -> None:
        secret = "ghp_" + "b" * 36
        state = agentlog.SessionState(session_id="title-redaction", last_ai_title=f"輪替 {secret} 金鑰")
        agentlog._resolve_title(state, self.config)
        self.assertEqual(state.title_source, "ai-title")
        self.assertNotIn(secret, state.title)

    def test_v6_renamed_title_from_ai_title_is_redacted(self) -> None:
        secret = "AKIA" + "Q" * 16
        state = agentlog.SessionState(
            session_id="title-redaction",
            title="首句標題",
            title_source="first-prompt",
            last_ai_title=f"{secret} 金鑰輪替",
        )
        agentlog._maybe_rename_title(state, self.config, {"title-redaction"})
        self.assertTrue(state.renamed)
        self.assertNotIn(secret, state.title)

    def test_v6_secret_straddling_the_40_char_cut_is_still_redacted(self) -> None:
        # 遮罩必須在截斷之前：若先截到 40 字，「sk-」後面只剩 12 個字元，已經不符合
        # sk-[A-Za-z0-9_-]{16,} 樣式，密鑰前半段就會漏進檔名。
        state = self._state_with_first_prompt("x" * 25 + "sk-" + "a" * 60)
        agentlog._resolve_title(state, self.config)
        self.assertNotIn("sk-", state.title)
        self.assertNotIn("aaaa", state.title)
        self.assertLessEqual(len(state.title), 40)


if __name__ == "__main__":
    unittest.main()
