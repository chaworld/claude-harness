"""規則檔檢查:模糊用語、指到不存在的踩坑編號、同一段話寫在兩個檔、總大小變大。

用法: python -X utf8 rule_text_lint.py [--root DIR] [--update-baseline]
對應 harness\\40-evolution.md §5 第 1、2、3 條。有違規回 1,沒有回 0。
大小基準在 scripts\\rule_text_baseline.json:檔案變小時用 --update-baseline 收緊;
真的需要變大時,先照 §5 第 3 條合併或刪掉一條,仍要變大才更新基準並在 commit 說明原因。
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys

ROOT: str = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASELINE: str = "scripts/rule_text_baseline.json"
RULE_GLOBS: tuple[str, ...] = (
    "CLAUDE.md", "AGENTS.md", "harness/00-*.md", "harness/10-*.md", "harness/20-*.md",
    "harness/30-*.md", "harness/40-*.md", "harness/90-*.md", "agents/*.md")
LESSON_FILES: tuple[str, ...] = ("harness/41-lessons.md", "harness/41-lessons-archive.md")
VAGUE: re.Pattern[str] = re.compile(r"保持高品質|盡量|適當地|必要時|視情況")
QUOTED: re.Pattern[str] = re.compile(r"「[^」]*」|`[^`]*`")
LESSON_REF: re.Pattern[str] = re.compile(r"(?<![\w-])L(\d{1,3})(?![\w-])")
LESSON_HEAD: re.Pattern[str] = re.compile(r"^#{2,3} L(\d+)\b", re.M)
LIST_MARK: re.Pattern[str] = re.compile(r"^\s*(?:[-*]|\d+\.|\[ \])\s*")
MIN_DUPLICATE: int = 40


def read(path: str) -> str:
    """讀 UTF-8 文字檔;有 BOM 也可以。"""
    with open(path, encoding="utf-8-sig") as handle:
        return handle.read()


def rule_files(root: str) -> list[str]:
    """列出要檢查的規則檔(相對路徑,正斜線)。"""
    found: list[str] = []
    for pattern in RULE_GLOBS:
        found += sorted(glob.glob(os.path.join(root, pattern)))
    return [os.path.relpath(p, root).replace("\\", "/") for p in found]


def check_vague(name: str, text: str) -> list[str]:
    """找模糊用語;放在引號或反引號裡的是在舉例,不算。"""
    problems = []
    for number, line in enumerate(text.splitlines(), 1):
        hit = VAGUE.search(QUOTED.sub("", line))
        if hit:
            problems.append(f"{name}:{number} 模糊用語「{hit.group()}」:改成看得出何時觸發的條件")
    return problems


def check_refs(name: str, text: str, known: set[int]) -> list[str]:
    """找指到不存在的踩坑編號;沒有任何踩坑紀錄可比對時不檢查。"""
    if not known:
        return []
    return [f"{name}:{number} 踩坑編號 L{ref} 不存在:改成正確的編號"
            for number, line in enumerate(text.splitlines(), 1)
            for ref in map(int, LESSON_REF.findall(line)) if ref > 6 and ref not in known]


def check_duplicates(texts: dict[str, str]) -> list[str]:
    """找一字不差出現在兩個檔的長句(去掉條列符號後比對)。"""
    first: dict[str, str] = {}
    problems = []
    for name, text in texts.items():
        for number, line in enumerate(text.splitlines(), 1):
            body = LIST_MARK.sub("", line).strip()
            if len(body) < MIN_DUPLICATE or body.startswith(("|", "#")):
                continue
            where = f"{name}:{number}"
            origin = first.setdefault(body, where)
            if origin.split(":")[0] != name:
                problems.append(f"{where} 和 {origin} 一字不差:留一份,另一份改成指過去")
    return problems


def check_size(texts: dict[str, str], baseline: dict[str, int]) -> list[str]:
    """總大小不可以超過基準。"""
    total = sum(len(t.encode("utf-8")) for t in texts.values())
    limit = baseline.get("total_bytes")
    if limit is None or total <= limit:
        return []
    return [f"{BASELINE}:1 規則檔總大小 {total} 超過基準 {limit}(多 {total - limit}):"
            "先合併或刪掉一條既有規則"]


def lint(root: str) -> tuple[list[str], int]:
    """跑全部檢查。

    Args:
        root: `.claude` 資料夾。

    Returns:
        (違規清單, 規則檔總大小 bytes)。
    """
    texts = {name: read(os.path.join(root, name)) for name in rule_files(root)}
    known: set[int] = set()
    for name in LESSON_FILES:
        path = os.path.join(root, name)
        if os.path.isfile(path):
            known |= {int(n) for n in LESSON_HEAD.findall(read(path))}
    path = os.path.join(root, BASELINE)
    baseline = json.loads(read(path)) if os.path.isfile(path) else {}
    problems: list[str] = []
    for name, text in texts.items():
        problems += check_vague(name, text) + check_refs(name, text, known)
    problems += check_duplicates(texts) + check_size(texts, baseline)
    return problems, sum(len(t.encode("utf-8")) for t in texts.values())


def main(argv: list[str] | None = None) -> int:
    """命令列進入點。"""
    parser = argparse.ArgumentParser(description="規則檔檢查")
    parser.add_argument("--root", default=ROOT)
    parser.add_argument("--update-baseline", action="store_true")
    args = parser.parse_args(argv)
    problems, total = lint(args.root)
    if args.update_baseline:
        with open(os.path.join(args.root, BASELINE), "w", encoding="utf-8", newline="\n") as out:
            out.write(json.dumps({"total_bytes": total}) + "\n")
        print(f"基準已更新:{total} bytes")
        return 0
    for problem in problems:
        print(problem)
    print(f"規則檔檢查:違規 {len(problems)} 筆,總大小 {total} bytes")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
