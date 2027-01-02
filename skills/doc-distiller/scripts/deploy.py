"""把整理好的 skill 目錄部署到 skills 目錄。

用法：``deploy.py <stage_dir> <target_dir> [--replace] [--no-lint]
[--allow-any-parent] [--log-dir DIR]``
"""

from __future__ import annotations

import argparse
import shutil
import sys
from datetime import datetime
from pathlib import Path

sys.dont_write_bytecode = True  # 避免在已安裝的 skill 目錄留下 __pycache__
sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I 模式不含腳本目錄

import lint  # noqa: E402
from logger import get_logger, setup_logging  # noqa: E402
from snapshot import sha256_of  # noqa: E402

logger = get_logger(__name__)

EXIT_OK = 0
EXIT_REFUSED = 1
EXIT_USAGE = 2
REQUIRED_PARENT_NAME = "skills"
EXCLUDED_DIRS = frozenset({".claude", "__pycache__", ".pytest_cache"})
EXCLUDED_SUFFIXES = frozenset({".pyc"})
BACKUP_TIME_FORMAT = "%Y%m%d-%H%M%S"


def is_excluded(rel: Path) -> bool:
    """判斷相對路徑是否屬於不部署的內容。

    Args:
        rel: 相對於 stage 的路徑。

    Returns:
        應排除時為 True。
    """
    return any(part in EXCLUDED_DIRS for part in rel.parts) or rel.suffix in EXCLUDED_SUFFIXES


def list_deployable(stage: Path) -> list[Path]:
    """列出要部署的檔案（相對路徑）。

    Args:
        stage: stage 目錄。

    Returns:
        排序後的相對路徑清單。
    """
    return sorted(
        path.relative_to(stage)
        for path in stage.rglob("*")
        if path.is_file() and not is_excluded(path.relative_to(stage))
    )


def make_backup_path(target: Path) -> Path:
    """產生同一層、不與既有目錄衝突的備份路徑。

    Args:
        target: 目標目錄。

    Returns:
        ``<target>.bak-YYYYmmdd-HHMMSS``（必要時加序號）。
    """
    stamp = datetime.now().strftime(BACKUP_TIME_FORMAT)
    candidate = target.with_name(f"{target.name}.bak-{stamp}")
    counter = 1
    while candidate.exists():
        candidate = target.with_name(f"{target.name}.bak-{stamp}-{counter}")
        counter += 1
    return candidate


def copy_and_verify(stage: Path, target: Path, files: list[Path]) -> list[Path]:
    """複製檔案並逐檔比對 sha256。

    Args:
        stage: 來源目錄。
        target: 目標目錄。
        files: 要複製的相對路徑。

    Returns:
        雜湊不一致的相對路徑清單。
    """
    target.mkdir(parents=True)
    mismatched: list[Path] = []
    for rel in files:
        destination = target / rel
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(stage / rel, destination)
        if sha256_of(stage / rel) != sha256_of(destination):
            mismatched.append(rel)
    return mismatched


def run_lint_gate(stage: Path) -> bool:
    """在程式內執行 lint，印出 FAIL 並回報是否可部署。

    Args:
        stage: stage 目錄。

    Returns:
        沒有 FAIL 時為 True。
    """
    issues = lint.lint_skill(stage)
    fails = [issue for issue in issues if issue.level == lint.FAIL]
    for issue in fails:
        print(issue.format())
    if fails:
        print(f"REFUSED lint-fail count={len(fails)}")
    return not fails


def deploy(stage: Path, target: Path, replace: bool) -> int:
    """執行覆蓋或新增部署（前置檢查已完成）。

    Args:
        stage: stage 目錄。
        target: 目標目錄。
        replace: 目標已存在時是否先備份再覆蓋。

    Returns:
        exit code。
    """
    backup: Path | None = None
    if target.exists():
        if not replace:
            print(f"REFUSED target-exists {target}")
            return EXIT_REFUSED
        backup = make_backup_path(target)
        target.rename(backup)
    files = list_deployable(stage)
    try:
        mismatched = copy_and_verify(stage, target, files)
    except OSError:
        logger.exception("複製失敗，嘗試還原")
        _rollback(target, backup)
        print("ERROR copy-failed")
        return EXIT_USAGE
    if mismatched:
        for rel in mismatched:
            print(f"MISMATCH {rel.as_posix()}")
        return EXIT_REFUSED
    print(f"DEPLOYED files={len(files)} target={target} backup={backup if backup else 'none'}")
    return EXIT_OK


def _rollback(target: Path, backup: Path | None) -> None:
    """複製失敗時移除半成品並把備份改回原名。

    Args:
        target: 目標目錄。
        backup: 備份目錄；沒有舊目錄時為 None。
    """
    try:
        if target.exists():
            shutil.rmtree(target)
        if backup is not None:
            backup.rename(target)
    except OSError:
        logger.exception("還原失敗，請手動檢查 %s 與 %s", target, backup)


def build_parser() -> argparse.ArgumentParser:
    """建立命令列解析器。

    Returns:
        設定好的 ArgumentParser。
    """
    parser = argparse.ArgumentParser(description="部署 skill 到 skills 目錄")
    parser.add_argument("stage_dir", type=Path)
    parser.add_argument("target_dir", type=Path)
    parser.add_argument("--replace", action="store_true")
    parser.add_argument("--no-lint", action="store_true")
    parser.add_argument("--allow-any-parent", action="store_true")
    parser.add_argument("--log-dir", type=Path, default=None)
    return parser


def validate_paths(stage: Path, target: Path, allow_any_parent: bool) -> str | None:
    """檢查 stage 與 target 是否合理。

    Args:
        stage: stage 目錄。
        target: 目標目錄。
        allow_any_parent: 是否放寬父目錄名稱限制。

    Returns:
        錯誤訊息；沒問題時為 None。
    """
    if not stage.is_dir():
        return f"stage 不是目錄: {stage}"
    resolved_stage, resolved_target = stage.resolve(), target.resolve()
    if resolved_target == resolved_stage or resolved_stage in resolved_target.parents:
        return "target 不可等於或位於 stage 之內"
    if not allow_any_parent and resolved_target.parent.name.lower() != REQUIRED_PARENT_NAME:
        return f"target 的父目錄必須叫 {REQUIRED_PARENT_NAME}: {resolved_target.parent}"
    return None


def main(argv: list[str] | None = None) -> int:
    """程式進入點。

    Args:
        argv: 命令列參數；None 時使用 sys.argv。

    Returns:
        exit code：0 成功、1 被拒絕或驗證不符、2 用法或 I/O 錯誤。
    """
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else EXIT_USAGE
    setup_logging(args.log_dir)
    problem = validate_paths(args.stage_dir, args.target_dir, args.allow_any_parent)
    if problem:
        logger.error("%s", problem)
        print(f"ERROR {problem}")
        return EXIT_USAGE
    try:
        if not args.no_lint and not run_lint_gate(args.stage_dir):
            return EXIT_REFUSED
        return deploy(args.stage_dir, args.target_dir, args.replace)
    except OSError:
        logger.exception("部署時發生 I/O 錯誤")
        print("ERROR io-failure during deploy")
        return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())
