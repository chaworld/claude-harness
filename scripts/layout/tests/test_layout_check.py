"""版面檢查的測試:每條規則各一組好壞樣本、報告落檔、看圖失敗。

網頁樣本用本機 Chrome 真的開起來量(整個檔只開一次)。看圖的模型一律用假的。
"""
import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path

import pymupdf
import pytest
from PIL import Image

LAYOUT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(LAYOUT_DIR))
import layout_check  # noqa: E402
import measure  # noqa: E402
from rules import Sheet, Text, check, overlaps  # noqa: E402

GOOD = '<h1 style="font-size:34px">季度報告</h1><p>這一季的營收比上一季多了兩成,主要來自新客戶。</p>'
PAGES = {
    'good': GOOD,
    'overflow': GOOD + '<div id="wide" style="width:2000px">很寬的表格</div>',
    'overlap': GOOD + '<div style="position:relative;height:60px"><b style="position:absolute">'
                      '營收成長兩成</b><b style="position:absolute;left:8px">成本下降一成</b></div>',
    'cut': GOOD + '<div style="width:90px;overflow:hidden;white-space:nowrap">'
                  '這段文字很長所以會被切掉看不到後面</div>',
    'ellipsis': GOOD + '<div style="width:90px;overflow:hidden;white-space:nowrap;'
                       'text-overflow:ellipsis">這段文字很長所以會被截短</div>',
    'faint': GOOD + '<p style="color:#ccc">這行字的顏色太淡了</p>',
    'layered': GOOD + '<div style="position:relative;height:60px">'
                      '<i style="position:absolute;inset:0;'
                      'background:#123"></i><span style="position:relative;color:#fff">'
                      '白字放在另外畫的深色塊上</span></div>',
    'tiny': GOOD + '<p style="font-size:9px">這一整段說明文字都只有九個像素那麼小</p>',
    'dark': '<style>body{background:#1a1030;color:#fff}</style>' + GOOD,
    'collapsed': GOOD + '<div style="height:0;overflow:hidden"><p>收合起來的內容不是毛病</p></div>',
}


@pytest.fixture(scope='module')
def pages(tmp_path_factory: pytest.TempPathFactory) -> dict[str, tuple[list[str], list[str]]]:
    """量完全部網頁樣本,回傳各頁的(必改, 建議)。"""
    base = tmp_path_factory.mktemp('pages')
    jobs = []
    for name, body in PAGES.items():
        path = base / (name + '.html')
        path.write_text('<!doctype html><meta charset="utf-8"><meta name="viewport" '
                        'content="width=device-width"><style>body{font:18px sans-serif}</style>'
                        + body, encoding='utf-8')
        folder = base / name
        folder.mkdir()
        jobs.append((path.as_uri(), folder))
    results = asyncio.run(measure.measure_pages(jobs))
    for result in results:
        assert isinstance(result, measure.Measured), result
    return {name: check(result.sheets) for name, result in zip(PAGES, results)}


@pytest.mark.parametrize('name,words', [
    ('overflow', '要左右滑'), ('overlap', '文字疊在一起'), ('cut', '文字被切掉'),
    ('faint', '字和底色太接近'), ('tiny', '字太小')])
def test_bad_pages_have_must(pages: dict, name: str, words: str) -> None:
    must = pages[name][0]
    assert len(must) == 1 and words in must[0]


@pytest.mark.parametrize('name', ['good', 'layered', 'collapsed', 'ellipsis', 'dark'])
def test_fine_pages_have_no_must(pages: dict, name: str) -> None:
    assert pages[name][0] == []


def test_suggestions(pages: dict) -> None:
    assert pages['good'][1] == []
    assert '截短' in pages['ellipsis'][1][0]
    assert '深色底' in pages['dark'][1][0]


def _sheet(sizes: list[int], kind: str = 'web') -> Sheet:
    """每種字級一段文字。"""
    texts = [Text(text='第%d段文字' % i, chars=20, size=s, rects=[[0, i * 100, 90, i * 100 + 20]])
             for i, s in enumerate(sizes)]
    return Sheet(name='電腦寬度', kind=kind, texts=texts)


def test_too_many_sizes_only_blocks_web() -> None:
    sizes = list(range(16, 28))
    assert '字忽大忽小' in check([_sheet(sizes)])[0][0]
    assert check([_sheet(sizes, 'slide')])[0] == []


def test_squeezed_punctuation_is_not_overlap() -> None:
    sheet = _sheet([18])
    sheet.texts = [Text(text='F1', chars=2, size=10, rects=[[331, 280, 346, 291]]),
                   Text(text='（', chars=1, size=10, rects=[[342, 281, 352, 291]])]
    assert overlaps(sheet.texts) == []
    sheet.texts[1].text = '字'
    sheet.texts[1].rects = [[333, 281, 343, 291]]
    assert len(overlaps(sheet.texts)) == 1


def test_html_deck_sizes_match_its_pdf(tmp_path: Path) -> None:
    slide = '<div class="slide" style="width:1280px;height:720px;font-size:%dpx">投影片的內文</div>'
    page = tmp_path / 'deck.html'
    page.write_text('<meta charset="utf-8">' + slide % 16 * 3, encoding='utf-8')
    result = asyncio.run(measure.measure_pages([(page.as_uri(), tmp_path)]))[0]
    assert isinstance(result, measure.Measured), result
    sheet = result.sheets[0]
    assert sheet.kind == 'slide' and sheet.texts[0].size == 12


def test_page_numbers_may_be_faint() -> None:
    sheet = _sheet([18])
    sheet.texts.append(
        Text(text='02 / 12', chars=7, size=18, rects=[[0, 500, 50, 520]], contrast=2))
    assert check([sheet])[0] == []


def test_empty_page_is_reported() -> None:
    assert '沒有任何看得到的文字' in check([Sheet(name='電腦寬度', kind='web', blank=True)])[0][0]
    must, suggest = check([Sheet(name='第 1 頁', kind='document')])
    assert not must and '沒有任何看得到的文字' in suggest[0]


def test_pdf_sizes_are_scaled_to_slide_width(tmp_path: Path) -> None:
    path = tmp_path / 'deck.pdf'
    with pymupdf.open() as document:
        page = document.new_page(width=1920, height=1080)
        page.insert_text((100, 200), 'Body text at eighteen points looks like nine', fontsize=18)
        page.insert_text((1850, 600), 'Runs off the page edge', fontsize=40)
        document.save(path)
    result = measure.measure_pdf(path, tmp_path)
    assert result.sheets[0].kind == 'slide' and result.sheets[0].texts[0].size == 9
    must = ' '.join(check(result.sheets)[0])
    assert '字太小' in must and '超出頁面' in must
    assert result.shots and result.shots[0].is_file()


@pytest.fixture
def state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """報告資料夾指到暫存目錄。"""
    folder = tmp_path / 'state'
    folder.mkdir()
    monkeypatch.setattr(layout_check, 'STATE', folder)
    return folder


def _report_of(state: Path, path: Path) -> dict:
    """讀某個檔的報告。"""
    return json.loads((state / (layout_check.digest(path) + '.json')).read_text(encoding='utf-8'))


def test_covers_merges_every_target(state: Path, tmp_path: Path) -> None:
    css, page = tmp_path / 'a.css', tmp_path / 'a.html'
    css.write_text('a{}', encoding='utf-8')
    page.write_text('<p>', encoding='utf-8')
    layout_check.save_reports([
        layout_check.Report('http://localhost/1', must=['破版'], look='ok'),
        layout_check.Report(str(page), look='ok')], [css], time.time() + 9)
    assert _report_of(state, css)['must'] == ['破版']
    assert _report_of(state, page)['must'] == []


def test_one_failed_look_is_not_hidden_by_others(state: Path, tmp_path: Path) -> None:
    css = tmp_path / 'a.css'
    css.write_text('a{}', encoding='utf-8')
    reports = [layout_check.Report('http://x/1', look='ok'),
               layout_check.Report('http://x/2', look='skipped')]
    layout_check.save_reports(reports, [css], time.time() + 9)
    assert _report_of(state, css)['look'] == 'skipped'


@pytest.mark.parametrize('answer,look,must,suggest', [
    ('好的 {"findings":[{"level":"must","where":"第 2 頁","what":"整頁藍底","fix":"改白底"},'
     '{"level":"suggest","where":"頁尾","what":"字淡","fix":"加深"}]}', 'ok', 1, 1),
    ('{"findings":[]}', 'ok', 0, 0), ('我看不懂', 'error', 0, 0), (None, 'error', 0, 0)])
def test_look_results(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, answer: 'str | None',
                      look: str, must: int, suggest: int) -> None:
    monkeypatch.setattr(layout_check, 'call_claude', lambda *a, **k: answer)
    report = layout_check.Report('x.html')
    layout_check.look(report, [tmp_path / '1.png'])
    assert (report.look, len(report.must), len(report.suggest)) == (look, must, suggest)


def test_look_timeout_keeps_measurements(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def slow(*_: object, **__: object) -> str:
        raise subprocess.TimeoutExpired('claude', 1)
    monkeypatch.setattr(layout_check, 'call_claude', slow)
    report = layout_check.Report('x.html', must=['破版'])
    layout_check.look(report, [tmp_path / '1.png'])
    assert report.look == 'error' and report.must == ['破版']


def test_failures_are_recorded_not_raised(state: Path, tmp_path: Path,
                                          monkeypatch: pytest.MonkeyPatch) -> None:
    async def broken(_: object) -> list:
        raise OSError('Chrome 開不起來')
    monkeypatch.setattr(layout_check, 'measure_pages', broken)
    page, broken_pdf = tmp_path / 'a.html', tmp_path / 'b.pdf'
    page.write_text('<p>', encoding='utf-8')
    broken_pdf.write_bytes(b'not a pdf')
    assert layout_check.main([str(page), str(broken_pdf)]) == 2
    assert 'Chrome' in _report_of(state, page)['error']
    assert _report_of(state, broken_pdf)['error']


def test_file_changed_while_checking_is_not_recorded(state: Path, tmp_path: Path) -> None:
    page = tmp_path / 'a.html'
    page.write_text('<p>新內容', encoding='utf-8')
    report = layout_check.Report(str(page), look='ok')
    assert layout_check.save_reports([report], [], time.time() - 60) == [page.resolve()]
    assert list(state.glob('*.json')) == []


def test_clock_precision_is_not_a_change(state: Path, tmp_path: Path) -> None:
    page = tmp_path / 'a.html'
    page.write_text('<p>', encoding='utf-8')
    report = layout_check.Report(str(page), look='ok')
    assert layout_check.save_reports([report], [], page.stat().st_mtime - 0.01) == []


def test_clean_old_survives_vanished_files(state: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ghost = state / 'gone.json'
    monkeypatch.setattr(Path, 'glob', lambda self, _: iter([ghost]))
    layout_check.clean_old()


def test_unreachable_url_does_not_count_for_its_sources(state: Path, tmp_path: Path) -> None:
    css = tmp_path / 'a.css'
    css.write_text('a{}', encoding='utf-8')
    dead = layout_check.Report('http://127.0.0.1:1/', error='打不開')
    layout_check.save_reports([dead], [css], time.time() + 9)
    assert list(state.glob('*.json')) == []
    layout_check.save_reports([dead, layout_check.Report('http://x/', must=['破版'], look='ok')],
                              [css], time.time() + 9)
    assert _report_of(state, css)['must'] == ['破版'] and not _report_of(state, css)['error']


def test_locked_file_is_reported_not_raised(state: Path, tmp_path: Path,
                                            monkeypatch: pytest.MonkeyPatch) -> None:
    def locked(_: Path) -> str:
        raise PermissionError('被占用')
    monkeypatch.setattr(layout_check, 'digest', locked)
    page = tmp_path / 'a.xyz'
    page.write_text('x', encoding='utf-8')
    assert layout_check.main([str(page)]) == 2
    assert list(state.glob('*.json')) == []


def test_lazy_images_are_loaded_before_the_shot(tmp_path: Path) -> None:
    Image.new('RGB', (600, 600), (200, 0, 0)).save(tmp_path / 'red.png')
    page = tmp_path / 'lazy.html'
    page.write_text('<meta name="viewport" content="width=device-width"><body style="margin:0">'
                    '<div style="height:6000px">上面</div><img src="red.png" loading="lazy">',
                    encoding='utf-8')
    [result] = asyncio.run(measure.measure_pages([(page.as_uri(), tmp_path)]))
    last = sorted(tmp_path.glob('desktop-*.png'))[-1]
    colors = Image.open(last).convert('RGB').getcolors(1 << 24)
    assert (200, 0, 0) in {color for _, color in colors}
    assert '沒載入' not in result.note


def test_missing_data_is_noted(tmp_path: Path) -> None:
    page = tmp_path / 'needs_server.html'
    page.write_text('<p>內容</p><img src="gone.png"><script>nothing()</script>', encoding='utf-8')
    [result] = asyncio.run(measure.measure_pages([(page.as_uri(), tmp_path)]))
    assert '有 2 樣東西沒載入' in result.note and 'gone.png' in result.note


SVG = ('<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 300">'
       '<rect width="800" height="300" fill="#eee"/>%s</svg>')


@pytest.mark.parametrize('inner,words', [
    ('<text x="20" y="60" font-size="24">看得清楚的標題</text>', ''),
    ('<text x="20" y="60" font-size="6">看不清楚的小字</text>', '字太小'),
    ('<circle cx="50" cy="50" r="30"/>', '')])
def test_svg_files_are_measured(state: Path, tmp_path: Path, inner: str, words: str) -> None:
    path = tmp_path / '圖 1.svg'
    path.write_text(SVG % inner, encoding='utf-8')
    [report] = layout_check.run([str(path)], with_look=False)
    assert report.error == '' and words in ''.join(report.must)
    assert bool(report.must) is bool(words)


def test_broken_image_blocks_unless_it_needs_a_server(state: Path, tmp_path: Path) -> None:
    page = tmp_path / 'a.html'
    page.write_text('<p>內容</p><img src="gone.png" alt="圖"><img src="/static/logo.png" alt="標">',
                    encoding='utf-8')
    [report] = layout_check.run([str(page)], with_look=False)
    assert len(report.must) == 1 and 'gone.png' in report.must[0]
    assert 'logo.png' not in report.must[0] and 'logo.png' in report.note


@pytest.mark.parametrize('head,size', [
    ('width="210mm" viewBox="0 0 210 100"', 4.5), ('width="460.8pt" viewBox="0 0 460.8 200"', 8),
    ('width="8in" viewBox="0 0 8 4"', 0.18)])
def test_svg_units_are_kept(state: Path, tmp_path: Path, head: str, size: float) -> None:
    path = tmp_path / 'a.svg'
    path.write_text('<svg xmlns="http://www.w3.org/2000/svg" %s><text x="1" y="50%%" '
                    'font-size="%s">標題</text></svg>' % (head, size), encoding='utf-8')
    [report] = layout_check.run([str(path)], with_look=False)
    assert report.error == '' and report.must == []
