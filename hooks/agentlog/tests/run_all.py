"""測試入口：跑 unittest discover，並把完整輸出（含每個測試名稱與結果）寫進 tests/logs/。

用法：
    python -X utf8 run_all.py

exit code 與測試結果一致（全綠才是 0）；測試全綠但清理檢查失敗（沙箱刪不掉、有
``agentlog-test-*`` 殘留、或在專案目錄底下新產生了 ``__pycache__``）時同樣回傳非 0。
"""
from __future__ import annotations

import datetime
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

# G4（2026-09-26 第 3 輪追加）：hooks\agentlog 整個可能被收進 .claude 的 git，跑測試不能在
# 那裡留下 __pycache__；本行程自己不寫 bytecode，子行程另外用 PYTHONDONTWRITEBYTECODE 關掉。
sys.dont_write_bytecode = True

_TEST_SANDBOX_GLOB = "agentlog-test-*"
_RMTREE_ATTEMPTS = 5
_RMTREE_RETRY_SECONDS = 0.5


def _remove_tree(path: Path) -> bool:
    """盡力刪除整個目錄（Windows 防毒偶爾會短暫鎖住新檔，所以重試幾次）。

    Returns:
        刪完之後這個目錄是否確實已經不存在。
    """
    for _ in range(_RMTREE_ATTEMPTS):
        shutil.rmtree(path, ignore_errors=True)
        if not path.exists():
            return True
        time.sleep(_RMTREE_RETRY_SECONDS)
    return not path.exists()


def main() -> int:
    """執行 ``unittest discover -v``，把輸出同時印到終端與 log 檔，回傳測試結果的 exit code。

    ``unittest discover`` 把每個 ``test_*.py`` 當成裸模組匯入（例如 ``test_classification``，
    不是 ``tests.test_classification``），這代表 ``tests/__init__.py`` 的 sys.path 早期綁定
    完全不會被執行到；``import agentlog`` 能不能成功，只取決於子行程的 cwd 或 PYTHONPATH 是否
    含有專案根目錄。這裡明確把兩者都釘死，不依賴呼叫者當下的工作目錄。

    R8（2026-09-26 第 2 次隔離修正）：在 %TEMP% 底下建一個這次測試專用的沙箱根目錄，
    設定環境變數 ``AGENTLOG_SANDBOX``（agentlog.py 寫入層的硬性邊界，見
    :func:`agentlog.guard_write_path`）與 ``TEMP``/``TMP``（讓 ``tempfile.mkdtemp()``——
    也就是 ``tests/_helpers.py`` 的 ``make_sandbox()``——自動把每個測試自己的沙盒建在
    這個根目錄底下），子行程（unittest 本身與它 spawn 出來的任何行程）都會繼承。
    測試跑完不論成功失敗都會清掉這個沙箱根目錄。

    F6（2026-09-26 第 3 輪修正）：清掉之前先數沙箱根目錄裡還剩幾個 ``agentlog-test-*``
    （每個測試的 tearDown 本來就該刪乾淨，剩下的就是 handle 洩漏）；清掉之後再確認沙箱
    根目錄真的不在了、真實 %TEMP% 也沒有多出任何 ``agentlog-test-*``。G4：子行程設
    ``PYTHONDONTWRITEBYTECODE=1``，並比對跑前跑後專案目錄底下的 ``__pycache__``。四項結果
    都寫進 log，任一項不合格就讓 exit code 變成非 0。
    """
    tests_dir = Path(__file__).resolve().parent
    project_root = tests_dir.parent
    logs_dir = tests_dir / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    log_path = logs_dir / f"{timestamp}.log"

    env = dict(os.environ)
    existing_pythonpath = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = (
        str(project_root)
        if not existing_pythonpath
        else f"{project_root}{os.pathsep}{existing_pythonpath}"
    )
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    pycache_before = set(project_root.rglob("__pycache__"))

    real_temp = Path(tempfile.gettempdir())
    test_dirs_before = {p.name for p in real_temp.glob(_TEST_SANDBOX_GLOB)}
    sandbox_root = real_temp / f"agentlog-sandbox-{timestamp}-{uuid.uuid4().hex[:8]}"
    sandbox_root.mkdir(parents=True, exist_ok=True)
    env["AGENTLOG_SANDBOX"] = str(sandbox_root)
    # 整套測試不准連網：公開 repo 防護的網路函式在這個變數存在時不建立任何連線。
    env["AGENTLOG_NO_NETWORK"] = "1"
    env["TEMP"] = str(sandbox_root)
    env["TMP"] = str(sandbox_root)

    cmd = [sys.executable, "-X", "utf8", "-m", "unittest", "discover", "-s", str(tests_dir), "-v"]
    try:
        result = subprocess.run(cmd, capture_output=True, cwd=str(project_root), env=env)
    finally:
        leaked = sorted(p.name for p in sandbox_root.glob(_TEST_SANDBOX_GLOB))
        sandbox_removed = _remove_tree(sandbox_root)
    test_dirs_after = {p.name for p in real_temp.glob(_TEST_SANDBOX_GLOB)}
    new_in_real_temp = sorted(test_dirs_after - test_dirs_before)
    pycache_after = set(project_root.rglob("__pycache__"))
    new_pycache = sorted(str(p.relative_to(project_root)) for p in pycache_after - pycache_before)
    cleanup_ok = sandbox_removed and not leaked and not new_in_real_temp and not new_pycache

    stdout_text = result.stdout.decode("utf-8", errors="replace")
    stderr_text = result.stderr.decode("utf-8", errors="replace")
    cleanup_report = (
        f"清理檢查：沙箱根目錄{'已刪除' if sandbox_removed else '刪不掉（仍殘留）'}；"
        f"tearDown 後仍殘留的 {_TEST_SANDBOX_GLOB} 沙盒 {len(leaked)} 個；"
        f"本次在 {real_temp} 新增的 {_TEST_SANDBOX_GLOB} 目錄 {len(new_in_real_temp)} 個；"
        f"本次在專案目錄新增的 __pycache__ {len(new_pycache)} 個"
        f"{'' if cleanup_ok else '（' + '、'.join(leaked + new_in_real_temp + new_pycache) + '）'}\n"
    )
    exit_code = result.returncode if cleanup_ok else (result.returncode or 1)
    combined = (
        f"command: {' '.join(cmd)}\n"
        f"started: {timestamp}\n"
        f"AGENTLOG_SANDBOX: {sandbox_root}\n"
        f"{'-' * 70}\n"
        f"{stdout_text}\n{stderr_text}\n"
        f"{'-' * 70}\n"
        f"{cleanup_report}"
        f"unittest exit code: {result.returncode}\n"
        f"exit code: {exit_code}\n"
    )
    log_path.write_text(combined, encoding="utf-8", newline="\n")

    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):  # noqa: BLE001 -- 輸出串流不支援 reconfigure 時沿用預設編碼即可，不影響測試結果
        pass
    print(combined)
    print(f"log 已寫入：{log_path}")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
