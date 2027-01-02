"""抽樣核對章節檔的頁碼引用是否真的對得上來源頁面文字。

用法：``page_check.py <skill_dir> --pages-root <dir> [--sample N] [--seed S]
[--min-rate R] [--report FILE] [--log-dir DIR]``

``<pages-root>/<來源檔 stem>/pNNN.txt`` 是 pdf_dump 的輸出。結果只是給人複查的證據。
"""

from __future__ import annotations

import argparse
import random
import re
import sys
from dataclasses import dataclass
from pathlib import Path

sys.dont_write_bytecode = True  # 避免在已安裝的 skill 目錄留下 __pycache__
sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I 模式不含腳本目錄

from lint import PAGE_RE, iter_page_refs, parse_source_line, read_text  # noqa: E402
from logger import get_logger, setup_logging  # noqa: E402

logger = get_logger(__name__)

EXIT_OK = 0
EXIT_FAIL = 1
EXIT_USAGE = 2
DEFAULT_SAMPLE = 10
DEFAULT_SEED = 0
CJK_HIT_RATIO = 0.30
MIN_STRONG_TOKEN_LEN = 5
MIN_STRONG_UPPERCASE = 2
MIN_DISTINCT_HITS = 2
PAGE_NEIGHBOR = 1
# pdf_dump 的頁檔位數會隨總頁數變動（至少 3 位）
PAGE_FILE_DIGIT_OPTIONS = (3, 4, 5)
SOURCE_LINE_INDEX = 1
HIT = "HIT"
MISS = "MISS"
SKIP = "SKIP"

ENGLISH_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9]{2,}")
CJK_RUN_RE = re.compile(r"[一-鿿]+")
STOPWORDS = frozenset(
    """the and for with that this from are not you your can has have had was were will would
    should could may might but all any each into out its our their they them than then also
    use used using uses via per one two three four five how what when where which who whom why
    more most some such only other over under between about after before while does did been
    being got get gets getting let lets make makes made many much very just like see seen
    show shows shown say says said take takes taken put puts set sets run runs ran way ways
    point points wait waits slide slides chapter chapters page pages figure figures question
    questions answer answers note notes example examples here there these those own same
    both either neither whether still yet now new old next last first second third often
    usually always never sometimes already again once further through during above below
    off down up out onto upon within without across along around because since until
    although though else instead rather quite able need needs want wants come comes came
    go goes went gone give gives gave know knows knew think thinks thought look looks
    find finds found keep keeps kept try tries tried call calls called per via etc
    case cases thing things part parts kind kinds type types form forms sort lot lots
    side sides end ends start starts begin begins list lists item items step steps
    due non per pre sub""".split()
)


@dataclass(frozen=True)
class Verdict:
    """單一抽樣行的判定結果。"""

    status: str
    path: str
    line: int
    page: int
    detail: str

    def format(self) -> str:
        """輸出成規格要求的單行格式。

        Returns:
            ``HIT|MISS|SKIP <章節檔>:<行號> p.<N> <詳細>``。
        """
        return f"{self.status} {self.path}:{self.line} p.{self.page} {self.detail}"


def extract_keywords(line: str) -> tuple[list[str], list[str]]:
    """取出一行的英文 token 與 CJK 二字組（頁碼引用本身先移除）。

    Args:
        line: 章節檔中的一行。

    Returns:
        ``(英文 token（保留原大小寫、不分大小寫去重、保序）, CJK 二字組（去重、保序）)``。
    """
    cleaned = PAGE_RE.sub(" ", line)
    english: list[str] = []
    seen: set[str] = set()
    for token in ENGLISH_TOKEN_RE.findall(cleaned):
        lowered = token.lower()
        if lowered not in STOPWORDS and lowered not in seen:
            seen.add(lowered)
            english.append(token)
    bigrams: list[str] = []
    for run in CJK_RUN_RE.findall(cleaned):
        for index in range(len(run) - 1):
            pair = run[index:index + 2]
            if pair not in bigrams:
                bigrams.append(pair)
    return english, bigrams


def target_pages(line: str) -> list[int]:
    """算出一行引用的頁碼及其前後各一頁。

    Args:
        line: 章節檔中的一行。

    Returns:
        遞增排序、不含 0 以下的頁碼清單。
    """
    pages: set[int] = set()
    for start, end in iter_page_refs(line):
        last = end if end is not None and end >= start else start
        pages.update(range(start - PAGE_NEIGHBOR, last + PAGE_NEIGHBOR + 1))
    return sorted(p for p in pages if p >= 1)


def load_page_text(stem_dir: Path, pages: list[int]) -> str:
    """讀取指定頁的文字並串成一個字串（小寫）。

    頁檔不存在時略過，因為 pdf_dump 位數會隨總頁數變動，也可能引用超出範圍。

    Args:
        stem_dir: ``<pages-root>/<stem>`` 目錄。
        pages: 要讀的頁碼。

    Returns:
        小寫化後的合併文字。
    """
    chunks: list[str] = []
    for number in pages:
        for digits in PAGE_FILE_DIGIT_OPTIONS:
            candidate = stem_dir / f"p{number:0{digits}d}.txt"
            if candidate.is_file():
                chunks.append(read_text(candidate))
                break
    return "\n".join(chunks).lower()


def judge_line(line: str, page_text: str) -> tuple[str, str]:
    """判定一行的關鍵詞是否出現在引用頁附近的文字。

    Args:
        line: 章節檔中的一行。
        page_text: 引用頁 ±1 頁的小寫文字。

    Returns:
        ``(HIT|MISS|SKIP, 命中的詞或原因)``。
    """
    english, bigrams = extract_keywords(line)
    if not CJK_RUN_RE.search(page_text):
        bigrams = []  # 來源頁沒有中文字時，二字組無從比對，視為不可比
    if not english and not bigrams:
        return SKIP, "no-comparable-keywords"
    page_tokens = {token.lower() for token in ENGLISH_TOKEN_RE.findall(page_text)}
    matched = [token for token in english if token.lower() in page_tokens]
    if len(matched) >= MIN_DISTINCT_HITS:
        return HIT, ",".join(matched)
    if len(english) == 1 and matched and _is_strong_token(matched[0]):
        return HIT, matched[0]
    if bigrams:
        found = [pair for pair in bigrams if pair in page_text]
        ratio = len(found) / len(bigrams)
        if ratio >= CJK_HIT_RATIO:
            return HIT, f"cjk={ratio:.2f}"
        if not english:
            return MISS, f"cjk={ratio:.2f}"
    return MISS, "english-not-found"


def _is_strong_token(token: str) -> bool:
    """判斷單一命中 token 是否足夠獨特（夠長、含數字或至少兩個大寫）。

    Args:
        token: 保留原大小寫的英文 token。

    Returns:
        足夠獨特時為 True。
    """
    uppercase = sum(1 for char in token if char.isupper())
    has_digit = any(char.isdigit() for char in token)
    return len(token) >= MIN_STRONG_TOKEN_LEN or has_digit or uppercase >= MIN_STRONG_UPPERCASE


def collect_candidates(lines: list[str]) -> list[int]:
    """找出章節檔中帶頁碼引用的行（0 起算索引）。

    Args:
        lines: 章節檔各行。

    Returns:
        索引清單。
    """
    return [i for i, line in enumerate(lines) if iter_page_refs(line)]


def check_chapter(
    rel: str, lines: list[str], pages_root: Path, sample: int, seed: int
) -> list[Verdict]:
    """對單一章節檔抽樣並判定。

    Args:
        rel: 章節檔相對路徑。
        lines: 章節檔各行。
        pages_root: pdf_dump 輸出根目錄。
        sample: 抽樣行數上限。
        seed: 亂數種子。

    Returns:
        判定清單，依行號排序。
    """
    source = parse_source_line(lines[SOURCE_LINE_INDEX]) if len(lines) > SOURCE_LINE_INDEX else None
    candidates = collect_candidates(lines)
    if not candidates:
        return []
    rng = random.Random(f"{seed}:{rel}")
    chosen = sorted(rng.sample(candidates, min(sample, len(candidates))))
    stem_dir = pages_root / Path(source).stem if source else None
    pages_dir_missing = stem_dir is None or not stem_dir.is_dir()
    if pages_dir_missing:
        logger.warning("找不到 %s 的頁面文字目錄: %s", rel, stem_dir)
    verdicts: list[Verdict] = []
    for index in chosen:
        line = lines[index]
        first_page = iter_page_refs(line)[0][0]
        if pages_dir_missing:
            verdicts.append(Verdict(MISS, rel, index + 1, first_page, "pages-dir-missing"))
            continue
        status, detail = judge_line(line, load_page_text(stem_dir, target_pages(line)))
        verdicts.append(Verdict(status, rel, index + 1, first_page, detail))
    return verdicts


def summarize(verdicts: list[Verdict]) -> tuple[int, int, int, float]:
    """統計 HIT/MISS/SKIP 與命中率（SKIP 不計入分母）。

    Args:
        verdicts: 判定清單。

    Returns:
        ``(hit, miss, skip, rate)``；分母為 0 時 rate 為 0.0。
    """
    hit = sum(1 for v in verdicts if v.status == HIT)
    miss = sum(1 for v in verdicts if v.status == MISS)
    skip = sum(1 for v in verdicts if v.status == SKIP)
    rate = hit / (hit + miss) if hit + miss else 0.0
    return hit, miss, skip, rate


def build_parser() -> argparse.ArgumentParser:
    """建立命令列解析器。

    Returns:
        設定好的 ArgumentParser。
    """
    parser = argparse.ArgumentParser(description="抽樣核對頁碼引用")
    parser.add_argument("skill_dir", type=Path)
    parser.add_argument("--pages-root", type=Path, required=True)
    parser.add_argument("--sample", type=int, default=DEFAULT_SAMPLE)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--min-rate", type=float, default=None)
    parser.add_argument("--report", type=Path, default=None)
    parser.add_argument("--log-dir", type=Path, default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    """程式進入點。

    Args:
        argv: 命令列參數；None 時使用 sys.argv。

    Returns:
        exit code：0 正常、1 命中率低於 --min-rate、2 用法或 I/O 錯誤。
    """
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else EXIT_USAGE
    setup_logging(args.log_dir)
    chapters_dir = args.skill_dir / "chapters"
    if not chapters_dir.is_dir() or not args.pages_root.is_dir() or args.sample < 1:
        logger.error("skill_dir/chapters、pages-root 必須是目錄，且 --sample >= 1")
        print("ERROR bad-arguments")
        return EXIT_USAGE
    verdicts: list[Verdict] = []
    try:
        for path in sorted(chapters_dir.glob("*.md")):
            lines = read_text(path).split("\n")
            rel = path.relative_to(args.skill_dir).as_posix()
            verdicts.extend(check_chapter(rel, lines, args.pages_root, args.sample, args.seed))
        hit, miss, skip, rate = summarize(verdicts)
        output = [v.format() for v in verdicts]
        output.append(f"SUMMARY hit={hit} miss={miss} skip={skip} rate={rate:.2f}")
        if args.report is not None:
            args.report.write_text("\n".join(output) + "\n", encoding="utf-8")
    except OSError:
        logger.exception("page_check 讀寫檔案時失敗")
        print("ERROR io-failure during page_check")
        return EXIT_USAGE
    for line in output:
        print(line)
    if args.min_rate is not None and rate < args.min_rate:
        return EXIT_FAIL
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
