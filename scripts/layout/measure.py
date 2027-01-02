"""打開成品、量出每段文字的大小與位置,並存截圖。

網頁用 Playwright 開本機的 Chrome;簡報與 Word 先轉成 PDF,再和 PDF 一起用 pymupdf 讀。
"""
import asyncio
import contextlib
import io
import re
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pymupdf
from PIL import Image
from playwright.async_api import Browser, Page, async_playwright
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PageTimeout

from rules import CONTRAST_WARN, Sheet, Text

HERE = Path(__file__).resolve().parent
EXPORT_PPTX = Path.home() / '.claude/skills/paper-slides/scripts/export_pdf_png.ps1'
WIDTHS = (('電腦寬度', 1440, 900), ('手機寬度', 390, 844))
MAX_SHOT_HEIGHT = 12000
TILE_HEIGHT = 1400
MAX_TILES = 6
MAX_PAGES = 24
SLIDE_WIDTH = 960
OFFICE_TIMEOUT = 120
# 有些圖片與區塊捲到才載入,截圖前先整頁捲一遍再回到最上面
SCROLL = """async limit => {
  document.querySelectorAll('img[loading=lazy]').forEach(i => { i.loading = 'eager'; });
  const end = Math.min(document.documentElement.scrollHeight, limit);
  for (let y = 0; y < end; y += innerHeight) {
    scrollTo(0, y);
    await new Promise(r => setTimeout(r, 60));
  }
  scrollTo(0, 0);
  const waiting = [...document.images].filter(i => !i.complete)
    .map(i => new Promise(r => { i.onload = i.onerror = r; }));
  await Promise.race([Promise.all(waiting), new Promise(r => setTimeout(r, 4000))]);
}"""
Rgb = tuple[int, int, int]


@dataclass
class Measured:
    """一份成品量到的東西。

    Attributes:
        sheets: 各畫面的文字與數字。
        shots: 給看圖模型的截圖。
        styles: 網頁載入的本機 css 檔。
        note: 沒看完整時的說明。
    """

    sheets: list[Sheet] = field(default_factory=list)
    shots: list[Path] = field(default_factory=list)
    styles: list[Path] = field(default_factory=list)
    note: str = ''


def luminance(rgb: Rgb) -> float:
    """相對亮度(WCAG),0 是黑、1 是白。"""
    parts = [v / 255 for v in rgb]
    linear = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in parts]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(one: Rgb, two: Rgb) -> float:
    """兩個顏色的對比(1–21)。"""
    high, low = sorted((luminance(one), luminance(two)), reverse=True)
    return round((high + 0.05) / (low + 0.05), 2)


def look_of(image: Image.Image) -> tuple[Rgb, float]:
    """取畫面的底色(最多的顏色)與鮮豔顏色佔的比例。"""
    small = image.convert('RGB')
    small.thumbnail((400, 4000), Image.Resampling.NEAREST)
    pixels = small.width * small.height
    colors = small.quantize(32).convert('RGB').getcolors(pixels) or [(1, (255, 255, 255))]
    ground = max(colors)[1]
    counts = small.convert('HSV').getcolors(pixels) or []
    vivid = sum(n for n, (_, sat, value) in counts if sat > 110 and value > 40)
    return ground, vivid / pixels  # type: ignore[return-value]


def _behind(image: Image.Image, box: tuple[float, float, float, float]) -> 'Rgb | None':
    """文字框裡最多的顏色,當作底色。"""
    left, top = max(0, int(box[0])), max(0, int(box[1]))
    right, bottom = min(image.width, int(box[2]) + 1), min(image.height, int(box[3]) + 1)
    if right - left < 2 or bottom - top < 2:
        return None
    crop = image.crop((left, top, right, bottom))
    return max(crop.getcolors(crop.width * crop.height))[1]  # type: ignore[return-value]


def _confirm(text: dict, image: Image.Image) -> 'float | None':
    """對比偏低時,用截圖上的實際底色再算一次,取較高的。

    樣式表推出來的底色,在字疊在另外放的色塊或圖片上時會是錯的。
    """
    ratio = text['contrast']
    if ratio is None or ratio >= CONTRAST_WARN:
        return ratio
    behind = _behind(image, tuple(text['rects'][0]))
    return ratio if behind is None else max(ratio, contrast(tuple(text['ink']), behind))


def _tiles(image: Image.Image, folder: Path, name: str, limit: int) -> list[Path]:
    """把長截圖切段存檔;手機截圖四段併成一張。"""
    pieces = [image.crop((0, top, image.width, min(top + TILE_HEIGHT, image.height)))
              for top in range(0, image.height, TILE_HEIGHT)]
    if image.width < 600:
        groups = [pieces[i:i + 4] for i in range(0, len(pieces), 4)]
        pieces = []
        for group in groups:
            joined = Image.new('RGB', ((image.width + 20) * len(group), TILE_HEIGHT), 'gray')
            for index, piece in enumerate(group):
                joined.paste(piece, (index * (image.width + 20), 0))
            pieces.append(joined)
    paths = []
    for index, piece in enumerate(pieces[:limit], 1):
        path = folder / ('%s-%d.png' % (name, index))
        piece.save(path)
        paths.append(path)
    return paths


def wrap_svg(path: Path, folder: Path) -> Path:
    """把 SVG 包成網頁,才能用同一套量測;回傳網頁路徑。

    Args:
        path: SVG 檔。
        folder: 網頁要放的資料夾。

    Raises:
        ValueError: 檔案裡沒有 svg 元素。
    """
    text = path.read_text(encoding='utf-8-sig', errors='replace')
    head = re.search(r'<svg\b[^>]*>', text)
    if head is None:
        raise ValueError('檔案裡沒有 svg 元素')
    box = re.search(r'viewBox\s*=\s*["\'][\d.eE+-]+[\s,]+[\d.eE+-]+[\s,]+([\d.]+)', head.group())
    style = ''
    if box:  # 沒寫寬度時照 viewBox 的原始大小,不要被撐滿整個畫面
        own = re.search(r'\swidth\s*=\s*["\']\s*[\d.]+[^"\'%]*["\']', head.group())
        style = 'svg{max-width:100%%;height:auto;%s}' % ('' if own else 'width:%spx' % box.group(1))
    page = folder / 'svg.html'
    page.write_text('<!doctype html><meta charset="utf-8"><base href="%s/"><style>body{margin:0}%s'
                    '</style><body>%s' % (path.resolve().parent.as_uri(), style,
                                          text[head.start():]), encoding='utf-8')
    return page


def _watch(page: Page, broken: set[str], urls: set[str]) -> None:
    """把載不到的資源與頁面程式的錯誤記進 broken,載不到的完整網址記進 urls。"""
    def _failed(url: str) -> None:
        urls.add(url)
        if not urlsplit(url).path.endswith('/favicon.ico'):
            broken.add(_short(url))

    page.on('requestfailed', lambda request: _failed(request.url))
    page.on('response', lambda reply: _failed(reply.url) if reply.status >= 400 else None)
    page.on('pageerror', lambda error: broken.add('程式錯誤 ' + str(error)[:80]))


async def _measure_page(browser: Browser, url: str, folder: Path) -> Measured:
    """量一個網頁的電腦與手機寬度。"""
    result = Measured()
    broken: set[str] = set()
    failed: set[str] = set()
    notes: list[str] = []
    script = (HERE / 'page.js').read_text(encoding='utf-8')
    script = script[script.index('() =>'):]
    for name, width, height in WIDTHS:
        page = await browser.new_page(viewport={'width': width, 'height': height})
        _watch(page, broken, failed)
        try:
            try:
                await page.goto(url, wait_until='load', timeout=20000)
            except PageTimeout:
                notes.append('頁面 20 秒內沒有載入完')
            await page.evaluate(SCROLL, MAX_SHOT_HEIGHT)
            await page.wait_for_timeout(800)
            data = await page.evaluate(script)
            if width < 600 and (data['deck'] or not data['viewport']):
                break
            tall = data['height'] > MAX_SHOT_HEIGHT
            shot = await page.screenshot(full_page=True, animations='disabled', clip={
                'x': 0, 'y': 0, 'width': width, 'height': MAX_SHOT_HEIGHT} if tall else None)
        finally:
            await page.close()
        image = Image.open(io.BytesIO(shot)).convert('RGB')
        ground, vivid = look_of(image)
        if data['background']:
            ground = tuple(round(v) for v in data['background'][:3])
            if ground == (255, 255, 255):  # body 沒設底色,以畫面上最多的顏色為準
                ground = look_of(image)[0]
        # 直接開本機檔時,/ 開頭的圖要有伺服器才找得到,不算破圖
        lost = [_short(i['url']) for i in data['images'] if i['url'] in failed
                and not (i['root'] and url.startswith('file:'))]
        scale = SLIDE_WIDTH / data['slideWidth'] if data['deck'] and data['slideWidth'] else 1
        texts = [Text(text=t['text'], chars=t['chars'], size=round(t['size'] * scale, 1),
                      rects=t['rects'], weight=t['weight'],
                      contrast=_confirm(t, image), svg=t['svg'],
                      loose=t['floating'] or t['scroll'] or t['rotated'], cut=t['cut'],
                      ellipsis=t['ellipsis']) for t in data['texts']]
        result.sheets.append(Sheet(name=name, kind='slide' if data['deck'] else 'web', texts=texts,
                                   overflow=data['overflow'], wide=data['wide'],
                                   luminance=luminance(ground), vivid=vivid,
                                   broken=list(dict.fromkeys(lost)),
                                   blank=all(low == high for low, high in image.getextrema())))
        result.shots += _tiles(image, folder, 'desktop' if width > 600 else 'mobile',
                               MAX_TILES if width > 600 else 2)
        if tall or image.height > TILE_HEIGHT * MAX_TILES:
            notes.append('頁面很長,看圖只看了前 %d px' % (TILE_HEIGHT * MAX_TILES))
        for href in data['styles']:
            if href.startswith('file:'):
                result.styles.append(_from_uri(href))
    if broken:
        notes.append('有 %d 樣東西沒載入(%s),畫面可能不完整。要靠伺服器給資料的頁面,'
                     '請改用伺服器的網址檢查,加上 --covers 檔案' % (
                         len(broken), '、'.join(sorted(broken)[:3])))
    result.note = ';'.join(dict.fromkeys(notes))
    return result


def _short(url: str) -> str:
    """網址最後的檔名,給人看的。"""
    return (unquote(urlsplit(url).path).rsplit('/', 1)[-1] or url)[:60]


def _from_uri(href: str) -> Path:
    """file: 網址轉成本機路徑(Python 3.12 沒有 Path.from_uri)。"""
    return Path(unquote(urlsplit(href).path).lstrip('/'))


async def measure_pages(urls: list[tuple[str, Path]]) -> 'list[Measured | Exception]':
    """同一個瀏覽器同時量多個網頁。

    Args:
        urls: (網址, 截圖資料夾)。

    Returns:
        與輸入同序的結果;某一頁失敗時是該例外。
    """
    async with async_playwright() as play:
        browser = await play.chromium.launch(channel='chrome', headless=True)
        try:
            return await asyncio.gather(*[_measure_page(browser, url, folder)
                                          for url, folder in urls], return_exceptions=True)
        finally:
            with contextlib.suppress(PlaywrightError):  # 關不掉不影響已經量好的結果
                await browser.close()


def to_pdf(path: Path, folder: Path) -> Path:
    """簡報或 Word 轉成 PDF。

    Args:
        path: pptx 或 docx。
        folder: 暫存資料夾。

    Returns:
        PDF 路徑。

    Raises:
        RuntimeError: 轉檔失敗。
    """
    pdf = folder / 'converted.pdf'
    if path.suffix.lower() == '.pptx':
        args = [str(EXPORT_PPTX), '-Pptx', str(path), '-OutDir', str(folder),
                '-PdfPath', str(pdf), '-NoPng']
    else:
        args = [str(HERE / 'docx_to_pdf.ps1'), '-Docx', str(path), '-PdfPath', str(pdf)]
    done = subprocess.run(['pwsh', '-NoProfile', '-File', *args], capture_output=True,
                          timeout=OFFICE_TIMEOUT, check=False)
    if done.returncode != 0 or not pdf.is_file():
        detail = (done.stderr or done.stdout).decode('utf-8', errors='replace').strip()
        raise RuntimeError('轉成 PDF 失敗:' + detail[-300:])
    return pdf


def measure_pdf(path: Path, folder: Path) -> Measured:
    """量 PDF 的每一頁(最多 MAX_PAGES 頁)。"""
    result = Measured()
    pages: list[Image.Image] = []
    with pymupdf.open(path) as document:
        if len(document) > MAX_PAGES:
            result.note = '共 %d 頁,只檢查前 %d 頁' % (len(document), MAX_PAGES)
        for number, page in enumerate(document, 1):
            if number > MAX_PAGES:
                break
            area = page.rect
            slide = area.width > area.height
            scale = SLIDE_WIDTH / area.width if slide else 1.0
            zoom = 1000 / area.width
            raw = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
            image = Image.frombytes('RGB', (raw.width, raw.height), raw.samples)
            pages.append(image)
            ground, vivid = look_of(image)
            sheet = Sheet(name='第 %d 頁' % number, kind='slide' if slide else 'document',
                          luminance=luminance(ground) if slide else None, vivid=vivid)
            for block in page.get_text('dict')['blocks']:
                lines = block.get('lines', [])
                for line in lines:
                    for span in line['spans']:
                        words = span['text'].strip()
                        box = span['bbox']
                        if not words or span.get('alpha', 255) == 0:
                            continue
                        color = span['color']
                        ink = (color >> 16 & 255, color >> 8 & 255, color & 255)
                        behind = _behind(image, tuple(v * zoom for v in box))
                        ratio = contrast(ink, behind) if behind else None
                        sheet.texts.append(Text(
                            text=words[:40], chars=len(words), size=round(span['size'] * scale, 1),
                            rects=[list(box)], loose=abs(line['dir'][1]) > 0.01,
                            # 字本身蓋滿外框時,最多的顏色就是字色,量不出底色
                            contrast=None if ratio is not None and ratio < 1.15 else ratio))
                        if (box[0] < area.x0 - 3 or box[2] > area.x1 + 3
                                or box[1] < area.y0 - 8 or box[3] > area.y1 + 8):
                            sheet.outside.append(words[:20])
            result.sheets.append(sheet)
    result.shots = _contact(pages, folder)
    return result


def _contact(pages: list[Image.Image], folder: Path) -> list[Path]:
    """把頁面排成一張 2×2 的截圖,頁碼由左到右、由上到下。"""
    paths = []
    for start in range(0, len(pages), 4):
        group = pages[start:start + 4]
        width, height = max(p.width for p in group), max(p.height for p in group)
        rows = (len(group) + 1) // 2
        board = Image.new('RGB', (width * 2 + 20, (height + 20) * rows), 'gray')
        for index, page in enumerate(group):
            board.paste(page, ((index % 2) * (width + 20), (index // 2) * (height + 20)))
        path = folder / ('pages-%02d-%02d.png' % (start + 1, start + len(group)))
        board.save(path)
        paths.append(path)
    return paths


def measure_file(path: Path, folder: Path) -> Measured:
    """量簡報、Word 或 PDF。"""
    if path.suffix.lower() == '.pdf':
        return measure_pdf(path, folder)
    with tempfile.TemporaryDirectory(prefix='layout-') as work:
        return measure_pdf(to_pdf(path, Path(work)), folder)
