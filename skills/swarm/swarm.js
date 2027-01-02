export const meta = {
  name: 'swarm',
  description: '把任務表交給一群 agent 同時做:依賴完成就開工、只重做失敗的那一件、全部做完才驗收',
  phases: [{ title: '工作' }, { title: '驗證' }],
}

// 用法見同資料夾 SKILL.md。args = {goal, contract?, check?, tasks, width?, model?, effort?}
// task = {id, do, owns?, reads?, check?, after?, size?, model?, effort?, each?}
const MAX_TRIES = 3
const QUICK = '每個 Bash 指令都用 timeout 參數設時限,一般 20000 毫秒,本來就久的再加長。指令直接從要跑的程式開始寫。單獨的 cat > /dev/null 這種等標準輸入的指令會卡到逾時,全部人都要等你,所以不要用。'
const VERIFY_GROUP = 4
const OUTAGE = 3 // 連續這麼多個 agent 沒有回應,就當成額度或連線中斷

const RESULT = {
  type: 'object',
  required: ['status', 'summary'],
  properties: {
    status: { enum: ['done', 'blocked', 'failed'] },
    summary: { type: 'string', description: '做了什麼、檢查結果;唯讀任務寫完整結論與出處' },
    needs: { type: 'array', items: { type: 'string' }, description: 'blocked 時:要等哪些任務 id 先完成' },
    posts: {
      type: 'array',
      description: '其他任務需要知道的事;沒有就省略',
      items: {
        type: 'object',
        required: ['to', 'text'],
        properties: { to: { type: 'string', description: '任務 id 或 all' }, text: { type: 'string' } },
      },
    },
  },
}
const VERDICTS = {
  type: 'object',
  required: ['verdicts'],
  properties: {
    verdicts: {
      type: 'array',
      items: {
        type: 'object',
        required: ['id', 'ok', 'evidence'],
        properties: { id: { type: 'string' }, ok: { type: 'boolean' }, evidence: { type: 'string' } },
      },
    },
  },
}

const input = typeof args === 'string' ? JSON.parse(args) : args
// 一列範本 + each 名單 → 每個名字一件,{x} 換成那個名字
const fill = (v, x) => (typeof v === 'string' ? v.replaceAll('{x}', x) : Array.isArray(v) ? v.map((y) => fill(y, x)) : v)
const some = (v) => (v && v.length ? [].concat(v) : undefined) // 只寫一個字串也當清單,空清單當沒寫
const tasks = ((input && input.tasks) || []).flatMap(({ each, ...t }) => (Array.isArray(each) && each.length
  ? each.map((x) => Object.fromEntries(Object.entries({ id: '{x}', ...t }).map(([k, v]) => [k, fill(v, x)])))
  : [each === undefined ? t : { ...t, do: '' }])).map((t) => ({ ...t, owns: some(t.owns), reads: some(t.reads), after: some(t.after) }))
const command = (check) => (/^(none|無)?$/i.test(check || '') ? '' : check)
const total = command(input && input.check)
const byId = new Map(tasks.map((t) => [t.id, t]))
const deps = new Map(tasks.map((t) => [t.id, new Set(t.after || [])]))

// a 是否(直接或間接)要等 b
function waitsFor(a, b, seen = new Set()) {
  if (seen.has(a)) return false
  seen.add(a)
  return [...(deps.get(a) || [])].some((d) => d === b || waitsFor(d, b, seen))
}

function clean(path) {
  const parts = []
  for (const x of path.replace(/\\/g, '/').toLowerCase().split('/')) {
    if (x === '..' && parts.length && parts[parts.length - 1] !== '..') parts.pop()
    else if (x && x !== '.') parts.push(x)
  }
  return parts.join('/')
}
const overlaps = (a, b) => !a || !b || a === b || a.startsWith(b + '/') || b.startsWith(a + '/')

function problems() {
  const out = []
  if (!tasks.length) out.push('tasks 是空的')
  if (byId.size !== tasks.length) out.push('有重複的任務 id')
  for (const t of tasks) {
    if (!t.id || !t.do) out.push(`任務缺 id 或 do:${JSON.stringify(t).slice(0, 80)}`)
    for (const d of t.after || []) if (!byId.has(d)) out.push(`${t.id} 的 after 指到不存在的 ${d}`)
    if (waitsFor(t.id, t.id)) out.push(`${t.id} 在互相等待的迴圈裡`)
    if ((t.owns || []).some((p) => /[*?]/.test(p))) out.push(`${t.id} 的 owns 有萬用字元:寫資料夾或逐一列出檔案`)
    if (/fable/i.test(`${t.model || ''}${input.model || ''}`)) out.push('工作者不能用 fable')
  }
  if (!input.check && tasks.some((t) => t.owns && !t.check)) {
    out.push('最外層沒有寫 check:填能驗全部成果的指令(例如 pytest -q tests);沒有,或只能證明載得進來、格式對,就寫 check: "none",全部做完後會分組驗收')
  }
  const paths = tasks.flatMap((t) => t.owns || [])
  const kinds = new Set(paths.map((p) => (/^[a-z]:/i.test(p) ? 'C:/' : /^[\\/]/.test(p) ? '/' : '相對路徑')))
  if (kinds.size > 1) out.push(`owns 混用 ${[...kinds].join('、')} 的寫法,看不出會不會重疊:統一成一種`)
  if (paths.some((p) => clean(p).startsWith('..'))) out.push('owns 不能用 .. 指到工作目錄外:改寫成絕對路徑')
  tasks.forEach((a, i) => tasks.slice(i + 1).forEach((b) => {
    if (waitsFor(a.id, b.id) || waitsFor(b.id, a.id)) return
    for (const x of a.owns || []) for (const y of b.owns || []) {
      if (overlaps(clean(x), clean(y))) out.push(`${a.id} 與 ${b.id} 會同時寫 ${x}:改用 after 排先後,或合併`)
    }
  }))
  return [...new Set(out)]
}

const bad = problems()
if (bad.length) return { ok: false, started: false, problems: bad }

// 排程:名額有空時,先放「後面還拖著最長一串工作」的任務。
const dependents = new Map(tasks.map((t) => [t.id, tasks.filter((x) => (x.after || []).includes(t.id))]))
const rankMemo = new Map()
function rank(id) {
  if (!rankMemo.has(id)) {
    rankMemo.set(id, (byId.get(id).size || 2) + Math.max(0, ...dependents.get(id).map((d) => rank(d.id))))
  }
  return rankMemo.get(id)
}
const width = Math.max(1, Math.min(16, input.width || 16))
const queue = []
let running = 0
let peak = 0
let silent = 0
let outage = false
// 讓剛解鎖的後續任務先排進佇列再放行,優先順序才有意義
async function settled() { for (let i = 0; i < 50; i += 1) await null }
function pump() {
  queue.sort((a, b) => b.priority - a.priority)
  while (running < width && queue.length) {
    const job = queue.shift()
    running += 1
    peak = Math.max(peak, running)
    job.start().then(job.resolve, () => job.resolve(null)).finally(async () => {
      running -= 1
      await settled()
      pump()
    })
  }
}
function run(priority, prompt, opts) {
  return new Promise((resolve) => {
    const start = async () => {
      if (outage) return null
      const text = typeof prompt === 'function' ? prompt() : prompt // 開工當下才組,排隊期間的留言才看得到
      const answer = await agent(text, opts).catch(() => null)
      silent = answer ? 0 : silent + 1
      if (silent >= OUTAGE) outage = true
      return answer
    }
    queue.push({ priority, start, resolve })
    settled().then(pump)
  })
}

const board = []
const post = (from, to, text) => board.push({ from, to, text })
const inbox = (id) => board.filter((p) => p.from !== id && (p.to === id || p.to === 'all'))
const seen = new Set()
const unread = (id) => board.filter((p) => p.to === id && p.from !== id && !seen.has(p))
const LATE = '這件已經交過,之後才收到上面的新留言。需要改就改,不需要改就說明原因後交件。'
const results = new Map()
const brief = (s) => (s.length > 70 ? s.slice(0, 70) + '…' : s)
const roster = tasks.map((t) => `- @${t.id}:${brief(t.do)}${t.owns ? `(寫 ${t.owns.join('、')})` : ''}`).join('\n')

function order(t, feedback, before) {
  const lines = [
    `你是 @${t.id},和其他 agent 同時在同一個工作目錄做一件大工作的不同部分。直接做你這一件,不再派子代理。`,
    `整體目標:${input.goal}`,
    input.contract && `共同約定(每個人都照這份,介面才接得起來):\n${input.contract}`,
    `你的任務:${t.do}`,
    t.reads && `先讀:${t.reads.join('、')}`,
    t.owns ? `只寫這些路徑:${t.owns.join('、')}。其他檔案有別人在改。` : '這是唯讀任務,不改檔案,結論寫在 summary。',
    command(t.check) ? `完成標準:這個指令成功:${t.check}` : '完成標準:交付物符合任務描述,而且你實際跑過或對照過原文。',
    t.owns && total && !t.check && `全部人做完後會統一跑:${total}`,
    `預估規模:${t.size || 2}(一般一件是 2,約一兩分鐘)。想知道花了多久,用 date 看。`,
    QUICK,
    '規格沒寫明的格式,照專案現有的同類寫法,不要自己另選一種。共同約定也可能寫錯:它和規格或專案現有檔案不一致時,照規格與現有檔案做,並留言告訴 @all 差在哪。',
    '大家在等最慢的那一件。做完要求的部分就交件,不加要求以外的功能與防護。',
    '共用或別人的檔案有問題時,寫進 posts(to 填負責的 id,沒有人負責就填 all),不要在自己的檔案裡繞過,協調者會統一修。',
    `同伴:\n${roster}`,
  ]
  const done = (t.after || []).filter((d) => (results.get(d) || {}).status === 'done')
  if (done.length) lines.push('已完成的前置任務:\n' + done.map((d) => `- @${d}:${results.get(d).summary}`).join('\n'))
  const mail = inbox(t.id)
  mail.forEach((p) => seen.add(p))
  if (mail.length) lines.push('給你的留言:\n' + mail.map((p) => `- @${p.from}:${p.text}`).join('\n'))
  if (before) lines.push(`你上次交件的內容(會保留,這次只寫補充或更正):\n${before}`)
  if (feedback) lines.push(feedback === LATE ? LATE : `這件已經做過一次但沒有通過,檔案還在。只修這個問題:\n${feedback}`)
  lines.push('同伴的檔案還沒出現是正常的,照共同約定寫就好。真的非等不可才回 blocked,並在 needs 寫要等誰。')
  return lines.filter(Boolean).join('\n\n')
}

// 驗收只在全部做完後進行。有指令可驗的不派驗證者;單件 check 寫 none 表示總檢查驗不到它。
const selfChecked = (t) => Boolean(command(t.check) || (total && !t.check))
const isDone = (t) => (results.get(t.id) || {}).status === 'done'
const sound = (t) => tasks.every((x) => !waitsFor(t.id, x.id) || isDone(x)) // 上游都完好
// 交件後又改過、以及驗過的先後;最後一次改動比最後一次驗收晚,就還要驗
let clock = 0
const changedAt = new Map()
const verifiedAt = new Map()
function due(t) {
  const seen = verifiedAt.get(t.id)
  const own = !selfChecked(t) || seen // 自己有指令可驗的,被驗證者退過件才再驗
  const dirty = tasks.some((x) => changedAt.get(x.id) > (seen || 0) && (x === t ? own : (!total || !selfChecked(t)) && waitsFor(t.id, x.id)))
  return isDone(t) && (dirty || (!selfChecked(t) && !seen))
}
async function verify(group) {
  const prompt = [
    '全部工作都做完了,獨立驗收下面幾件。讀成果與它引用的原始資料,能執行的就執行,找出和要求不符的地方,包含和其他件接不起來的地方。不修改檔案。',
    `整體目標:${input.goal}`,
    input.contract && `共同約定:\n${input.contract}`,
    ...group.map((t) => `@${t.id}\n要求:${t.do}\n寫入:${(t.owns || ['無']).join('、')}\n${t.reads ? `規格:${t.reads.join('、')}\n` : ''}${command(t.check) ? `檢查指令:${t.check}\n` : ''}回報:${results.get(t.id).summary}`
      + inbox(t.id).map((p) => `\n收到的留言:@${p.from} ${p.text}`).join('')
      + board.filter((p) => p.from === t.id).map((p) => `\n已送出的留言:@${p.to} ${p.text}`).join('')),
    QUICK,
    '每件給一個 verdict。不通過只限違反「要求、共同約定或它引用的規格」原文寫明的事,evidence 引用那句原文,加上檔案位置或指令輸出。原文沒寫的極端情況寫在 evidence 當備註,照樣算通過。共同約定和規格或專案現有檔案不一致時,照後者做的算通過。',
  ].filter(Boolean).join('\n\n')
  const ask = () => run(0, prompt, { label: `verifier-${groups += 1}`, phase: '驗證', schema: VERDICTS, model: input.model, effort: input.effort })
  const answer = await ask() || (outage ? null : await ask()) // 偶發斷線再試一次
  if (answer) clock += 1
  return group.map((t) => {
    if (answer) verifiedAt.set(t.id, clock)
    const verdict = answer && (answer.verdicts || []).find((v) => v.id.replace(/^@/, '') === t.id)
    const { missing, ...rest } = results.get(t.id)
    results.set(t.id, { ...rest, verified: verdict ? verdict.evidence : false, ...(verdict ? {} : { missing: true }) })
    return verdict && !verdict.ok ? t : null
  }).filter(Boolean)
}
let groups = 0
// 退件的照先後重做,再驗一次;用到它的下游也重驗,因為上游改過了。同一件最多重做 2 次
async function accept() {
  const count = new Map()
  const why = (r) => `驗證者的證據:${r.verified}`
  const close = (t, status, r, reason) => results.set(t.id, { ...r, status, summary: `${r.summary}\n${reason}`, verified: false })
  for (;;) {
    const pending = tasks.filter((t) => due(t) && sound(t))
    if (!pending.length) return
    const batches = pending.flatMap((_, i) => (i % VERIFY_GROUP ? [] : [pending.slice(i, i + VERIFY_GROUP)]))
    const rejected = (await Promise.all(batches.map(verify))).flat()
    const old = new Map(rejected.map((t) => [t, results.get(t.id)]))
    rejected.forEach((t) => count.set(t, (count.get(t) || 0) + 1))
    const again = outage ? [] : rejected.filter((t) => count.get(t) < MAX_TRIES)
    await redo(again, (t) => why(old.get(t)))
    for (const t of rejected) { // 沒有重做成功的,標明原因,不留在「完成」
      const now = results.get(t.id)
      const status = outage ? 'paused' : again.includes(t) ? 'skipped' : 'failed'
      if (now === old.get(t)) close(t, status, now, why(now))
      else if (!isDone(t)) close(t, now.status, now, why(old.get(t)))
    }
    if (outage) return
  }
}

async function work(t, feedback = '') {
  let tries = MAX_TRIES
  const reason = feedback === LATE ? '' : feedback // 退件理由,每次重做都要看得到
  let told = Boolean(feedback) // 途中收到的留言只補處理一次
  let before = told ? results.get(t.id).summary : ''
  const keep = (text) => (before ? `${before}\n補充:${text}` : text) // 上次交的結論不能不見
  for (let attempt = 1; attempt <= tries; attempt += 1) {
    const r = await run(rank(t.id), () => order(t, feedback.startsWith(reason) ? feedback : `${reason}\n${feedback}`, before), {
      label: attempt > 1 ? `${t.id}#${attempt}` : t.id,
      phase: '工作',
      schema: RESULT,
      model: t.model || input.model,
      effort: t.effort || input.effort,
    })
    if (!r && outage) return { status: 'paused', summary: keep(`額度或連線中斷,還沒做完。${feedback === LATE ? '' : feedback}`), attempts: attempt }
    if (!r) { feedback = '上一個 agent 中途斷線,先看檔案做到哪裡再接著做。'; continue }
    for (const p of r.posts || []) post(t.id, p.to.replace(/^@/, ''), p.text)
    if (r.status === 'blocked' && attempt < tries) {
      const needs = (r.needs || []).map((n) => n.replace(/^@/, '')).filter((n) => byId.has(n) && n !== t.id)
      const loop = needs.find((n) => waitsFor(n, t.id))
      if (loop) { feedback = `@${loop} 也在等你,不能互相等。照共同約定先做完你這一邊。\n${r.summary}`; continue }
      needs.forEach((n) => deps.get(t.id).add(n))
      await Promise.all(needs.map((n) => finished.get(n)))
      await Promise.all(tasks.filter((x) => needs.some((n) => n === x.id || waitsFor(n, x.id))).map((x) => woken.get(x.id))) // 他們和上游被叫醒重做的,也等改完
      feedback = `上次停在:${r.summary}\n你要等的任務已結束:\n` +
        needs.map((n) => `- @${n}:${results.get(n).status},${results.get(n).summary}`).join('\n')
      continue
    }
    if (r.status !== 'done') { feedback = r.summary; continue }
    const summary = keep(r.summary)
    if (!told && unread(t.id).length) { told = true; before = summary; feedback = LATE; tries += 1; continue } // 做的途中有人點名留言,不算重做
    const done = { status: 'done', summary, attempts: attempt }
    return t.owns || command(t.check) ? done : { ...done, verified: false } // 唯讀結論,由驗證者或協調者核對
  }
  return { status: 'failed', summary: keep(feedback.split('\n你要等的任務已結束:')[0]), attempts: tries }
}

// 交件後才被點名的,叫醒一次;還有沒看到的就列在 unread 交給協調者
const woken = new Map()
// 重做一批已交件的任務;有先後關係的可能寫同一個檔案,照先後來
function redo(list, why) {
  const jobs = new Map()
  const go = (t) => {
    if (!jobs.has(t.id)) {
      const upstream = list.filter((x) => waitsFor(t.id, x.id))
      jobs.set(t.id, Promise.all(upstream.map(go)).then(async () => { // 上游改壞了就不接著改
        if (!sound(t)) return
        results.set(t.id, await work(t, why(t)))
        changedAt.set(t.id, clock += 1)
      }))
      woken.set(t.id, jobs.get(t.id))
    }
    return jobs.get(t.id)
  }
  return Promise.all(list.map(go))
}

const finished = new Map()
const release = new Map()
for (const t of tasks) finished.set(t.id, new Promise((resolve) => release.set(t.id, resolve)))

await Promise.all(tasks.map(async (t) => {
  await Promise.all((t.after || []).map((d) => finished.get(d)))
  const broken = (t.after || []).filter((d) => results.get(d).status !== 'done')
  const outcome = broken.length
    ? { status: 'skipped', summary: `前置任務沒完成:${broken.join('、')}`, attempts: 0 }
    : await work(t)
  results.set(t.id, outcome)
  release.get(t.id)()
  if (outcome.status !== 'done') log(`@${t.id} ${outcome.status}:${brief(outcome.summary)}`)
}))

if (!outage) await redo(tasks.filter((t) => isDone(t) && unread(t.id).length), () => LATE)
if (!outage) await accept()

const list = tasks.map((t) => ({ id: t.id, ...results.get(t.id) }))
const open = list.filter((r) => r.status !== 'done')
const unchecked = tasks.filter((t) => results.get(t.id).missing || due(t)).map((t) => t.id) // 該驗而沒驗到
return { ok: !open.length && !unchecked.length && !outage, started: true, paused: outage, done: list.length - open.length, total: list.length, peak, open, unverified: unchecked, results: list, board, unread: tasks.flatMap((t) => unread(t.id)) }
