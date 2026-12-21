"""純 Python 的 PowerShell 結構檢查(fast tier 用,免付 pwsh 冷啟動 ~330ms)。

只檢查「必定是語法錯」的結構問題:括號 ( ) { } [ ] 不成對、字串或 here-string 未結束、
區塊註解未結束。pwsh 的完整語法解析留在 test tier(scripts/tests/parse-check.ps1)。
處理:單/雙引號字串、雙引號內的 $( ) 子運算式(可巢狀)、here-string(@' '@ / @" "@,結尾須在行首)、
# 行註解、<# #> 區塊註解、反引號跳脫。
"""

from __future__ import annotations

PAIRS = {")": "(", "}": "{", "]": "["}


def check(text: str) -> tuple[int, str] | None:
    """回傳第一個結構錯誤 (行號, 說明);沒有錯誤回傳 None。"""
    i, n, line = 0, len(text), 1
    # 堆疊元素:(種類, 開啟行號);種類為 ( { [ 或 '$(' (雙引號字串內的子運算式)
    stack: list[tuple[str, int]] = []
    # 字串狀態堆疊:雙引號字串內可開 $( ),其內又可再開字串
    mode: list[str] = ["code"]

    def at_line_start(pos: int) -> bool:
        """pos 前面到行首之間只有空白時回傳 True。"""
        j = pos - 1
        while j >= 0 and text[j] in " \t":
            j -= 1
        return j < 0 or text[j] == "\n"

    while i < n:
        c = text[i]
        if c == "\n":
            line += 1
            i += 1
            continue
        m = mode[-1]
        if m == "dq":  # 雙引號字串
            if c == "`":
                if i + 1 < n and text[i + 1] == "\n":
                    line += 1
                i += 2
                continue
            if c == '"' or c in "“”„":
                if i + 1 < n and text[i + 1] == '"':
                    i += 2
                    continue
                mode.pop()
                i += 1
                continue
            if c == "$" and i + 1 < n and text[i + 1] == "(":
                stack.append(("$(", line))
                mode.append("code")
                i += 2
                continue
            i += 1
            continue
        if m == "sq":
            if c == "'" or c in "‘’":
                if i + 1 < n and text[i + 1] == "'":
                    i += 2
                    continue
                mode.pop()
            i += 1
            continue
        if m in ("hsq", "hdq"):
            q = "'" if m == "hsq" else '"'
            if c == q and i + 1 < n and text[i + 1] == "@" and at_line_start(i):
                if i > 0 and text[i - 1] != "\n":
                    # pwsh: WhitespaceBeforeHereStringFooter
                    return line, "whitespace before here-string terminator"
                mode.pop()
                i += 2
                continue
            if m == "hdq" and c == "$" and i + 1 < n and text[i + 1] == "(":
                stack.append(("$(", line))
                mode.append("code")
                i += 2
                continue
            if m == "hdq" and c == "`":
                i += 2
                continue
            i += 1
            continue
        if m == "block":
            if c == "#" and i + 1 < n and text[i + 1] == ">":
                mode.pop()
                i += 2
                continue
            i += 1
            continue
        # code 模式
        if c == "`":
            if i + 1 < n and text[i + 1] == "\n":
                line += 1
            i += 2
            continue
        if c == "<" and i + 1 < n and text[i + 1] == "#":
            mode.append("block")
            i += 2
            continue
        if c == "#":
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        if c == "@" and i + 1 < n and text[i + 1] in "'\"":
            k = i + 2
            while k < n and text[k] in " \t":
                k += 1
            if k < n and text[k] in "\r\n":
                mode.append("hsq" if text[i + 1] == "'" else "hdq")
                i = k
                continue
        if c == "'" or c in "‘’":
            mode.append("sq")
            stack.append(("'", line))
            stack.pop()
            i += 1
            continue
        if c == '"' or c in "“”„":
            mode.append("dq")
            i += 1
            continue
        if c in "({[":
            stack.append((c, line))
        elif c in ")}]":
            if not stack:
                return line, f"unmatched '{c}'"
            top, ol = stack[-1]
            want = PAIRS[c]
            if top == "$(" and c == ")":
                stack.pop()
                mode.pop()  # 回到外層雙引號字串
            elif top == want:
                stack.pop()
            else:
                return line, f"'{c}' closes '{top}' opened at line {ol}"
        i += 1

    m = mode[-1]
    if m in ("dq", "sq"):
        return line, "unterminated string"
    if m in ("hsq", "hdq"):
        return line, "unterminated here-string (terminator must start the line)"
    if m == "block":
        return line, "unterminated <# block comment"
    if stack:
        top, ol = stack[-1]
        return ol, f"'{top}' opened here is never closed"
    return None
