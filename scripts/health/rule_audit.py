"""守衛規則稽核:從對話紀錄重建每條守衛規則的觸發次數與抽樣,並測試規則依據是否還成立。

設計:C:\\Users\\USER\\.claude\\docs\\designs\\2026-12-21-守衛規則循環.md
用法:python -X utf8 rule_audit.py [--days 7] [--projects-dir DIR] [--rules FILE]
      [--out-dir DIR] [--json FILE] [--offline]
輸出:<out-dir>\\rules-<今天>.md;--json 另寫摘要(health_check.py 讀它登記 R0–R3)。
只讀對話紀錄與登錄表;依據指令照登錄表執行(會自己清掉暫存檔)。結束碼:0 成功,2 登錄表有誤。
"""
import argparse
import bisect
import datetime as dt
import json
import locale
import logging
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from collections.abc import Iterator

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_telemetry import iso_week, parse_ts, tool_uses  # noqa: E402

LOG = logging.getLogger('rule_audit')
HERE = os.path.dirname(os.path.abspath(__file__))
CLAUDE_DIR = os.path.dirname(os.path.dirname(HERE))
CHANGELOG_URL = 'https://code.claude.com/docs/en/changelog.md'
FETCH_TIMEOUT = 30
CMD_TIMEOUT = 30
SAMPLES = 3
DEDUP_SECONDS = 120
SKIP_PATH = re.compile(r'scratch|Temp-claude|eval|bench', re.I)
SKIP_SESSION = ('verify-', 'verif-')
LINE_MARKERS = (b'"tool_use"', b'"hook_', b'Stop hook feedback', b'hook error')
INJECT_EVENTS = {'SessionStart', 'SubagentStart'}
PRE_BLOCK = re.compile(r'(?m)^PreToolUse:\w+ hook error: \[([^\]\n]*)\]:\s*')
STOP_HEADER = re.compile(r'\[([^\]\n]*)\]:\s*')
SCRIPT_MARK = re.compile(r'\.(?:py|ps1|cmd)\b|hooks[\\/]', re.I)
VERSION_LINE = re.compile(r'^\*\*(\d+\.\d+\.\d+)\*\*\s*$')
WS = re.compile(r'\s+')
PREMISE_TYPES = {'none', 'cmd', 'claude'}


class RuleFileError(ValueError):
    """登錄表讀不到或格式不對。"""


def load_rules(path: str) -> list[dict]:
    """讀登錄表並檢查格式。

    Args:
        path: rules.json 路徑。

    Returns:
        規則清單。

    Raises:
        RuleFileError: 檔案讀不到、不是合法 JSON,或欄位不齊。
    """
    try:
        with open(path, encoding='utf-8') as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        raise RuleFileError(f'讀不到登錄表 {path}:{exc}') from exc
    rules = data.get('rules') if isinstance(data, dict) else None
    if not isinstance(rules, list) or not rules:
        raise RuleFileError('登錄表沒有 rules 清單')
    seen: set[str] = set()
    for rule in rules:
        rid = rule.get('id') if isinstance(rule, dict) else None
        if not isinstance(rid, str) or not rid or rid in seen:
            raise RuleFileError(f'規則 id 空白或重複:{rid!r}')
        seen.add(rid)
        match = rule.get('match')
        if not (isinstance(match, list) and match and all(isinstance(m, str) and m for m in match)):
            raise RuleFileError(f'{rid}:match 必須是非空字串清單')
        bad_status = rule.get('status') not in ('active', 'retired')
        if bad_status or not isinstance(rule.get('guard'), str):
            raise RuleFileError(f'{rid}:status 或 guard 不對')
        premise = rule.get('premise')
        kind = premise.get('type') if isinstance(premise, dict) else None
        if kind not in PREMISE_TYPES:
            raise RuleFileError(f'{rid}:premise.type 必須是 {sorted(PREMISE_TYPES)}')
        if kind == 'cmd' and not (isinstance(premise.get('argv'), list) and premise.get('expect')):
            raise RuleFileError(f'{rid}:cmd 依據要有 argv 與 expect')
        if kind == 'claude' and not (premise.get('verified_version') and premise.get('keywords')):
            raise RuleFileError(f'{rid}:claude 依據要有 verified_version 與 keywords')
    return rules


def transcript_files(projects_dir: str, since: dt.datetime) -> list[str]:
    """列出修改時間在 since 之後、而且不是評測或暫存工作區的對話紀錄。"""
    out = []
    cut = since.timestamp()
    for base, _dirs, files in os.walk(projects_dir):
        if SKIP_PATH.search(base):
            continue
        for name in files:
            path = os.path.join(base, name)
            if name.endswith('.jsonl') and os.path.getmtime(path) >= cut:
                out.append(path)
    return sorted(out)


def _tool_summary(block: dict) -> str:
    """把 tool_use 區塊壓成一行摘要。"""
    inp = block.get('input') or {}
    detail = inp.get('command') or inp.get('file_path') or inp.get('subagent_type') or ''
    return f"{block.get('name')}: " + re.sub(r'\s+', ' ', str(detail))[:200]


def _block_text(content: object) -> str:
    """tool_result 的 content 轉文字。"""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return ' '.join(str(b.get('text', '')) for b in content if isinstance(b, dict))
    return ''


def guard_texts(obj: dict) -> list[tuple[str, str, str]]:
    """從一行紀錄取出守衛訊息。

    Args:
        obj: 對話紀錄的一行。

    Returns:
        (來源, 觸發的 toolUseID, 訊息文字) 清單;不是守衛訊息就回空清單。
    """
    att = obj.get('attachment') or {}
    kind, event = att.get('type', ''), att.get('hookEvent', '')
    tid = str(att.get('toolUseID', ''))
    if kind == 'hook_blocking_error' and event not in INJECT_EVENTS:
        err = att.get('blockingError')
        text = err.get('blockingError', '') if isinstance(err, dict) else ''
        return [(event or 'hook', tid, re.sub(r'^\[[^\]\n]*\]:\s*', '', str(text)))]
    if kind == 'hook_success' and event in ('PreToolUse', 'PostToolUse'):
        try:
            hso = json.loads(str(att.get('stdout', ''))).get('hookSpecificOutput') or {}
        except (ValueError, AttributeError):
            return []
        text = hso.get('permissionDecisionReason') if hso.get('permissionDecision') == 'deny' \
            else hso.get('additionalContext')
        return [(event, tid, str(text))] if text else []
    content = (obj.get('message') or {}).get('content')
    if obj.get('type') != 'user':
        return []
    if isinstance(content, str) and content.startswith('Stop hook feedback'):
        return [('Stop', '', seg) for seg in _stop_segments(content)]
    found = []
    for block in content if isinstance(content, list) else []:
        if isinstance(block, dict) and block.get('type') == 'tool_result' and block.get('is_error'):
            text = _block_text(block.get('content'))
            if not text.startswith('PreToolUse:'):
                continue  # 指令輸出裡剛好印出這種字串的不算(例如 grep 對話紀錄)
            heads = list(PRE_BLOCK.finditer(text))
            for i, head in enumerate(heads):
                end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
                found.append(('PreToolUse', str(block.get('tool_use_id', '')),
                              text[head.end():end]))
    return found


def _stop_segments(content: str) -> list[str]:
    """把 Stop hook feedback 依「[指令]:」切段;指令不是腳本的段落(例如目標判定)略過。"""
    body = content.split(':', 1)[1] if ':' in content else content
    heads = list(STOP_HEADER.finditer(body))
    if not heads:
        return [body.strip()]
    segs = []
    for i, head in enumerate(heads):
        if SCRIPT_MARK.search(head.group(1)):
            end = heads[i + 1].start() if i + 1 < len(heads) else len(body)
            segs.append(body[head.end():end].strip())
    return segs


def scan_file(path: str, since_iso: str) -> Iterator[dict]:
    """掃一個對話紀錄檔,逐筆產出守衛訊息(含觸發的工具呼叫與之後兩個)。"""
    tools: dict[str, str] = {}
    order: list[int] = []
    summaries: list[str] = []
    events: list[dict] = []
    with open(path, 'rb') as fh:
        for no, raw in enumerate(fh, 1):
            if not any(m in raw for m in LINE_MARKERS):
                continue
            try:
                obj = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(obj, dict):
                continue
            if obj.get('type') == 'assistant':
                for block in tool_uses(obj):
                    tools[str(block.get('id'))] = _tool_summary(block)
                    order.append(no)
                    summaries.append(_tool_summary(block))
                continue
            ts = str(obj.get('timestamp', ''))
            session = str(obj.get('sessionId', ''))
            if ts < since_iso or session.startswith(SKIP_SESSION):
                continue
            for source, tid, text in guard_texts(obj):
                if text.strip():
                    events.append({'line': no, 'ts': ts, 'session': session, 'source': source,
                                   'tid': tid, 'text': text, 'file': path})
    for ev in events:
        pos = bisect.bisect_right(order, ev['line'])
        ev['trigger'] = tools.get(ev.pop('tid'), '')
        ev['after'] = summaries[pos:pos + 2]
        yield ev


def split_segments(text: str) -> list[str]:
    """字元完整性一次會列好幾條問題,依行首的 [char-integrity] 切開。"""
    return [s for s in re.split(r'\n(?=\[char-integrity\])', text) if s.strip()]


def classify(text: str, rules: list[dict]) -> str | None:
    """回傳第一條 match 子字串出現在文字裡的規則 id;都不中回 None。"""
    for rule in rules:
        if any(m in text for m in rule['match']):
            return rule['id']
    return None


def collect(files: list[str], since: dt.datetime, rules: list[dict]) -> dict:
    """掃全部檔案,依規則歸類並去重。

    Returns:
        {'hits': {規則 id: [事件...]}, 'unregistered': [事件...], 'messages': 總數}
    """
    since_iso = since.strftime('%Y-%m-%dT%H:%M:%S')
    hits: dict[str, list[dict]] = {r['id']: [] for r in rules}
    unregistered: list[dict] = []
    last_seen: dict[tuple, dt.datetime] = {}
    total = 0
    for path in files:
        for ev in scan_file(path, since_iso):
            for seg in split_segments(ev['text']):
                rid = classify(seg, rules)
                key = (ev['session'], rid or re.sub(r'\s+', ' ', seg)[:80], ev['trigger'][:80])
                when = parse_ts(ev['ts']) or dt.datetime.now(dt.timezone.utc)
                prev = last_seen.get(key)
                last_seen[key] = when
                if prev is not None and abs((when - prev).total_seconds()) <= DEDUP_SECONDS:
                    continue  # 同一事件的 hook_blocking_error 與 Stop hook feedback 會各記一次
                total += 1
                item = {**ev, 'text': seg}
                (hits[rid] if rid else unregistered).append(item)
    return {'hits': hits, 'unregistered': unregistered, 'messages': total}


def _decode(data: bytes) -> str:
    """子行程輸出先試 UTF-8,失敗再用系統字碼頁(pwsh、cmd 重導時用 cp950)。"""
    try:
        return data.decode('utf-8')
    except UnicodeDecodeError:
        return data.decode(locale.getencoding(), 'replace')


def run_cmd_premise(premise: dict) -> tuple[str, str]:
    """執行 cmd 依據。

    Returns:
        (結果, 說明);結果為「成立」「不成立」「無法測試」。
    """
    argv = [sys.executable if a == '{python}' else str(a) for a in premise['argv']]
    env = dict(os.environ)
    for key, value in (premise.get('env') or {}).items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = str(value)
    try:
        proc = subprocess.run(argv, capture_output=True, stdin=subprocess.DEVNULL, env=env,
                              timeout=premise.get('timeout', CMD_TIMEOUT), check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return '無法測試', f'{type(exc).__name__}: {exc}'[:200]
    out = (_decode(proc.stdout) + _decode(proc.stderr)).strip()
    ok = re.search(premise['expect'], out, re.M) is not None
    return ('成立' if ok else '不成立'), re.sub(r'\s+', ' ', out)[:200]


def fetch_changelog() -> str | None:
    """抓官方更新紀錄;抓不到回 None。"""
    req = urllib.request.Request(CHANGELOG_URL, headers={'User-Agent': 'rule-audit'})
    try:
        with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT) as resp:
            return resp.read().decode('utf-8', 'replace')
    except (urllib.error.URLError, OSError, ValueError) as exc:
        LOG.warning('抓不到更新紀錄:%s', exc)
        return None


def _vtuple(version: str) -> tuple[int, ...]:
    """版本字串轉成可比較的 tuple。"""
    return tuple(int(x) for x in version.split('.'))


def changelog_entries(text: str) -> list[tuple[str, str]]:
    """把更新紀錄切成 (版本, 條目文字) 清單。"""
    out, version = [], None
    for line in text.splitlines():
        head = VERSION_LINE.match(line)
        if head:
            version = head.group(1)
        elif version and line.strip():
            out.append((version, line.strip()))
    return out


def check_claude_premise(premise: dict, entries: list[tuple[str, str]] | None) -> tuple[str, str]:
    """比對更新紀錄:verified_version 之後的版本出現關鍵字就是「待確認」。"""
    if entries is None:
        return '無法測試', '抓不到官方更新紀錄'
    base = _vtuple(premise['verified_version'])
    words = [k.lower() for k in premise['keywords']]
    found = [f'{v}:{line[:160]}' for v, line in entries
             if _vtuple(v) > base and any(w in line.lower() for w in words)]
    if found:
        return '待確認', ' / '.join(found[:3])
    return '成立', f'{premise["verified_version"]} 之後沒有相關條目'


def check_premises(rules: list[dict], offline: bool) -> dict[str, tuple[str, str]]:
    """測每條規則的依據。

    Returns:
        {規則 id: (結果, 說明)}。
    """
    results: dict[str, tuple[str, str]] = {}
    needs_web = any(r['premise']['type'] == 'claude' and r['status'] == 'active' for r in rules)
    entries = None
    if needs_web and not offline:
        text = fetch_changelog()
        entries = changelog_entries(text) if text else None
    for rule in rules:
        premise = rule['premise']
        if rule['status'] == 'retired':
            results[rule['id']] = ('已停用', premise.get('why', ''))
        elif premise['type'] == 'none':
            results[rule['id']] = ('不測', premise.get('why', ''))
        elif offline:
            results[rule['id']] = ('未測', '--offline')
        elif premise['type'] == 'cmd':
            results[rule['id']] = run_cmd_premise(premise)
        else:
            results[rule['id']] = check_claude_premise(premise, entries)
    return results


def max_weekly(events: list[dict]) -> int:
    """同一條規則在單一 ISO 週內的最多觸發數。"""
    weeks: dict[str, int] = {}
    for ev in events:
        when = parse_ts(ev['ts'])
        if when:
            week = iso_week(when.date())
            weeks[week] = weeks.get(week, 0) + 1
    return max(weeks.values(), default=0)


def render(rules: list[dict], data: dict, premises: dict, days: int, n_files: int) -> str:
    """產出 Markdown 報告。"""
    today = dt.date.today().isoformat()
    hits = data['hits']
    flags = [r for r in rules if premises[r['id']][0] in ('不成立', '待確認')]
    md = [f'# 守衛規則稽核 {today}', '',
          f'範圍:最近 {days} 天、{n_files} 個對話紀錄檔;守衛訊息 {data["messages"]} 則,'
          f'未登錄 {len(data["unregistered"])} 則;依據要重新確認 {len(flags)} 條。', '',
          '| 規則 | 守衛 | 踩坑 | 狀態 | 次數 | 對話數 | 依據 | 依據結果 |',
          '|---|---|---|---|---|---|---|---|']
    for rule in sorted(rules, key=lambda r: -len(hits[r['id']])):
        evs = hits[rule['id']]
        res = premises[rule['id']][0]
        md.append(f"| {rule['id']} | {rule['guard']} | {','.join(rule['lessons'])} | "
                  f"{rule['status']} | {len(evs)} | {len({e['session'] for e in evs})} | "
                  f"{rule['premise']['type']} | {res} |")
    md += ['', '## 依據要重新確認或無法測試', '']
    for rule in rules:
        res, note = premises[rule['id']]
        if res in ('不成立', '待確認', '無法測試'):
            md.append(f"- {rule['id']}({res}):{note}")
    md += ['', '## 未登錄的守衛訊息(最多 10 則)', '']
    for ev in data['unregistered'][:10]:
        md.append(f"- {ev['ts'][:16]} {ev['source']}:{WS.sub(' ', ev['text'])[:160]}")
    md += ['', f'## 抽樣(每條最近 {SAMPLES} 筆:觸發 → 之後兩個動作)', '']
    for rule in rules:
        evs = sorted(hits[rule['id']], key=lambda e: e['ts'])[-SAMPLES:]
        if not evs:
            continue
        md.append(f"### {rule['id']}")
        for ev in evs:
            md.append(f"- {ev['ts'][:16]} 觸發:{ev['trigger'] or '(收尾)'}")
            for step in ev['after']:
                md.append(f'  - 之後:{step}')
        md.append('')
    return '\n'.join(md) + '\n'


def main(argv: list[str] | None = None) -> int:
    """執行稽核並輸出報告;回傳結束碼。"""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--days', type=int, default=7)
    ap.add_argument('--projects-dir', default=os.path.join(CLAUDE_DIR, 'projects'))
    ap.add_argument('--rules', default=os.path.join(HERE, 'rules.json'))
    ap.add_argument('--out-dir', default=os.path.join(CLAUDE_DIR, 'docs', 'metrics', 'health'))
    ap.add_argument('--json', dest='json_out')
    ap.add_argument('--offline', action='store_true', help='不抓網路、不跑依據指令')
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format='%(levelname)s %(message)s')
    try:
        rules = load_rules(args.rules)
    except RuleFileError as exc:
        LOG.error('%s', exc)
        return 2
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=args.days)
    files = transcript_files(args.projects_dir, since)
    data = collect(files, since, rules)
    premises = check_premises(rules, args.offline)
    os.makedirs(args.out_dir, exist_ok=True)
    report = os.path.join(args.out_dir, f'rules-{dt.date.today().isoformat()}.md')
    with open(report, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write(render(rules, data, premises, args.days, len(files)))
    weekly = {r['id']: max_weekly(data['hits'][r['id']]) for r in rules}
    top = max(weekly, key=lambda k: weekly[k])
    summary = {'failed': 0,
               'premise_flags': sum(1 for v in premises.values() if v[0] in ('不成立', '待確認')),
               'premise_untested': sum(1 for v in premises.values() if v[0] == '無法測試'),
               'unregistered': len(data['unregistered']), 'messages': data['messages'],
               'max_weekly_hits': weekly[top], 'top_rule': top,
               'report': os.path.basename(report),
               'hits': {k: len(v) for k, v in data['hits'].items()}}
    if args.json_out:
        with open(args.json_out, 'w', encoding='utf-8') as fh:
            json.dump(summary, fh, ensure_ascii=False, indent=1)
    print(report)
    return 0


if __name__ == '__main__':
    sys.exit(main())
