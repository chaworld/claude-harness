"""doc-distiller 集中式 logging 設定。

提供 console + RotatingFileHandler 雙通道。診斷訊息走 logger，
使用者要看的結果行則由各腳本自行 print，兩者分開。
"""

from __future__ import annotations

import logging
import logging.handlers
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True  # 避免在已安裝的 skill 目錄留下 __pycache__
LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s %(filename)s:%(lineno)d %(message)s"
LOG_FILE_NAME = "doc-distiller.log"
MAX_LOG_BYTES = 1_000_000
LOG_BACKUP_COUNT = 3
_HANDLER_TAG = "_doc_distiller_handler"


def default_log_dir() -> Path:
    """回傳預設 log 目錄（系統暫存目錄下的 doc-distiller/logs）。

    Returns:
        預設的 log 目錄路徑。
    """
    return Path(tempfile.gettempdir()) / "doc-distiller" / "logs"


def _remove_own_handlers(root: logging.Logger) -> None:
    """移除先前由本模組掛上的 handler，避免重複呼叫造成重複輸出。

    Args:
        root: 要清理的 root logger。
    """
    for handler in list(root.handlers):
        if getattr(handler, _HANDLER_TAG, False):
            root.removeHandler(handler)
            handler.close()


def setup_logging(log_dir: Path | None = None) -> None:
    """設定 console（stderr，WARNING 以上）與檔案（DEBUG 以上）兩個通道。

    console 走 stderr 是為了讓 stdout 只留給使用者要看的結果行。
    log 目錄無法建立時只保留 console 並記一筆錯誤，不中斷主流程。

    Args:
        log_dir: log 檔目錄；None 時使用預設目錄。
    """
    root = logging.getLogger()
    _remove_own_handlers(root)
    root.setLevel(logging.DEBUG)
    formatter = logging.Formatter(LOG_FORMAT)

    console = logging.StreamHandler()
    console.setLevel(logging.WARNING)
    console.setFormatter(formatter)
    setattr(console, _HANDLER_TAG, True)
    root.addHandler(console)

    target_dir = log_dir if log_dir is not None else default_log_dir()
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        file_handler = logging.handlers.RotatingFileHandler(
            target_dir / LOG_FILE_NAME,
            maxBytes=MAX_LOG_BYTES,
            backupCount=LOG_BACKUP_COUNT,
            encoding="utf-8",
        )
    except OSError:
        root.exception("無法建立 log 檔於 %s，僅使用 console", target_dir)
        return
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(formatter)
    setattr(file_handler, _HANDLER_TAG, True)
    root.addHandler(file_handler)


def get_logger(name: str) -> logging.Logger:
    """取得指定名稱的 logger。

    Args:
        name: logger 名稱，通常傳入 ``__name__``。

    Returns:
        標準庫 Logger 物件。
    """
    return logging.getLogger(name)
