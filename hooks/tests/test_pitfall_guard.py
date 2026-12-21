"""pitfall_guard.py 的測試。用法:python -X utf8 test_pitfall_guard.py(全過 exit 0)。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile

HOOKS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# 測試的命中紀錄寫到暫存區,不污染真實的 pitfall_guard.hits.jsonl(子行程繼承這個環境變數)
HITS_TMP = os.path.join(tempfile.mkdtemp(prefix='pitfall_test_'), 'hits.jsonl')
os.environ['PITFALL_GUARD_HITS_LOG'] = HITS_TMP
sys.path.insert(0, HOOKS)
import pitfall_guard as pg  # noqa: E402

FAILS: list[str] = []


def check(name: str, cond: bool) -> None:
    """記錄一條斷言結果。"""
    print(('PASS ' if cond else 'FAIL ') + name)
    if not cond:
        FAILS.append(name)


def pre(tool: str, cwd: str = r'C:\proj', **tin: str) -> tuple[str, str] | None:
    return pg.check_pre({'tool_name': tool, 'tool_input': tin, 'cwd': cwd})


def run_hook(mode: str, payload: dict) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, '-X', 'utf8',
                           os.path.join(HOOKS, 'pitfall_guard.py'), mode],
                          input=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
                          capture_output=True, timeout=30)


# R1 .cmd 非 ASCII
check(
    'R1 Write .cmd 中文註解 → 擋',
    (pre('Write', file_path=r'C:\p\run.cmd', content='@echo off\nrem 啟動\n') or ('',))[0] == 'block'
)
check(
    'R1 Edit .bat 中文 → 擋',
    (pre('Edit', file_path=r'C:\p\a.BAT', new_string='echo 好') or ('',))[0] == 'block'
)
check(
    'R1 Write .cmd 純 ASCII → 放行',
    pre('Write', file_path=r'C:\p\run.cmd', content='@echo off\npython main.py %*\n') is None
)
check('R1 Write .py 中文 → 不擋', pre('Write', file_path=r'C:\p\a.py', content='# 中文') is None)
check(
    'R1 Bash 重導中文到 .cmd → 擋',
    (pre('Bash', command="printf 'rem 中文' > run.cmd") or ('',))[0] == 'block'
)
check('R1 Bash 執行中文路徑下的 .cmd(沒寫入)→ 不擋', pre('Bash', command='cmd //c "C:/報表/run.cmd"') is None)
for c in ('python build.py 2>&1 && cmd //c run.bat 中文', 'echo 中文 > out.txt && ./deploy.bat',
          'cd C:/測試 && npm run build > build.log 2>&1 && ./post.bat',
          'git commit -m "改 a -> b.bat 的說明"',
          'echo ok > tmp.txt # 用 .bat 執行'):
    check(f'R1 驗收反例不擋:{c}', (pre('Bash', command=c) or ('',))[0] != 'block')
check(
    'R1 heredoc 中文寫進 .cmd → 擋',
    (pre('Bash', command="cat > run.cmd <<'EOF'\n@echo off\nrem 啟動\nEOF") or ('',))[0] == 'block'
)
check(
    'R1 heredoc ASCII 寫進中文路徑的 .cmd → 放行',
    pre('Bash', command="cd C:/報表 && cat > run.cmd <<'EOF'\n@echo off\nEOF") is None
)
for c in ('"中文" | Out-File a.bat', 'echo 中文 | tee a.bat', 'echo 中文 | Out-File a.cmd',
          'Set-Content -Value "中文" -Path a.cmd', 'printf "中文" > "a b.cmd"', 'echo 中文 1> a.cmd',
          "@'\n@echo off\nrem 中文\n'@ | Set-Content run.cmd"):
    check(f'R1 驗收漏擋補上:{c!r}', (pre('PowerShell', command=c) or ('',))[0] == 'block')
for c in ('2>&1 | tee build.log', 'cmd //c 中文\\build.bat | tee log.txt',
          "@'\n@echo off\n'@ | Set-Content C:\\報表\\run.cmd",
          'echo hi > a.cmd && echo 中文 > b.txt', 'cp 中文.bat dest.bat', 'echo 中文 2> err.cmd.log'):
    check(f'R1 不誤擋:{c!r}', (pre('PowerShell', command=c) or ('',))[0] != 'block')
check(
    'R1 Set-Content -Value 中文 → 擋',
    (pre('PowerShell', command="Set-Content -Path run.cmd -Value 'rem 中文'") or ('',))[0] == 'block'
)

# R2 中文路徑 Node 建置
hit = pre('Bash', command='npm run build', cwd=r'C:\Users\USER\Desktop\期末報告\deck')
check('R2 中文 cwd + npm run build → 提醒', bool(hit) and hit[0] == 'context' and 'L332' in hit[1])
check(
    'R2 英文路徑 npm run build → 不提醒', pre('Bash', command='npm run build', cwd=r'C:\proj\web') is None
)
check('R2 中文路徑但不是建置 → 不提醒', pre('Bash', command='npm test', cwd=r'C:\報表') is None)

# R3 D:\雜
hit = pre('Write', file_path=r'D:\雜\_lab\成品\a.md', content='x')
check('R3 Write 到 D:\\雜 → 提醒', bool(hit) and 'L302' in hit[1])
check('R3 Bash /d/雜 → 提醒', bool(pre('Bash', command='cp a.docx "/d/雜/成品/"')))
check('R3 D:\\雜誌 不是 D:\\雜 → 不提醒', pre('Write', file_path=r'D:\雜誌\a.md', content='x') is None)

# R4 41-lessons 取號
hit = pre(
    'Bash', command="cat >> C:/Users/USER/.claude/harness/41-lessons.md <<'EOF'\n## L999\nEOF"
)
cur, nxt = pg.next_lesson_id()
check('R4 追加 41-lessons → 附下一個編號', bool(hit) and f'L{nxt}' in hit[1] and cur > 300)
check(
    'R4 只讀 41-lessons → 不提醒',
    pre('Bash', command='tail -5 C:/Users/USER/.claude/harness/41-lessons.md') is None
)

# R5/R6 PostToolUse
octal = 'M "\\346\\226\\207\\344\\273\\266.txt"'
check(
    'R5 git 輸出八進位跳脫 → 提醒',
    'L183' in (
        pg.check_post(
            {'tool_input': {'command': 'git status --short'}, 'tool_response': {'stdout': octal}}
        ) or ''
    )
)
check(
    'R5 已加 quotePath=false → 不提醒',
    pg.check_post(
        {
            'tool_input': {'command': 'git -c core.quotePath=false status'},
            'tool_response': {'stdout': octal}
        }
    ) is None
)
check(
    'R5 非 git 指令 → 不提醒',
    pg.check_post({'tool_input': {'command': 'cat x'}, 'tool_response': {'stdout': octal}}) is None
)
check(
    'R6 node 崩潰 0xC0000409 → 提醒',
    'L332' in (
        pg.check_post(
            {'tool_input': {'command': 'npx vite build'}, 'tool_response': 'exit -1073740791'}
        ) or ''
    )
)
check(
    'R6 讀紀錄檔看到 0xC0000409 字樣 → 不提醒',
    pg.check_post(
        {'tool_input': {'command': 'grep 0xC0000409 41-lessons.md'}, 'tool_response': '0xC0000409'}
    ) is None
)

# R7 Stop
msg = '設定已寫好。這個值在專案層會不會生效,未查證。'
check(
    'R7 未查證 + 本回合沒查證 → 擋',
    pg.check_stop(
        {'last_assistant_message': msg}, [('PowerShell', {}), ('Skill', {'skill': 'update-config'})]
    ) is not None
)
check('R7 有派 agent 查 → 放行', pg.check_stop({'last_assistant_message': msg}, [('Agent', {})]) is None)
check(
    'R7 有用 web-research skill → 放行',
    pg.check_stop({'last_assistant_message': msg}, [('Skill', {'skill': 'web-research'})]) is None
)
check('R7 寫了試過什麼 → 放行', pg.check_stop({'last_assistant_message': '試過 A、B 都查不到,未查證。'}, []) is None)
check('R7 「沒試過」不算試過 → 擋', pg.check_stop({'last_assistant_message': '我沒試過,未查證。'}, []) is not None)
check('R7 引號裡的「未查證」是講規則 → 放行', pg.check_stop({'last_assistant_message': '查不到就標「未查證」。'}, []) is None)
check('R7 碰不到資料 → 放行', pg.check_stop({'last_assistant_message': '路由器租約表我碰不到,未查證。'}, []) is None)
check(
    'R7 stop_hook_active → 放行(不無限迴圈)',
    pg.check_stop({'last_assistant_message': msg, 'stop_hook_active': True}, []) is None
)

check(
    'R7 表格寫條目標題「L326 未查證就丟給你」→ 放行',
    pg.check_stop({'last_assistant_message': '| L326 未查證就丟給你 | failed | avoided |'}, []) is None
)
check(
    'R7 條目編號離很遠的真未查證 → 擋',
    pg.check_stop(
        {'last_assistant_message': '依 L240 的規定處理好了。另外這個設定值在專案層會不會生效,我沒去看,未查證。'}, []
    ) is not None
)

# R8 settings 沒查官方文件
st = {'last_assistant_message': '設定已寫好,ask 優先於 allow。'}
check(
    'R8 Write 專案 settings.json 沒查文件 → 擋',
    'L324' in (pg.check_stop(st, [('Write', {'file_path': r'C:\p\.claude\settings.json'})]) or '')
)
check(
    'R8 用 update-config 沒查文件 → 擋',
    'L324' in (pg.check_stop(st, [('Skill', {'skill': 'update-config'})]) or '')
)
check(
    'R8 有派 claude-code-guide → 放行',
    pg.check_stop(
        st,
        [
            ('Skill', {'skill': 'update-config'}),
            ('Agent', {'subagent_type': 'claude-code-guide', 'prompt': 'x'})
        ]
    ) is None
)
check(
    'R8 有 WebFetch 官方文件 → 放行',
    pg.check_stop(
        st,
        [
            ('Edit', {'file_path': r'C:\p\settings.local.json'}),
            ('WebFetch', {'url': 'https://code.claude.com/docs/en/settings'})
        ]
    ) is None
)
check(
    'R8 改的是別的 json → 不擋',
    pg.check_stop(st, [('Write', {'file_path': r'C:\p\package.json'})]) is None
)
check(
    'R8 stop_hook_active → 放行',
    pg.check_stop({**st, 'stop_hook_active': True}, [('Skill', {'skill': 'update-config'})]) is None
)
check(
    'R3 桌面的雜 → 提醒',
    'L351' in (
        (pre('Write', file_path=r'C:\Users\USER\Desktop\雜\a.md', content='x') or ('', ''))[1]
    )
)

# R9 回覆語言
ENGLISH = ('The baseline is measured and the design doc has been reviewed. Before I start, '
           'one thing changes what this work will be: most of the gains come from line wrapping, '
           'and the protected hooks still need an unlock file before the second batch can run.')
CHINESE = ('基準已經量好,設計文件也審查完了。動工前有一件事要先講清楚:這次的十倍大部分是斷行,'
           '受保護的 hook 還需要解鎖檔才能做第二批。') * 2
check('R9 整段英文 → 擋', 'L353' in (pg.check_stop({'last_assistant_message': ENGLISH}, []) or ''))
check('R9 繁體中文 → 放行', pg.check_stop({'last_assistant_message': CHINESE}, []) is None)
check(
    'R9 中文夾英文術語與路徑 → 放行',
    pg.check_stop({'last_assistant_message': CHINESE + ' 改了 `hooks/pitfall_guard.py` 的 '
                   'check_stop,quality-gate 全過,PreToolUse hook 沒動。'}, []) is None
)
check(
    'R9 程式碼區塊裡的英文不算 → 放行',
    pg.check_stop({'last_assistant_message': '改好了,執行這行:\n```powershell\n' + ENGLISH
                   + '\n```'}, []) is None
)
check(
    'R9 英文短句 → 放行',
    pg.check_stop({'last_assistant_message': 'Done. All tests pass.'}, []) is None
)
check(
    'R9 stop_hook_active → 放行',
    pg.check_stop({'last_assistant_message': ENGLISH, 'stop_hook_active': True}, []) is None
)
check('R9 不需要 transcript 也能判定', pg.mostly_english(ENGLISH) and not pg.mostly_english(CHINESE))

# R10 禁用的中文縮寫
m = pg.check_stop({'last_assistant_message': '已經實測過,路徑都寫死在設定裡。'}, [])
check('R10 用了縮寫 → 擋,列出詞與白話說法',
      m is not None and m.startswith(pg.ABBR_TAG) and '「實測」改成「實際執行測試」' in m
      and '「寫死」改成「直接寫成固定數字」' in m)
check('R10 同一個詞只列一次', m is not None and m.count('「實測」') == 1)
check('R10 引號裡是在講詞本身 → 放行',
      pg.check_stop({'last_assistant_message': '你禁用的「寫死」和"實測"我都避開了。'}, []) is None)
check('R10 程式碼、行內 code、路徑裡的不算 → 放行',
      pg.check_stop({'last_assistant_message':
                     '見 `實測.md` 與 C:\\docs\\唯讀\\a.md:\n```\n寫死\n```'}, []) is None)
check('R10 沒有縮寫 → 放行', pg.check_stop({'last_assistant_message': CHINESE}, []) is None)
check('R10 stop_hook_active → 放行',
      pg.check_stop({'last_assistant_message': '實測通過', 'stop_hook_active': True}, []) is None)
m = pg.check_stop({'last_assistant_message': '我沒試過,未查證。不過全綠。'}, [])
check('R10 與 R7 同時命中 → 同一則訊息兩段都有',
      m is not None and 'L324、L326' in m and '「全綠」改成「測試全部通過」' in m
      and m.index('L324、L326') < m.index(pg.ABBR_TAG))
check('R10 清單與白話說法數量一致(10 個)', len(pg.BANNED_ABBR) == 10 and all(pg.BANNED_ABBR.values()))

# 端到端:實際子行程的 exit code 與輸出格式
r = run_hook(
    'pre', {'tool_name': 'Write', 'tool_input': {'file_path': 'x.cmd', 'content': 'rem 中文'}}
)
check('E2E pre 擋下 exit 2 且 stderr 有修法', r.returncode == 2 and '修法' in r.stderr.decode('utf-8'))
sid = 'test-' + next(tempfile._get_candidate_names())
r = run_hook(
    'pre',
    {
        'tool_name': 'Write',
        'session_id': sid,
        'tool_input': {'file_path': r'D:\雜\a.md', 'content': 'x'}
    }
)
out = json.loads(r.stdout.decode('utf-8') or '{}')
check(
    'E2E pre 提醒 exit 0 + additionalContext JSON',
    r.returncode == 0 and out.get('hookSpecificOutput', {}).get('hookEventName') == 'PreToolUse'
)
r2 = run_hook(
    'pre',
    {
        'tool_name': 'Write',
        'session_id': sid,
        'tool_input': {'file_path': r'D:\雜\b.md', 'content': 'x'}
    }
)
check('E2E 同 session 第二次同條提醒不再送', r2.returncode == 0 and not r2.stdout)
check(
    'E2E 壞 JSON → 放行',
    subprocess.run(
        [sys.executable, os.path.join(HOOKS, 'pitfall_guard.py'), 'pre'],
        input=b'not json',
        capture_output=True
    ).returncode == 0
)
check('E2E 未知模式 → 放行', run_hook('xyz', {}).returncode == 0)
r = run_hook('stop', {'last_assistant_message': '這版實測沒問題。', 'session_id': 'e2e-abbr',
                      'transcript_path': ''})
with open(HITS_TMP, encoding='utf-8') as fh:
    hits = [json.loads(x) for x in fh if x.strip()]
check('E2E stop 縮寫 → exit 2、stderr 有白話說法、只記 stop-abbr',
      r.returncode == 2 and '實際執行測試' in r.stderr.decode('utf-8')
      and [h['rule'] for h in hits if h['session'] == 'e2e-abbr'] == ['stop-abbr'])



def test_pitfall_guard_all_checks() -> None:
    """讓 pytest 收集:模組匯入時已跑完全部斷言,這裡只檢查有沒有失敗。"""
    assert not FAILS, FAILS


if __name__ == '__main__':
    print(f'\n{"全部通過" if not FAILS else f"失敗 {len(FAILS)} 條"}')
    sys.exit(1 if FAILS else 0)
