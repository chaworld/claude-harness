"""agent_model_guard.py -- PreToolUse hook (Agent|Task)。

規則:
  - tool_input.subagent_type 為 code-test,且 model 有值又不是 sonnet(不分大小寫)→ exit 2。
  - model 不分大小寫含 fable(任何 subagent_type)→ exit 2。
  - 其餘一律 exit 0:沒帶 model、別的 subagent_type、stdin 讀不到、JSON 壞掉、欄位缺漏、
    未預期例外(fail-open)。
設計:docs\\designs\\2026-12-02-hook-python-改寫.md。
"""
from __future__ import annotations

import json
import re
import sys
from typing import Any

# 對應 .ps1 32 行 `$model -match '(?i)fable'`
FABLE_RX = re.compile(r'fable', re.IGNORECASE)

CODE_TEST_MSG = (
    'BLOCKED by agent-model-guard: code-test 固定 sonnet(30-templates T7)。'
    '這次派工帶了 model:"{model}";請改成 model:"sonnet",'
    '或拿掉 model 參數(沿用 agents\\code-test.md 前言的 sonnet)。'
)
FABLE_MSG = (
    'Fable 只任主對話指揮官,不得作為 subagent 的 model(harness\\10-dispatch.md §3.5);'
    '請改用 opus、sonnet 或 haiku。'
)


def _as_text(value: Any) -> str:
    """對應 PowerShell 的 `[string]$x`:None 變空字串,其他轉成字串。"""
    if value is None:
        return ''
    return value if isinstance(value, str) else str(value)


def evaluate(payload: Any) -> str | None:
    """依事件內容判斷是否擋下。

    Args:
        payload: stdin 解析出的 JSON。

    Returns:
        要寫到 stderr 的擋下訊息;放行則為 None。
    """
    if not isinstance(payload, dict):
        return None
    tool_input = payload.get('tool_input')
    if not isinstance(tool_input, dict):
        return None
    subagent_type = _as_text(tool_input.get('subagent_type'))
    model = _as_text(tool_input.get('model')).strip()
    # PowerShell 的 -eq / -ne 不分大小寫,所以兩邊都轉小寫比較。
    if subagent_type.lower() == 'code-test' and model != '' and model.lower() != 'sonnet':
        return CODE_TEST_MSG.format(model=model)
    if FABLE_RX.search(model):
        return FABLE_MSG
    return None


def main() -> int:
    """hook 進入點;任何例外都放行(fail-open)。

    Returns:
        結束代碼:0 放行、2 擋下。
    """
    try:
        raw = sys.stdin.buffer.read().decode('utf-8-sig', errors='replace')
        if not raw:
            return 0
        message = evaluate(json.loads(raw))
        if message is None:
            return 0
        sys.stderr.buffer.write((message + '\n').encode('utf-8'))
        sys.stderr.buffer.flush()
        return 2
    except Exception:  # noqa: BLE001 -- 設計規定:未預期例外一律放行
        return 0


if __name__ == '__main__':
    sys.exit(main())
