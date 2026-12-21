"""測試共用工具：建立隔離沙盒（state/vault/projects/repo 全在暫存目錄）、寫設定檔與 stdin。

隔離硬規則：所有測試一律透過這裡的 helper 把 state_dir / vault_root / vault_copy_dir /
projects_dir 導向暫存目錄，絕不觸碰正式的 state_dir（C:\\Users\\USER\\AppData\\Local\\agentlog\\state\\）
或任何真實 repo / vault 路徑。
"""
from __future__ import annotations

import json
import logging
import shutil
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
GOLDEN_DIR = FIXTURES_DIR / "golden"

_RMTREE_ATTEMPTS = 5
_RMTREE_RETRY_SECONDS = 0.2

# 驗收條 6 與 G2/G3 共用的 12 種假密鑰（全部是假值，格式對齊計畫書 §3.5 的遮罩樣式）。
FAKE_SECRET_VALUES: dict[str, str] = {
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
    "key_value": "api_key=FAKEKEY" + "9" * 12,
    "discord_webhook": "https://discord.com/api/webhooks/123456789012345678/fakeWebhookSecretPart",
    "slack_webhook": "https://hooks.slack.com/services/T0000000/B0000000/" + "X" * 24,
    "line_notify": "https://notify-api.line.me/api/notify?id=fakeLineNotifyPart",
    "email": "someone@example.com",
}
FAKE_SECRET_BLOB = " ".join(FAKE_SECRET_VALUES.values())


@dataclass
class Sandbox:
    """一組互不相干的隔離目錄，供單一測試使用。"""

    root: Path
    state_dir: Path
    vault_root: Path
    vault_copy_dir: Path
    projects_dir: Path
    config_path: Path

    def repo(self, name: str = "repo", worktree: bool = False) -> Path:
        """建一個假 git repo（``.git`` 是目錄，或 worktree 模式下是指向檔案），回傳其路徑。"""
        repo_dir = self.root / name
        repo_dir.mkdir(parents=True, exist_ok=True)
        if worktree:
            real_git_dir = self.root / f".{name}-gitdir"
            (real_git_dir / "worktrees" / name).mkdir(parents=True, exist_ok=True)
            (real_git_dir / "config").write_text(
                '[core]\n\trepositoryformatversion = 0\n[remote "origin"]\n'
                "\turl = https://example.com/nobody/repo.git\n",
                encoding="utf-8",
            )
            (real_git_dir / "worktrees" / name / "config").write_text("", encoding="utf-8")
            (repo_dir / ".git").write_text(f"gitdir: {real_git_dir}\n", encoding="utf-8")
        else:
            git_dir = repo_dir / ".git"
            git_dir.mkdir(parents=True, exist_ok=True)
            (git_dir / "config").write_text(
                '[core]\n\trepositoryformatversion = 0\n[remote "origin"]\n'
                "\turl = https://example.com/nobody/repo.git\n",
                encoding="utf-8",
            )
            # R7（2026-09-26 第 2 次隔離修正）：.git 是資料夾時必須含 HEAD 才算「有效」
            # 的 repo 標記，否則 find_git_root 不會認得它。
            (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        return repo_dir

    def write_config(self, **overrides: object) -> Path:
        """把 overrides 疊在隔離路徑之上寫成 config.json，回傳路徑。"""
        data: dict[str, object] = {
            "author": "onedream",
            "vault_copy_dir": str(self.vault_copy_dir),
            "vault_root": str(self.vault_root),
            "state_dir": str(self.state_dir),
            "projects_dir": str(self.projects_dir),
            # 既有測試的假 repo 沒有可查的公開 remote；預設關掉公開 repo 防護以維持舊語意，
            # 要測防護的測試自己用 overrides 傳 public_repo_guard=True。
            "public_repo_guard": False,
        }
        data.update(overrides)
        self.config_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return self.config_path

    def write_stdin(self, name: str, **fields: object) -> Path:
        """把 fields 寫成一個 stdin JSON 檔，回傳路徑。"""
        path = self.root / name
        path.write_text(json.dumps(fields, ensure_ascii=False), encoding="utf-8")
        return path


def make_sandbox(base: Path | None = None) -> Sandbox:
    """建立一組全新的隔離沙盒（含目錄與預設 config.json）。"""
    root = Path(tempfile.mkdtemp(prefix="agentlog-test-", dir=str(base) if base else None))
    state_dir = root / "state"
    vault_root = root / "vault_root"
    vault_copy_dir = vault_root / "30-39 Resources" / "Claude Memory" / "agent-logs"
    projects_dir = root / "projects"
    for d in (state_dir, vault_root, vault_copy_dir, projects_dir):
        d.mkdir(parents=True, exist_ok=True)
    sandbox = Sandbox(
        root=root,
        state_dir=state_dir,
        vault_root=vault_root,
        vault_copy_dir=vault_copy_dir,
        projects_dir=projects_dir,
        config_path=root / "agentlog.json",
    )
    sandbox.write_config()
    return sandbox


def close_agentlog_handlers_under(root: Path) -> None:
    """關閉並移除 ``agentlog`` logger 上、檔案落在 root 底下的 handler。

    F6（2026-09-26 第 3 輪修正）：Windows 上開著的檔案刪不掉；以前 ``main()`` 結束後
    log handler 一直開著，``cleanup_sandbox`` 又用 ``ignore_errors=True`` 默默失敗，
    於是在 %TEMP% 留下 567 個只剩 ``state\\agentlog.log`` 的殘留目錄。``main()`` 現在
    自己會收掉 handler，這裡是測試端的雙保險。
    """
    logger = logging.getLogger("agentlog")
    root_resolved = root.resolve()
    for handler in logger.handlers[:]:
        filename = getattr(handler, "baseFilename", None)
        if not filename:
            continue
        if Path(filename).resolve().is_relative_to(root_resolved):
            logger.removeHandler(handler)
            handler.close()


def cleanup_sandbox(sandbox: Sandbox) -> None:
    """刪除整個沙盒目錄（測試 tearDown 用）。

    先關掉還開著、指向這個沙盒的 agentlog log handler，再刪目錄（Windows 防毒偶爾會短暫
    鎖住新檔，所以重試幾次）；最後還是刪不乾淨就拋 ``AssertionError``，讓殘留直接在測試
    結果裡現形，而不是默默留在 %TEMP%。

    Raises:
        AssertionError: 重試後沙盒目錄仍然存在。
    """
    close_agentlog_handlers_under(sandbox.root)
    for _ in range(_RMTREE_ATTEMPTS):
        shutil.rmtree(sandbox.root, ignore_errors=True)
        if not sandbox.root.exists():
            return
        time.sleep(_RMTREE_RETRY_SECONDS)
    raise AssertionError(f"沙盒刪不乾淨（多半是還有開著的檔案 handle）：{sandbox.root}")


def snapshot_tree(root: Path) -> dict[str, tuple[str, int, int]]:
    """列出 root 底下每個檔案與資料夾的（類型、大小、mtime_ns），供「前後完全相同」比對。

    資料夾的 mtime 在底下有檔案被新增或刪除時就會變，所以連「建了又刪」的暫存檔也抓得到。
    """
    result: dict[str, tuple[str, int, int]] = {}
    for path in root.rglob("*"):
        stat = path.stat()
        kind = "d" if path.is_dir() else "f"
        size = stat.st_size if kind == "f" else 0
        result[str(path.relative_to(root))] = (kind, size, stat.st_mtime_ns)
    return result


def copy_fixture(name: str, dest_dir: Path, new_name: str | None = None) -> Path:
    """把 tests/fixtures/<name> 複製一份到 dest_dir，回傳新路徑（供測試修改不影響原始夾具）。

    警告：真實夾具裡每一行都還留著取樣機器當時的真實 cwd（例如 ``D:\\iron-people``、
    ``D:\\onedream``，這兩個在這台機器上剛好都是真的 git repo！）。R6 上路後，路由錨點
    改成直接採信 transcript 自己的 cwd 欄位——如果測試沒有覆寫掉它，agentlog 會把正本
    寫進那些「真的存在的」真實 repo 裡，而不是測試沙盒。任何要跑到 ``_write_outputs``
    （非 --dry-run）的測試都必須改用 :func:`copy_fixture_with_cwd_override`，不能用這支。
    """
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / (new_name or name)
    shutil.copyfile(FIXTURES_DIR / name, dest)
    return dest


def copy_fixture_with_cwd_override(
    name: str, dest_dir: Path, new_cwd: Path, new_name: str | None = None
) -> Path:
    """複製夾具，並把每一行的 ``cwd`` 欄位覆寫成 ``new_cwd``。

    R6（2026-09-26 送驗前規格修正）之後，路由錨點固定採信 transcript 自己第一筆帶
    cwd 的行；真實夾具裡的 cwd 是取樣機器當時的真實路徑，其中至少兩個
    （``D:\\iron-people``、``D:\\onedream``）在這台機器上剛好真的是 git repo。不覆寫掉
    的話，任何非 --dry-run 的測試都可能把檔案寫進這些真實目錄，而不是測試沙盒。
    這支函式是唯一安全的用法：所有需要實際寫檔（非 dry-run）的端對端測試都必須用它，
    並傳入測試自己建立的沙盒路徑。
    """
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / (new_name or name)
    src = FIXTURES_DIR / name
    new_cwd_str = str(new_cwd)
    out_lines: list[str] = []
    with src.open("r", encoding="utf-8") as f:
        for raw in f:
            raw = raw.rstrip("\n")
            if not raw.strip():
                continue
            try:
                obj = json.loads(raw)
            except json.JSONDecodeError:
                out_lines.append(raw)
                continue
            if isinstance(obj, dict) and isinstance(obj.get("cwd"), str) and obj["cwd"]:
                obj["cwd"] = new_cwd_str
            out_lines.append(json.dumps(obj, ensure_ascii=False))
    dest.write_text("\n".join(out_lines) + "\n", encoding="utf-8", newline="\n")
    return dest


def new_session_id() -> str:
    """產生一個隨機 session id（UUID4 字串），供測試互不干擾。"""
    return str(uuid.uuid4())
