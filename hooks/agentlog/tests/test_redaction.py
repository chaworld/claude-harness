"""驗收條 6：遮罩規則——假 token、webhook、email、私有 IP、自訂樣式。"""
import unittest

import agentlog
from tests._helpers import cleanup_sandbox, make_sandbox


class RedactionTests(unittest.TestCase):
    """對應驗收條 6：注入假 token 後輸出不得再出現原值。"""

    def setUp(self) -> None:
        self.config = agentlog.Config(
            vault_copy_dir="X", vault_root="Y", state_dir="Z", projects_dir="W"
        )

    def test_v6_openai_style_key_is_redacted(self) -> None:
        raw = "sk-" + "a" * 20
        out = agentlog.redact_text(f"my key is {raw}", self.config)
        self.assertNotIn(raw, out)
        self.assertIn("<redacted>", out)

    def test_v6_github_pat_is_redacted(self) -> None:
        raw = "ghp_" + "b" * 36
        out = agentlog.redact_text(raw, self.config)
        self.assertNotIn(raw, out)

    def test_v6_github_pat_new_style_is_redacted(self) -> None:
        raw = "github_pat_" + "c" * 30
        out = agentlog.redact_text(raw, self.config)
        self.assertNotIn(raw, out)

    def test_v6_slack_token_is_redacted(self) -> None:
        raw = "xoxb-" + "1234567890-abcdef"
        out = agentlog.redact_text(raw, self.config)
        self.assertNotIn(raw, out)

    def test_v6_aws_key_is_redacted(self) -> None:
        raw = "AKIA" + "Q" * 16
        out = agentlog.redact_text(raw, self.config)
        self.assertNotIn(raw, out)

    def test_v6_jwt_is_redacted(self) -> None:
        # 真實 JWT 範例（jwt.io 預設示範用值，非任何人的真實密鑰）。
        raw = (
            "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"
            ".eyJzdWIiOiIxMjM0NTY3ODkwIiwibmFtZSI6IkpvaG4gRG9lIn0"
            ".SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
        )
        out = agentlog.redact_text(raw, self.config)
        self.assertNotIn(raw, out)
        self.assertIn("<redacted>", out)

    def test_v6_bearer_token_is_redacted(self) -> None:
        raw_token = "x" * 40
        out = agentlog.redact_text(f"header value: Bearer {raw_token}", self.config)
        self.assertNotIn(raw_token, out)
        self.assertIn("Bearer <redacted>", out)

    def test_v6_bearer_after_authorization_keyword_still_hides_token(self) -> None:
        # 「Authorization:」本身也是鍵值樣式的關鍵字，兩條規則會疊加套用；
        # 這裡只要求原始密鑰片段確實消失（疊加後的確切字面不強制規定）。
        raw_token = "y" * 40
        out = agentlog.redact_text(f"Authorization: Bearer {raw_token}", self.config)
        self.assertNotIn(raw_token, out)
        self.assertIn("<redacted>", out)

    def test_v6_discord_webhook_is_redacted(self) -> None:
        raw = "https://discord.com/api/webhooks/123456789012345678/abcDEF-secretpart"
        out = agentlog.redact_text(raw, self.config)
        self.assertNotIn("secretpart", out)
        self.assertIn("<webhook-redacted>", out)

    def test_v6_key_value_style_is_redacted(self) -> None:
        raw = "api_key=abcdef123456SECRET"
        out = agentlog.redact_text(raw, self.config)
        self.assertNotIn("abcdef123456SECRET", out)

    def test_v6_email_is_masked_by_default(self) -> None:
        out = agentlog.redact_text("contact me at someone@example.com please", self.config)
        self.assertNotIn("someone@example.com", out)
        self.assertIn("<email>", out)

    def test_v6_email_kept_when_mask_emails_false(self) -> None:
        config = agentlog.Config(
            vault_copy_dir="X", vault_root="Y", state_dir="Z", projects_dir="W", mask_emails=False
        )
        out = agentlog.redact_text("someone@example.com", config)
        self.assertIn("someone@example.com", out)

    def test_private_ip_untouched_by_default(self) -> None:
        out = agentlog.redact_text("connect to 10.9.9.9 now", self.config)
        self.assertIn("10.9.9.9", out)

    def test_private_ip_masked_when_enabled(self) -> None:
        config = agentlog.Config(
            vault_copy_dir="X",
            vault_root="Y",
            state_dir="Z",
            projects_dir="W",
            mask_private_ips=True,
        )
        out = agentlog.redact_text("connect to 10.9.9.9 now", config)
        self.assertNotIn("10.9.9.9", out)

    def test_extra_redact_patterns_applied(self) -> None:
        config = agentlog.Config(
            vault_copy_dir="X",
            vault_root="Y",
            state_dir="Z",
            projects_dir="W",
            extra_redact_patterns=[r"MYSECRET-\d+"],
        )
        out = agentlog.redact_text("token is MYSECRET-42 here", config)
        self.assertNotIn("MYSECRET-42", out)

    def test_empty_string_returns_empty(self) -> None:
        self.assertEqual(agentlog.redact_text("", self.config), "")


class RemoteCredentialStrippingTests(unittest.TestCase):
    """驗收條 6：frontmatter 的 remote: 取自 .git/config；URL 裡的帳密不論哪種 scheme 都要拿掉。"""

    def setUp(self) -> None:
        self.sandbox = make_sandbox()
        self.addCleanup(cleanup_sandbox, self.sandbox)

    def _remote_for(self, url: str) -> str:
        repo = self.sandbox.repo("remote-repo")
        (repo / ".git" / "config").write_text(
            f'[core]\n\trepositoryformatversion = 0\n[remote "origin"]\n\turl = {url}\n',
            encoding="utf-8",
        )
        return agentlog._read_git_remote(str(repo))

    def test_v6_credentials_stripped_for_https_http_and_ssh(self) -> None:
        secret = "ghp_" + "e" * 36
        for url in (
            f"https://someone:{secret}@github.com/nobody/repo.git",
            f"http://someone:{secret}@example.com/nobody/repo.git",
            f"ssh://someone:{secret}@example.com/nobody/repo.git",
        ):
            with self.subTest(url=url.split("://")[0]):
                remote = self._remote_for(url)
                self.assertNotIn(secret, remote)
                self.assertNotIn("someone", remote)
                self.assertTrue(remote.endswith("/nobody/repo"))


if __name__ == "__main__":
    unittest.main()
