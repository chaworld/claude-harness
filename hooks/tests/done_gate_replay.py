"""done_gate_replay.py -- 用歷史 transcript 重播完成閘的判定,量誤擋率。

用法:python -X utf8 done_gate_replay.py --since 2026-11-25 --out <md 路徑>
         [--projects <目錄>] [--seed 20261203] [--sample 20]
掃 <projects>\\*\\*.jsonl(只取修改時間在 since 之後的主 transcript,不含子代理檔),
逐回合呼叫 done_gate.evaluate(與 hook 同一個判定函式),輸出總數與固定 seed 的 would-block 抽樣。
不呼叫 LLM,除了 --out 不改任何檔。契約檔以「現在」磁碟上的內容判定(歷史檔案可能已不存在)。
"""
import argparse
import datetime
import glob
import os
import random
import re
import sys
import time
from dataclasses import dataclass

HOOKS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HOOKS_DIR)
import done_gate  # noqa: E402

DEFAULT_PROJECTS = os.path.join(os.path.dirname(HOOKS_DIR), 'projects')
MAX_FILES_SHOWN = 5
MAX_CMDS_SHOWN = 5
CMD_CHARS = 100


@dataclass
class Hit:
    """一個 would-block 回合。"""

    session: str
    start: str
    files: list[str]
    commands: list[str]
    pending: list[str]


def scan_file(path: str, cache: done_gate.ContractCache) -> tuple[int, int, list[Hit]]:
    """逐行順向掃一個 transcript,對每個回合套用 done_gate.evaluate。

    Args:
        path: transcript 路徑。
        cache: 契約檔查詢快取。

    Returns:
        (回合數, 有改到有專屬測試的檔的回合數, would-block 回合清單)。
    """
    turns = touched = 0
    hits: list[Hit] = []
    start: str | None = None
    events: list[done_gate.Event] = []
    in_turn = False

    def close_turn() -> None:
        nonlocal touched
        if not in_turn:
            return
        verdict = done_gate.evaluate(events, cache)
        if verdict.files:
            touched += 1
        if verdict.violation:
            hits.append(Hit(os.path.basename(path), start or '?', verdict.files,
                            verdict.later_shell, verdict.pending_files))

    with open(path, 'rb') as handle:
        for raw in handle:
            found = done_gate.classify_line(raw.rstrip(b'\r\n'))
            if found is None:
                continue
            if found[0] == 'user':
                close_turn()
                turns += 1
                in_turn = True
                start = found[1]  # type: ignore[assignment]
                events = []
            elif in_turn:
                events.extend(found[1])  # type: ignore[arg-type]
    close_turn()
    return turns, touched, hits


def _short(command: str) -> str:
    """指令摘要:空白壓成單一空格,截 CMD_CHARS 字。"""
    return re.sub(r'\s+', ' ', command).strip()[:CMD_CHARS]


def render(args: argparse.Namespace, n_files: int, turns: int, touched: int,
           hits: list[Hit], seconds: float) -> str:
    """產生 Markdown 報告。"""
    rng = random.Random(args.seed)
    sample = rng.sample(hits, min(args.sample, len(hits)))
    lines = [
        '# 完成閘重播報告',
        '',
        '- 產生時間:' + datetime.datetime.now().astimezone().isoformat(timespec='seconds'),
        '- 參數:since=%s、projects=%s、seed=%d、sample=%d'
        % (args.since, args.projects, args.seed, args.sample),
        '- 耗時:%.1f 秒' % seconds,
        '',
        '| 項目 | 數量 |',
        '|---|---|',
        '| 掃描的 transcript 檔數 | %d |' % n_files,
        '| 總回合數 | %d |' % turns,
        '| 有改到「有專屬測試的檔」的回合數 | %d |' % touched,
        '| would-block 回合數 | %d |' % len(hits),
        '',
        '## would-block 抽樣(%d 筆,共 %d 筆)' % (len(sample), len(hits)),
        '',
    ]
    for i, hit in enumerate(sample, 1):
        shown = hit.files[:MAX_FILES_SHOWN]
        more = ' 等 %d 個' % (len(hit.files) - MAX_FILES_SHOWN) \
            if len(hit.files) > MAX_FILES_SHOWN else ''
        lines.append('### %d. %s @ %s' % (i, hit.session, hit.start))
        lines.append('- 被改的檔:' + '; '.join(shown) + more)
        lines.append('- 仍未驗的檔:' + '; '.join(hit.pending[:MAX_FILES_SHOWN]))
        if hit.commands:
            lines.append('- 最後一次改檔之後的 Bash/PowerShell 指令(前 %d 條,每條 %d 字內):'
                         % (MAX_CMDS_SHOWN, CMD_CHARS))
            lines.extend('  - `' + _short(c).replace('`', "'") + '`'
                         for c in hit.commands[:MAX_CMDS_SHOWN])
        else:
            lines.append('- 最後一次改檔之後沒有任何 Bash/PowerShell 指令')
        lines.append('')
    return '\n'.join(lines)


def main() -> int:
    """命令列進入點。"""
    parser = argparse.ArgumentParser(description='完成閘歷史重播')
    parser.add_argument('--since', required=True, help='YYYY-MM-DD,只取此日之後修改的檔')
    parser.add_argument('--projects', default=DEFAULT_PROJECTS)
    parser.add_argument('--out', required=True)
    parser.add_argument('--seed', type=int, default=20261203)
    parser.add_argument('--sample', type=int, default=20)
    args = parser.parse_args()
    since_ts = datetime.datetime.strptime(args.since, '%Y-%m-%d').timestamp()
    started = time.time()
    paths = sorted(p for p in glob.glob(os.path.join(args.projects, '*', '*.jsonl'))
                   if os.path.getmtime(p) >= since_ts
                   and not done_gate.ISOLATED_CWD_RE.search(os.path.basename(os.path.dirname(p))))
    cache: done_gate.ContractCache = {}
    turns = touched = 0
    hits: list[Hit] = []
    for path in paths:
        t, c, h = scan_file(path, cache)
        turns += t
        touched += c
        hits.extend(h)
    report = render(args, len(paths), turns, touched, hits, time.time() - started)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, 'w', encoding='utf-8', newline='\n') as handle:
        handle.write(report)
    print('files=%d turns=%d touched=%d would_block=%d seconds=%.1f'
          % (len(paths), turns, touched, len(hits), time.time() - started))
    return 0


if __name__ == '__main__':
    sys.exit(main())
