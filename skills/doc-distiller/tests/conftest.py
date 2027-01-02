"""pytest 共用 fixture 與輔助工具：CLI 執行器、測試用 PDF 產生器與最小 skill 產生器。

所有 CLI 都以子行程黑箱執行（``python -I -B``），每次執行的命令列、exit code 與
stdout 都會追加到 %TEMP%\\doc-distiller\\test-logs\\pytest_<時間戳>.log 供事後查證。
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pymupdf
import pytest


sys.dont_write_bytecode = True  # 避免測試過程在 STAGE 產生 __pycache__
SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
CLI_TIMEOUT_SECONDS = 120
LOG_KEY = pytest.StashKey[Path]()

PAGE_TEXTS = [
    "Router forwards packets between networks using forwarding tables.",
    "Transport protocol provides reliable delivery with acknowledgement and retransmission.",
    "Congestion window grows during slow start until threshold is reached.",
]
BLANK_PAGE_TEXT = ""

SKILL_MD = """---
name: demo-skill
description: Demo skill used by the doc-distiller tests.
---

# Demo

Read chapters/ch01-demo.md for content and glossary.md for terms.
Figures live in source/ch01.pdf.
"""

GLOSSARY_MD = """# Glossary

| 中文 | 英文 | 縮寫 | 備註 |
|---|---|---|---|
| 路由器 | router |  |  |
| 確認 | acknowledgement | ACK |  |
"""

CHANGELOG_MD = "# CHANGELOG\n\n## v0.1\n\n- first version\n"
MAINTAINING_MD = "# MAINTAINING\n\nHow to maintain.\n"
TESTS_MD = "# tests\n\n| id | question |\n|---|---|\n| T01 | what is a router |\n"

CHAPTER_TUTOR = """# Chapter 1 Demo
來源：source/ch01.pdf｜demo version｜頁碼規則：PDF 頁碼

## 小節頁碼地圖
| 小節 | 頁碼 |
|---|---|
| 1.1 | p.1–2 |

## 核心觀念
### 1.1 Forwarding
1. Router forwards packets between networks. (p.1)
2. Transport protocol provides reliable delivery. (p.2)

## 易混淆對照
- Forwarding versus routing. (p.1)

## 解題步驟
1. Read the table. (p.1)

## 常見錯誤
- Mixing up layers. (p.2)

## 圖表索引
- Figure of congestion window. (p.3)

## 講義例題
- Example about slow start. (p.3)
"""

CHAPTER_REFERENCE = (
    CHAPTER_TUTOR.replace("## 解題步驟", "## 操作步驟").replace("## 講義例題", "## 範例")
)

DISTILL_JSON = """{
  "schema": 1,
  "mode": "%s",
  "language": "zh-TW",
  "sources": {"ch01": {"file": "source/ch01.pdf", "pages": 4}},
  "chapters": {"chapters/ch01-demo.md": "ch01"}
}
"""


@dataclass(frozen=True)
class CliResult:
    """一次 CLI 子行程執行的結果。

    Attributes:
        code: 子行程的 exit code。
        stdout: 以 UTF-8 解碼的標準輸出；無法解碼的位元組以替換字元取代。
        stderr: 以同樣方式解碼的標準錯誤輸出。
    """

    code: int
    stdout: str
    stderr: str

    @property
    def lines(self) -> list[str]:
        """把 stdout 依行切開並濾掉空白行，方便直接比對輸出內容。

        Returns:
            stdout 去掉空行（含只有空白字元的行）後的各行，順序不變。
        """
        return [line for line in self.stdout.splitlines() if line.strip()]


def pytest_configure(config: pytest.Config) -> None:
    """在測試開始前決定本次執行的 log 檔路徑，並存進 config.stash。

    log 目錄是 %TEMP%\\doc-distiller\\test-logs\\（不存在就建立），檔名帶執行當下的
    時間戳，讓每次 pytest 執行各寫一份 log。

    Args:
        config: pytest 設定物件；用它的 stash 保存 log 檔路徑，供 run_cli 讀取。
    """
    log_dir = Path(tempfile.gettempdir()) / "doc-distiller" / "test-logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    config.stash[LOG_KEY] = log_dir / f"pytest_{stamp}.log"


def pytest_terminal_summary(
    terminalreporter: object, exitstatus: int, config: pytest.Config
) -> None:
    """測試全部跑完後，在終端摘要的最後印出本次 log 檔路徑。

    Args:
        terminalreporter: pytest 的終端輸出器，用來多寫一行 ``test log: <路徑>``。
        exitstatus: pytest 的結束狀態碼；本 hook 用不到，只是簽名要求。
        config: pytest 設定物件，從 stash 取回 pytest_configure 存入的 log 檔路徑。
    """
    terminalreporter.write_line(f"test log: {config.stash[LOG_KEY]}")  # type: ignore[attr-defined]


def _append_log(path: Path, argv: list[str], result: CliResult) -> None:
    """把一次子行程執行的命令列、exit code 與 stdout 以 UTF-8 追加到 log 檔。

    每筆紀錄依序是 ``$ <命令列>``、``exit=<code>``、stdout 內容，最後以 ``---`` 分隔。

    Args:
        path: log 檔路徑。
        argv: 子行程的完整命令列參數。
        result: 該次執行結果；只記錄 exit code 與 stdout，不記錄 stderr。
    """
    with path.open("a", encoding="utf-8") as handle:
        handle.write(f"$ {' '.join(argv)}\nexit={result.code}\n{result.stdout}\n---\n")


@pytest.fixture
def run_cli(request: pytest.FixtureRequest, tmp_path: Path) -> Callable[..., CliResult]:
    """提供執行 scripts 目錄下 CLI 的函式，並把每次執行都記到本次 log 檔。

    回傳的函式以 ``python -I -B`` 執行 ``scripts/<script>.py``，並自動在參數最後加上
    ``--log-dir <tmp_path>/_applogs``，讓 CLI 自己的 log 寫進本測試的暫存目錄。

    Args:
        request: pytest 的 FixtureRequest，用來從 config.stash 取得本次 log 檔路徑。
        tmp_path: pytest 提供的本測試暫存目錄；CLI 的 log 寫到其下的 _applogs。

    Returns:
        ``run(script, *args)`` 函式：script 是不含 .py 的腳本名稱，args 是傳給 CLI
        的參數，呼叫後回傳 CliResult。
    """
    log_path: Path = request.config.stash[LOG_KEY]
    app_log_dir = tmp_path / "_applogs"

    def run(script: str, *args: str) -> CliResult:
        """以子行程執行 scripts/<script>.py，收集輸出並寫進 log 檔。

        Args:
            script: 不含 .py 的腳本名稱，例如 ``lint``、``pdf_dump``。
            *args: 依序傳給該 CLI 的命令列參數；``--log-dir`` 會自動附在最後。

        Returns:
            含 exit code，以及以 UTF-8 解碼的 stdout、stderr 的 CliResult。

        Raises:
            subprocess.TimeoutExpired: 子行程執行超過 CLI_TIMEOUT_SECONDS（120 秒）時。
        """
        script_path = str(SCRIPTS_DIR / f"{script}.py")
        argv = [sys.executable, "-I", "-B", script_path, *args, "--log-dir", str(app_log_dir)]
        done = subprocess.run(
            argv, capture_output=True, timeout=CLI_TIMEOUT_SECONDS, check=False
        )
        result = CliResult(
            done.returncode,
            done.stdout.decode("utf-8", errors="replace"),
            done.stderr.decode("utf-8", errors="replace"),
        )
        _append_log(log_path, argv, result)
        return result

    return run


def write_pdf(path: Path, texts: list[str]) -> Path:
    """用 pymupdf 產生測試用 PDF：每個字串各占一頁，從座標 (72, 72) 開始寫入。

    空字串的頁面不寫任何文字，會產生沒有文字層的空白頁。

    Args:
        path: PDF 的輸出路徑；父目錄必須已經存在。
        texts: 每一頁要寫入的英文文字，清單長度就是頁數。

    Returns:
        寫好的 PDF 路徑（即傳入的 path）。
    """
    doc = pymupdf.open()
    for text in texts:
        page = doc.new_page()
        if text:
            page.insert_text((72, 72), text)
    doc.save(path)
    doc.close()
    return path


@pytest.fixture
def make_pdf() -> Callable[[Path, list[str] | None], Path]:
    """提供產生測試 PDF 的函式，預設內容是 3 頁英文文字加 1 頁空白頁。

    Returns:
        ``make(path, texts=None)`` 函式：先建立父目錄再寫出 PDF，並回傳 PDF 路徑。
    """

    def make(path: Path, texts: list[str] | None = None) -> Path:
        """在指定路徑建立測試 PDF，必要時先建立父目錄。

        Args:
            path: PDF 的輸出路徑。
            texts: 每頁的文字；None 時使用 PAGE_TEXTS 三頁文字加一頁空白頁，共 4 頁。

        Returns:
            寫好的 PDF 路徑。
        """
        path.parent.mkdir(parents=True, exist_ok=True)
        return write_pdf(path, texts if texts is not None else [*PAGE_TEXTS, BLANK_PAGE_TEXT])

    return make


@pytest.fixture
def make_skill() -> Callable[..., Path]:
    """提供在指定目錄建立一份能通過 lint 的最小 skill 的函式。

    Returns:
        ``make(root, mode="tutor", with_json=True)`` 函式，回傳建好的 skill 根目錄。
    """

    def make(root: Path, mode: str = "tutor", with_json: bool = True) -> Path:
        """在 root 下建立一份能通過 lint 的最小 skill，所有文字檔都以 LF 換行寫入。

        內容有 SKILL.md、glossary.md、CHANGELOG.md、MAINTAINING.md、
        tests/test-questions.md、4 頁的 source/ch01.pdf（3 頁文字加 1 頁空白頁），
        以及共 27 行的 chapters/ch01-demo.md，所以測試追加的內容會從第 28 行開始。

        Args:
            root: skill 根目錄；其下的 chapters、source、tests 子目錄必須尚未存在。
            mode: ``"tutor"`` 時章節檔使用講義版標題（解題步驟、講義例題），其他值使用
                reference 版標題（操作步驟、範例）；同時寫進 distill.json 的 mode 欄位。
            with_json: True 時另外寫入 distill.json（記載來源 PDF 共 4 頁）；False 時不寫，
                讓 lint 自行從章節標題推斷模式。

        Returns:
            建好的 skill 根目錄（即傳入的 root）。
        """
        (root / "chapters").mkdir(parents=True)
        (root / "source").mkdir()
        (root / "tests").mkdir()
        write_pdf(root / "source" / "ch01.pdf", [*PAGE_TEXTS, BLANK_PAGE_TEXT])
        chapter = CHAPTER_TUTOR if mode == "tutor" else CHAPTER_REFERENCE
        files = {
            "SKILL.md": SKILL_MD,
            "glossary.md": GLOSSARY_MD,
            "CHANGELOG.md": CHANGELOG_MD,
            "MAINTAINING.md": MAINTAINING_MD,
            "chapters/ch01-demo.md": chapter,
            "tests/test-questions.md": TESTS_MD,
        }
        if with_json:
            files["distill.json"] = DISTILL_JSON % mode
        for rel, content in files.items():
            (root / rel).write_text(content, encoding="utf-8", newline="\n")
        return root

    return make
