"""page_check.py 的 CLI 黑箱測試。

涵蓋範圍：HIT／MISS／SKIP 判定與 SUMMARY 命中率、只比對引用頁前後各一頁、
中文二字組比對、--seed 抽樣可重現、--min-rate 門檻、頁面目錄缺漏與錯誤參數、
--report 輸出，以及 v2 關鍵詞規則（停用詞、整個 token 比對、單一 token 的
獨特性條件、來源頁沒有中文時不比對中文）。
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from conftest import CliResult


CH = "chapters/ch01-demo.md"


@pytest.fixture
def prepared(
    run_cli: Callable[..., CliResult],
    make_skill: Callable[..., Path],
    tmp_path: Path,
) -> tuple[Path, Path]:
    """建立最小 skill，並先用 pdf_dump 把 source/ch01.pdf 抽成逐頁文字供 page_check 比對。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        make_skill: conftest 提供的 skill 產生函式。
        tmp_path: pytest 提供的本測試暫存目錄。

    Returns:
        ``(skill 目錄, pages-root)``；頁文字在 ``<pages-root>/ch01/p001.txt`` 等檔案。

    Raises:
        AssertionError: pdf_dump 沒有以 exit 0 結束時。
    """
    skill = make_skill(tmp_path / "skill")
    pages_root = tmp_path / "pages"
    pdf = skill / "source" / "ch01.pdf"
    assert run_cli("pdf_dump", str(pdf), str(pages_root / "ch01")).code == 0
    return skill, pages_root


def test_hit_miss_skip_lines_and_summary(
    run_cli: Callable[..., CliResult],
    prepared: tuple[Path, Path],
) -> None:
    """用預設抽樣數跑完整份範例章節檔，逐行確認 HIT、MISS、SKIP 的判定與 SUMMARY。

    第 11、12 行的英文關鍵詞出現在引用頁而 HIT；第 15、21 行找不到英文關鍵詞而 MISS；
    第 7 行的頁碼地圖表格列沒有可比對的關鍵詞而 SKIP。最後一行統計 hit=3、miss=4、
    skip=1、rate=0.43（SKIP 不計入分母）。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        prepared: ``(skill 目錄, pages-root)``，頁文字已由 pdf_dump 產生。
    """
    skill, pages_root = prepared
    result = run_cli("page_check", str(skill), "--pages-root", str(pages_root))
    assert result.code == 0
    assert f"HIT {CH}:11 p.1 Router,forwards,packets,networks" in result.lines
    assert f"HIT {CH}:12 p.2 Transport,protocol,provides,reliable,delivery" in result.lines
    assert f"MISS {CH}:15 p.1 english-not-found" in result.lines
    assert f"MISS {CH}:21 p.2 english-not-found" in result.lines
    assert f"SKIP {CH}:7 p.1 no-comparable-keywords" in result.lines
    assert result.lines[-1] == "SUMMARY hit=3 miss=4 skip=1 rate=0.43"


def test_neighbor_page_counts(
    run_cli: Callable[..., CliResult],
    prepared: tuple[Path, Path],
) -> None:
    """引用頁本身含關鍵詞時判 HIT：第 24 行引用 p.3，congestion 與 window 都在第 3 頁。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        prepared: ``(skill 目錄, pages-root)``，頁文字已由 pdf_dump 產生。
    """
    skill, pages_root = prepared
    result = run_cli("page_check", str(skill), "--pages-root", str(pages_root))
    assert f"HIT {CH}:24 p.3 congestion,window" in result.lines


def test_neighbor_window_is_plus_minus_one(
    run_cli: Callable[..., CliResult],
    prepared: tuple[Path, Path],
) -> None:
    """比對範圍只有引用頁前後各一頁：同樣的關鍵詞引用 p.1 時 MISS，引用 p.4 時 HIT。

    關鍵詞實際在第 3 頁；引用 p.1（第 28 行）只比對第 1、2 頁，差了 2 頁所以找不到；
    引用 p.4（第 29 行）會比對第 3 到 5 頁，因此命中。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        prepared: ``(skill 目錄, pages-root)``，頁文字已由 pdf_dump 產生。
    """
    skill, pages_root = prepared
    # 第 3 頁的關鍵字被改引用 p.1：距離 2 頁，超出 ±1，必須 MISS
    with (skill / CH).open("a", encoding="utf-8", newline="\n") as handle:
        handle.write("- Congestion window (p.1)\n- Congestion window (p.4)\n")
    result = run_cli("page_check", str(skill), "--pages-root", str(pages_root))
    assert f"MISS {CH}:28 p.1 english-not-found" in result.lines
    assert f"HIT {CH}:29 p.4 Congestion,window" in result.lines


def test_cjk_bigram_hit_when_pages_have_cjk(
    run_cli: Callable[..., CliResult],
    make_skill: Callable[..., Path],
    tmp_path: Path,
) -> None:
    """來源頁有中文時改用二字組比對：「路由器負責轉送」對上頁面「路由器負責封包轉送」而 HIT。

    頁面目錄只手動放一個 p001.txt；用 --sample 100 確保第 28 行一定被抽到，
    輸出的詳細欄位是 ``cjk=<比例>``。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        make_skill: conftest 提供的 skill 產生函式。
        tmp_path: pytest 提供的暫存目錄，存放手動建立的頁面文字。
    """
    skill = make_skill(tmp_path / "skill")
    pages = tmp_path / "pages" / "ch01"
    pages.mkdir(parents=True)
    (pages / "p001.txt").write_text("路由器負責封包轉送", encoding="utf-8")
    with (skill / CH).open("a", encoding="utf-8", newline="\n") as handle:
        handle.write("- 路由器負責轉送 (p.1)\n")
    pages_root = str(tmp_path / "pages")
    result = run_cli("page_check", str(skill), "--pages-root", pages_root, "--sample", "100")
    assert any(line.startswith(f"HIT {CH}:28 p.1 cjk=") for line in result.lines)


def test_seed_is_reproducible(
    run_cli: Callable[..., CliResult],
    prepared: tuple[Path, Path],
) -> None:
    """相同的 --seed 7 與 --sample 3 跑兩次，輸出完全相同，且恰好是 3 筆抽樣加 1 行 SUMMARY。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        prepared: ``(skill 目錄, pages-root)``，頁文字已由 pdf_dump 產生。
    """
    skill, pages_root = prepared
    args = (str(skill), "--pages-root", str(pages_root), "--sample", "3")
    first = run_cli("page_check", *args, "--seed", "7")
    second = run_cli("page_check", *args, "--seed", "7")
    assert first.lines == second.lines
    assert len(first.lines) == 4  # 3 筆抽樣 + SUMMARY


def test_different_seeds_can_sample_differently(
    run_cli: Callable[..., CliResult],
    prepared: tuple[Path, Path],
) -> None:
    """--sample 3 時改用 seed 0 到 5 各跑一次，至少出現兩種不同的抽樣結果。

    證明 --seed 確實會影響抽到哪幾行，而不是固定取前幾行。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        prepared: ``(skill 目錄, pages-root)``，頁文字已由 pdf_dump 產生。
    """
    skill, pages_root = prepared
    outputs = {
        tuple(run_cli("page_check", str(skill), "--pages-root", str(pages_root),
                      "--sample", "3", "--seed", str(seed)).lines)
        for seed in range(6)
    }
    assert len(outputs) > 1


def test_min_rate_below_threshold_exits_1(
    run_cli: Callable[..., CliResult],
    prepared: tuple[Path, Path],
) -> None:
    """命中率 0.43 低於 --min-rate 0.5 時 exit 1，但仍照常印出 SUMMARY；門檻降到 0.4 就 exit 0。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        prepared: ``(skill 目錄, pages-root)``，頁文字已由 pdf_dump 產生。
    """
    skill, pages_root = prepared
    low = run_cli("page_check", str(skill), "--pages-root", str(pages_root), "--min-rate", "0.5")
    assert low.code == 1
    assert low.lines[-1] == "SUMMARY hit=3 miss=4 skip=1 rate=0.43"
    ok = run_cli("page_check", str(skill), "--pages-root", str(pages_root), "--min-rate", "0.4")
    assert ok.code == 0


def test_missing_pages_dir_marks_miss(
    run_cli: Callable[..., CliResult],
    make_skill: Callable[..., Path],
    tmp_path: Path,
) -> None:
    """pages-root 存在、但沒有對應來源的 ch01 子目錄時，抽到的行一律判 MISS。

    MISS 的原因寫成 pages-dir-missing，與「找不到關鍵詞」的 MISS 區分開來。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        make_skill: conftest 提供的 skill 產生函式。
        tmp_path: pytest 提供的暫存目錄，用來建立空的 pages 目錄。
    """
    skill = make_skill(tmp_path / "skill")
    (tmp_path / "pages").mkdir()
    result = run_cli("page_check", str(skill), "--pages-root", str(tmp_path / "pages"))
    assert f"MISS {CH}:11 p.1 pages-dir-missing" in result.lines


def test_bad_pages_root_exits_2(
    run_cli: Callable[..., CliResult],
    make_skill: Callable[..., Path],
    tmp_path: Path,
) -> None:
    """--pages-root 指向不存在的目錄時，page_check 以 exit 2 結束。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        make_skill: conftest 提供的 skill 產生函式。
        tmp_path: pytest 提供的暫存目錄，用來組出不存在的路徑 nope。
    """
    skill = make_skill(tmp_path / "skill")
    result = run_cli("page_check", str(skill), "--pages-root", str(tmp_path / "nope"))
    assert result.code == 2


def test_report_file_written(
    run_cli: Callable[..., CliResult],
    prepared: tuple[Path, Path],
    tmp_path: Path,
) -> None:
    """指定 --report 時，報告檔的每一行都與 stdout 輸出完全相同。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        prepared: ``(skill 目錄, pages-root)``，頁文字已由 pdf_dump 產生。
        tmp_path: pytest 提供的暫存目錄，存放報告檔 pc.txt。
    """
    skill, pages_root = prepared
    report = tmp_path / "pc.txt"
    result = run_cli(
        "page_check", str(skill), "--pages-root", str(pages_root), "--report", str(report)
    )
    assert report.read_text(encoding="utf-8").splitlines() == result.lines


V2_LINES = [
    "- point wait got (p.1)",
    "- IPv6 (p.1)",
    "- multiplexing (p.1)",
    "- TCP (p.1)",
    "- cat (p.1)",
    "- routing protocol (p.1)",
    "- routing xyzzy (p.1)",
    "- point wait got IPv6 (p.1)",
    "- ipv4 (p.1)",
    "- 路由器 (p.1)",
]


@pytest.fixture
def v2_result(
    run_cli: Callable[..., CliResult],
    make_skill: Callable[..., Path],
    tmp_path: Path,
) -> CliResult:
    """跑一次 v2 關鍵詞規則的共用情境：把 V2_LINES 十行接在章節檔第 28 到 37 行。

    第 1 頁只有一行英文（含 IPv4、multiplexing、TCP、cat、routing protocol 等），
    完全沒有中文；用 --sample 100 確保每一行都被抽到。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        make_skill: conftest 提供的 skill 產生函式。
        tmp_path: pytest 提供的暫存目錄，存放手動建立的頁面文字。

    Returns:
        page_check 的執行結果，供各個 test_v2_* 檢查對應行的判定。
    """
    skill = make_skill(tmp_path / "skill")
    pages = tmp_path / "pages" / "ch01"
    pages.mkdir(parents=True)
    (pages / "p001.txt").write_text(
        "point wait got IPv4 addressing multiplexing TCP cat dog routing protocol",
        encoding="utf-8",
    )
    with (skill / CH).open("a", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(V2_LINES) + "\n")
    return run_cli(
        "page_check", str(skill), "--pages-root", str(tmp_path / "pages"), "--sample", "100"
    )


def test_v2_generic_words_only_are_not_comparable(v2_result: CliResult) -> None:
    """第 28 行只有 point、wait、got 這類停用詞，沒有可比對的關鍵詞而判 SKIP。

    Args:
        v2_result: v2 共用情境的 page_check 執行結果。
    """
    assert f"SKIP {CH}:28 p.1 no-comparable-keywords" in v2_result.lines


def test_v2_no_substring_match_ipv6_vs_ipv4(v2_result: CliResult) -> None:
    """英文以整個 token 比對：第 29 行的 IPv6 不會因為頁面上有 IPv4 而部分相符，判 MISS。

    Args:
        v2_result: v2 共用情境的 page_check 執行結果。
    """
    assert f"MISS {CH}:29 p.1 english-not-found" in v2_result.lines


def test_v2_single_long_token_hits(v2_result: CliResult) -> None:
    """只有一個關鍵詞、但長度至少 5（multiplexing）且出現在頁面上時，第 30 行判 HIT。

    Args:
        v2_result: v2 共用情境的 page_check 執行結果。
    """
    assert f"HIT {CH}:30 p.1 multiplexing" in v2_result.lines


def test_v2_single_token_with_two_uppercase_hits(v2_result: CliResult) -> None:
    """只有一個關鍵詞、但含兩個以上大寫字母（TCP）時，長度只有 3 也夠獨特，第 31 行判 HIT。

    Args:
        v2_result: v2 共用情境的 page_check 執行結果。
    """
    assert f"HIT {CH}:31 p.1 TCP" in v2_result.lines


def test_v2_single_short_plain_token_misses(v2_result: CliResult) -> None:
    """只有一個短的全小寫關鍵詞（cat）時，即使頁面上有也不夠獨特，第 32 行判 MISS。

    Args:
        v2_result: v2 共用情境的 page_check 執行結果。
    """
    assert f"MISS {CH}:32 p.1 english-not-found" in v2_result.lines


def test_v2_two_distinct_tokens_hit(v2_result: CliResult) -> None:
    """兩個不同的關鍵詞（routing、protocol）都出現在頁面上時，第 33 行判 HIT。

    Args:
        v2_result: v2 共用情境的 page_check 執行結果。
    """
    assert f"HIT {CH}:33 p.1 routing,protocol" in v2_result.lines


def test_v2_two_tokens_with_one_match_misses(v2_result: CliResult) -> None:
    """兩個關鍵詞只有 routing 命中、xyzzy 找不到時，命中數不到兩個，第 34 行判 MISS。

    Args:
        v2_result: v2 共用情境的 page_check 執行結果。
    """
    assert f"MISS {CH}:34 p.1 english-not-found" in v2_result.lines


def test_v2_generic_words_ignored_next_to_unmatched_token(v2_result: CliResult) -> None:
    """停用詞不算命中：第 35 行的 point、wait、got 雖然在頁面上，剩下的 IPv6 找不到，仍判 MISS。

    Args:
        v2_result: v2 共用情境的 page_check 執行結果。
    """
    assert f"MISS {CH}:35 p.1 english-not-found" in v2_result.lines


def test_v2_single_token_with_digit_hits(v2_result: CliResult) -> None:
    """單一關鍵詞含數字（ipv4）時，長度不足 5 也算獨特，且不分大小寫對上 IPv4，第 36 行判 HIT。

    Args:
        v2_result: v2 共用情境的 page_check 執行結果。
    """
    assert f"HIT {CH}:36 p.1 ipv4" in v2_result.lines


def test_v2_cjk_only_line_skipped_when_pages_have_no_cjk(v2_result: CliResult) -> None:
    """只有中文的第 37 行（路由器）在來源頁完全沒有中文時無從比對，判 SKIP 而不是 MISS。

    Args:
        v2_result: v2 共用情境的 page_check 執行結果。
    """
    assert f"SKIP {CH}:37 p.1 no-comparable-keywords" in v2_result.lines


def test_v2_stopword_list_is_large_and_has_required_words() -> None:
    """直接匯入 page_check 檢查 STOPWORDS：至少 150 個，且包含規格指定的 12 個泛用字。

    這些泛用字（got、point、wait、use、example、slide 等）在講義裡常見卻沒有鑑別力；
    匯入時暫時把 scripts 目錄加到 sys.path，用完立即移除。
    """
    scripts_dir = Path(__file__).resolve().parent.parent / "scripts"
    sys.path.insert(0, str(scripts_dir))
    try:
        import page_check
    finally:
        sys.path.remove(str(scripts_dir))
    assert len(page_check.STOPWORDS) >= 150
    for word in ["got", "point", "wait", "use", "example", "slide", "chapter",
                 "page", "figure", "question", "answer", "note"]:
        assert word in page_check.STOPWORDS
