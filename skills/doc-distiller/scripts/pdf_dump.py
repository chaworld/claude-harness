"""逐頁抽取 PDF 文字，並可選擇把指定頁渲染成 PNG。

用法：``pdf_dump.py <pdf> <out_dir> [--png PAGES] [--zoom 1.5] [--log-dir DIR]``
"""

from __future__ import annotations

import argparse
import json
import sys
import unicodedata
from pathlib import Path

sys.dont_write_bytecode = True  # 避免在已安裝的 skill 目錄留下 __pycache__
sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I 模式不含腳本目錄

import pymupdf  # noqa: E402
from logger import get_logger, setup_logging  # noqa: E402

logger = get_logger(__name__)

EXIT_OK = 0
EXIT_USAGE = 2
MIN_PAGE_DIGITS = 3
SUSPECT_MIN_CHARS = 20
SUSPECT_BAD_RATIO = 0.30
DEFAULT_ZOOM = 1.5
OK_CONTROL_CHARS = {"\n", "\r", "\t"}
REPLACEMENT_CHAR = "�"


class DumpError(Exception):
    """抽取過程中的使用者可理解錯誤（對應 exit 2）。"""


def parse_page_spec(spec: str, page_count: int) -> list[int]:
    """解析 ``"3,5-7"`` 形式的頁碼規格（1 起算）。

    Args:
        spec: 頁碼規格字串。
        page_count: PDF 總頁數，用來檢查範圍。

    Returns:
        遞增排序且不重複的頁碼清單。

    Raises:
        DumpError: 格式錯誤或頁碼超出範圍。
    """
    pages: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            if "-" in part:
                start_text, end_text = part.split("-", 1)
                start, end = int(start_text), int(end_text)
            else:
                start = end = int(part)
        except ValueError as exc:
            raise DumpError(f"無法解析頁碼規格: {part!r}") from exc
        if start < 1 or end < start or end > page_count:
            raise DumpError(f"頁碼 {part} 超出 1..{page_count}")
        pages.update(range(start, end + 1))
    return sorted(pages)


def _is_bad_char(char: str) -> bool:
    """判斷單一字元是否為替換字元、私用區字元或不該出現的控制字元。

    Args:
        char: 單一字元。

    Returns:
        壞字元時為 True。
    """
    category = unicodedata.category(char)
    if char == REPLACEMENT_CHAR or category == "Co":
        return True
    return category == "Cc" and char not in OK_CONTROL_CHARS


def bad_char_ratio(text: str) -> float:
    """計算壞字元在「去掉頭尾空白後的文字」中所占的比例。

    壞字元指替換字元 U+FFFD、私用區字元，以及換行、CR、tab 以外的控制字元。
    分母是 ``text.strip()`` 後的總長度，中間的空白、換行與 tab 也算進分母，
    只是本身不算壞字元；例如兩個替換字元加上「 ab」共 5 個字元，比例是 2/5 = 0.4。

    Args:
        text: 單頁文字。

    Returns:
        0.0 到 1.0 的比例；去掉頭尾空白後是空字串時為 0.0。
    """
    stripped = text.strip()
    if not stripped:
        return 0.0
    return sum(1 for char in stripped if _is_bad_char(char)) / len(stripped)


def is_suspect(text: str) -> bool:
    """判斷單頁文字層是否可疑（過少或壞字元過多）。

    Args:
        text: 單頁文字。

    Returns:
        可疑時為 True，代表應改看圖。
    """
    return len(text.strip()) < SUSPECT_MIN_CHARS or bad_char_ratio(text) > SUSPECT_BAD_RATIO


def dump_pdf(
    pdf_path: Path, out_dir: Path, png_spec: str | None, zoom: float
) -> dict[str, object]:
    """抽出每頁文字、寫 summary.json，並依需求渲染 PNG。

    Args:
        pdf_path: 來源 PDF。
        out_dir: 輸出目錄。
        png_spec: 要渲染成 PNG 的頁碼規格，None 表示不渲染。
        zoom: PNG 縮放倍率。

    Returns:
        summary.json 的內容（dict）。

    Raises:
        DumpError: PDF 無法開啟、加密、沒有頁面，或頁碼規格錯誤。
    """
    try:
        doc = pymupdf.open(pdf_path)
    except (RuntimeError, OSError, ValueError) as exc:
        logger.exception("無法開啟 PDF: %s", pdf_path)
        raise DumpError(f"無法開啟 PDF: {pdf_path}") from exc
    with doc:
        if doc.needs_pass:
            raise DumpError(f"PDF 已加密: {pdf_path}")
        page_count = doc.page_count
        if page_count < 1:
            raise DumpError(f"PDF 沒有頁面: {pdf_path}")
        png_pages = parse_page_spec(png_spec, page_count) if png_spec else []
        digits = max(MIN_PAGE_DIGITS, len(str(page_count)))
        out_dir.mkdir(parents=True, exist_ok=True)
        chars: list[int] = []
        suspects: list[int] = []
        for index in range(page_count):
            number = index + 1
            page = doc[index]
            text = page.get_text("text")
            (out_dir / f"p{number:0{digits}d}.txt").write_text(text, encoding="utf-8")
            chars.append(len(text.strip()))
            if is_suspect(text):
                suspects.append(number)
            if number in png_pages:
                png_dir = out_dir / "png"
                png_dir.mkdir(exist_ok=True)
                pixmap = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom))
                pixmap.save(png_dir / f"p{number:0{digits}d}.png")
    summary = {
        "pdf": str(pdf_path.resolve()),
        "pages": page_count,
        "chars": chars,
        "suspect_pages": suspects,
    }
    (out_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return summary


def build_parser() -> argparse.ArgumentParser:
    """建立命令列解析器。

    Returns:
        設定好的 ArgumentParser。
    """
    parser = argparse.ArgumentParser(description="逐頁抽取 PDF 文字")
    parser.add_argument("pdf", type=Path)
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("--png", default=None, help='要渲染的頁碼，例如 "3,5-7"')
    parser.add_argument("--zoom", type=float, default=DEFAULT_ZOOM)
    parser.add_argument("--log-dir", type=Path, default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    """程式進入點。

    Args:
        argv: 命令列參數；None 時使用 sys.argv。

    Returns:
        exit code：0 成功、2 用法或 I/O 錯誤。
    """
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else EXIT_USAGE
    setup_logging(args.log_dir)
    if args.zoom <= 0:
        print("ERROR zoom must be positive")
        return EXIT_USAGE
    try:
        summary = dump_pdf(args.pdf, args.out_dir, args.png, args.zoom)
    except DumpError as exc:
        logger.error("%s", exc)
        print(f"ERROR {exc}")
        return EXIT_USAGE
    except OSError:
        logger.exception("寫入輸出時發生 I/O 錯誤")
        print("ERROR io-failure while writing output")
        return EXIT_USAGE
    print(f"OK pages={summary['pages']} suspect={len(summary['suspect_pages'])} out={args.out_dir}")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
