"""殘留檢查:找出 repo 裡舊版殘檔、過期引用、未掛載或掛錯位置的 hook、沒進關卡的測試。

類別鍵:residue-file、stale-ref、unmounted-hook、mount-outside-hooks、test-not-gated。
有違規 exit 1(每筆一行:類別、路徑、修法);允許清單讀 scripts\\check_residue.allow.json。
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hook_map  # noqa: E402  同目錄模組,必須先把目錄放進 sys.path

REPO_ROOT: Path = Path(__file__).resolve().parent.parent
CANONICAL_ROOT: str = r"C:\Users\USER\.claude"
CATEGORIES: tuple[str, ...] = (
    "residue-file", "stale-ref", "unmounted-hook", "mount-outside-hooks", "test-not-gated",
)
SCAN_DIRS: tuple[str, ...] = ("harness", "agents", "scripts", "hooks", "skills")
EXCLUDED_DIR_NAMES: frozenset[str] = frozenset({"__pycache__"})
EXCLUDED_REL_PREFIXES: tuple[str, ...] = (
    "skills/synced", "scripts/gemini-yt/profile", "scripts/gemini-yt/archive",
)
EXCLUDED_REL_GLOBS: tuple[str, ...] = ("skills/firecrawl*",)
RESIDUE_MARKERS: tuple[str, ...] = (".bak", ".draft.", ".candidate.", ".corrupt")
TEST_PATTERNS: tuple[str, ...] = (
    "test-*.ps1", "*.tests.ps1", "*-test.ps1", "*-tests.ps1", "test_*.py",
)
TEST_ROOTS: tuple[str, ...] = ("scripts", "hooks")
FIXES: dict[str, str] = {
    "residue-file": "搬到 backups\\<日期>\\ 或刪除",
    "stale-ref": "改成現行路徑或章節名",
    "unmounted-hook": "掛載到 settings.json / agents 前言、搬到 scripts\\ 或刪除",
    "mount-outside-hooks": "把腳本搬進 hooks\\ 並改掛載路徑",
    "test-not-gated": "在 .claude\\quality.json 加一條 command 跑它(或所在目錄、run_all.py)",
}
# 路徑字元:排除空白、引號、括號、樣式符號與冒號(冒號留給「檔名:行號」)
_PATH_CHARS = r"[^\s`\"'<>*{}()|,;:\[\]]"
# 第 1 群組結尾含副檔名;後面不可接樣式符號、路徑分隔符或 `.字`
# (排除 foo.json.bak,以及 harness/CLAUDE.md/settings 這種用斜線串起來的名詞列舉)
_REF_TAIL = r"\.(?:md|ps1|py|json))(?![\w*<>{}/\\]|\.\w)(?::(\d+)(?:-(\d+))?)?"
_ABS_REF_RE = re.compile(
    r"(?<![\w*<>{}])C:[\\/]+Users[\\/]+USER[\\/]+\.claude[\\/]+("
    + _PATH_CHARS + r"+?" + _REF_TAIL,
    re.IGNORECASE,
)
_REL_REF_RE = re.compile(
    r"(?<![\w.\\/:*<>{}-])((?:harness|scripts|hooks|agents|skills|docs)[\\/]"
    + _PATH_CHARS + r"+?" + _REF_TAIL,
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Violation:
    """一筆違規。

    Attributes:
        category: 類別鍵。
        path: 相對 root、正斜線的路徑(stale-ref 附 :行號)。
        detail: 違規說明。
    """

    category: str
    path: str
    detail: str

    @property
    def match_path(self) -> str:
        """比對允許清單用的路徑(去掉 stale-ref 附的行號)。"""
        return re.sub(r":\d+$", "", self.path)

    def render(self) -> str:
        """輸出成一行文字。

        Returns:
            `類別 路徑 說明 修法:…`。
        """
        return f"{self.category} {self.path} {self.detail} 修法:{FIXES[self.category]}"


def _is_excluded(rel: str) -> bool:
    """判斷相對路徑(正斜線)是否在掃描排除範圍。

    Args:
        rel: 相對 root 的路徑。

    Returns:
        True 表示排除。
    """
    low = rel.lower()
    if any(low == p or low.startswith(p + "/") for p in EXCLUDED_REL_PREFIXES):
        return True
    parts = low.split("/")
    for pattern in EXCLUDED_REL_GLOBS:
        depth = pattern.count("/") + 1
        if len(parts) >= depth and fnmatch.fnmatchcase("/".join(parts[:depth]), pattern):
            return True
    return False


def iter_scan_files(root: Path) -> list[Path]:
    """列出掃描範圍內的檔案:root 根目錄的檔案與五個子資料夾遞迴。

    Args:
        root: repo 根目錄。

    Returns:
        排序後的檔案路徑。
    """
    files: list[Path] = []
    if root.is_dir():
        files.extend(p for p in root.iterdir() if p.is_file())
    for name in SCAN_DIRS:
        base = root / name
        for dirpath, dirnames, filenames in os.walk(base):
            current = Path(dirpath)
            dirnames[:] = [
                d for d in dirnames
                if d not in EXCLUDED_DIR_NAMES
                and not _is_excluded((current / d).relative_to(root).as_posix())
            ]
            files.extend(current / f for f in filenames)
    return sorted(files)


def _rel(path: Path, root: Path) -> str:
    """轉成相對 root 的正斜線路徑。

    Args:
        path: 檔案路徑。
        root: repo 根目錄。

    Returns:
        相對路徑字串。
    """
    return path.relative_to(root).as_posix()


def check_residue_files(root: Path) -> list[Violation]:
    """residue-file:檔名含 .bak、.draft.、.candidate.、.corrupt。

    Args:
        root: repo 根目錄。

    Returns:
        違規清單。
    """
    found: list[Violation] = []
    for path in iter_scan_files(root):
        if any(marker in path.name.lower() for marker in RESIDUE_MARKERS):
            found.append(Violation("residue-file", _rel(path, root), "是舊版或暫存殘檔"))
    return found


def rule_files(root: Path) -> list[Path]:
    """規則檔:CLAUDE.md、harness\\[0-9]*.md(不含 41-lessons*.md)、agents\\*.md。

    Args:
        root: repo 根目錄。

    Returns:
        規則檔路徑。
    """
    files: list[Path] = []
    if (root / "CLAUDE.md").is_file():
        files.append(root / "CLAUDE.md")
    harness = root / "harness"
    if harness.is_dir():
        files.extend(
            p for p in sorted(harness.glob("[0-9]*.md"))
            if p.is_file() and not p.name.lower().startswith("41-lessons")
        )
    agents = root / "agents"
    if agents.is_dir():
        files.extend(p for p in sorted(agents.glob("*.md")) if p.is_file())
    return files


def _line_count(path: Path) -> int:
    """計算檔案行數。

    Args:
        path: 檔案路徑。

    Returns:
        行數;讀不到回傳 0。
    """
    try:
        return len(path.read_text(encoding="utf-8-sig", errors="replace").splitlines())
    except OSError:
        return 0


def _is_name_enumeration(ref: str, root: Path) -> bool:
    """`harness/CLAUDE.md` 這類「目錄/根目錄檔」多半是用斜線列舉名詞,不是路徑。

    Args:
        ref: 相對 root 的引用(正斜線)。
        root: repo 根目錄。

    Returns:
        引用只有一層目錄、該路徑不存在、但同名檔在 root 根目錄時為 True。
    """
    parts = ref.split("/")
    return len(parts) == 2 and not (root / ref).exists() and (root / parts[1]).is_file()


def check_stale_refs(root: Path) -> list[Violation]:
    """stale-ref:規則檔引用不存在的檔,或「檔名:行號」超過該檔行數。

    只檢查能解析成 root 底下的引用;含 * < > { } 的字串視為樣式,不比對。

    Args:
        root: repo 根目錄。

    Returns:
        違規清單。
    """
    found: list[Violation] = []
    for rule in rule_files(root):
        rule_rel = _rel(rule, root)
        seen: set[tuple[str, str]] = set()
        text = rule.read_text(encoding="utf-8-sig", errors="replace")
        for lineno, line in enumerate(text.splitlines(), start=1):
            for regex in (_ABS_REF_RE, _REL_REF_RE):
                for match in regex.finditer(line):
                    ref = match.group(1).replace("\\", "/")
                    target = root / ref
                    key = (ref.lower(), match.group(2) or "")
                    if key in seen:
                        continue
                    seen.add(key)
                    where = f"{rule_rel}:{lineno}"
                    if _is_name_enumeration(ref, root):
                        continue
                    if not target.exists():
                        found.append(Violation("stale-ref", where, f"引用 {ref} 不存在"))
                    elif match.group(2) and target.is_file():
                        limit = max(int(match.group(2)), int(match.group(3) or 0))
                        total = _line_count(target)
                        if limit > total:
                            found.append(
                                Violation(
                                    "stale-ref", where,
                                    f"引用 {ref}:{limit} 超過該檔行數 {total}",
                                )
                            )
    return found


def _relative_script(script: str, root: Path) -> str | None:
    """把掛載的腳本路徑轉成相對 root 的正斜線路徑。

    root 之外但在正本路徑底下的腳本,也依正本路徑換算,讓暫存樹的測試與關卡行為一致。

    Args:
        script: 反斜線絕對路徑。
        root: repo 根目錄。

    Returns:
        相對路徑;不在 root 或正本底下時回傳 None。
    """
    norm = script.replace("/", "\\")
    for base in (str(root), CANONICAL_ROOT):
        prefix = base.rstrip("\\/").replace("/", "\\").lower() + "\\"
        if norm.lower().startswith(prefix):
            return norm[len(prefix):].replace("\\", "/")
    return None


def check_mounts(root: Path, entries: list[dict[str, object]]) -> list[Violation]:
    """unmounted-hook 與 mount-outside-hooks。

    Args:
        root: repo 根目錄。
        entries: hook_map 的掛載清單。

    Returns:
        兩類違規合併的清單。
    """
    found: list[Violation] = []
    mounted: set[str] = set()
    reported: set[str] = set()
    for entry in entries:
        script = entry.get("script")
        if not isinstance(script, str):
            continue
        rel = _relative_script(script, root)
        if rel is not None:
            mounted.add(rel.lower())
        if rel is None or not rel.lower().startswith("hooks/"):
            shown = rel if rel is not None else script.replace("\\", "/")
            if shown not in reported:
                reported.add(shown)
                found.append(
                    Violation(
                        "mount-outside-hooks", shown, f"掛載來源 {entry.get('source')} 的腳本不在 hooks\\"
                    )
                )
    hooks_dir = root / "hooks"
    if hooks_dir.is_dir():
        for path in sorted(hooks_dir.iterdir()):
            if path.is_file() and path.suffix.lower() in hook_map.SCRIPT_SUFFIXES:
                rel = _rel(path, root)
                if rel.lower() not in mounted:
                    found.append(Violation("unmounted-hook", rel, "不在掛載清單"))
    return found


def _command_texts(quality_path: Path) -> list[str]:
    """讀 quality.json 所有條目的 command(字串條目本身即 command)。

    Args:
        quality_path: quality.json 路徑。

    Returns:
        正規化(小寫、反斜線)後的 command 清單;檔案不存在回傳空清單。

    Raises:
        ValueError: JSON 格式錯誤。
    """
    if not quality_path.is_file():
        return []
    data = json.loads(quality_path.read_text(encoding="utf-8-sig"))
    commands: list[str] = []
    for value in data.values():
        if isinstance(value, str):
            commands.append(value)
        elif isinstance(value, dict) and isinstance(value.get("command"), str):
            commands.append(value["command"])
    return [c.replace("/", "\\").lower() for c in commands]


def _is_gated(path: Path, root: Path, commands: list[str]) -> bool:
    """測試檔是否進關卡:command 含檔名、pytest 加所在目錄路徑,或同目錄 run_all.py。

    Args:
        path: 測試檔。
        root: repo 根目錄。
        commands: 正規化後的 command 清單。

    Returns:
        True 表示已進關卡。
    """
    rel_dir = _rel(path.parent, root).replace("/", "\\").lower()
    dir_forms = [str(root).replace("/", "\\").rstrip("\\").lower() + "\\" + rel_dir,
                 CANONICAL_ROOT.lower() + "\\" + rel_dir]
    name_re = re.compile(r"(?<![\w\-.])" + re.escape(path.name.lower()) + r"(?![\w\-])")
    for command in commands:
        if name_re.search(command):
            return True
        for form in dir_forms:
            dir_re = re.compile(re.escape(form) + r"(?![\w\-.]|\\[\w\-.])")
            runs_dir = "pytest" in command and dir_re.search(command)
            if runs_dir or (form + "\\run_all.py") in command:
                return True
    return False


def check_tests_gated(root: Path, quality_path: Path) -> list[Violation]:
    """test-not-gated:scripts\\、hooks\\ 下的測試檔沒有進 quality.json 關卡。

    Args:
        root: repo 根目錄。
        quality_path: quality.json 路徑。

    Returns:
        違規清單。

    Raises:
        ValueError: quality.json 格式錯誤。
    """
    commands = _command_texts(quality_path)
    found: list[Violation] = []
    for path in iter_scan_files(root):
        rel = _rel(path, root)
        top = rel.split("/")[0]
        if top not in TEST_ROOTS or "fixtures" in rel.lower().split("/")[:-1]:
            continue
        if not any(fnmatch.fnmatchcase(path.name.lower(), p) for p in TEST_PATTERNS):
            continue
        if not _is_gated(path, root, commands):
            found.append(Violation("test-not-gated", rel, "沒有任何 quality.json 條目會執行它"))
    return found


def load_allow(allow_path: Path) -> list[dict[str, str]]:
    """讀允許清單;不存在視為空。

    Args:
        allow_path: 允許清單路徑。

    Returns:
        條目清單。

    Raises:
        ValueError: 格式錯誤或缺 check/path/reason。
    """
    if not allow_path.is_file():
        return []
    data = json.loads(allow_path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, list):
        raise ValueError("允許清單必須是陣列")
    for item in data:
        if not isinstance(item, dict):
            raise ValueError(f"允許清單條目不是物件:{item!r}")
        for key in ("check", "path", "reason"):
            if not isinstance(item.get(key), str) or not item[key].strip():
                raise ValueError(f"允許清單條目缺 {key}:{item!r}")
        if item["check"] not in CATEGORIES:
            raise ValueError(f"允許清單的 check 不是已知類別:{item['check']}")
    return data


def is_allowed(violation: Violation, allow: list[dict[str, str]]) -> bool:
    """違規是否被允許清單涵蓋。

    Args:
        violation: 違規。
        allow: 允許清單。

    Returns:
        True 表示放行。
    """
    path = violation.match_path.lower()
    return any(
        item["check"] == violation.category
        and fnmatch.fnmatchcase(path, item["path"].replace("\\", "/").lower())
        for item in allow
    )


def run_checks(
    root: Path, settings: Path, agents_dir: Path, quality: Path, allow_path: Path
) -> tuple[list[Violation], int]:
    """執行五類檢查並套用允許清單。

    Args:
        root: repo 根目錄。
        settings: settings.json 路徑。
        agents_dir: agents 資料夾。
        quality: quality.json 路徑。
        allow_path: 允許清單路徑。

    Returns:
        (未允許的違規清單, 被允許略過的筆數)。

    Raises:
        OSError: 設定檔讀不到。
        ValueError: 任一 JSON 格式錯誤。
    """
    allow = load_allow(allow_path)
    entries = hook_map.collect_hooks(settings, agents_dir)
    every = (
        check_residue_files(root)
        + check_stale_refs(root)
        + check_mounts(root, entries)
        + check_tests_gated(root, quality)
    )
    order = {name: i for i, name in enumerate(CATEGORIES)}
    every.sort(key=lambda v: (order[v.category], v.path))
    kept = [v for v in every if not is_allowed(v, allow)]
    return kept, len(every) - len(kept)


def build_parser() -> argparse.ArgumentParser:
    """建立命令列參數解析器。

    Returns:
        設定好的 ArgumentParser。
    """
    parser = argparse.ArgumentParser(description="殘留檢查")
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    parser.add_argument("--settings", type=Path, default=None)
    parser.add_argument("--agents-dir", type=Path, default=None)
    parser.add_argument("--quality", type=Path, default=None)
    parser.add_argument("--allow", type=Path, default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    """命令列進入點。

    Args:
        argv: 參數清單;None 時讀 sys.argv。

    Returns:
        exit code:0 無違規,1 有違規,2 設定檔讀取或格式錯誤。
    """
    sys.stdout.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    root: Path = args.root
    try:
        violations, allowed = run_checks(
            root,
            args.settings or root / "settings.json",
            args.agents_dir or root / "agents",
            args.quality or root / ".claude" / "quality.json",
            args.allow or root / "scripts" / "check_residue.allow.json",
        )
    except (OSError, ValueError) as exc:
        print(f"殘留檢查無法執行:{exc}")
        return 2
    for violation in violations:
        print(violation.render())
    print(f"殘留檢查:違規 {len(violations)} 筆(允許清單略過 {allowed} 筆)")
    return 1 if violations else 0


if __name__ == "__main__":
    sys.exit(main())
