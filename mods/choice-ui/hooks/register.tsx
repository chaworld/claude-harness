import type { Register } from 'claude-code'
import { MAX_OPTIONS, PUSH_MARKER, parseDecision } from './parse'

const NOTIFY_SCRIPT = 'C:/Users/USER/.claude/hooks/notify-phone.ps1'
const STORE_KEY = 'enabled'

export const GUIDE = [
  '【選單的使用時機】先直接做,少讓使用者做決定。只有下列三種情況才呼叫 AskUserQuestion 工具出選單(不要在文字裡列 A/B/C 再叫使用者打字回答):',
  '1. 動作不可逆或對外(刪除、覆寫既有資料、送出、發布、push),需要使用者放行;',
  '2. 使用者的規則明寫要先問、先提案或停下;',
  '3. 方向選錯要整份重做(整份簡報或整個頁面的視覺方向、架構選型)。',
  '其餘情況不出選單、不停下來問:直接交出你推薦的做法,用一兩句說明為什麼這樣做;有其他值得考慮的做法,用文字附在後面(最多 2 個,各一句差別),使用者不回覆也能繼續。',
  '文字改寫、措辭、命名、格式這類取捨一律直接給推薦版。',
  '- 出選單時:推薦的選項放第一個;取捨說明放在各選項的 description;需要比較程式碼或版面時用 preview。',
  '- 選項超過 4 個時,先收斂到 4 個以內(其餘讓使用者用 Other 自行輸入);一次最多問 4 題。',
].join('\n')

function pushPayload(question: string): string {
  return JSON.stringify({ hook_event_name: 'Stop', last_assistant_message: `${PUSH_MARKER} 等你選:${question}` })
}

export const register: Register = on => {
  let usedAskThisTurn = false

  on('session.start', async ($, e, next) => {
    await $.command.register({
      name: 'choice-ui',
      description: '開關「模型漏用選單時自動補彈選單」(on / off / 無參數看狀態)',
      argumentHint: '[on|off]',
    })
    return next(e)
  })

  on('command.run', { command: 'choice-ui' }, async ($, e) => {
    const arg = e.args.trim().toLowerCase()
    if (arg === 'on' || arg === 'off') {
      await $.store.set(STORE_KEY, arg === 'on')
      return { text: `choice-ui 補網層已${arg === 'on' ? '開啟' : '關閉'}。` }
    }
    if (arg !== '') return { text: '用法:/choice-ui [on|off]' }
    const enabled = (await $.store.get(STORE_KEY)) !== false
    return { text: `choice-ui 補網層目前:${enabled ? '開啟' : '關閉'}。` }
  })

  on('prompt.compose', async (_$, e, next) => {
    const out = await next(e)
    return { sections: [...out.sections, { id: 'choice-ui', text: GUIDE, scope: 'session' as const }] }
  })

  on('turn.start', (_$, e, next) => {
    usedAskThisTurn = false
    return next(e)
  })

  on('tool.call', { tool: 'AskUserQuestion' }, async ($, e, next) => {
    usedAskThisTurn = true
    try {
      const first = e.questions[0]?.question
      // 推播呼叫刻意在兩個 hook 各內嵌一份:plugin validate 不允許把 $ 傳給自訂函式。
      if (first) {
        $.process
          .run(['pwsh', '-NoProfile', '-File', NOTIFY_SCRIPT], { stdin: pushPayload(first), timeoutMs: 20000 })
          .then(r => {
            if (r.exitCode !== 0) $.ui.log(`choice-ui: 推播腳本結束碼 ${r.exitCode}`, { to: 'debug' })
          })
          .catch(err => {
            $.ui.log(`choice-ui: 推播失敗 ${String(err)}`, { to: 'debug' })
          })
      }
    } catch (err) {
      $.ui.log(`choice-ui: 推播準備失敗 ${String(err)}`, { to: 'debug' })
    }
    return next(e)
  }).catch((_$, e, next) => next(e))

  on('turn.complete', async ($, e, next) => {
    const result = await next(e)
    try {
      if (e.agentId !== undefined || e.reason !== 'answer' || usedAskThisTurn) return result
      if ((await $.store.get(STORE_KEY)) === false) return result
      const decision = parseDecision(e.answer)
      if (decision.kind === 'none') return result
      if (decision.kind === 'too-many') {
        $.ui.toast(`偵測到 ${decision.count} 個選項,超過選單上限 ${MAX_OPTIONS} 個,請直接輸入`)
        return result
      }
      const { question, options } = decision
      if (!decision.hasPushMarker) {
        $.process
          .run(['pwsh', '-NoProfile', '-File', NOTIFY_SCRIPT], { stdin: pushPayload(question), timeoutMs: 20000 })
          .then(r => {
            if (r.exitCode !== 0) $.ui.log(`choice-ui: 推播腳本結束碼 ${r.exitCode}`, { to: 'debug' })
          })
          .catch(err => {
            $.ui.log(`choice-ui: 推播失敗 ${String(err)}`, { to: 'debug' })
          })
      }
      $.clock.after(50, () => {
        void $.ui
          .ask(question, options)
          .then(choice => $.prompt.submit({ text: options.includes(choice) ? `我選:${choice}` : choice }))
          .catch(err => {
            $.ui.log(`choice-ui: 選單未送出 ${String(err)}`, { to: 'debug' })
          })
      })
    } catch (err) {
      $.ui.log(`choice-ui: 補網層錯誤 ${String(err)}`, { to: 'debug' })
    }
    return result
  })
}
