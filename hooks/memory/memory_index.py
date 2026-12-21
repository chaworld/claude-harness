"""確定性重建 MEMORY.md 索引,並把記憶時效報告附加到每日體檢報告。

設計:C:\\Users\\USER\\.claude\\docs\\designs\\2026-12-01-memory-loop.md(P2-3)。
由 scripts\\daily-vault-review.ps1 在 claude -p 成功之後呼叫。不帶 --write 時只把新索引印到 stdout。

用法:
    python -X utf8 memory_index.py [--write] [--report <_每日體檢.md>] [--skip-list <_體檢略過清單.md>]
                                   [--memory-dir <dir>] [--projects <dir>] [--today YYYY-MM-DD]
                                   [--hook-log <memory-hooks.log>]
"""
from __future__ import annotations

import argparse
import datetime as dt
import glob
import json
import os
import re
import sys
from dataclasses import dataclass

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import memory_common as mc  # noqa: E402

LOG = mc.get_logger("memory_index")

DEFAULT_PROJECTS = r"C:\Users\USER\.claude\projects"
INDEX_NAME = "MEMORY.md"
DEFAULT_HEADER = [
    "# Memory Index",
    "> ⚠️ = 已過 review_by，內容可能過時：引用前先查證，查證後更新內容並把 review_by 往後推，或降級（index: false）。",
    "",
]
ENTRY_RE = re.compile(r"^- \[(?P<title>[^\]]*)\]\((?P<slug>[^)]+?\.md)\)(?P<rest>.*)$")
STALE_SUFFIX_RE = re.compile(r"\s*⚠️過期待查\(review_by [^)]*\)\s*$")
REPORT_HEADING = "## 記憶時效(腳本)"
HARD_CAP = 40
READ_WINDOW_DAYS = 30
REVERIFY_MAX = 5
READ_TOOLS = {"Read", "mcp__qmd__get", "mcp__qmd__multi_get"}
FALSE_VALUES = {"false", "no", "0", "off"}
HOOKS_MOUNTED = dt.date(2026, 12, 1)  # 記憶 hook 掛載日(設計文件「驗證結果」節)
RETIRE_WINDOW_DAYS = 28
HOOK_LOG_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}) \S+ \w+ memory_loop\.(\w+) \S+ (.*)$")
HOOK_LOG_BACKUPS = 2  # memory_common.get_logger 的 RotatingFileHandler backupCount


@dataclass
class Note:
    """一則記憶筆記的索引相關欄位。"""

    slug: str
    title: str
    description: str
    updated: dt.date | None
    verified: dt.date | None
    review_by: dt.date | None
    indexable: bool
    superseded_by: str | None
    ages: bool


def load_notes(memory_dir: str) -> dict[str, Note]:
    """讀記憶資料夾最上層的筆記(略過 MEMORY.md 與 `_` 開頭的體檢檔)。

    Args:
        memory_dir: 記憶資料夾。

    Returns:
        檔名 → Note。
    """
    notes: dict[str, Note] = {}
    for path in sorted(glob.glob(os.path.join(memory_dir, "*.md"))):
        slug = os.path.basename(path)
        if slug == INDEX_NAME or slug.startswith("_"):
            continue
        text = mc.read_note(path)
        if text is None:
            LOG.warning("讀不到筆記 %s", path)
            continue
        fm = mc.parse_frontmatter(text)
        notes[slug] = Note(
            slug=slug,
            title=fm.get("title") or fm.get("name") or slug[:-3],
            description=fm.get("description", ""),
            updated=mc.parse_date(fm.get("updated")),
            verified=mc.verified_date(fm),
            review_by=mc.parse_date(fm.get("review_by")),
            indexable=fm.get("index", "").strip().lower() not in FALSE_VALUES,
            superseded_by=mc.wikilink_target(fm.get("superseded_by")),
            ages=mc.ages(fm),
        )
    return notes


def split_index(text: str) -> tuple[list[str], list[tuple[str, str]], list[str]]:
    """把現行索引拆成表頭、條目(檔名, 去掉 ⚠️ 後綴的整行)、條目後的其他行。

    Args:
        text: MEMORY.md 全文。

    Returns:
        (表頭行, 條目, 其他行)。沒有任何條目時表頭用預設值。
    """
    header: list[str] = []
    entries: list[tuple[str, str]] = []
    other: list[str] = []
    for line in text.splitlines():
        m = ENTRY_RE.match(line)
        if m:
            entries.append((m.group("slug"), STALE_SUFFIX_RE.sub("", line)))
        elif entries:
            if line.strip():
                other.append(line)
        else:
            header.append(line)
    if not header:
        header = list(DEFAULT_HEADER)
    return header, entries, other


def stale_suffix(note: Note, today: dt.date) -> str:
    """review_by 早於今天時的行尾標記。"""
    if note.review_by and note.review_by < today:
        return f" ⚠️過期待查(review_by {note.review_by.isoformat()})"
    return ""


def build_index(notes: dict[str, Note], current: str, today: dt.date) -> tuple[str, list[str]]:
    """依現行順序重建索引:保留既有條目文字,移除不該進索引的,新條目依 updated、檔名附加在後。

    Args:
        notes: load_notes 的結果。
        current: 現行 MEMORY.md 全文(不存在時給空字串)。
        today: 判斷過期的基準日。

    Returns:
        (新索引全文, 條目檔名清單)。
    """
    header, entries, other = split_index(current)
    keep = {s for s, n in notes.items() if n.indexable and not n.superseded_by}
    lines: list[str] = []
    order: list[str] = []
    for slug, line in entries:
        if slug in keep and slug not in order:
            order.append(slug)
            lines.append(line + stale_suffix(notes[slug], today))
    new = sorted(
        (s for s in keep if s not in order),
        key=lambda s: (notes[s].updated or dt.date.min, s),
    )
    for slug in new:
        n = notes[slug]
        hook = f" — {n.description}" if n.description else ""
        order.append(slug)
        lines.append(f"- [{n.title}]({slug}){hook}{stale_suffix(n, today)}")
    body = header + lines + (["", *other] if other else [])
    return "\n".join(body) + "\n", order


def recent_reads(projects: str, today: dt.date, known: set[str]) -> dict[str, int]:
    """掃近 30 天 transcript,數每則記憶筆被 Read / qmd get 讀過幾次。

    Args:
        projects: transcript 根目錄(遞迴找 *.jsonl,含子代理)。
        today: 基準日。
        known: 存在的筆記檔名;其他名字不計。

    Returns:
        檔名 → 讀取次數。
    """
    since = today - dt.timedelta(days=READ_WINDOW_DAYS)
    cut = dt.datetime.combine(since, dt.time()).timestamp()
    counts: dict[str, int] = {}
    for path in glob.glob(os.path.join(projects, "**", "*.jsonl"), recursive=True):
        try:
            if os.path.getmtime(path) < cut:
                continue
            with open(path, encoding="utf-8", errors="replace") as f:
                for raw in f:
                    if '"tool_use"' not in raw or "emory" not in raw:
                        continue
                    _count_line(raw, since, known, counts)
        except OSError as e:
            LOG.warning("讀 transcript 失敗 %s: %s", path, e)
    return counts


def _count_line(raw: str, since: dt.date, known: set[str], counts: dict[str, int]) -> None:
    try:
        o = json.loads(raw)
    except ValueError:
        return
    if not isinstance(o, dict) or o.get("type") != "assistant":
        return
    day = mc.parse_date(str(o.get("timestamp") or ""))
    if day is None or day < since:
        return
    content = (o.get("message") or {}).get("content")
    if not isinstance(content, list):
        return
    for block in content:
        if (not isinstance(block, dict) or block.get("type") != "tool_use"
                or block.get("name") not in READ_TOOLS):
            continue
        for name in mc.memory_names(json.dumps(block.get("input") or {}, ensure_ascii=False)):
            if name in known:
                counts[name] = counts.get(name, 0) + 1


def window_start(today: dt.date) -> dt.date:
    """hook 觸發統計的起日:近 RETIRE_WINDOW_DAYS 天(含今天),但不早於掛載日。"""
    return max(HOOKS_MOUNTED, today - dt.timedelta(days=RETIRE_WINDOW_DAYS - 1))


def hook_counts(log_path: str, today: dt.date) -> dict[str, int]:
    """讀 memory-hooks.log(含輪替出的 .1、.2),算統計窗內各 hook 的觸發次數。

    Args:
        log_path: hook 日誌路徑。
        today: 基準日。

    Returns:
        {"recall_inject": 回想注入次數, "recall_empty": 命中回想但沒有結果次數, "read_notice": 時效提醒次數}。
    """
    start = window_start(today)
    counts = {"recall_inject": 0, "recall_empty": 0, "read_notice": 0}
    paths = [log_path] + [f"{log_path}.{i}" for i in range(1, HOOK_LOG_BACKUPS + 1)]
    for path in paths:
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                lines = f.readlines()
        except OSError:
            continue
        for line in lines:
            m = HOOK_LOG_RE.match(line)
            if m is None:
                continue
            day = mc.parse_date(m.group(1))
            if day is None or not start <= day <= today:
                continue
            hook, msg = m.group(2), m.group(3)
            if hook == "recall_hook" and msg.startswith("注入"):
                counts["recall_inject"] += 1
            elif hook == "recall_hook" and msg.startswith("命中回想但沒有結果"):
                counts["recall_empty"] += 1
            elif hook == "read_hook" and msg.startswith("提醒"):
                counts["read_notice"] += 1
    return counts


def hook_review(counts: dict[str, int], skip: set[str], today: dt.date) -> list[str]:
    """hook 觸發統計與撤除判定的報告行(設計文件未決問題:上線 4 週觸發 0 次就撤)。

    Args:
        counts: hook_counts 的結果。
        skip: 略過清單的識別鍵。
        today: 基準日。

    Returns:
        markdown 條列行。
    """
    due = HOOKS_MOUNTED + dt.timedelta(days=RETIRE_WINDOW_DAYS)
    out = [f"- hook 觸發({window_start(today).isoformat()} 起):"
           f"recall_hook 注入 {counts['recall_inject']} 次、"
           f"命中但沒有結果 {counts['recall_empty']} 次;read_hook 提醒 {counts['read_notice']} 次"]
    if today < due:
        out.append(f"- hook 撤除判定日 {due.isoformat()}(還有 {(due - today).days} 天)")
        return out
    out.append(f"- hook 撤除判定(近 {RETIRE_WINDOW_DAYS} 天觸發 0 次就列撤除候選)")
    for name, key, unit in (
        ("recall_hook", "recall_inject", "注入"), ("read_hook", "read_notice", "提醒")
    ):
        n = counts[key]
        if n and name == "recall_hook":
            out.append(f"  - {name} 保留:{unit} {n} 次(誤中與 M8 有沒有改善要看 loop_telemetry,這裡不自動判定)")
        elif n:
            out.append(f"  - {name} 保留:{unit} {n} 次")
        elif f"hook-retire:{name}" not in skip:
            out.append(f"  - hook-retire:{name} — {unit} 0 次;拆掉 settings.json 的掛載屬紅區,需使用者授權")
    return out


def skipped_keys(skip_list: str | None) -> set[str]:
    """讀略過清單的識別鍵(每行 `- <鍵> — …`)。"""
    if not skip_list:
        return set()
    text = mc.read_note(skip_list) or ""
    return {m.group(1) for m in re.finditer(r"^- (\S+)", text, re.M)}


def build_report(notes: dict[str, Note], order: list[str], reads: dict[str, int], skip: set[str],
                 today: dt.date, hooks: dict[str, int] | None = None) -> str:
    """產生「## 記憶時效(腳本)」一節。

    Args:
        notes: 所有筆記。
        order: 新索引的條目檔名。
        reads: 近 30 天讀取次數。
        skip: 略過清單的識別鍵。
        today: 基準日。
        hooks: hook_counts 的結果;None 時不輸出 hook 觸發與撤除判定。

    Returns:
        以 REPORT_HEADING 開頭的 markdown。
    """
    out = [REPORT_HEADING, ""]
    cap = f"(超出硬上限 {HARD_CAP},A 級)" if len(order) > HARD_CAP else ""
    out.append(f"- 索引條目 {len(order)}{cap}")
    stale = [s for s in order if stale_suffix(notes[s], today)]
    out.append(f"- 過期記憶 {len(stale)} 則" + (f":{'、'.join(s[:-3] for s in stale)}" if stale else ""))
    sup = sorted(s for s, n in notes.items() if n.superseded_by)
    broken = [
        s for s in sup
        if f"{notes[s].superseded_by}.md" not in notes and notes[s].superseded_by not in notes
    ]
    out.append(
        f"- 已被取代(不進索引)的記憶 {len(sup)} 則"
        + (f":{'、'.join(s[:-3] for s in sup)}" if sup else "")
    )
    out += [f"- ⚠️ superseded_by 指向不存在的筆:{s[:-3]} → {notes[s].superseded_by}" for s in broken]
    cands = []
    for slug, n in reads.items():
        note = notes.get(slug)
        if (note is None or note.superseded_by or not note.ages
                or f"memory-reverify:{slug[:-3]}" in skip):
            continue
        age = (today - note.verified).days if note.verified else None
        if age is None or age > mc.STALE_DAYS:
            cands.append((-n, note.verified or dt.date.min, slug, age))
    cands.sort()
    out.append(f"- 重驗候選(project/reference 型,近 {READ_WINDOW_DAYS} 天讀過,查證日超過 {mc.STALE_DAYS} 天或沒有日期)"
               f"{len(cands)} 則"
               + (f",列前 {REVERIFY_MAX}" if len(cands) > REVERIFY_MAX else ""))
    for neg, verified, slug, age in cands[:REVERIFY_MAX]:
        when = f"{verified.isoformat()}({age} 天前)" if age is not None else "無日期"
        out.append(f"  - memory-reverify:{slug[:-3]} — 讀過 {-neg} 次,查證日 {when}")
    if hooks is not None:
        out += hook_review(hooks, skip, today)
    return "\n".join(out) + "\n"


def append_report(path: str, section: str) -> None:
    """把報告節寫進體檢報告末尾;同名節已存在就整節換掉(重跑不重複)。"""
    text = mc.read_note(path) or ""
    start = text.find(REPORT_HEADING)
    if start >= 0:
        nxt = text.find("\n## ", start + len(REPORT_HEADING))
        text = text[:start] + (text[nxt + 1:] if nxt >= 0 else "")
    text = text.rstrip("\n") + "\n\n" + section if text.strip() else section
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def main(argv: list[str] | None = None) -> int:
    """命令列進入點。

    Args:
        argv: 參數(測試用);None 時讀 sys.argv。

    Returns:
        exit code:0 成功;1 記憶資料夾不存在或寫檔失敗。
    """
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--memory-dir", default=mc.MEMORY_DIR)
    ap.add_argument("--projects", default=DEFAULT_PROJECTS)
    ap.add_argument("--today", type=dt.date.fromisoformat, default=dt.date.today())
    ap.add_argument("--write", action="store_true", help="寫回 MEMORY.md(沒有變動就不寫)")
    ap.add_argument("--report", help="把記憶時效節附加到這份體檢報告")
    ap.add_argument("--skip-list", help="體檢略過清單")
    ap.add_argument("--hook-log", default=mc.LOG_PATH, help="記憶 hook 日誌(算觸發次數與撤除判定)")
    a = ap.parse_args(argv)
    if not os.path.isdir(a.memory_dir):
        LOG.error("記憶資料夾不存在:%s", a.memory_dir)
        print(f"記憶資料夾不存在:{a.memory_dir}", file=sys.stderr)
        return 1
    notes = load_notes(a.memory_dir)
    index_path = os.path.join(a.memory_dir, INDEX_NAME)
    current = mc.read_note(index_path) or ""
    new_text, order = build_index(notes, current, a.today)
    try:
        if a.write:
            if new_text != current:
                with open(index_path, "w", encoding="utf-8", newline="\n") as f:
                    f.write(new_text)
                LOG.info("MEMORY.md 已重建,%d 條", len(order))
        else:
            sys.stdout.buffer.write(new_text.encode("utf-8"))
        if a.report:
            reads = recent_reads(a.projects, a.today, set(notes))
            hooks = hook_counts(a.hook_log, a.today)
            append_report(
                a.report,
                build_report(notes, order, reads, skipped_keys(a.skip_list), a.today, hooks),
            )
    except OSError as e:
        LOG.error("寫檔失敗:%s", e)
        print(f"寫檔失敗:{e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
