"""目錄檔案雜湊快照與比對。

用法：
``snapshot.py take <dir> <out.json> [--log-dir DIR]``
``snapshot.py diff <a.json> <b.json> [--allow GLOB ...] [--log-dir DIR]``
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # 避免在已安裝的 skill 目錄留下 __pycache__
sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I 模式不含腳本目錄

from logger import get_logger, setup_logging  # noqa: E402

logger = get_logger(__name__)

EXIT_OK = 0
EXIT_DIFF = 1
EXIT_USAGE = 2
HASH_CHUNK_BYTES = 1 << 20
ADDED = "ADDED"
REMOVED = "REMOVED"
CHANGED = "CHANGED"
ALLOWED_PREFIX = "ALLOWED-"


def sha256_of(path: Path) -> str:
    """計算檔案的 sha256。

    Args:
        path: 檔案路徑。

    Returns:
        十六進位雜湊字串。
    """
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(HASH_CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def take_snapshot(root: Path) -> dict:
    """對目錄下所有檔案拍雜湊快照。

    Args:
        root: 要拍快照的目錄。

    Returns:
        ``{"root": 絕對路徑, "files": {相對路徑(正斜線): sha256}}``。
    """
    files = {
        path.relative_to(root).as_posix(): sha256_of(path)
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }
    return {"root": str(root.resolve()), "files": files}


def load_snapshot(path: Path) -> dict[str, str]:
    """讀取快照檔的 files 對照表。

    Args:
        path: 快照 JSON 路徑。

    Returns:
        相對路徑 -> sha256。

    Raises:
        ValueError: JSON 格式不符。
    """
    data = json.loads(path.read_text(encoding="utf-8"))
    files = data.get("files") if isinstance(data, dict) else None
    if not isinstance(files, dict):
        raise ValueError(f"快照格式錯誤: {path}")
    return {str(k): str(v) for k, v in files.items()}


def diff_snapshots(before: dict[str, str], after: dict[str, str]) -> list[tuple[str, str]]:
    """比較兩份快照。

    Args:
        before: 舊快照的 files。
        after: 新快照的 files。

    Returns:
        依路徑排序的 ``(ADDED|REMOVED|CHANGED, 相對路徑)`` 清單。
    """
    result: list[tuple[str, str]] = []
    for rel in sorted(set(before) | set(after)):
        if rel not in before:
            result.append((ADDED, rel))
        elif rel not in after:
            result.append((REMOVED, rel))
        elif before[rel] != after[rel]:
            result.append((CHANGED, rel))
    return result


def is_allowed(rel: str, patterns: list[str]) -> bool:
    """判斷路徑是否被任一 glob 涵蓋。

    Args:
        rel: 相對路徑（正斜線）。
        patterns: glob 清單。

    Returns:
        被涵蓋時為 True。
    """
    return any(fnmatch.fnmatchcase(rel, pattern) for pattern in patterns)


def build_parser() -> argparse.ArgumentParser:
    """建立命令列解析器。

    Returns:
        設定好的 ArgumentParser。
    """
    parser = argparse.ArgumentParser(description="目錄雜湊快照")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--log-dir", type=Path, default=None)
    sub = parser.add_subparsers(dest="command", required=True)
    take = sub.add_parser("take", help="拍快照", parents=[common])
    take.add_argument("dir", type=Path)
    take.add_argument("out", type=Path)
    diff = sub.add_parser("diff", help="比對兩份快照", parents=[common])
    diff.add_argument("a", type=Path)
    diff.add_argument("b", type=Path)
    diff.add_argument("--allow", nargs="+", action="extend", default=[], metavar="GLOB")
    return parser


def run_take(directory: Path, out: Path) -> int:
    """執行 take 子命令。

    Args:
        directory: 要拍快照的目錄。
        out: 輸出 JSON 路徑。

    Returns:
        exit code。
    """
    if not directory.is_dir():
        logger.error("不是目錄: %s", directory)
        print(f"ERROR not-a-directory {directory}")
        return EXIT_USAGE
    snapshot = take_snapshot(directory)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"OK files={len(snapshot['files'])} out={out}")
    return EXIT_OK


def run_diff(path_a: Path, path_b: Path, allow: list[str]) -> int:
    """執行 diff 子命令。

    Args:
        path_a: 舊快照。
        path_b: 新快照。
        allow: 允許差異的 glob 清單。

    Returns:
        exit code：有未被允許的差異為 1。
    """
    differences = diff_snapshots(load_snapshot(path_a), load_snapshot(path_b))
    unallowed = 0
    for kind, rel in differences:
        if is_allowed(rel, allow):
            print(f"{ALLOWED_PREFIX}{kind} {rel}")
        else:
            unallowed += 1
            print(f"{kind} {rel}")
    return EXIT_DIFF if unallowed else EXIT_OK


def main(argv: list[str] | None = None) -> int:
    """程式進入點。

    Args:
        argv: 命令列參數；None 時使用 sys.argv。

    Returns:
        exit code：0 成功、1 有未允許差異、2 用法或 I/O 錯誤。
    """
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else EXIT_USAGE
    setup_logging(args.log_dir)
    try:
        if args.command == "take":
            return run_take(args.dir, args.out)
        return run_diff(args.a, args.b, args.allow)
    except (OSError, ValueError):
        logger.exception("snapshot 執行失敗")
        print("ERROR snapshot-failed")
        return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())
