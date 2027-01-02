"""pdf_dump.py 的測試：CLI 黑箱測試，加上直接匯入模組檢查可疑頁的判定函式。

涵蓋範圍：逐頁文字檔的命名與 UTF-8 內容、summary.json 欄位與可疑頁、--png 指定頁
渲染與 --zoom 對圖檔大小的影響、1000 頁時改用 4 位數檔名、非 PDF／檔案不存在／
頁碼超出範圍時 exit 2、CLI 的 log 檔，以及 is_suspect、bad_char_ratio 的邊界值。
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

import pytest

from conftest import CliResult


PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _dump(
    run_cli: Callable[..., CliResult],
    make_pdf: Callable[..., Path],
    tmp_path: Path,
    *extra: str,
) -> tuple[Path, Path, CliResult]:
    """產生預設的 4 頁測試 PDF（第 4 頁空白），再對它執行 pdf_dump。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        make_pdf: conftest 提供的 PDF 產生函式。
        tmp_path: pytest 提供的暫存目錄；PDF 寫到 in.pdf，輸出目錄是 out。
        *extra: 接在 pdf 與 out_dir 後面的 pdf_dump 參數，例如 ``--png 2``。

    Returns:
        ``(PDF 路徑, 輸出目錄, CLI 執行結果)``。
    """
    pdf = make_pdf(tmp_path / "in.pdf")
    out = tmp_path / "out"
    result = run_cli("pdf_dump", str(pdf), str(out), *extra)
    return pdf, out, result


def test_page_files_and_console_line(
    run_cli: Callable[..., CliResult],
    make_pdf: Callable[..., Path],
    tmp_path: Path,
) -> None:
    """4 頁 PDF 抽取成功時，stdout 只有一行 OK 摘要，並產生 p001.txt 到 p004.txt。

    摘要行是 ``OK pages=4 suspect=1 out=<輸出目錄>``，其中可疑頁是空白的第 4 頁。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        make_pdf: conftest 提供的 PDF 產生函式。
        tmp_path: pytest 提供的暫存目錄。
    """
    _, out, result = _dump(run_cli, make_pdf, tmp_path)
    assert result.code == 0
    assert result.lines == [f"OK pages=4 suspect=1 out={out}"]
    names = sorted(p.name for p in out.glob("p*.txt"))
    assert names == ["p001.txt", "p002.txt", "p003.txt", "p004.txt"]


def test_text_is_utf8_and_matches_page(
    run_cli: Callable[..., CliResult],
    make_pdf: Callable[..., Path],
    tmp_path: Path,
) -> None:
    """每頁文字檔以 UTF-8 寫出且內容對得上該頁：第 1、2 頁有原本的英文句子，第 4 頁為空。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        make_pdf: conftest 提供的 PDF 產生函式。
        tmp_path: pytest 提供的暫存目錄。
    """
    _, out, _ = _dump(run_cli, make_pdf, tmp_path)
    text = (out / "p001.txt").read_bytes().decode("utf-8")
    assert "Router forwards packets" in text
    assert "Transport protocol" in (out / "p002.txt").read_text(encoding="utf-8")
    assert (out / "p004.txt").read_text(encoding="utf-8").strip() == ""


def test_summary_json_fields_and_suspect_blank_page(
    run_cli: Callable[..., CliResult],
    make_pdf: Callable[..., Path],
    tmp_path: Path,
) -> None:
    """summary.json 只有 chars、pages、pdf、suspect_pages 四個欄位，且數值正確。

    pages 為 4；pdf 是來源檔的絕對路徑；chars 有 4 筆，第 1 頁超過 20 字、空白的
    第 4 頁為 0；suspect_pages 只列出第 4 頁。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        make_pdf: conftest 提供的 PDF 產生函式。
        tmp_path: pytest 提供的暫存目錄。
    """
    pdf, out, _ = _dump(run_cli, make_pdf, tmp_path)
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert sorted(summary) == ["chars", "pages", "pdf", "suspect_pages"]
    assert summary["pages"] == 4
    assert summary["pdf"] == str(pdf.resolve())
    assert len(summary["chars"]) == 4
    assert summary["chars"][0] > 20 and summary["chars"][3] == 0
    assert summary["suspect_pages"] == [4]


def test_png_pages_rendered(
    run_cli: Callable[..., CliResult],
    make_pdf: Callable[..., Path],
    tmp_path: Path,
) -> None:
    """``--png 2,3-4`` 只把第 2、3、4 頁渲染成 out/png 下的 PNG，檔案開頭是 PNG 簽章。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        make_pdf: conftest 提供的 PDF 產生函式。
        tmp_path: pytest 提供的暫存目錄。
    """
    _, out, result = _dump(run_cli, make_pdf, tmp_path, "--png", "2,3-4")
    assert result.code == 0
    pngs = sorted(p.name for p in (out / "png").iterdir())
    assert pngs == ["p002.png", "p003.png", "p004.png"]
    assert (out / "png" / "p002.png").read_bytes().startswith(PNG_SIGNATURE)


def test_no_png_dir_without_option(
    run_cli: Callable[..., CliResult],
    make_pdf: Callable[..., Path],
    tmp_path: Path,
) -> None:
    """沒有指定 --png 時，輸出目錄下不會建立 png 子目錄。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        make_pdf: conftest 提供的 PDF 產生函式。
        tmp_path: pytest 提供的暫存目錄。
    """
    _, out, _ = _dump(run_cli, make_pdf, tmp_path)
    assert not (out / "png").exists()


def test_zoom_changes_png_size(
    run_cli: Callable[..., CliResult],
    make_pdf: Callable[..., Path],
    tmp_path: Path,
) -> None:
    """同一頁分別用 --zoom 1 與 --zoom 3 渲染，放大 3 倍的 PNG 檔案比較大。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        make_pdf: conftest 提供的 PDF 產生函式。
        tmp_path: pytest 提供的暫存目錄，分別輸出到 small 與 large。
    """
    pdf = make_pdf(tmp_path / "in.pdf")
    small, large = tmp_path / "small", tmp_path / "large"
    assert run_cli("pdf_dump", str(pdf), str(small), "--png", "1", "--zoom", "1").code == 0
    assert run_cli("pdf_dump", str(pdf), str(large), "--png", "1", "--zoom", "3").code == 0
    assert (large / "png" / "p001.png").stat().st_size > (small / "png" / "p001.png").stat().st_size


def test_four_digit_names_for_1000_pages(
    run_cli: Callable[..., CliResult],
    make_pdf: Callable[..., Path],
    tmp_path: Path,
) -> None:
    """1000 頁的 PDF 改用 4 位數檔名（p0001.txt 到 p1000.txt），不再產生 p001.txt。

    每頁都是空白，所以 1000 頁全被列為可疑頁，stdout 是
    ``OK pages=1000 suspect=1000 out=<輸出目錄>``。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        make_pdf: conftest 提供的 PDF 產生函式。
        tmp_path: pytest 提供的暫存目錄。
    """
    pdf = make_pdf(tmp_path / "big.pdf", [""] * 1000)
    out = tmp_path / "out"
    result = run_cli("pdf_dump", str(pdf), str(out))
    assert result.code == 0
    assert (out / "p0001.txt").is_file() and (out / "p1000.txt").is_file()
    assert not (out / "p001.txt").exists()
    assert result.lines == [f"OK pages=1000 suspect=1000 out={out}"]


def test_not_a_pdf_exits_2(run_cli: Callable[..., CliResult], tmp_path: Path) -> None:
    """副檔名是 .pdf、內容卻是純文字時，pdf_dump 以 exit 2 結束，第一行輸出以 ERROR 開頭。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        tmp_path: pytest 提供的暫存目錄，存放假的 fake.pdf。
    """
    fake = tmp_path / "fake.pdf"
    fake.write_text("this is not a pdf", encoding="utf-8")
    result = run_cli("pdf_dump", str(fake), str(tmp_path / "out"))
    assert result.code == 2
    assert result.lines[0].startswith("ERROR ")


def test_missing_file_exits_2(run_cli: Callable[..., CliResult], tmp_path: Path) -> None:
    """輸入的 PDF 檔不存在時，pdf_dump 以 exit 2 結束。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        tmp_path: pytest 提供的暫存目錄，用來組出不存在的 none.pdf。
    """
    result = run_cli("pdf_dump", str(tmp_path / "none.pdf"), str(tmp_path / "out"))
    assert result.code == 2


def test_png_page_out_of_range_exits_2(
    run_cli: Callable[..., CliResult],
    make_pdf: Callable[..., Path],
    tmp_path: Path,
) -> None:
    """--png 指定第 9 頁、但 PDF 只有 4 頁時 exit 2，並輸出 ``ERROR 頁碼 9 超出 1..4``。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        make_pdf: conftest 提供的 PDF 產生函式。
        tmp_path: pytest 提供的暫存目錄。
    """
    _, _, result = _dump(run_cli, make_pdf, tmp_path, "--png", "9")
    assert result.code == 2
    assert result.lines[0] == "ERROR 頁碼 9 超出 1..4"


def test_log_file_written_to_log_dir(
    run_cli: Callable[..., CliResult],
    make_pdf: Callable[..., Path],
    tmp_path: Path,
) -> None:
    """CLI 會把自己的 log 寫進 --log-dir 指定目錄下的 doc-distiller.log。

    run_cli 自動把 --log-dir 指到 ``<tmp_path>/_applogs``，所以檢查該處的 log 檔。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        make_pdf: conftest 提供的 PDF 產生函式。
        tmp_path: pytest 提供的暫存目錄。
    """
    _dump(run_cli, make_pdf, tmp_path)
    assert (tmp_path / "_applogs" / "doc-distiller.log").is_file()


def _import_pdf_dump(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """把 scripts 目錄暫時加到 sys.path 最前面，再匯入 pdf_dump 模組。

    pytest 以 -I 執行時 sys.path 不含 scripts 目錄，所以要靠 monkeypatch 加入；
    測試結束後 monkeypatch 會自動還原 sys.path。

    Args:
        monkeypatch: pytest 提供的 monkeypatch，用來暫時修改 sys.path。

    Returns:
        匯入後的 pdf_dump 模組。
    """
    scripts_dir = Path(__file__).resolve().parent.parent / "scripts"
    monkeypatch.syspath_prepend(str(scripts_dir))
    import pdf_dump

    return pdf_dump


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("\ufffd" * 7 + "a" * 13, True),
        ("\ue000" * 7 + "a" * 13, True),
        ("\x01" * 7 + "a" * 13, True),
        ("\ufffd" * 6 + "a" * 14, False),
        ("\ue000" * 6 + "a" * 14, False),
        ("\x01" * 6 + "a" * 14, False),
        ("Routers forward packets between networks.\nThey use tables.\t", False),
        ("aaaa\ufffd aaaa aaaa aaaa aaaa", False),
    ],
)
def test_is_suspect_bad_char_ratio_boundary(
    monkeypatch: pytest.MonkeyPatch, text: str, expected: bool
) -> None:
    """壞字元占比超過 30% 才算可疑頁；剛好 30% 與一般英文段落都不算。

    參數化案例涵蓋替換字元 U+FFFD、私用區字元 U+E000 與控制字元 0x01 三種壞字元，
    每種各測 20 字中占 7 個（35%）與占 6 個（30%）；另有含換行與 tab 的正常句子，
    以及壞字元只有 1 個的長字串。

    Args:
        monkeypatch: 用來把 scripts 加入 sys.path 以匯入 pdf_dump。
        text: 要判定的單頁文字。
        expected: is_suspect 預期的回傳值。
    """
    module = _import_pdf_dump(monkeypatch)
    assert module.is_suspect(text) is expected


def test_bad_char_ratio_values_and_ignorable_whitespace(monkeypatch: pytest.MonkeyPatch) -> None:
    """bad_char_ratio 的分母是去掉頭尾空白後的總長度，中間的空白也算在內。

    兩個替換字元加上「 ab」是 2/5 = 0.4；只有控制字元時（尾端空白去掉後）是 1.0；
    夾在中間的換行與 tab 不算壞字元，結果為 0.0；私用區字元與字母交錯是 0.5；
    只有空白的字串為 0.0。

    Args:
        monkeypatch: 用來把 scripts 加入 sys.path 以匯入 pdf_dump。
    """
    module = _import_pdf_dump(monkeypatch)
    assert module.bad_char_ratio("\ufffd\ufffd ab\n\t") == 0.4
    assert module.bad_char_ratio("\x01\x02\x03\x04 \n") == 1.0
    assert module.bad_char_ratio("ab\ncd\te") == 0.0
    assert module.bad_char_ratio("\ue000a\ue001b\ue002c\ue003d") == 0.5
    assert module.bad_char_ratio("   \n") == 0.0


def test_short_text_page_is_flagged_suspect(monkeypatch: pytest.MonkeyPatch) -> None:
    """去掉頭尾空白後不到 20 字元的頁面，就算沒有壞字元也算可疑；夠長的乾淨句子則不算。

    Args:
        monkeypatch: 用來把 scripts 加入 sys.path 以匯入 pdf_dump。
    """
    module = _import_pdf_dump(monkeypatch)
    assert module.is_suspect("short text") is True
    assert module.is_suspect("This page has enough clean characters.") is False
