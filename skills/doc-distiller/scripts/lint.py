"""檢查被產生的 skill 是否符合 doc-distiller 規定的格式。

用法：``lint.py <skill_dir> [--report FILE] [--fix-eol] [--log-dir DIR]``
每個問題一行：``<LEVEL> <CODE> <相對路徑>:<行號> <訊息>``，最後一行 ``SUMMARY``。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

sys.dont_write_bytecode = True  # 避免在已安裝的 skill 目錄留下 __pycache__
sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I 模式不含腳本目錄

import pymupdf  # noqa: E402
import yaml  # noqa: E402
from logger import get_logger, setup_logging  # noqa: E402

logger = get_logger(__name__)

EXIT_OK = 0
EXIT_FAIL = 1
EXIT_USAGE = 2

FAIL = "FAIL"
WARN = "WARN"
INFO = "INFO"

DEFAULT_LIMITS: dict[str, int] = {
    "skill_body_max_lines": 150,
    "skill_body_hard_max_lines": 500,
    "chapter_max_lines": 300,
    "max_items_per_subsection": 10,
    "description_max_chars": 1024,
}
DEFAULT_BANNED_TERMS: list[str] = [
    "網絡", "協議", "擁塞", "數據包", "默認", "信息", "服務器", "地址",
]
DEFAULT_LANGUAGE = "zh-TW"
SUPPORTED_SCHEMA = 1
MODES = ("tutor", "reference")

TOC_HEADING = "目錄"
SECTIONS_COMMON_HEAD = ["小節頁碼地圖", "核心觀念", "易混淆對照"]
SECTIONS_BY_MODE: dict[str, list[str]] = {
    "tutor": SECTIONS_COMMON_HEAD + ["解題步驟", "常見錯誤", "圖表索引", "講義例題"],
    "reference": SECTIONS_COMMON_HEAD + ["操作步驟", "常見錯誤", "圖表索引", "範例"],
}
TUTOR_MARKER = "講義例題"
REFERENCE_MARKER = "範例"
CORE_HEADING = "核心觀念"
GLOSSARY_HEADER = ["中文", "英文", "縮寫", "備註"]
GLOSSARY_COLUMNS = 4
PENDING_MARK = "[待確認]"
PENDING_SECTION_KEY = "已知待確認"
SOURCE_PREFIX = "來源："
SOURCE_SEPARATOR = "｜"
SOURCE_LINE_NO = 2
TEXT_SOURCE_SUFFIXES = (".md", ".txt")
SOURCE_SUFFIXES = (".pdf",) + TEXT_SOURCE_SUFFIXES

NAME_RE = re.compile(r"^[a-z0-9-]{1,64}$")
PAGE_RE = re.compile(r"p\.(\d+)(?:\s*[–-]\s*(\d+))?")
H2_RE = re.compile(r"^##\s+(.+?)\s*$")
H3_RE = re.compile(r"^###\s+(.+?)\s*$")
ITEM_RE = re.compile(r"^(?:\d+\.\s|-\s)")
FENCE_RE = re.compile(r"^\s*(```|~~~)")
TEXT_PAGE_RE = re.compile(r"^<!-- page (\d+) -->$")
CHAPTER_REF_RE = re.compile(r"chapters/[A-Za-z0-9_.\-]+\.md")
SOURCE_REF_RE = re.compile(r"source/[A-Za-z0-9_.\-/]+\.(?:pdf|md|txt)")
PLACEHOLDER_RE = re.compile(r"X{2,}|N{2,}")
CHANGELOG_REF_RE = re.compile(r"([A-Za-z0-9_./\-]+\.md):(\d+)")
HEADING_RE = re.compile(r"^(#+)\s")
EOL_EXTRA_FILES = ("CHANGELOG.md", "MAINTAINING.md")
PENDING_PREVIEW_CHARS = 60


@dataclass(frozen=True)
class Issue:
    """單一檢查結果。"""

    level: str
    code: str
    path: str
    line: int
    message: str

    def format(self) -> str:
        """輸出成規格要求的單行格式。

        Returns:
            ``<LEVEL> <CODE> <path>:<line> <message>``。
        """
        return f"{self.level} {self.code} {self.path}:{self.line} {self.message}"


@dataclass
class Config:
    """lint 使用的設定（來自 distill.json 或推斷）。"""

    mode: str | None = None
    language: str = DEFAULT_LANGUAGE
    limits: dict[str, int] = field(default_factory=lambda: dict(DEFAULT_LIMITS))
    banned_terms: list[str] = field(default_factory=lambda: list(DEFAULT_BANNED_TERMS))
    source_pages: dict[str, int] = field(default_factory=dict)


def normalize_eol(raw: bytes) -> str:
    """把位元組解碼成 UTF-8 文字並統一換行為 LF。

    Args:
        raw: 檔案原始位元組。

    Returns:
        只含 LF 換行的文字。
    """
    text = raw.decode("utf-8", errors="replace")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def read_text(path: Path) -> str:
    """讀檔並統一換行。

    Args:
        path: 檔案路徑。

    Returns:
        只含 LF 換行的文字。
    """
    return normalize_eol(path.read_bytes())


def parse_source_line(line: str) -> str | None:
    """從章節檔第 2 行取出來源路徑。

    Args:
        line: 章節檔第 2 行。

    Returns:
        來源相對路徑；格式不符時為 None。
    """
    if not line.startswith(SOURCE_PREFIX):
        return None
    rest = line[len(SOURCE_PREFIX):]
    path_text = rest.split(SOURCE_SEPARATOR, 1)[0].strip()
    return path_text or None


def iter_page_refs(line: str) -> list[tuple[int, int | None]]:
    """找出一行中所有頁碼引用。

    Args:
        line: 單行文字。

    Returns:
        ``(起始頁, 結束頁或 None)`` 清單。
    """
    refs: list[tuple[int, int | None]] = []
    for match in PAGE_RE.finditer(line):
        end = int(match.group(2)) if match.group(2) else None
        refs.append((int(match.group(1)), end))
    return refs


def count_source_pages(path: Path) -> int | None:
    """取得來源檔頁數。

    PDF 用 pymupdf；.md/.txt 取 ``<!-- page N -->`` 標記的最大 N，沒有標記視為 1 頁。

    Args:
        path: 來源檔路徑。

    Returns:
        頁數；PDF 無法開啟時為 None。
    """
    if path.suffix.lower() == ".pdf":
        try:
            with pymupdf.open(path) as doc:
                return int(doc.page_count)
        except (RuntimeError, OSError, ValueError):
            logger.exception("無法開啟來源 PDF: %s", path)
            return None
    numbers = [1]
    for line in read_text(path).split("\n"):
        match = TEXT_PAGE_RE.match(line.strip())
        if match:
            numbers.append(int(match.group(1)))
    return max(numbers)


def split_frontmatter(text: str) -> tuple[str | None, int]:
    """切出 SKILL.md 的 frontmatter。

    Args:
        text: SKILL.md 全文。

    Returns:
        ``(frontmatter 文字或 None, body 起始行索引)``。
    """
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        return None, 0
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            return "\n".join(lines[1:index]), index + 1
    return None, 0


def check_eol(skill_dir: Path, files: list[Path], fix: bool) -> list[Issue]:
    """檢查（或修復）CRLF 換行。

    Args:
        skill_dir: skill 根目錄。
        files: 要檢查的檔案。
        fix: True 時改寫成 LF 並改報 INFO。

    Returns:
        EOL 相關問題清單。
    """
    issues: list[Issue] = []
    for path in files:
        raw = path.read_bytes()
        if b"\r" not in raw:
            continue
        rel = path.relative_to(skill_dir).as_posix()
        first_line = raw[: raw.index(b"\r")].count(b"\n") + 1
        if fix:
            path.write_bytes(normalize_eol(raw).encode("utf-8"))
            issues.append(Issue(INFO, "EOL", rel, first_line, "已把 CRLF 改成 LF"))
        else:
            issues.append(Issue(FAIL, "EOL", rel, first_line, "含 CR 字元，需改成 LF"))
    return issues


def load_config(skill_dir: Path, issues: list[Issue]) -> Config:
    """讀取 distill.json；缺少或壞掉時回傳預設設定。

    Args:
        skill_dir: skill 根目錄。
        issues: 用來累積 CFG-JSON / CFG-MODE 問題的清單。

    Returns:
        設定物件（mode 可能為 None，之後由章節檔推斷）。
    """
    config = Config()
    json_path = skill_dir / "distill.json"
    if not json_path.is_file():
        return config
    try:
        data = json.loads(read_text(json_path))
    except json.JSONDecodeError as exc:
        issues.append(Issue(FAIL, "CFG-JSON", "distill.json", exc.lineno, f"JSON 解析失敗: {exc.msg}"))
        return config
    if not isinstance(data, dict) or data.get("schema") != SUPPORTED_SCHEMA:
        issues.append(Issue(FAIL, "CFG-JSON", "distill.json", 1, "schema 必須是 1 的 JSON 物件"))
        return config
    _apply_json(config, data, issues)
    return config


def _apply_json(config: Config, data: dict, issues: list[Issue]) -> None:
    """把 distill.json 的欄位套到設定物件。

    Args:
        config: 要更新的設定。
        data: 解析後的 distill.json。
        issues: 累積問題的清單。
    """
    if "mode" in data:
        if data["mode"] in MODES:
            config.mode = data["mode"]
        else:
            message = f"mode 必須是 tutor 或 reference: {data['mode']!r}"
            issues.append(Issue(FAIL, "CFG-MODE", "distill.json", 1, message))
    if isinstance(data.get("language"), str):
        config.language = data["language"]
    limits = data.get("limits")
    if isinstance(limits, dict):
        for key, value in limits.items():
            if key in DEFAULT_LIMITS and isinstance(value, int):
                config.limits[key] = value
    banned = data.get("banned_terms")
    if isinstance(banned, list):
        config.banned_terms = [term for term in banned if isinstance(term, str)]
    sources = data.get("sources")
    if isinstance(sources, dict):
        for info in sources.values():
            if isinstance(info, dict) and isinstance(info.get("file"), str):
                pages = info.get("pages")
                if isinstance(pages, int):
                    config.source_pages[info["file"]] = pages


def h2_headings(lines: list[str]) -> list[tuple[str, int]]:
    """列出所有二級標題（忽略 code fence 內的行）。

    Args:
        lines: 檔案各行。

    Returns:
        ``(標題, 行號)`` 清單，行號 1 起算。
    """
    result: list[tuple[str, int]] = []
    in_fence = False
    for number, line in enumerate(lines, start=1):
        if FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        match = None if in_fence else H2_RE.match(line)
        if match:
            result.append((match.group(1), number))
    return result


def infer_mode(chapter_lines: dict[str, list[str]]) -> str | None:
    """依章節檔的二級標題推斷模式。

    Args:
        chapter_lines: 相對路徑 -> 該檔各行。

    Returns:
        ``tutor`` / ``reference``；混用或都沒有時為 None。
    """
    has_tutor = has_reference = False
    for lines in chapter_lines.values():
        titles = {title for title, _ in h2_headings(lines)}
        has_tutor = has_tutor or TUTOR_MARKER in titles
        has_reference = has_reference or REFERENCE_MARKER in titles
    if has_tutor and not has_reference:
        return "tutor"
    if has_reference and not has_tutor:
        return "reference"
    return None


def check_skill_md(skill_dir: Path, text: str | None, config: Config) -> list[Issue]:
    """檢查 SKILL.md 的 frontmatter 與長度。

    Args:
        skill_dir: skill 根目錄。
        text: SKILL.md 全文；檔案不存在時為 None。
        config: 設定。

    Returns:
        SKILL-FM / SKILL-LEN 問題清單。
    """
    if text is None:
        return [Issue(FAIL, "SKILL-FM", "SKILL.md", 1, "SKILL.md 不存在")]
    issues: list[Issue] = []
    front, body_start = split_frontmatter(text)
    if front is None:
        return [Issue(FAIL, "SKILL-FM", "SKILL.md", 1, "找不到 frontmatter（--- 區塊）")]
    try:
        meta = yaml.safe_load(front)
    except yaml.YAMLError as exc:
        logger.warning("frontmatter YAML 解析失敗: %s", exc)
        return [Issue(FAIL, "SKILL-FM", "SKILL.md", 1, "frontmatter 不是合法 YAML")]
    if not isinstance(meta, dict):
        return [Issue(FAIL, "SKILL-FM", "SKILL.md", 1, "frontmatter 必須是 key: value 對照")]
    issues.extend(_check_meta(meta, config.limits["description_max_chars"]))
    body_lines = len(text.split("\n")[body_start:])
    if text.endswith("\n"):
        body_lines -= 1
    hard = config.limits["skill_body_hard_max_lines"]
    soft = config.limits["skill_body_max_lines"]
    if body_lines > hard:
        issues.append(Issue(FAIL, "SKILL-LEN", "SKILL.md", 1, f"body {body_lines} 行，超過硬上限 {hard}"))
    elif body_lines > soft:
        issues.append(Issue(WARN, "SKILL-LEN", "SKILL.md", 1, f"body {body_lines} 行，超過建議上限 {soft}"))
    return issues


def _check_meta(meta: dict, description_max: int) -> list[Issue]:
    """檢查 frontmatter 內的 name 與 description。

    Args:
        meta: frontmatter 解析結果。
        description_max: description 最大字元數。

    Returns:
        SKILL-FM 問題清單。
    """
    issues: list[Issue] = []
    name = meta.get("name")
    description = meta.get("description")
    if not isinstance(name, str) or not name:
        issues.append(Issue(FAIL, "SKILL-FM", "SKILL.md", 1, "缺少 name"))
    elif not NAME_RE.match(name):
        message = f"name 不符 ^[a-z0-9-]{{1,64}}$: {name}"
        issues.append(Issue(FAIL, "SKILL-FM", "SKILL.md", 1, message))
    if not isinstance(description, str) or not description.strip():
        issues.append(Issue(FAIL, "SKILL-FM", "SKILL.md", 1, "缺少 description 或為空"))
    elif len(description) > description_max:
        message = f"description {len(description)} 字元，超過 {description_max}"
        issues.append(Issue(FAIL, "SKILL-FM", "SKILL.md", 1, message))
    return issues


def check_links(skill_dir: Path, skill_text: str | None, chapters: list[Path]) -> list[Issue]:
    """檢查 SKILL.md 與 chapters、glossary、source 之間的連結。

    Args:
        skill_dir: skill 根目錄。
        skill_text: SKILL.md 全文；不存在時為 None。
        chapters: 章節檔路徑清單。

    Returns:
        SKILL-LINK 問題清單。
    """
    if skill_text is None:
        return []
    issues: list[Issue] = []
    targets = [p.relative_to(skill_dir).as_posix() for p in chapters]
    if (skill_dir / "glossary.md").is_file():
        targets.append("glossary.md")
    for rel in targets:
        if rel not in skill_text:
            issues.append(Issue(FAIL, "SKILL-LINK", "SKILL.md", 1, f"{rel} 沒有在 SKILL.md 出現"))
    seen: set[str] = set()
    for number, line in enumerate(skill_text.split("\n"), start=1):
        refs = CHAPTER_REF_RE.findall(line) + SOURCE_REF_RE.findall(line)
        if "glossary.md" in line:
            refs.append("glossary.md")
        for ref in refs:
            if ref in seen or PLACEHOLDER_RE.search(ref):
                continue
            seen.add(ref)
            if not (skill_dir / ref).is_file():
                issues.append(Issue(FAIL, "SKILL-LINK", "SKILL.md", number, f"{ref} 不存在"))
    return issues


def check_chapter(
    skill_dir: Path, path: Path, lines: list[str], config: Config, page_cache: dict[str, int | None]
) -> list[Issue]:
    """檢查單一章節檔的來源、標題、條目數、長度與頁碼。

    Args:
        skill_dir: skill 根目錄。
        path: 章節檔路徑。
        lines: 該檔各行。
        config: 設定。
        page_cache: 來源相對路徑 -> 頁數的快取。

    Returns:
        該章節檔的問題清單。
    """
    rel = path.relative_to(skill_dir).as_posix()
    issues: list[Issue] = []
    source_rel = parse_source_line(lines[1]) if len(lines) >= SOURCE_LINE_NO else None
    pages: int | None = None
    if source_rel is None:
        issues.append(Issue(FAIL, "CH-SRC", rel, SOURCE_LINE_NO, "第 2 行必須是「來源：source/<檔名>｜…」"))
    elif not (skill_dir / source_rel).is_file():
        issues.append(Issue(FAIL, "CH-SRC", rel, SOURCE_LINE_NO, f"來源檔不存在: {source_rel}"))
    else:
        pages = _pages_for(skill_dir, source_rel, config, page_cache)
        if pages is None:
            issues.append(Issue(FAIL, "CH-SRC", rel, SOURCE_LINE_NO, f"來源檔無法開啟: {source_rel}"))
    titles = h2_headings(lines)
    if config.mode in SECTIONS_BY_MODE:
        issues.extend(_check_headings(rel, titles, SECTIONS_BY_MODE[config.mode]))
    issues.extend(_check_items(rel, lines, config.limits["max_items_per_subsection"]))
    max_lines = config.limits["chapter_max_lines"]
    if len(lines) > max_lines and TOC_HEADING not in {title for title, _ in titles}:
        issues.append(Issue(FAIL, "CH-LEN", rel, 1, f"{len(lines)} 行超過 {max_lines} 行卻沒有「## 目錄」"))
    if pages is not None:
        issues.extend(_check_pages(rel, lines, pages))
    return issues


def _pages_for(
    skill_dir: Path, source_rel: str, config: Config, cache: dict[str, int | None]
) -> int | None:
    """取得來源頁數，優先採用 distill.json 的記載。

    Args:
        skill_dir: skill 根目錄。
        source_rel: 來源相對路徑。
        config: 設定。
        cache: 頁數快取。

    Returns:
        頁數；無法取得時為 None。
    """
    if source_rel in config.source_pages:
        return config.source_pages[source_rel]
    if source_rel not in cache:
        cache[source_rel] = count_source_pages(skill_dir / source_rel)
    return cache[source_rel]


def _check_headings(rel: str, titles: list[tuple[str, int]], expected: list[str]) -> list[Issue]:
    """比對二級標題是否與規定的順序一致。

    Args:
        rel: 章節檔相對路徑。
        titles: ``(標題, 行號)`` 清單。
        expected: 該模式規定的標題順序（不含目錄）。

    Returns:
        CH-HEAD 問題清單。
    """
    issues: list[Issue] = []
    names = [title for title, _ in titles]
    if TOC_HEADING in names and names[0] != TOC_HEADING:
        line = titles[names.index(TOC_HEADING)][1]
        issues.append(Issue(FAIL, "CH-HEAD", rel, line, "「## 目錄」必須是第一個二級標題"))
    body = [(title, line) for title, line in titles if title != TOC_HEADING]
    body_names = [title for title, _ in body]
    for name in expected:
        if name not in body_names:
            issues.append(Issue(FAIL, "CH-HEAD", rel, 1, f"缺少二級標題「## {name}」"))
    for title, line in body:
        if title not in expected:
            issues.append(Issue(FAIL, "CH-HEAD", rel, line, f"多出二級標題「## {title}」"))
    known = [(title, line) for title, line in body if title in expected]
    wanted = [name for name in expected if name in body_names]
    for (title, line), name in zip(known, wanted):
        if title != name:
            issues.append(Issue(FAIL, "CH-HEAD", rel, line, f"標題順序錯誤，此處應為「## {name}」"))
            break
    return issues


def _check_items(rel: str, lines: list[str], limit: int) -> list[Issue]:
    """檢查「核心觀念」下每個 ### 小節的條目數。

    Args:
        rel: 章節檔相對路徑。
        lines: 該檔各行。
        limit: 每小節條目上限。

    Returns:
        CH-ITEMS 問題清單。
    """
    issues: list[Issue] = []
    in_core = False
    in_fence = False
    current: tuple[str, int] | None = None
    count = 0

    def flush() -> None:
        """若目前小節的條目數超過上限就記錄 CH-ITEMS。"""
        if current is not None and count > limit:
            message = f"「{current[0]}」有 {count} 條，超過 {limit}"
            issues.append(Issue(FAIL, "CH-ITEMS", rel, current[1], message))

    for number, line in enumerate(lines, start=1):
        if FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        h2 = H2_RE.match(line)
        if h2:
            flush()
            current, count = None, 0
            in_core = h2.group(1) == CORE_HEADING
            continue
        if not in_core:
            continue
        h3 = H3_RE.match(line)
        if h3:
            flush()
            current, count = (h3.group(1), number), 0
        elif current is not None and ITEM_RE.match(line):
            count += 1
    flush()
    return issues


def _check_pages(rel: str, lines: list[str], pages: int) -> list[Issue]:
    """檢查全檔頁碼引用是否落在 1..來源頁數。

    Args:
        rel: 章節檔相對路徑。
        lines: 該檔各行。
        pages: 來源頁數。

    Returns:
        CH-PAGE 問題清單。
    """
    issues: list[Issue] = []
    for number, line in enumerate(lines, start=1):
        for start, end in iter_page_refs(line):
            for value in (start, end):
                if value is not None and not 1 <= value <= pages:
                    issues.append(Issue(FAIL, "CH-PAGE", rel, number, f"p.{value} 超出 1..{pages}"))
    return issues


def check_terms(skill_dir: Path, files: list[Path], config: Config) -> list[Issue]:
    """檢查禁用詞（僅 zh-TW）。

    Args:
        skill_dir: skill 根目錄。
        files: SKILL.md、glossary.md、章節檔等要檢查的檔案。
        config: 設定。

    Returns:
        TERM 問題清單。
    """
    if config.language != DEFAULT_LANGUAGE:
        return []
    issues: list[Issue] = []
    for path in files:
        rel = path.relative_to(skill_dir).as_posix()
        for number, line in enumerate(read_text(path).split("\n"), start=1):
            for term in config.banned_terms:
                if term in line:
                    issues.append(Issue(FAIL, "TERM", rel, number, f"禁用詞「{term}」"))
    return issues


def split_table_row(line: str) -> list[str]:
    """把 markdown 表格列切成儲存格。

    Args:
        line: 以 ``|`` 開頭的表格列。

    Returns:
        去掉頭尾空白的儲存格文字。
    """
    inner = line.strip()
    inner = inner[1:] if inner.startswith("|") else inner
    inner = inner[:-1] if inner.endswith("|") else inner
    return [cell.strip() for cell in inner.split("|")]


def check_glossary(path: Path) -> list[Issue]:
    """檢查 glossary.md 第一個表格的表頭、欄數與英文欄重複。

    Args:
        path: glossary.md 路徑。

    Returns:
        GLOSS 問題清單。
    """
    lines = read_text(path).split("\n")
    start = next((i for i, line in enumerate(lines) if line.lstrip().startswith("|")), None)
    if start is None:
        return [Issue(FAIL, "GLOSS", "glossary.md", 1, "找不到 markdown 表格")]
    issues: list[Issue] = []
    if split_table_row(lines[start]) != GLOSSARY_HEADER:
        issues.append(Issue(FAIL, "GLOSS", "glossary.md", start + 1, "表頭必須是「中文 | 英文 | 縮寫 | 備註」"))
    seen: dict[str, int] = {}
    index = start + 1
    while index < len(lines) and lines[index].lstrip().startswith("|"):
        cells = split_table_row(lines[index])
        number = index + 1
        index += 1
        if index == start + 2:
            continue  # 分隔列（|---|---|）
        if len(cells) != GLOSSARY_COLUMNS:
            issues.append(Issue(FAIL, "GLOSS", "glossary.md", number, f"應有 4 欄，實際 {len(cells)} 欄"))
            continue
        key = cells[1].lower()
        if not key:
            continue
        if key in seen:
            message = f"英文欄「{cells[1]}」與第 {seen[key]} 行重複"
            issues.append(Issue(FAIL, "GLOSS", "glossary.md", number, message))
        else:
            seen[key] = number
    return issues


def check_pending(skill_dir: Path, chapter_lines: dict[str, list[str]]) -> list[Issue]:
    """列出 [待確認] 標記，並與 CHANGELOG「已知待確認」段比對。

    Args:
        skill_dir: skill 根目錄。
        chapter_lines: 章節檔相對路徑 -> 各行。

    Returns:
        PENDING 問題清單。
    """
    issues: list[Issue] = []
    actual: set[tuple[str, int]] = set()
    for rel, lines in chapter_lines.items():
        for number, line in enumerate(lines, start=1):
            if PENDING_MARK in line:
                actual.add((rel, number))
                preview = line.strip()[:PENDING_PREVIEW_CHARS]
                issues.append(Issue(INFO, "PENDING", rel, number, preview))
    changelog = skill_dir / "CHANGELOG.md"
    if not changelog.is_file():
        return issues
    listed, heading_line = _changelog_pending(read_text(changelog))
    if heading_line is None or listed == actual:
        return issues
    missing = sorted(actual - listed)
    extra = sorted(listed - actual)
    detail = f"CHANGELOG 未列: {_fmt_refs(missing)}；CHANGELOG 多列: {_fmt_refs(extra)}"
    issues.append(Issue(WARN, "PENDING", "CHANGELOG.md", heading_line, "已知待確認與實際不一致。" + detail))
    return issues


def _fmt_refs(refs: list[tuple[str, int]]) -> str:
    """把 (檔名, 行號) 清單排成文字。

    Args:
        refs: 引用清單。

    Returns:
        逗號分隔文字；空時為 ``-``。
    """
    return ", ".join(f"{name}:{line}" for name, line in refs) or "-"


def _changelog_pending(text: str) -> tuple[set[tuple[str, int]], int | None]:
    """解析 CHANGELOG 的「已知待確認」段。

    Args:
        text: CHANGELOG.md 全文。

    Returns:
        ``(檔名:行號 集合, 該段標題行號；沒有該段時為 None)``。
    """
    lines = text.split("\n")
    start = next(
        (
            i
            for i, line in enumerate(lines)
            if HEADING_RE.match(line) and PENDING_SECTION_KEY in line
        ),
        None,
    )
    if start is None:
        return set(), None
    level = len(HEADING_RE.match(lines[start]).group(1))
    refs: set[tuple[str, int]] = set()
    for line in lines[start + 1:]:
        heading = HEADING_RE.match(line)
        if heading and len(heading.group(1)) <= level:
            break
        for name, number in CHANGELOG_REF_RE.findall(line):
            refs.add((name if "/" in name else f"chapters/{name}", int(number)))
    return refs, start + 1


def lint_skill(skill_dir: Path, fix_eol: bool = False) -> list[Issue]:
    """對 skill 目錄跑完所有檢查。

    Args:
        skill_dir: 被產生的 skill 目錄。
        fix_eol: True 時把 CRLF 改成 LF。

    Returns:
        依檢查順序排列的問題清單。
    """
    skill_md = skill_dir / "SKILL.md"
    chapters_dir = skill_dir / "chapters"
    chapters = sorted(chapters_dir.glob("*.md")) if chapters_dir.is_dir() else []
    glossary = skill_dir / "glossary.md"
    text_files = [p for p in [skill_md, glossary, *chapters] if p.is_file()]
    eol_files = text_files + [skill_dir / n for n in EOL_EXTRA_FILES if (skill_dir / n).is_file()]
    issues = check_eol(skill_dir, eol_files, fix_eol)

    config = load_config(skill_dir, issues)
    skill_text = read_text(skill_md) if skill_md.is_file() else None
    chapter_lines = {
        p.relative_to(skill_dir).as_posix(): read_text(p).split("\n") for p in chapters
    }
    for lines in chapter_lines.values():
        if lines and lines[-1] == "":
            lines.pop()
    if config.mode is None and not any(i.code == "CFG-MODE" for i in issues):
        config.mode = infer_mode(chapter_lines)
        if config.mode is None:
            where = "distill.json" if (skill_dir / "distill.json").is_file() else "SKILL.md"
            issues.append(Issue(FAIL, "CFG-MODE", where, 1, "無法判定 tutor 或 reference 模式"))

    issues.extend(check_skill_md(skill_dir, skill_text, config))
    issues.extend(check_links(skill_dir, skill_text, chapters))
    page_cache: dict[str, int | None] = {}
    for path in chapters:
        rel = path.relative_to(skill_dir).as_posix()
        issues.extend(check_chapter(skill_dir, path, chapter_lines[rel], config, page_cache))
    issues.extend(check_terms(skill_dir, text_files, config))
    if glossary.is_file():
        issues.extend(check_glossary(glossary))
    issues.extend(check_pending(skill_dir, chapter_lines))
    if not (skill_dir / "tests" / "test-questions.md").is_file():
        message = "缺少 tests/test-questions.md"
        issues.append(Issue(WARN, "TESTS", "tests/test-questions.md", 1, message))
    return issues


def count_levels(issues: list[Issue]) -> tuple[int, int, int]:
    """統計各等級問題數。

    Args:
        issues: 問題清單。

    Returns:
        ``(fail, warn, info)``。
    """
    return (
        sum(1 for i in issues if i.level == FAIL),
        sum(1 for i in issues if i.level == WARN),
        sum(1 for i in issues if i.level == INFO),
    )


def render_report(issues: list[Issue]) -> list[str]:
    """把問題清單轉成輸出行（含最後的 SUMMARY）。

    Args:
        issues: 問題清單。

    Returns:
        要輸出的各行。
    """
    fail, warn, info = count_levels(issues)
    return [issue.format() for issue in issues] + [f"SUMMARY fail={fail} warn={warn} info={info}"]


def build_parser() -> argparse.ArgumentParser:
    """建立命令列解析器。

    Returns:
        設定好的 ArgumentParser。
    """
    parser = argparse.ArgumentParser(description="檢查 skill 格式")
    parser.add_argument("skill_dir", type=Path)
    parser.add_argument("--report", type=Path, default=None)
    parser.add_argument("--fix-eol", action="store_true")
    parser.add_argument("--log-dir", type=Path, default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    """程式進入點。

    Args:
        argv: 命令列參數；None 時使用 sys.argv。

    Returns:
        exit code：0 通過、1 有 FAIL、2 用法或 I/O 錯誤。
    """
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else EXIT_USAGE
    setup_logging(args.log_dir)
    if not args.skill_dir.is_dir():
        logger.error("不是目錄: %s", args.skill_dir)
        print(f"ERROR not-a-directory {args.skill_dir}")
        return EXIT_USAGE
    try:
        issues = lint_skill(args.skill_dir, args.fix_eol)
        output = render_report(issues)
        if args.report is not None:
            args.report.write_text("\n".join(output) + "\n", encoding="utf-8")
    except OSError:
        logger.exception("lint 讀寫檔案時失敗")
        print("ERROR io-failure during lint")
        return EXIT_USAGE
    for line in output:
        print(line)
    return EXIT_FAIL if count_levels(issues)[0] else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
