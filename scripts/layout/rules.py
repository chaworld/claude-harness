"""版面量測規則:把量到的文字與畫面數字變成「必改」與「建議」。

門檻用使用者嫌過的版本與後來接受的版本校準,紀錄在
docs\\designs\\2026-12-24-版面與指示檢查.md 的「實測結果」。
"""
import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field

OVERFLOW_PX = 4            # 頁面比視窗寬多少才算要左右滑
OVERLAP_SHARE = 0.3        # 兩段文字重疊,佔較小那段的比例
ADJACENT_SHARE = 0.7       # 左右重疊少於字高的這個比例,算相鄰不算重疊
CONTRAST_MUST = 3.0
CONTRAST_WARN = 4.5
TINY_SHARE = 0.02          # 太小的字佔全部字數的比例
SMALL_SHARE = 0.3
SIZES_MUST = 10            # 字級種類,超過就必改
SIZES_WARN = 8
DARK_LUMINANCE = 0.2
VIVID_SHARE = 0.12         # 鮮豔顏色佔畫面的比例
MAX_EXAMPLES = 3


@dataclass
class Text:
    """一段文字。

    Attributes:
        text: 內容開頭。
        chars: 字數。
        size: 字級(網頁是 px,投影片是換算成 960pt 寬的 pt,直式文件是 pt)。
        rects: 每一行的外框 (左, 上, 右, 下)。
        weight: 字重。
        contrast: 與底色的對比;算不出來是 None。
        svg: 是否在 SVG 圖裡。
        loose: 固定、可捲動或旋轉的文字,不參加重疊判斷。
        cut: 是否被裁掉一部分。
        ellipsis: 裁掉時是否有「…」。
    """

    text: str
    chars: int
    size: float
    rects: list[list[float]]
    weight: int = 400
    contrast: 'float | None' = None
    svg: bool = False
    loose: bool = False
    cut: bool = False
    ellipsis: bool = False


@dataclass
class Sheet:
    """一次量測的畫面(網頁的一種寬度,或文件的一頁)。

    Attributes:
        name: 給人看的位置,例如「電腦寬度」「第 3 頁」。
        kind: web、slide 或 document。
        texts: 畫面上的文字。
        overflow: 頁面超出視窗的寬度。
        wide: 超出的元素。
        outside: 超出紙張範圍的文字。
        luminance: 底色亮度(0–1);不適用時是 None。
        vivid: 鮮豔顏色佔畫面的比例。
        broken: 沒有顯示出來的圖片。
        blank: 整個畫面只有一種顏色。
    """

    name: str
    kind: str
    texts: list[Text] = field(default_factory=list)
    overflow: float = 0
    wide: list[str] = field(default_factory=list)
    outside: list[str] = field(default_factory=list)
    luminance: 'float | None' = None
    vivid: float = 0
    broken: list[str] = field(default_factory=list)
    blank: bool = False


@dataclass
class Problem:
    """一個畫面上的一種毛病:是否必改、名稱、例子、幾處。"""

    must: bool
    title: str
    detail: str
    count: int = 1


def tiny_limit(kind: str, svg: bool) -> float:
    """低於多少算太小。"""
    if kind == 'document':
        return 8
    if kind == 'slide':
        return 9.5
    if svg:
        return 10
    return 12


def small_limit(kind: str) -> float:
    """低於多少算偏小;直式文件不看。"""
    return {'web': 16, 'slide': 16}.get(kind, 0)


def _examples(texts: list[Text]) -> str:
    """舉幾段文字當例子。"""
    picked = list(dict.fromkeys(t.text[:20] for t in texts))[:MAX_EXAMPLES]
    return '、'.join('「%s」' % p for p in picked)


def _glyph(rect: list[float]) -> tuple[float, float, float, float]:
    """外框上下各縮兩成,接近字真正佔的範圍。"""
    left, top, right, bottom = rect
    trim = (bottom - top) * 0.2
    return left, top + trim, right, bottom - trim


def overlaps(texts: list[Text]) -> list[tuple[Text, Text]]:
    """找出互相蓋到的文字(同一段自己的各行不算)。

    Args:
        texts: 同一個畫面的文字。

    Returns:
        蓋到的配對。
    """
    boxes = sorted(((_glyph(r), t) for t in texts if not t.loose for r in t.rects),
                   key=lambda item: item[0][1])
    found: dict[tuple[int, int], tuple[Text, Text]] = {}
    active: list[tuple[tuple[float, float, float, float], Text]] = []
    for box, text in boxes:
        active = [a for a in active if a[0][3] > box[1]]
        for other_box, other in active:
            if other is text or other.text == text.text \
                    or not all(re.search(r'\w', t.text) for t in (other, text)):
                continue
            width = min(box[2], other_box[2]) - max(box[0], other_box[0])
            height = min(box[3], other_box[3]) - max(box[1], other_box[1])
            # 相鄰的字常因標點擠壓而互相探進一點點,要蓋到將近一個字寬才算
            line = min(b[3] - b[1] for b in (box, other_box))
            if height <= 0 or width < ADJACENT_SHARE * line:
                continue
            smaller = min((b[2] - b[0]) * (b[3] - b[1]) for b in (box, other_box))
            if smaller > 0 and width * height > OVERLAP_SHARE * smaller:
                found.setdefault((id(other), id(text)), (other, text))
        active.append((box, text))
    return list(found.values())


def _is_mark(text: Text) -> bool:
    """頁碼、編號、打勾這類小記號:顏色淡是正常的,不列入對比檢查。"""
    return not re.search(r'[^\W\d_]{2}', text.text)


def _problems(sheet: Sheet) -> Iterator[Problem]:
    """逐畫面的規則:破版、重疊、裁切、對比。"""
    if sheet.overflow > OVERFLOW_PX:
        where = '、'.join(sheet.wide) or '找不到是哪個元素'
        yield Problem(True, '頁面比畫面寬,要左右滑', '寬了 %d px,超出的是 %s' % (sheet.overflow, where))
    if sheet.broken:
        yield Problem(True, '圖片沒有顯示出來', '、'.join(sheet.broken[:3]), len(sheet.broken))
    if sheet.outside:
        yield Problem(True, '文字超出頁面範圍', '「%s」' % sheet.outside[0], len(sheet.outside))
    pairs = overlaps(sheet.texts)
    if pairs:
        shown = '「%s」和「%s」' % (pairs[0][0].text[:16], pairs[0][1].text[:16])
        yield Problem(True, '文字疊在一起', shown, len(pairs))
    cut = [t for t in sheet.texts if t.cut and not t.ellipsis]
    if cut:
        yield Problem(True, '文字被切掉', _examples(cut), len(cut))
    shortened = [t for t in sheet.texts if t.cut and t.ellipsis]
    if shortened:
        yield Problem(False, '文字用「…」截短', _examples(shortened), len(shortened))
    rated = [t for t in sheet.texts if t.contrast is not None and not _is_mark(t)]
    faint = [t for t in rated if (t.contrast or 0) < CONTRAST_MUST]
    if faint:
        yield Problem(True, '字和底色太接近,看不清楚(對比不到 3)', _examples(faint), len(faint))
    weak = [t for t in rated if CONTRAST_MUST <= (t.contrast or 0) < CONTRAST_WARN]
    if weak:
        yield Problem(False, '字的顏色偏淡(對比不到 4.5)', _examples(weak), len(weak))


def check_sheets(sheets: list[Sheet]) -> tuple[list[str], list[str]]:
    """跑逐畫面的規則,同一種問題併成一行。

    Returns:
        (必改, 建議)。
    """
    grouped: dict[tuple[bool, str], list[tuple[str, Problem]]] = {}
    for sheet in sheets:
        for problem in _problems(sheet):
            grouped.setdefault((problem.must, problem.title), []).append((sheet.name, problem))
    result: tuple[list[str], list[str]] = ([], [])
    for (must, title), items in grouped.items():
        total = sum(p.count for _, p in items)
        spots = ';'.join('%s:%s' % (name, p.detail) for name, p in items[:MAX_EXAMPLES])
        more = ';另外 %s 也有' % '、'.join(n for n, _ in items[MAX_EXAMPLES:MAX_EXAMPLES + 8]) \
            if len(items) > MAX_EXAMPLES else ''
        result[0 if must else 1].append('%s,共 %d 處。%s%s' % (title, total, spots, more))
    return result


def check_whole(sheets: list[Sheet]) -> tuple[list[str], list[str]]:
    """整份成品的規則:字級、字重、底色、色塊。同一個網頁的多種寬度只看第一種。

    Returns:
        (必改, 建議)。
    """
    must: list[str] = []
    warn: list[str] = []
    if not sheets:
        return must, warn
    kind = sheets[0].kind
    unit = 'px' if kind == 'web' else 'pt'
    texts = sheets[0].texts if kind == 'web' else [t for s in sheets for t in s.texts]
    total = sum(t.chars for t in texts)
    if total == 0:  # 純圖形的 SVG、掃描的 PDF 本來就沒有文字,全空白才擋
        (must if sheets[0].blank else warn).append('沒有任何看得到的文字,可能是資料沒有載入')
        return must, warn
    tiny = [t for t in texts if t.size < tiny_limit(kind, t.svg)]
    share = sum(t.chars for t in tiny) / total
    if share > TINY_SHARE:
        must.append('字太小:%d%% 的字小於 %d%s,例如 %s' % (
            round(share * 100), tiny_limit(kind, False), unit, _examples(tiny)))
    small = [t for t in texts if t.size < small_limit(kind) - 0.5]
    share = sum(t.chars for t in small) / total
    if share > SMALL_SHARE:
        warn.append('字偏小:%d%% 的字小於 %d%s' % (round(share * 100), small_limit(kind), unit))
    sizes = Counter[int]()
    for text in texts:
        if not text.svg:
            sizes[round(text.size)] += text.chars
    listed = '、'.join(str(s) for s in sorted(sizes))
    # 簡報每頁各自排版,被接受的那幾份也有 13 到 24 種,這個數字分不出好壞,只看網頁
    if len(sizes) > SIZES_WARN and kind == 'web':
        target = must if len(sizes) > SIZES_MUST else warn
        target.append('字忽大忽小:用了 %d 種大小(%s%s),整理成 4 到 6 種' % (len(sizes), listed, unit))
    thin = sum(t.chars for t in texts if t.weight < 400)
    if thin:
        warn.append('有 %d 個字用了很細的字重,改成 400 以上' % thin)
    dark = [s.name for s in sheets if s.luminance is not None and s.luminance < DARK_LUMINANCE]
    if dark:
        warn.append('深色底:%s。給人閱讀的頁面預設用白底或淺灰底' % '、'.join(dark[:6]))
    vivid = [s for s in sheets if s.vivid > VIVID_SHARE]
    if vivid:
        warn.append('大片鮮豔顏色:%s' % '、'.join(
            '%s佔 %d%%' % (s.name, round(s.vivid * 100)) for s in vivid[:6]))
    return must, warn


def check(sheets: list[Sheet]) -> tuple[list[str], list[str]]:
    """跑全部規則。

    Args:
        sheets: 量到的畫面。

    Returns:
        (必改, 建議),整份的在前、逐畫面的在後。
    """
    whole, each = check_whole(sheets), check_sheets(sheets)
    return whole[0] + each[0], whole[1] + each[1]
