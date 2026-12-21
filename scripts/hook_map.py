"""hook 掛載對照表:讀 settings.json 的 hooks 與 agents 前言的 hooks,列出或產生對照表。

用法:
    python -X utf8 hook_map.py --list-json
    python -X utf8 hook_map.py --write
    python -X utf8 hook_map.py --check

--settings、--agents-dir、--out 預設指向正本;--tests-dir 指定找「對應測試」的資料夾。
agents 前言是 YAML,這裡只用標準庫逐行解析,不引入 PyYAML。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO_ROOT: Path = Path(__file__).resolve().parent.parent
DEFAULT_SETTINGS: Path = REPO_ROOT / "settings.json"
DEFAULT_AGENTS_DIR: Path = REPO_ROOT / "agents"
DEFAULT_OUT: Path = REPO_ROOT / "harness" / "hook-map.md"
DEFAULT_TESTS_DIR: Path = REPO_ROOT / "hooks" / "tests"
PYTHON_EXE: str = r"C:\Users\USER\AppData\Local\Programs\Python\Python312\python.exe"
SCRIPT_SUFFIXES: tuple[str, ...] = (".py", ".ps1")
HEADER: str = (
    "本檔由 scripts\\hook_map.py 產生,不要手改;"
    "改掛載請改 settings.json 或 agents 前言後重新產生。"
)
COLUMNS: tuple[str, ...] = (
    "事件", "matcher", "if", "腳本", "直譯器", "async", "來源", "對應測試",
)
_AGENT_KEY_RE = re.compile(r"^\s*(?:-\s+)?(matcher|command|if|async|type):\s*(.*?)\s*$")
_AGENT_EVENT_RE = re.compile(r"^\s{2}(\w+):\s*$")


def _unquote(value: str) -> str:
    """去掉字串頭尾成對的單引號或雙引號。

    Args:
        value: 原始字串。

    Returns:
        去引號後的字串。
    """
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def _find_script(tokens: list[str]) -> str | None:
    """從詞元清單找第一個副檔名是 .py 或 .ps1 的項目,轉成反斜線。

    Args:
        tokens: 直譯器之後的詞元。

    Returns:
        反斜線路徑;找不到回傳 None。
    """
    for token in tokens:
        cleaned = _unquote(token)
        if cleaned.lower().endswith(SCRIPT_SUFFIXES):
            return cleaned.replace("/", "\\")
    return None


def _make_entry(
    event: str,
    matcher: str | None,
    condition: str | None,
    tokens: list[str],
    is_async: bool | None,
    source: str,
) -> dict[str, object]:
    """組出一筆掛載紀錄。

    Args:
        event: 事件名稱。
        matcher: matcher 字串或 None。
        condition: if 條件或 None。
        tokens: 第一項是直譯器,其餘是參數。
        is_async: async 旗標或 None。
        source: `settings` 或 `agents/<檔名>`。

    Returns:
        含七個固定欄位的 dict。
    """
    return {
        "event": event,
        "matcher": matcher,
        "if": condition,
        "script": _find_script(tokens[1:]),
        "interpreter": _unquote(tokens[0]) if tokens else None,
        "async": is_async,
        "source": source,
    }


def parse_settings(settings_path: Path) -> list[dict[str, object]]:
    """讀 settings.json 的 hooks 區塊(statusLine 不算 hook)。

    Args:
        settings_path: settings.json 路徑。

    Returns:
        掛載紀錄清單,順序同檔案。

    Raises:
        OSError: 檔案讀不到。
        ValueError: JSON 格式錯誤。
    """
    data = json.loads(settings_path.read_text(encoding="utf-8-sig"))
    entries: list[dict[str, object]] = []
    for event, groups in (data.get("hooks") or {}).items():
        for group in groups:
            for hook in group.get("hooks", []):
                command = hook.get("command")
                if not command:
                    continue
                args = hook.get("args")
                tokens = [command, *args] if args else command.split()
                entries.append(
                    _make_entry(
                        event, group.get("matcher"), hook.get("if"),
                        tokens, hook.get("async"), "settings",
                    )
                )
    return entries


def parse_agent_hooks(text: str, file_name: str) -> list[dict[str, object]]:
    """解析 agents\\*.md 前言裡的 hooks。

    只認 `事件:` / `- matcher:` / `- type:` / `command:` / `if:` / `async:` 這幾種行,
    command 是「直譯器 參數… 腳本」的單一字串。

    Args:
        text: 整份 md 內容。
        file_name: 檔名,用來組 source 欄位。

    Returns:
        掛載紀錄清單。
    """
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return []
    front: list[str] = []
    for line in lines[1:]:
        if line.strip() == "---":
            break
        front.append(line)

    entries: list[dict[str, object]] = []
    source = f"agents/{file_name}"
    state: dict[str, object] = {"event": None, "matcher": None, "pending": None}

    def flush() -> None:
        """把暫存的 hook 項目寫入 entries。"""
        pending = state["pending"]
        if isinstance(pending, dict) and pending.get("command") and state["event"]:
            command = str(pending["command"])
            is_async = pending.get("async")
            entries.append(
                _make_entry(
                    str(state["event"]),
                    state["matcher"] if isinstance(state["matcher"], str) else None,
                    pending.get("if") if isinstance(pending.get("if"), str) else None,
                    command.split(),
                    None if is_async is None else str(is_async).lower() == "true",
                    source,
                )
            )
        state["pending"] = None

    in_hooks = False
    for line in front:
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip())
        if indent == 0:
            flush()
            in_hooks = line.startswith("hooks:")
            continue
        if not in_hooks:
            continue
        event_match = _AGENT_EVENT_RE.match(line)
        if event_match:
            flush()
            state["event"] = event_match.group(1)
            state["matcher"] = None
            continue
        key_match = _AGENT_KEY_RE.match(line)
        if not key_match:
            continue
        key, value = key_match.group(1), _unquote(key_match.group(2))
        if key == "matcher":
            flush()
            state["matcher"] = value
        elif key == "type" and line.lstrip().startswith("-"):
            flush()
            state["pending"] = {}
        else:
            if state["pending"] is None:
                state["pending"] = {}
            pending = state["pending"]
            if isinstance(pending, dict) and key != "type":
                pending[key] = value
    flush()
    return entries


def collect_hooks(settings_path: Path, agents_dir: Path) -> list[dict[str, object]]:
    """合併 settings 與 agents 前言的掛載清單。

    Args:
        settings_path: settings.json 路徑。
        agents_dir: agents 資料夾;不存在視為沒有 agents。

    Returns:
        settings 在前、agents(依檔名排序)在後的掛載紀錄清單。

    Raises:
        OSError: settings 讀不到。
        ValueError: settings JSON 格式錯誤。
    """
    entries = parse_settings(settings_path)
    if agents_dir.is_dir():
        for md_file in sorted(agents_dir.glob("*.md")):
            text = md_file.read_text(encoding="utf-8-sig")
            entries.extend(parse_agent_hooks(text, md_file.name))
    return entries


def _normalize_name(name: str) -> str:
    """小寫並把 `-` 視為 `_`,用來比對腳本與測試檔名。

    Args:
        name: 檔名或主檔名。

    Returns:
        正規化後的字串。
    """
    return name.lower().replace("-", "_")


def find_tests(script: str | None, tests_dir: Path) -> list[str]:
    """找檔名含該腳本主檔名的測試檔。

    Args:
        script: 腳本路徑。
        tests_dir: 測試資料夾。

    Returns:
        相對 tests_dir 的測試檔名(正斜線,已排序)。
    """
    if not script or not tests_dir.is_dir():
        return []
    stem = _normalize_name(Path(script.replace("\\", "/")).stem)
    found: list[str] = []
    for path in tests_dir.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in SCRIPT_SUFFIXES:
            continue
        if "__pycache__" in path.parts:
            continue
        if stem in _normalize_name(path.name):
            found.append(path.relative_to(tests_dir).as_posix())
    return sorted(found)


def _display_script(script: str | None) -> str:
    """腳本在 repo 底下就顯示相對路徑,讓產出與執行環境無關。

    Args:
        script: 反斜線絕對路徑。

    Returns:
        顯示用路徑。
    """
    if not script:
        return ""
    prefix = str(REPO_ROOT).lower() + "\\"
    if script.lower().startswith(prefix):
        return script[len(prefix):]
    return script


def _cell(value: object) -> str:
    """把欄位值轉成 Markdown 表格儲存格文字。

    Args:
        value: 欄位值。

    Returns:
        已跳脫 `|` 的字串;None 與 False 轉成空字串,True 轉成「是」。
    """
    if value is None or value is False:
        return ""
    if value is True:
        return "是"
    return str(value).replace("|", "\\|")


def render_markdown(entries: list[dict[str, object]], tests_dir: Path) -> str:
    """產生對照表 Markdown。

    Args:
        entries: 掛載清單。
        tests_dir: 找對應測試的資料夾。

    Returns:
        以 LF 換行、結尾有換行的完整內容。
    """
    lines = [HEADER, "", "| " + " | ".join(COLUMNS) + " |", "|" + "---|" * len(COLUMNS)]
    for entry in entries:
        script = entry["script"] if isinstance(entry["script"], str) else None
        interpreter = entry["interpreter"]
        if isinstance(interpreter, str):
            interpreter = Path(interpreter.replace("\\", "/")).name
        tests = ", ".join(find_tests(script, tests_dir))
        cells = [
            entry["event"], entry["matcher"], entry["if"], _display_script(script),
            interpreter, entry["async"], entry["source"], tests,
        ]
        lines.append("| " + " | ".join(_cell(c) for c in cells) + " |")
    return "\n".join(lines) + "\n"


def build_parser() -> argparse.ArgumentParser:
    """建立命令列參數解析器。

    Returns:
        設定好的 ArgumentParser。
    """
    parser = argparse.ArgumentParser(description="hook 掛載對照表")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--list-json", action="store_true", help="輸出掛載清單 JSON")
    mode.add_argument("--write", action="store_true", help="產生對照表檔")
    mode.add_argument("--check", action="store_true", help="比對既有對照表檔")
    parser.add_argument("--settings", type=Path, default=DEFAULT_SETTINGS)
    parser.add_argument("--agents-dir", type=Path, default=DEFAULT_AGENTS_DIR)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--tests-dir", type=Path, default=DEFAULT_TESTS_DIR)
    return parser


def main(argv: list[str] | None = None) -> int:
    """命令列進入點。

    Args:
        argv: 參數清單;None 時讀 sys.argv。

    Returns:
        exit code:0 正常,1 對照表不一致,2 讀不到或解析失敗。
    """
    sys.stdout.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    try:
        entries = collect_hooks(args.settings, args.agents_dir)
    except (OSError, ValueError) as exc:
        print(f"讀取掛載來源失敗:{exc}")
        return 2
    if args.list_json:
        print(json.dumps(entries, ensure_ascii=False, indent=2))
        return 0
    expected = render_markdown(entries, args.tests_dir)
    if args.write:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(expected, encoding="utf-8", newline="\n")
        print(f"已寫入 {args.out}(共 {len(entries)} 筆)")
        return 0
    try:
        current = args.out.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
    except OSError:
        current = None
    if current == expected:
        print(f"hook 對照表一致:{args.out}")
        return 0
    print(f"hook 對照表與 settings.json / agents 前言不一致:{args.out}")
    print(f"跑 {PYTHON_EXE} -X utf8 {REPO_ROOT}\\scripts\\hook_map.py --write")
    return 1


if __name__ == "__main__":
    sys.exit(main())
