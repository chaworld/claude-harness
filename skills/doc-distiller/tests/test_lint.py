"""lint.py 的 CLI 黑箱測試：每個檢查碼至少有一個會觸發的案例，另有合法 skill 的通過案例。

涵蓋範圍：tutor／reference 兩種模式在有無 distill.json 時都能通過；SKILL-FM、
SKILL-LEN、SKILL-LINK、CFG-MODE、CFG-JSON、CH-SRC、CH-HEAD、CH-ITEMS、CH-LEN、
CH-PAGE、TERM、EOL、GLOSS、PENDING、TESTS 各檢查碼的觸發條件與輸出格式；
以及 --report、--fix-eol、SUMMARY 計數與 exit code 的對應。
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest

from conftest import CliResult


CH = "chapters/ch01-demo.md"
OK_SUMMARY = "SUMMARY fail=0 warn=0 info=0"


@pytest.fixture
def skill(make_skill: Callable[..., Path], tmp_path: Path) -> Path:
    """建立一份能通過 lint 的最小 tutor skill（含 distill.json），讓各測試修改後觸發檢查。

    Args:
        make_skill: conftest 提供的 skill 產生函式。
        tmp_path: pytest 提供的本測試暫存目錄。

    Returns:
        skill 根目錄 ``<tmp_path>/skill``。
    """
    return make_skill(tmp_path / "skill")


def edit(root: Path, rel: str, old: str, new: str) -> None:
    """把 skill 內某個檔案中第一次出現的 old 換成 new，再以 UTF-8、LF 換行寫回。

    Args:
        root: skill 根目錄。
        rel: 相對於 root 的檔案路徑。
        old: 要被取代的原文字。
        new: 取代後的新文字。

    Raises:
        AssertionError: 檔案中找不到 old 時，避免測試在沒改到內容的情況下誤判。
    """
    path = root / rel
    text = path.read_text(encoding="utf-8")
    assert old in text, f"{old!r} not in {rel}"
    path.write_text(text.replace(old, new, 1), encoding="utf-8", newline="\n")


def append(root: Path, rel: str, text: str) -> None:
    """以 UTF-8、LF 換行在 skill 內某個檔案的尾端追加文字。

    Args:
        root: skill 根目錄。
        rel: 相對於 root 的檔案路徑。
        text: 要追加的文字；換行要自己帶。
    """
    with (root / rel).open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def test_valid_tutor_with_json_passes(run_cli: Callable[..., CliResult], skill: Path) -> None:
    """含 distill.json 的合法 tutor skill 通過 lint：exit 0，只輸出全為 0 的 SUMMARY。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    result = run_cli("lint", str(skill))
    assert result.code == 0
    assert result.lines == [OK_SUMMARY]


def test_valid_reference_with_json_passes(
    run_cli: Callable[..., CliResult],
    make_skill: Callable[..., Path],
    tmp_path: Path,
) -> None:
    """含 distill.json 的合法 reference skill 通過 lint：exit 0，只輸出全為 0 的 SUMMARY。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        make_skill: 用來建立 reference 模式的 skill。
        tmp_path: pytest 提供的暫存目錄。
    """
    result = run_cli("lint", str(make_skill(tmp_path / "ref", mode="reference")))
    assert result.code == 0
    assert result.lines == [OK_SUMMARY]


def test_valid_tutor_without_json_infers(
    run_cli: Callable[..., CliResult],
    make_skill: Callable[..., Path],
    tmp_path: Path,
) -> None:
    """沒有 distill.json 時，lint 從「## 講義例題」推斷出 tutor 模式並通過檢查。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        make_skill: 用來建立不含 distill.json 的 skill。
        tmp_path: pytest 提供的暫存目錄。
    """
    result = run_cli("lint", str(make_skill(tmp_path / "t", with_json=False)))
    assert result.code == 0
    assert result.lines == [OK_SUMMARY]


def test_valid_reference_without_json_infers(
    run_cli: Callable[..., CliResult],
    make_skill: Callable[..., Path],
    tmp_path: Path,
) -> None:
    """沒有 distill.json 時，lint 從「## 範例」推斷出 reference 模式並通過檢查。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        make_skill: 用來建立不含 distill.json 的 reference skill。
        tmp_path: pytest 提供的暫存目錄。
    """
    root = make_skill(tmp_path / "r", mode="reference", with_json=False)
    result = run_cli("lint", str(root))
    assert result.code == 0
    assert result.lines == [OK_SUMMARY]


def test_not_a_directory_exits_2(run_cli: Callable[..., CliResult], tmp_path: Path) -> None:
    """傳入不存在的 skill 目錄時，lint 以 exit 2 結束。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        tmp_path: pytest 提供的暫存目錄，用來組出不存在的路徑 missing。
    """
    result = run_cli("lint", str(tmp_path / "missing"))
    assert result.code == 2


def test_report_file_matches_stdout(
    run_cli: Callable[..., CliResult],
    skill: Path,
    tmp_path: Path,
) -> None:
    """指定 --report 時，報告檔的每一行都與 stdout 輸出完全相同。

    先在章節檔追加一行 [待確認]，讓輸出除了 SUMMARY 之外還多一行 INFO。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
        tmp_path: pytest 提供的暫存目錄，存放報告檔 report.txt。
    """
    append(skill, CH, "- Unsure [待確認] (p.1)\n")
    report = tmp_path / "report.txt"
    result = run_cli("lint", str(skill), "--report", str(report))
    assert report.read_text(encoding="utf-8").splitlines() == result.lines


# ---- SKILL-FM / SKILL-LEN / SKILL-LINK ----


def test_skill_fm_missing_description(run_cli: Callable[..., CliResult], skill: Path) -> None:
    """SKILL.md 的 frontmatter 刪掉 description 後，報 FAIL SKILL-FM 缺少 description。

    預期 exit 1，錯誤記在 SKILL.md 第 1 行。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    edit(skill, "SKILL.md", "description: Demo skill used by the doc-distiller tests.\n", "")
    result = run_cli("lint", str(skill))
    assert result.code == 1
    assert "FAIL SKILL-FM SKILL.md:1 缺少 description 或為空" in result.lines


def test_skill_fm_bad_name(run_cli: Callable[..., CliResult], skill: Path) -> None:
    """name 改成含大寫與底線的 Bad_Name 時，報 FAIL SKILL-FM 名稱不符命名規則，exit 1。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    edit(skill, "SKILL.md", "name: demo-skill", "name: Bad_Name")
    result = run_cli("lint", str(skill))
    assert result.code == 1
    assert "FAIL SKILL-FM SKILL.md:1 name 不符 ^[a-z0-9-]{1,64}$: Bad_Name" in result.lines


def test_skill_fm_description_too_long(run_cli: Callable[..., CliResult], skill: Path) -> None:
    """description 長達 1025 字元（上限 1024）時，報 FAIL SKILL-FM 並寫出實際字數。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    edit(skill, "SKILL.md", "Demo skill used by the doc-distiller tests.", "x" * 1025)
    result = run_cli("lint", str(skill))
    assert result.code == 1
    assert "FAIL SKILL-FM SKILL.md:1 description 1025 字元，超過 1024" in result.lines


def test_skill_fm_invalid_yaml(run_cli: Callable[..., CliResult], skill: Path) -> None:
    """name 的值寫成未閉合的 ``[unclosed`` 時，報 FAIL SKILL-FM 不是合法 YAML，exit 1。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    edit(skill, "SKILL.md", "name: demo-skill", "name: [unclosed")
    result = run_cli("lint", str(skill))
    assert result.code == 1
    assert "FAIL SKILL-FM SKILL.md:1 frontmatter 不是合法 YAML" in result.lines


def test_skill_fm_no_frontmatter(run_cli: Callable[..., CliResult], skill: Path) -> None:
    """SKILL.md 整份換成沒有 ``---`` 區塊的內容時，報 FAIL SKILL-FM 找不到 frontmatter。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    (skill / "SKILL.md").write_text("# no frontmatter\n", encoding="utf-8")
    result = run_cli("lint", str(skill))
    assert result.code == 1
    assert "FAIL SKILL-FM SKILL.md:1 找不到 frontmatter（--- 區塊）" in result.lines


def test_skill_len_warn_over_150(run_cli: Callable[..., CliResult], skill: Path) -> None:
    """SKILL.md 本文追加 160 行、共 165 行時，只報 WARN SKILL-LEN，exit 仍為 0。

    165 行超過建議上限 150，但還沒到硬上限 500，所以只是警告。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    append(skill, "SKILL.md", "filler\n" * 160)
    result = run_cli("lint", str(skill))
    assert result.code == 0
    assert "WARN SKILL-LEN SKILL.md:1 body 165 行，超過建議上限 150" in result.lines


def test_skill_len_fail_over_500(run_cli: Callable[..., CliResult], skill: Path) -> None:
    """SKILL.md 本文追加 510 行、共 515 行時，超過硬上限 500，報 FAIL SKILL-LEN，exit 1。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    append(skill, "SKILL.md", "filler\n" * 510)
    result = run_cli("lint", str(skill))
    assert result.code == 1
    assert "FAIL SKILL-LEN SKILL.md:1 body 515 行，超過硬上限 500" in result.lines


def test_skill_len_respects_json_limits(run_cli: Callable[..., CliResult], skill: Path) -> None:
    """distill.json 把 limits.skill_body_max_lines 設成 3 時，本文只有 5 行也報 WARN。

    確認建議上限可以由 distill.json 覆寫，而不是固定使用預設的 150。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    extra = '"language": "zh-TW", "limits": {"skill_body_max_lines": 3},'
    edit(skill, "distill.json", '"language": "zh-TW",', extra)
    result = run_cli("lint", str(skill))
    assert "WARN SKILL-LEN SKILL.md:1 body 5 行，超過建議上限 3" in result.lines


def test_skill_link_chapter_not_mentioned(run_cli: Callable[..., CliResult], skill: Path) -> None:
    """SKILL.md 沒有提到 chapters/ch01-demo.md 時，報 FAIL SKILL-LINK 該章節檔未出現。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    edit(skill, "SKILL.md", "chapters/ch01-demo.md", "the chapter")
    result = run_cli("lint", str(skill))
    assert result.code == 1
    assert "FAIL SKILL-LINK SKILL.md:1 chapters/ch01-demo.md 沒有在 SKILL.md 出現" in result.lines


def test_skill_link_glossary_not_mentioned(run_cli: Callable[..., CliResult], skill: Path) -> None:
    """SKILL.md 沒有提到 glossary.md 時，報 FAIL SKILL-LINK glossary.md 未出現，exit 1。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    edit(skill, "SKILL.md", "glossary.md", "the terms")
    result = run_cli("lint", str(skill))
    assert result.code == 1
    assert "FAIL SKILL-LINK SKILL.md:1 glossary.md 沒有在 SKILL.md 出現" in result.lines


def test_skill_link_dead_paths(run_cli: Callable[..., CliResult], skill: Path) -> None:
    """SKILL.md 引用不存在的檔案時，每個失效路徑各報一筆 FAIL SKILL-LINK。

    在第 10 行追加 chapters/ghost.md 與 source/ghost.pdf 兩個不存在的路徑，
    預期兩者都在第 10 行報「不存在」，exit 1。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    append(skill, "SKILL.md", "See chapters/ghost.md and source/ghost.pdf.\n")
    result = run_cli("lint", str(skill))
    assert result.code == 1
    assert "FAIL SKILL-LINK SKILL.md:10 chapters/ghost.md 不存在" in result.lines
    assert "FAIL SKILL-LINK SKILL.md:10 source/ghost.pdf 不存在" in result.lines


def test_skill_link_placeholder_paths_ignored(
    run_cli: Callable[..., CliResult],
    skill: Path,
) -> None:
    """含 XX 佔位字的路徑（source/chXX.pdf）視為範例寫法，不檢查是否存在，lint 仍 exit 0。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    append(skill, "SKILL.md", "Read source/chXX.pdf for figures.\n")
    assert run_cli("lint", str(skill)).code == 0


# ---- CFG-MODE / CFG-JSON ----


def test_cfg_mode_invalid_in_json(run_cli: Callable[..., CliResult], skill: Path) -> None:
    """distill.json 的 mode 寫成 wizard 時，報 FAIL CFG-MODE 並列出錯誤的值，exit 1。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    edit(skill, "distill.json", '"mode": "tutor"', '"mode": "wizard"')
    result = run_cli("lint", str(skill))
    assert result.code == 1
    assert "FAIL CFG-MODE distill.json:1 mode 必須是 tutor 或 reference: 'wizard'" in result.lines


def test_cfg_mode_mixed_chapters_without_json(
    run_cli: Callable[..., CliResult],
    make_skill: Callable[..., Path],
    tmp_path: Path,
) -> None:
    """沒有 distill.json 且章節檔同時有「## 範例」與「## 講義例題」時，無法推斷模式。

    預期報 FAIL CFG-MODE；因為沒有 distill.json 可以指，錯誤記在 SKILL.md 第 1 行，
    exit 1。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        make_skill: 用來建立不含 distill.json 的 skill。
        tmp_path: pytest 提供的暫存目錄。
    """
    root = make_skill(tmp_path / "m", with_json=False)
    edit(root, CH, "## 講義例題", "## 範例\n- x\n\n## 講義例題")
    result = run_cli("lint", str(root))
    assert result.code == 1
    assert "FAIL CFG-MODE SKILL.md:1 無法判定 tutor 或 reference 模式" in result.lines


def test_cfg_mode_no_marker_without_json(
    run_cli: Callable[..., CliResult],
    make_skill: Callable[..., Path],
    tmp_path: Path,
) -> None:
    """沒有 distill.json，且章節檔兩種模式的標記標題都沒有時，報 FAIL CFG-MODE，exit 1。

    把「## 講義例題」改成「## 其他」，讓章節檔既不像 tutor 也不像 reference。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        make_skill: 用來建立不含 distill.json 的 skill。
        tmp_path: pytest 提供的暫存目錄。
    """
    root = make_skill(tmp_path / "n", with_json=False)
    edit(root, CH, "## 講義例題", "## 其他")
    result = run_cli("lint", str(root))
    assert result.code == 1
    assert "FAIL CFG-MODE SKILL.md:1 無法判定 tutor 或 reference 模式" in result.lines


def test_cfg_json_unparsable(run_cli: Callable[..., CliResult], skill: Path) -> None:
    """distill.json 的內容只有 ``{``、無法解析時，報 FAIL CFG-JSON「JSON 解析失敗」。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    (skill / "distill.json").write_text("{", encoding="utf-8")
    result = run_cli("lint", str(skill))
    assert result.code == 1
    assert any(line.startswith("FAIL CFG-JSON distill.json:1 JSON 解析失敗") for line in result.lines)


def test_cfg_json_wrong_schema(run_cli: Callable[..., CliResult], skill: Path) -> None:
    """distill.json 的 schema 寫成 2 時，報 FAIL CFG-JSON 要求 schema 必須是 1，exit 1。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    edit(skill, "distill.json", '"schema": 1', '"schema": 2')
    result = run_cli("lint", str(skill))
    assert result.code == 1
    assert "FAIL CFG-JSON distill.json:1 schema 必須是 1 的 JSON 物件" in result.lines


# ---- 章節檔 ----


def test_ch_src_missing_prefix(run_cli: Callable[..., CliResult], skill: Path) -> None:
    """章節檔第 2 行沒有以「來源：」開頭（改成 Source:）時，報 FAIL CH-SRC 格式錯誤。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    edit(skill, CH, "來源：source/ch01.pdf", "Source: source/ch01.pdf")
    result = run_cli("lint", str(skill))
    assert result.code == 1
    assert f"FAIL CH-SRC {CH}:2 第 2 行必須是「來源：source/<檔名>｜…」" in result.lines


def test_ch_src_file_missing(run_cli: Callable[..., CliResult], skill: Path) -> None:
    """章節檔第 2 行指向不存在的 source/nope.pdf 時，報 FAIL CH-SRC 來源檔不存在。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    edit(skill, CH, "來源：source/ch01.pdf", "來源：source/nope.pdf")
    result = run_cli("lint", str(skill))
    assert result.code == 1
    assert f"FAIL CH-SRC {CH}:2 來源檔不存在: source/nope.pdf" in result.lines


def test_ch_head_missing_section(run_cli: Callable[..., CliResult], skill: Path) -> None:
    """章節檔刪掉「## 圖表索引」標題時，報 FAIL CH-HEAD 缺少這個二級標題，exit 1。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    edit(skill, CH, "## 圖表索引\n", "")
    result = run_cli("lint", str(skill))
    assert result.code == 1
    assert f"FAIL CH-HEAD {CH}:1 缺少二級標題「## 圖表索引」" in result.lines


def test_ch_head_extra_section(run_cli: Callable[..., CliResult], skill: Path) -> None:
    """章節檔末尾多出「## 額外」標題時，在第 29 行報 FAIL CH-HEAD 多出二級標題。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    append(skill, CH, "\n## 額外\n- x\n")
    result = run_cli("lint", str(skill))
    assert result.code == 1
    assert f"FAIL CH-HEAD {CH}:29 多出二級標題「## 額外」" in result.lines


def test_ch_head_wrong_order(run_cli: Callable[..., CliResult], skill: Path) -> None:
    """對調「## 核心觀念」與「## 易混淆對照」後，在第 9 行報 FAIL CH-HEAD 順序錯誤。

    錯誤訊息要指出該處應為「## 核心觀念」，exit 1。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    edit(skill, CH, "## 核心觀念", "## TMP")
    edit(skill, CH, "## 易混淆對照", "## 核心觀念")
    edit(skill, CH, "## TMP", "## 易混淆對照")
    result = run_cli("lint", str(skill))
    assert result.code == 1
    assert f"FAIL CH-HEAD {CH}:9 標題順序錯誤，此處應為「## 核心觀念」" in result.lines


def test_ch_head_toc_must_be_first(run_cli: Callable[..., CliResult], skill: Path) -> None:
    """「## 目錄」出現在章節檔末尾（第 28 行）而不是第一個二級標題時，報 FAIL CH-HEAD。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    append(skill, CH, "## 目錄\n- x\n")
    result = run_cli("lint", str(skill))
    assert result.code == 1
    assert f"FAIL CH-HEAD {CH}:28 「## 目錄」必須是第一個二級標題" in result.lines


def test_ch_head_reference_rejects_tutor_sections(
    run_cli: Callable[..., CliResult],
    make_skill: Callable[..., Path],
    tmp_path: Path,
) -> None:
    """reference 章節檔把「## 範例」換成 tutor 專用的「## 講義例題」時，兩種錯誤都要報。

    預期同時有缺少「## 範例」（第 1 行）與多出「## 講義例題」（第 26 行）
    兩筆 FAIL CH-HEAD，exit 1。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        make_skill: 用來建立 reference 模式的 skill。
        tmp_path: pytest 提供的暫存目錄。
    """
    root = make_skill(tmp_path / "r", mode="reference")
    edit(root, CH, "## 範例", "## 講義例題")
    result = run_cli("lint", str(root))
    assert result.code == 1
    assert f"FAIL CH-HEAD {CH}:1 缺少二級標題「## 範例」" in result.lines
    assert f"FAIL CH-HEAD {CH}:26 多出二級標題「## 講義例題」" in result.lines


def test_ch_items_over_limit(run_cli: Callable[..., CliResult], skill: Path) -> None:
    """「1.1 Forwarding」小節增加到 11 條時，在第 10 行的小節標題報 FAIL CH-ITEMS。

    每個小節最多 10 條，錯誤訊息寫出實際條數 11，exit 1。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    extra = "".join(f"{n}. item (p.1)\n" for n in range(3, 12))
    edit(skill, CH, "2. Transport protocol provides reliable delivery. (p.2)\n",
         "2. Transport protocol provides reliable delivery. (p.2)\n" + extra)
    result = run_cli("lint", str(skill))
    assert result.code == 1
    assert f"FAIL CH-ITEMS {CH}:10 「1.1 Forwarding」有 11 條，超過 10" in result.lines


def test_ch_items_exactly_limit_passes(run_cli: Callable[..., CliResult], skill: Path) -> None:
    """同一小節剛好 10 條時還沒超過上限，lint exit 0。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    extra = "".join(f"{n}. item (p.1)\n" for n in range(3, 11))
    edit(skill, CH, "2. Transport protocol provides reliable delivery. (p.2)\n",
         "2. Transport protocol provides reliable delivery. (p.2)\n" + extra)
    assert run_cli("lint", str(skill)).code == 0


def test_ch_len_without_toc(run_cli: Callable[..., CliResult], skill: Path) -> None:
    """章節檔追加 300 行、共 327 行卻沒有「## 目錄」時，報 FAIL CH-LEN，exit 1。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    append(skill, CH, "- filler\n" * 300)
    result = run_cli("lint", str(skill))
    assert result.code == 1
    assert f"FAIL CH-LEN {CH}:1 327 行超過 300 行卻沒有「## 目錄」" in result.lines


def test_ch_len_with_toc_passes(run_cli: Callable[..., CliResult], skill: Path) -> None:
    """章節檔同樣超過 300 行，但在最前面加上「## 目錄」時就不報 CH-LEN，lint exit 0。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    append(skill, CH, "- filler\n" * 300)
    edit(skill, CH, "## 小節頁碼地圖", "## 目錄\n- x\n\n## 小節頁碼地圖")
    assert run_cli("lint", str(skill)).code == 0


def test_ch_page_out_of_range(run_cli: Callable[..., CliResult], skill: Path) -> None:
    """來源 PDF 只有 4 頁時，引用 p.9、範圍 p.3–7 與 p.0 都報 FAIL CH-PAGE 超出 1..4。

    三行依序追加在第 28、29、30 行；範圍引用是以超出的終點 p.7 報錯，exit 1。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    append(skill, CH, "- Bad (p.9)\n- Range (p.3–7)\n- Zero (p.0)\n")
    result = run_cli("lint", str(skill))
    assert result.code == 1
    assert f"FAIL CH-PAGE {CH}:28 p.9 超出 1..4" in result.lines
    assert f"FAIL CH-PAGE {CH}:29 p.7 超出 1..4" in result.lines
    assert f"FAIL CH-PAGE {CH}:30 p.0 超出 1..4" in result.lines


def test_ch_page_uses_pdf_page_count_without_json(
    run_cli: Callable[..., CliResult],
    make_skill: Callable[..., Path],
    tmp_path: Path,
) -> None:
    """沒有 distill.json 時，頁數改由來源 PDF 本身計算（4 頁），所以 p.5 報 FAIL CH-PAGE。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        make_skill: 用來建立不含 distill.json 的 skill。
        tmp_path: pytest 提供的暫存目錄。
    """
    root = make_skill(tmp_path / "np", with_json=False)
    append(root, CH, "- Bad (p.5)\n")
    result = run_cli("lint", str(root))
    assert result.code == 1
    assert f"FAIL CH-PAGE {CH}:28 p.5 超出 1..4" in result.lines


def test_ch_page_prefers_json_page_count(run_cli: Callable[..., CliResult], skill: Path) -> None:
    """distill.json 記載的頁數優先於 PDF 實際頁數：改成 2 頁後，第 24 行的 p.3 報超出 1..2。

    PDF 本身有 4 頁，若 lint 改讀 PDF 就不會報錯，藉此確認採用的是 distill.json 的值。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    edit(skill, "distill.json", '"pages": 4', '"pages": 2')
    result = run_cli("lint", str(skill))
    assert result.code == 1
    assert f"FAIL CH-PAGE {CH}:24 p.3 超出 1..2" in result.lines


def test_ch_page_markdown_source_uses_page_markers(
    run_cli: Callable[..., CliResult],
    make_skill: Callable[..., Path],
    tmp_path: Path,
) -> None:
    """來源是 markdown 時，以 ``<!-- page N -->`` 標記中最大的 N 當作頁數。

    notes.md 只有 page 1 與 page 3 兩個標記，頁數是 3 而不是標記個數 2：既有的 p.3
    引用都通過（exit 0），追加 p.4 之後才在第 28 行報 FAIL CH-PAGE 超出 1..3。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        make_skill: 用來建立不含 distill.json 的 skill。
        tmp_path: pytest 提供的暫存目錄。
    """
    root = make_skill(tmp_path / "md", with_json=False)
    (root / "source" / "notes.md").write_text(
        "<!-- page 1 -->\nhello\n<!-- page 3 -->\nworld\n", encoding="utf-8", newline="\n"
    )
    edit(root, CH, "來源：source/ch01.pdf", "來源：source/notes.md")
    result = run_cli("lint", str(root))
    assert result.code == 0
    append(root, CH, "- Bad (p.4)\n")
    assert f"FAIL CH-PAGE {CH}:28 p.4 超出 1..3" in run_cli("lint", str(root)).lines


# ---- TERM / EOL ----


@pytest.mark.parametrize("rel", ["SKILL.md", "glossary.md", CH])
def test_term_banned_word_in_checked_files(
    run_cli: Callable[..., CliResult],
    skill: Path,
    rel: str,
) -> None:
    """在 SKILL.md、glossary.md 或章節檔追加含「網絡」的句子時，報 FAIL TERM 禁用詞。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
        rel: 參數化的受檢檔案相對路徑，三個檔案各跑一次。
    """
    append(skill, rel, "這是網絡。\n")
    result = run_cli("lint", str(skill))
    assert result.code == 1
    assert any(
        line.startswith(f"FAIL TERM {rel}:") and line.endswith("禁用詞「網絡」")
        for line in result.lines
    )


def test_term_not_checked_in_other_files(run_cli: Callable[..., CliResult], skill: Path) -> None:
    """禁用詞只檢查 SKILL.md、glossary.md 與章節檔，其他檔案出現「網絡」不報錯。

    在 CHANGELOG.md 與 tests/test-questions.md 各追加「網絡」，lint 仍 exit 0。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    append(skill, "CHANGELOG.md", "網絡\n")
    append(skill, "tests/test-questions.md", "網絡\n")
    assert run_cli("lint", str(skill)).code == 0


def test_term_skipped_when_language_not_zh_tw(
    run_cli: Callable[..., CliResult],
    skill: Path,
) -> None:
    """distill.json 的 language 改成 en 時不檢查禁用詞，章節檔出現「網絡」也 exit 0。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    edit(skill, "distill.json", '"language": "zh-TW"', '"language": "en"')
    append(skill, CH, "- 網絡 (p.1)\n")
    assert run_cli("lint", str(skill)).code == 0


def test_term_custom_banned_list_from_json(run_cli: Callable[..., CliResult], skill: Path) -> None:
    """distill.json 的 banned_terms 自訂為 forbidden 時，章節檔第 28 行的 forbidden 報 FAIL TERM。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    extra = '"language": "zh-TW", "banned_terms": ["forbidden"],'
    edit(skill, "distill.json", '"language": "zh-TW",', extra)
    append(skill, CH, "- forbidden (p.1)\n")
    result = run_cli("lint", str(skill))
    assert f"FAIL TERM {CH}:28 禁用詞「forbidden」" in result.lines


def test_eol_crlf_fails_and_fix_eol_repairs(run_cli: Callable[..., CliResult], skill: Path) -> None:
    """SKILL.md 改成 CRLF 時報 FAIL EOL；加 --fix-eol 會改回 LF，之後重跑完全乾淨。

    依序確認：第一次 exit 1；--fix-eol 那次 exit 0 並報 INFO EOL；檔案裡不再有 CR；
    第三次 lint 只輸出全為 0 的 SUMMARY。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    path = skill / "SKILL.md"
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    failed = run_cli("lint", str(skill))
    assert failed.code == 1
    assert "FAIL EOL SKILL.md:1 含 CR 字元，需改成 LF" in failed.lines
    fixed = run_cli("lint", str(skill), "--fix-eol")
    assert fixed.code == 0
    assert "INFO EOL SKILL.md:1 已把 CRLF 改成 LF" in fixed.lines
    assert b"\r" not in path.read_bytes()
    assert run_cli("lint", str(skill)).lines == [OK_SUMMARY]


@pytest.mark.parametrize("rel", ["CHANGELOG.md", "MAINTAINING.md", "glossary.md", CH])
def test_eol_checked_for_all_text_files(
    run_cli: Callable[..., CliResult],
    skill: Path,
    rel: str,
) -> None:
    """CHANGELOG.md、MAINTAINING.md、glossary.md 與章節檔改成 CRLF 時，都報 FAIL EOL。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
        rel: 參數化的受檢檔案相對路徑，四個檔案各跑一次。
    """
    path = skill / rel
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    result = run_cli("lint", str(skill))
    assert result.code == 1
    assert f"FAIL EOL {rel}:1 含 CR 字元，需改成 LF" in result.lines


# ---- GLOSS ----


def test_gloss_bad_header(run_cli: Callable[..., CliResult], skill: Path) -> None:
    """glossary.md 表頭把「英文」寫成 English 時，在第 3 行報 FAIL GLOSS 表頭格式錯誤。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    edit(skill, "glossary.md", "| 中文 | 英文 | 縮寫 | 備註 |", "| 中文 | English | 縮寫 | 備註 |")
    result = run_cli("lint", str(skill))
    assert result.code == 1
    assert "FAIL GLOSS glossary.md:3 表頭必須是「中文 | 英文 | 縮寫 | 備註」" in result.lines


def test_gloss_row_with_wrong_column_count(run_cli: Callable[..., CliResult], skill: Path) -> None:
    """glossary.md 追加一列只有 3 欄的資料時，在第 7 行報 FAIL GLOSS 欄數不符，exit 1。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    append(skill, "glossary.md", "| 只有 | 三欄 | x |\n")
    result = run_cli("lint", str(skill))
    assert result.code == 1
    assert "FAIL GLOSS glossary.md:7 應有 4 欄，實際 3 欄" in result.lines


def test_gloss_duplicate_english_case_insensitive(
    run_cli: Callable[..., CliResult],
    skill: Path,
) -> None:
    """英文欄重複比對不分大小寫：新增的 Router 與第 5 行的 router 視為重複，報 FAIL GLOSS。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    append(skill, "glossary.md", "| 路由 | Router |  |  |\n")
    result = run_cli("lint", str(skill))
    assert result.code == 1
    assert "FAIL GLOSS glossary.md:7 英文欄「Router」與第 5 行重複" in result.lines


def test_gloss_no_table(run_cli: Callable[..., CliResult], skill: Path) -> None:
    """glossary.md 只剩標題、沒有任何 markdown 表格時，報 FAIL GLOSS 找不到表格，exit 1。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    (skill / "glossary.md").write_text("# empty\n", encoding="utf-8")
    result = run_cli("lint", str(skill))
    assert result.code == 1
    assert "FAIL GLOSS glossary.md:1 找不到 markdown 表格" in result.lines


# ---- PENDING / TESTS ----


def test_pending_marker_reported_as_info(run_cli: Callable[..., CliResult], skill: Path) -> None:
    """章節檔第 28 行含 [待確認] 時，只報 INFO PENDING 並附上該行內容，exit 仍為 0。

    最後一行 SUMMARY 的 info 計數為 1。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    append(skill, CH, "- Unsure thing [待確認] (p.1)\n")
    result = run_cli("lint", str(skill))
    assert result.code == 0
    assert f"INFO PENDING {CH}:28 - Unsure thing [待確認] (p.1)" in result.lines
    assert result.lines[-1] == "SUMMARY fail=0 warn=0 info=1"


def test_pending_changelog_mismatch_warns(run_cli: Callable[..., CliResult], skill: Path) -> None:
    """CHANGELOG 的「已知待確認」與章節檔實際的 [待確認] 位置不一致時，報 WARN PENDING。

    CHANGELOG 列的是 ch01-demo.md:5，實際在 :28，所以警告同時列出「未列」與
    「多列」兩邊；警告記在 CHANGELOG.md 第 7 行的小節標題，exit 0。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    append(skill, CH, "- Unsure thing [待確認] (p.1)\n")
    append(skill, "CHANGELOG.md", "\n### 已知待確認\n1. chapters/ch01-demo.md:5\n")
    result = run_cli("lint", str(skill))
    assert result.code == 0
    assert (
        "WARN PENDING CHANGELOG.md:7 已知待確認與實際不一致。"
        "CHANGELOG 未列: chapters/ch01-demo.md:28；CHANGELOG 多列: chapters/ch01-demo.md:5"
    ) in result.lines


def test_pending_changelog_consistent_no_warn(
    run_cli: Callable[..., CliResult],
    skill: Path,
) -> None:
    """CHANGELOG 的「已知待確認」正確列出 ch01-demo.md:28 時不報警告。

    該小節後面接著的其他小節不會被誤讀成待確認清單；預期 exit 0，
    SUMMARY 只有 [待確認] 本身的 info=1。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    append(skill, CH, "- Unsure thing [待確認] (p.1)\n")
    append(skill, "CHANGELOG.md", "\n### 已知待確認\n1. chapters/ch01-demo.md:28\n\n### 其他\nx\n")
    result = run_cli("lint", str(skill))
    assert result.code == 0
    assert result.lines[-1] == "SUMMARY fail=0 warn=0 info=1"


def test_tests_file_missing_warns(run_cli: Callable[..., CliResult], skill: Path) -> None:
    """刪掉 tests/test-questions.md 時只報 WARN TESTS，exit 0，SUMMARY 的 warn 為 1。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    (skill / "tests" / "test-questions.md").unlink()
    result = run_cli("lint", str(skill))
    assert result.code == 0
    assert "WARN TESTS tests/test-questions.md:1 缺少 tests/test-questions.md" in result.lines
    assert result.lines[-1] == "SUMMARY fail=0 warn=1 info=0"


def test_summary_counts_and_exit_code_reflect_fail(
    run_cli: Callable[..., CliResult],
    skill: Path,
) -> None:
    """同時有一筆 FAIL（p.9 超出頁數）與一筆 WARN（缺測試題檔）時，SUMMARY 計數正確。

    預期最後一行是 fail=1、warn=1、info=0，而且只要有 FAIL 就 exit 1。

    Args:
        run_cli: 執行 scripts 下 CLI 的函式。
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    append(skill, CH, "- Bad (p.9)\n")
    (skill / "tests" / "test-questions.md").unlink()
    result = run_cli("lint", str(skill))
    assert result.code == 1
    assert result.lines[-1] == "SUMMARY fail=1 warn=1 info=0"


def test_distill_json_roundtrip_is_valid_json(skill: Path) -> None:
    """確認 fixture 產生的 distill.json 是合法 JSON 且 schema 為 1，排除測試資料本身寫錯。

    Args:
        skill: 能通過 lint 的最小 tutor skill 目錄。
    """
    assert json.loads((skill / "distill.json").read_text(encoding="utf-8"))["schema"] == 1
