import type { On } from 'claude-code'
import { expect, mock, test } from 'claude-code/testing'
import type { Engine } from 'claude-code/testing'
import { parseDecision } from '../hooks/parse'

const ABC = ['兩個方案如下:', '', 'A. 直接改寫', 'B. **漸進重構**', 'C) 先不動', '', '你要選哪一個?'].join('\n')
const NUM_PUSH = ['1) 繼續執行', '2) 先停下來', '', '〔推播〕💬 繼續還是先停下來'].join('\n')
const TABLE_INFO = ['| 項目 | 數量 |', '|---|---|', '| 檔案 | 3 |', '| 測試 | 5 |', '', '以上是統計結果。'].join('\n')
const FIVE = ['A. 一', 'B. 二', 'C. 三', 'D. 四', 'E. 五', '', '選哪個?'].join('\n')
const TABLE_OPT = ['| 選項 | 說明 |', '|---|---|', '| 快速版 | 省時 |', '| 完整版 | 完整 |', '', '要用哪個?'].join('\n')

test('parseDecision: A/B/C 加結尾問號解析出 3 個 label', () => {
  const d = parseDecision(ABC)
  expect(d).toEqual({ kind: 'ask', question: '你要選哪一個?', options: ['直接改寫', '漸進重構', '先不動'], hasPushMarker: false })
})

test('parseDecision: 1) 2) 加〔推播〕💬 解析出 2 個', () => {
  const d = parseDecision(NUM_PUSH)
  expect(d).toEqual({ kind: 'ask', question: '繼續還是先停下來', options: ['繼續執行', '先停下來'], hasPushMarker: true })
})

const ARGV = ['pwsh', '-NoProfile', '-File', 'C:/Users/USER/.claude/hooks/notify-phone.ps1']

test('parseDecision: 編號步驟/發現清單加是非問句 → none', () => {
  expect(parseDecision('1. 安裝套件\n2. 設定環境變數\n3. 重新啟動服務\n\n需要我幫你執行嗎?')).toEqual({ kind: 'none' })
  expect(parseDecision('1) 路徑寫錯\n2) 缺少測試\n\n要我直接修嗎?')).toEqual({ kind: 'none' })
})

test('parseDecision: 編號清單含選擇詞 → ask', () => {
  const a = parseDecision('1. Redis\n2. Memcached\n3. 本機快取\n\n你要選哪一個?')
  expect(a.kind === 'ask' ? a.options : []).toEqual(['Redis', 'Memcached', '本機快取'])
  const b = parseDecision('1) 先修 bug\n2) 先寫測試\n\n〔推播〕💬 先修還是先寫測試')
  expect(b.kind === 'ask' ? b.options : []).toEqual(['先修 bug', '先寫測試'])
})

test('parseDecision: 純資訊表格且結尾沒問號不觸發', () => {
  expect(parseDecision(TABLE_INFO)).toEqual({ kind: 'none' })
})

test('parseDecision: 選項表格取第一欄、5 個選項回報 too-many', () => {
  const t = parseDecision(TABLE_OPT)
  expect(t.kind === 'ask' ? t.options : []).toEqual(['快速版', '完整版'])
  expect(parseDecision(FIVE)).toEqual({ kind: 'too-many', count: 5 })
})

test('parseDecision: label 截到 40 字、去掉粗體', () => {
  const d = parseDecision(`A. **${'長'.repeat(60)}**\nB. 短\n要哪個?`)
  expect(d.kind === 'ask' ? d.options[0]?.length : 0).toBe(40)
})

type Rig = {
  toasts: string[]
  submits: string[]
  pushes: string[]
  argvs: string[][]
  asks: string[][]
  advance: () => Promise<void>
}

const run = ($: Engine, args = '') =>
  $.command.run({ command: 'choice-ui', args, origin: { kind: 'composer' }, presentation: { isFullscreen: false, columns: 80 } })

const complete = ($: Engine, answer: string, reason: 'answer' | 'aborted' | 'error' = 'answer') =>
  $.turn.complete({ answer, durationMs: 1, isAborted: reason === 'aborted', turnId: 't1', reason })

function rig(on: On, pick: string | undefined): Rig {
  const r: Rig = { toasts: [], submits: [], pushes: [], argvs: [], asks: [], advance: async () => {} }
  mock.store(on)
  const clock = mock.clock(on)
  r.advance = async () => {
    for (let i = 0; i < 3; i++) await clock.advance(100)
  }
  on('turn.complete', (_$, e) => ({ text: e.answer }))
  on('turn.start', (_$, e) => ({ turnId: e.turnId }))
  on('session.start', (_$, e) => ({ cwd: e.cwd }))
  on('command.register', () => ({ value: { command: 'choice-ui' } }))
  on('ui.toast', (_$, e) => {
    r.toasts.push(e.text)
    return { value: undefined }
  })
  on('ui.log', () => ({ value: undefined }))
  on('process.run', (_$, e) => {
    r.pushes.push(String(e.init?.stdin))
    r.argvs.push([...e.argv])
    return { value: { exitCode: 0, stdout: '', stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }
  })
  on('prompt.submit', (_$, e) => {
    r.submits.push(e.text)
    return { text: e.text } as never
  })
  on('tool.call', { tool: 'AskUserQuestion' }, (_$, e) => {
    const q = e.questions[0]
    r.asks.push((q?.options ?? []).map(o => o.label))
    if (pick === undefined) return { deny: 'dismissed' }
    return { result: { questions: e.questions, answers: { [q?.question ?? '']: pick } } } as never
  })
  return r
}

test('prompt.compose 多出 id 為 choice-ui 的 session section', async ($, on) => {
  rig(on, undefined)
  on('prompt.compose', () => ({ sections: [{ id: 'intro', text: 'x', scope: 'shared' as const }] }))
  const out = await $.prompt.compose({ model: 'm', promptModel: 'm', surfaces: [], tools: [], outputStyle: null, traits: [] })
  const sec = out.sections.find(s => s.id === 'choice-ui')
  expect(sec?.scope).toBe('session')
  expect(sec?.text).toContain('AskUserQuestion')
  expect(out.sections[0]?.id).toBe('intro')
})

test('turn.complete 原樣回傳回答,並補彈選單、送出「我選:」', async ($, on) => {
  const r = rig(on, '先不動')
  await $.session.start({ cwd: 'C:\\x', surface: null, isInteractive: true })
  await $.turn.start({ text: 'hi', turnId: 't1' })
  const out = await complete($, ABC)
  expect(out.text).toBe(ABC)
  await r.advance()
  expect(r.asks).toEqual([['直接改寫', '漸進重構', '先不動']])
  expect(r.submits).toEqual(['我選:先不動'])
  expect(r.pushes.length).toBe(1)
  expect(r.pushes[0]).toContain('等你選')
  expect(r.argvs).toEqual([ARGV])
})

test('Other 自由文字原文送出,不加前綴', async ($, on) => {
  const r = rig(on, '都不要,改用 C 計畫')
  await $.turn.start({ text: 'hi', turnId: 't1' })
  await complete($, ABC)
  await r.advance()
  expect(r.submits).toEqual(['都不要,改用 C 計畫'])
})

test('使用者關閉選單時什麼都不送', async ($, on) => {
  const r = rig(on, undefined)
  await $.turn.start({ text: 'hi', turnId: 't1' })
  await complete($, ABC)
  await r.advance()
  expect(r.asks.length).toBe(1)
  expect(r.submits).toEqual([])
})

test('回答含〔推播〕💬 時不另外推播', async ($, on) => {
  const r = rig(on, '繼續執行')
  await $.turn.start({ text: 'hi', turnId: 't1' })
  await complete($, NUM_PUSH)
  await r.advance()
  expect(r.pushes.length).toBe(0)
  expect(r.submits).toEqual(['我選:繼續執行'])
})

test('5 個選項不彈並 toast', async ($, on) => {
  const r = rig(on, 'x')
  await $.turn.start({ text: 'hi', turnId: 't1' })
  await complete($, FIVE)
  await r.advance()
  expect(r.asks.length).toBe(0)
  expect(r.toasts).toEqual(['偵測到 5 個選項,超過選單上限 4 個,請直接輸入'])
})

test('本回合模型已用過 AskUserQuestion 就不補彈,並推播一次', async ($, on) => {
  const r = rig(on, 'x')
  await $.turn.start({ text: 'hi', turnId: 't1' })
  await $.tool.call({
    tool: 'AskUserQuestion',
    questions: [{ question: '選哪個?', header: '選擇', options: [{ label: 'a', description: 'a' }, { label: 'b', description: 'b' }], multiSelect: false }],
  })
  expect(r.pushes.length).toBe(1)
  expect(r.argvs).toEqual([ARGV])
  await complete($, ABC)
  await r.advance()
  expect(r.asks.length).toBe(1)
  expect(r.submits).toEqual([])
})

test('非正常結束(aborted / error)不補彈', async ($, on) => {
  const r = rig(on, 'x')
  await $.turn.start({ text: 'hi', turnId: 't1' })
  await complete($, ABC, 'aborted')
  await complete($, ABC, 'error')
  await r.advance()
  expect(r.asks.length).toBe(0)
})

test('/choice-ui off 後不補彈,on 後恢復,無參數顯示狀態', async ($, on) => {
  const r = rig(on, '先不動')
  await $.session.start({ cwd: 'C:\\x', surface: null, isInteractive: true })
  expect((await run($)).text).toContain('開啟')
  expect((await run($, 'off')).text).toContain('關閉')
  expect((await run($)).text).toContain('關閉')
  await $.turn.start({ text: 'hi', turnId: 't1' })
  await complete($, ABC)
  await r.advance()
  expect(r.asks.length).toBe(0)
  await run($, 'on')
  await $.turn.start({ text: 'hi', turnId: 't2' })
  await complete($, ABC)
  await r.advance()
  expect(r.asks.length).toBe(1)
})
