// 引擎測試:用假的 agent 跑,不花額度。執行:node C:\Users\USER\.claude\skills\swarm\tests\test_swarm.mjs
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const source = readFileSync(new URL('../swarm.js', import.meta.url), 'utf8').replace('export const meta', 'const meta')
const Script = Object.getPrototypeOf(async () => {}).constructor
const tick = (ms) => new Promise((r) => setTimeout(r, ms))
const nameOf = (label) => label.split('#')[0]

async function swarm(args, reply = () => ({ status: 'done', summary: 'ok' }), ms = 5) {
  const calls = []
  const agent = async (prompt, opts) => {
    const call = { label: opts.label, prompt, opts, start: performance.now() }
    calls.push(call)
    await tick(typeof ms === 'function' ? ms(opts.label) : ms)
    call.end = performance.now()
    return reply(opts.label, prompt, calls)
  }
  const out = await Promise.race([
    new Script('agent', 'log', 'phase', 'args', source)(agent, () => {}, () => {}, args),
    tick(5000).then(() => { throw new Error('卡住了') }),
  ])
  return { out, calls, call: (label) => calls.find((c) => c.label === label) }
}
const plan = (tasks, extra = {}) => ({ goal: '目標', tasks: tasks.map((t) => ({ do: '做事', check: 'true', ...t })), ...extra })
const tests = {
  async '50 件全部完成,同時最多 16 個'() {
    const { out, calls } = await swarm(plan(Array.from({ length: 50 }, (_, i) => ({ id: `t${i}` }))))
    assert.deepEqual([out.ok, out.done, out.peak, calls.length], [true, 50, 16, 50])
  },
  async '依賴一完成就開工,不等同一批最慢的'() {
    const { call } = await swarm(plan([{ id: 'fast' }, { id: 'slow' }, { id: 'next', after: ['fast'] }]),
      undefined, (l) => (l === 'slow' ? 120 : 10))
    assert.ok(call('next').start < call('slow').end)
    assert.ok(call('next').start >= call('fast').end)
    assert.match(call('next').prompt, /@fast:ok/)
  },
  async '名額不夠時先做關鍵路徑'() {
    const { calls } = await swarm(plan([{ id: 'small', size: 1 }, { id: 'big', size: 5 }, { id: 'root', size: 1 }, { id: 'tail', size: 9, after: ['root'] }], { width: 1 }))
    assert.deepEqual(calls.map((c) => c.label), ['root', 'tail', 'big', 'small'])
  },
  async '同時寫同一個檔案會在開工前擋下'() {
    const { out, calls } = await swarm(plan([{ id: 'a', owns: ['src/'] }, { id: 'b', owns: ['./src/x.py'] }]))
    assert.equal(out.started, false)
    assert.match(out.problems[0], /a 與 b/)
    assert.equal(calls.length, 0)
  },
  async '排了先後就可以寫同一個檔案'() {
    const { out } = await swarm(plan([{ id: 'a', owns: ['x.py'] }, { id: 'm' , after: ['a'] }, { id: 'b', owns: ['x.py'], after: ['m'] }]))
    assert.equal(out.ok, true)
  },
  async '檔名開頭相同不算重疊'() {
    const { out } = await swarm(plan([{ id: 'a', owns: ['src/x'] }, { id: 'b', owns: ['src/x2.py'] }]))
    assert.equal(out.ok, true)
  },
  async '互相等待、不存在的依賴、重複 id、fable、空表都擋下'() {
    for (const [p, rx] of [
      [plan([{ id: 'a', after: ['b'] }, { id: 'b', after: ['a'] }]), /迴圈/],
      [plan([{ id: 'a', after: ['z'] }]), /不存在/],
      [plan([{ id: 'a' }, { id: 'a' }]), /重複/],
      [plan([{ id: 'a' }], { model: 'fable' }), /fable/],
      [plan([]), /空的/],
    ]) assert.match((await swarm(p)).out.problems.join(), rx)
  },
  async '失敗的只重做那一件,並附上證據'() {
    const { out, calls, call } = await swarm(plan([{ id: 'a' }, { id: 'b' }]),
      (l) => (l === 'a' ? { status: 'failed', summary: 'AssertionError 42' } : { status: 'done', summary: 'ok' }))
    assert.equal(out.ok, true)
    assert.deepEqual(calls.map((c) => c.label).sort(), ['a', 'a#2', 'b'])
    assert.match(call('a#2').prompt, /AssertionError 42/)
  },
  async '一直失敗會停在 3 次,只跳過依賴它的任務'() {
    const { out, calls } = await swarm(plan([{ id: 'a' }, { id: 'b', after: ['a'] }, { id: 'c' }]),
      (l) => (nameOf(l) === 'a' ? { status: 'failed', summary: 'x' } : { status: 'done', summary: 'ok' }))
    assert.deepEqual(out.results.map((r) => r.status), ['failed', 'skipped', 'done'])
    assert.equal(calls.filter((c) => nameOf(c.label) === 'a').length, 3)
  },
  async '留言送得到被點名的人,不送給別人'() {
    const { out, call } = await swarm(plan([{ id: 'a' }, { id: 'b', after: ['a'] }, { id: 'c', after: ['a'] }]),
      (l) => ({ status: 'done', summary: 'ok', posts: l === 'a' ? [{ to: '@b', text: '欄位改名 foo' }] : [] }))
    assert.match(call('b').prompt, /@a:欄位改名 foo/)
    assert.doesNotMatch(call('c').prompt, /欄位改名/)
    assert.equal(out.board.length, 1)
  },
  async 'blocked 會等對方做完再繼續'() {
    const { out, call } = await swarm(plan([{ id: 'a' }, { id: 'b' }]),
      (l) => (l === 'a' ? { status: 'blocked', summary: '要 b 的格式', needs: ['b'] } : { status: 'done', summary: `${l} 好了` }),
      (l) => (l === 'b' ? 60 : 5))
    assert.equal(out.ok, true)
    assert.ok(call('a#2').start >= call('b').end)
    assert.match(call('a#2').prompt, /b 好了/)
  },
  async '兩件互相 blocked 不會卡死'() {
    const { out } = await swarm(plan([{ id: 'a' }, { id: 'b' }]),
      (l) => (l.includes('#') ? { status: 'done', summary: 'ok' } : { status: 'blocked', summary: 'x', needs: [l === 'a' ? 'b' : 'a'] }))
    assert.equal(out.ok, true)
  },
  async '沒有檢查指令的才派驗證者,4 件一組,被退回會重做'() {
    let rejected = false
    const { out, calls, call } = await swarm(
      plan([...Array.from({ length: 5 }, (_, i) => ({ id: `r${i}`, check: undefined })), { id: 'k' }]),
      (l, prompt) => {
        if (!l.startsWith('verifier')) return { status: 'done', summary: 'ok' }
        const ids = [...prompt.matchAll(/^@(r\d)$/gm)].map((m) => m[1])
        assert.ok(ids.length <= 4 && !prompt.includes('@k'))
        return { verdicts: ids.map((id) => {
          const fail = id === 'r0' && !rejected
          if (fail) rejected = true
          return { id, ok: !fail, evidence: 'r0 漏了一項' }
        }) }
      })
    assert.equal(out.ok, true)
    assert.match(calls.filter((c) => c.label === 'r0')[1].prompt, /r0 漏了一項/)
    assert.equal(calls.filter((c) => c.label.startsWith('verifier')).length, 3) // 2 組,加上退件重驗 1 次
  },
  async '驗收在整個蜂群結束後才開始,不在途中逐件驗'() {
    const { out, calls } = await swarm(plan([...Array.from({ length: 9 }, (_, i) => ({ id: `t${i}`, check: undefined })), { id: 'next', check: undefined, after: ['t0'] }], { check: 'none' }),
      (l, prompt) => (l.startsWith('verifier') ? { verdicts: [...prompt.matchAll(/^@(\w+)$/gm)].map((m) => ({ id: m[1], ok: true, evidence: 'e' })) } : { status: 'done', summary: 'ok' }),
      (l) => (l === 't8' ? 60 : 5))
    const [checks, work] = [true, false].map((v) => calls.filter((c) => c.label.startsWith('verifier') === v))
    assert.ok(out.ok && checks.length === 3)
    assert.ok(Math.min(...checks.map((c) => c.start)) >= Math.max(...work.map((c) => c.end)), '還沒全部做完就開始驗')
    assert.ok(Math.max(...checks.map((c) => c.start)) < Math.min(...checks.map((c) => c.end)), '各組沒有同時驗')
  },
  async '上游被退件重做後,用到它的下游也重驗;一直不過就算失敗'() {
    const { out, calls } = await swarm(plan(['a', 'b', 'c'].map((id) => ({ id, check: undefined, after: id === 'b' ? ['a'] : [] })), { check: 'none' }),
      (l, prompt) => (l.startsWith('verifier') ? { verdicts: ['a', 'b', 'c'].filter((id) => prompt.includes(`@${id}\n要求`)).map((id) => ({ id, ok: id !== 'a', evidence: '少一欄' })) } : { status: 'done', summary: 'ok' }))
    const checks = calls.filter((c) => c.label.startsWith('verifier'))
    assert.deepEqual(checks.map((c) => ['a', 'b', 'c'].filter((id) => c.prompt.includes(`@${id}\n要求`)).join('')), ['abc', 'ab', 'ab'])
    assert.deepEqual([out.ok, out.results.map((x) => x.status).join()], [false, 'failed,done,done'])
    assert.match(out.results[0].summary, /少一欄/)
  },
  async '有整體檢查時不逐件派驗證者,唯讀結論標成未驗證'() {
    const { out, calls, call } = await swarm(plan([{ id: 'a', check: undefined, owns: ['a'] }, { id: 'look', check: undefined }], { check: 'pytest' }))
    assert.equal(calls.length, 2)
    assert.match(call('a').prompt, /統一跑:pytest/)
    assert.deepEqual(out.results.map((r) => r.verified), [undefined, false])
  },
  async '有任務會寫檔卻漏填總檢查時不開工'() {
    const { out, calls } = await swarm(plan([{ id: 'a', check: undefined, owns: ['a'] }]))
    assert.deepEqual([out.started, calls.length], [false, 0])
    assert.match(out.problems.join(), /沒有寫 check/)
  },
  async 'check 寫 none 時改派驗證者'() {
    const { out, calls } = await swarm(plan([{ id: 'a', check: undefined, owns: ['a'] }], { check: 'none' }),
      (l) => (l.startsWith('verifier') ? { verdicts: [{ id: 'a', ok: true, evidence: '對過' }] } : { status: 'done', summary: 'ok' }))
    assert.deepEqual([out.ok, calls.length], [true, 2])
    assert.doesNotMatch(calls[0].prompt, /統一跑/)
  },
  async '等的對象正在等湊組驗證時不會卡死'() {
    const verdict = (l, prompt) => ({ verdicts: ['x', 'y', 'z'].filter((id) => prompt.includes(`@${id}\n要求`)).map((id) => ({ id, ok: true, evidence: '對過' })) })
    for (const slow of ['x', 'y']) {
      const { out } = await swarm(plan(['x', 'y', 'z'].map((id) => ({ id, check: undefined, owns: [id] })), { check: 'none' }),
        (l, prompt) => {
          if (l.startsWith('verifier')) return verdict(l, prompt)
          return l === 'x' ? { status: 'blocked', summary: '要 y', needs: ['y'] } : { status: 'done', summary: 'ok' }
        }, (l) => (l === slow ? 40 : 5))
      assert.equal(out.ok, true)
    }
  },
  async '還在排隊的任務開工時看得到後來的留言'() {
    const { call } = await swarm(plan([{ id: 'a', size: 9 }, { id: 'b', size: 1 }], { width: 1 }),
      (l) => ({ status: 'done', summary: 'ok', posts: l === 'a' ? [{ to: 'b', text: '欄位改名' }] : [] }))
    assert.match(call('b').prompt, /@a:欄位改名/)
  },
  async '點名留言來晚了,還在做或已交件的人都會被叫醒一次'() {
    for (const [slow, after] of [['a', []], ['b', []], ['a', ['b']]]) {
      const { out, calls } = await swarm(plan([{ id: 'a' }, { id: 'b' }, { id: 'c', after }], { check: 'pytest' }),
        (l) => ({ status: 'done', summary: 'ok', posts: l === 'a' ? [{ to: '@b', text: '欄位改名' }] : [] }),
        (l) => (l === slow ? 40 : 10))
      const woken = calls.filter((c) => c.label.startsWith('b'))
      assert.equal(woken.length, 2)
      assert.match(woken[1].prompt, /@a:欄位改名[^]*交件/)
      assert.deepEqual([out.ok, out.unread.length], [true, 0])
    }
  },
  async '驗證者看得到工作者送出的留言'() {
    const { call } = await swarm(plan([{ id: 'a', check: undefined }, { id: 'b' }], { check: 'none' }), (l) => (l.startsWith('verifier')
      ? { verdicts: [{ id: 'a', ok: true, evidence: 'e' }] }
      : { status: 'done', summary: 'ok', posts: l === 'a' ? [{ to: 'b', text: '欄位改名' }] : [] }))
    assert.match(call('verifier-1').prompt, /已送出的留言:@b 欄位改名/)
  },
  async '有先後的兩件都被叫醒時,照先後一件一件來'() {
    const { calls } = await swarm(plan([{ id: 'a', owns: ['x'] }, { id: 'b', owns: ['x'], after: ['a'] }, { id: 'z', after: ['b'] }]),
      (l) => ({ status: 'done', summary: 'ok', posts: l === 'z' ? [{ to: 'b', text: '改' }, { to: 'a', text: '改' }] : [] }))
    const [a2, b2] = ['a', 'b'].map((id) => calls.filter((c) => c.label === id)[1])
    assert.ok(b2.start >= a2.end)
  },
  async '工作者和驗證者都被提醒指令要設時限'() {
    const { calls } = await swarm(plan([{ id: 'a', check: undefined }], { check: 'none' }), (l) => (l.startsWith('verifier')
      ? { verdicts: [{ id: 'a', ok: true, evidence: 'e' }] } : { status: 'done', summary: 'ok' }))
    assert.equal(calls.length, 2)
    for (const c of calls) assert.match(c.prompt, /timeout 參數/)
  },
  async '同一個檔案換個寫法也擋得下來,不同檔案不誤擋'() {
    for (const [a, b, ok] of [['.', 'src/a', 0], ['src/./a.py', 'src/a.py', 0], ['src//a.py', 'src/a.py', 0], ['src/../a', 'a', 0],
      ['src/*.py', 'docs/a', 0], ['src/a.py', 'src/ab.py', 1], ['lib/src/a.py', 'src/a.py', 1], ['D:\\w\\src\\a', 'src/a', 0], ['/x/a', '/x/b', 1]]) {
      const { out } = await swarm(plan([{ id: 'a', owns: [a] }, { id: 'b', owns: [b] }]))
      assert.equal(out.started, Boolean(ok), `${a} ${b}`)
    }
  },
  async '開工單說明約定寫錯時以規格與現有檔案為準'() {
    const { calls } = await swarm(plan([{ id: 'a' }, { id: 'b' }]))
    assert.ok(calls.filter((c) => /^[ab]$/.test(c.label)).every((c) => c.prompt.includes('照規格與現有檔案做')))
  },
  async '一列範本展開成很多件'() {
    const { out, calls } = await swarm(plan([
      { each: ['a', 'b', 'c'], id: 'f-{x}', do: '照 specs/{x}.md 做', owns: ['out/{x}.py'], reads: ['specs/{x}.md'] },
      { id: 'doc', after: ['f-a', 'f-c'] },
    ]))
    assert.deepEqual([out.ok, out.total], [true, 4])
    const p = calls.find((c) => c.label === 'f-b').prompt
    assert.ok(p.includes('照 specs/b.md 做') && p.includes('out/b.py') && !p.includes('{x}'))
    const dup = await swarm(plan([{ each: ['a', 'b'], id: '{x}', do: '做 {x}', owns: ['same.py'] }]))
    assert.equal(dup.out.started, false)
    const none = await swarm(plan([{ each: [], id: '{x}', do: '做 {x}' }]))
    assert.equal(none.out.started, false)
  },
  async '要等的人正被叫醒重做時,等他改完才開工'() {
    const { out, calls } = await swarm(plan([{ id: 'x' }, { id: 'y' }, { id: 'z', after: ['x', 'y'] }], { check: 'pytest' }), (l, prompt) => {
      if (l === 'z') return { status: 'done', summary: 'ok', posts: [{ to: 'x', text: '改一下' }, { to: 'y', text: '改一下' }] }
      return l === 'y' && prompt.includes('給你的留言') ? { status: 'blocked', summary: '等 x', needs: ['x'] } : { status: 'done', summary: 'ok' }
    }, (l) => (l === 'x' ? 60 : 5))
    const again = calls.filter((c) => c.label === 'x')[1]
    assert.ok(out.ok && calls.find((c) => c.label === 'y#2').start >= again.end)
  },
  async '驗證者也知道約定可能寫錯,each 寫錯型別會說明'() {
    const { calls } = await swarm(plan([{ id: 'a', check: undefined }], { check: 'none' }), (l) => (l === 'a'
      ? { status: 'done', summary: 'ok' } : { verdicts: [{ id: 'a', ok: true, evidence: 'e' }] }))
    assert.ok(calls.find((c) => c.label.startsWith('verifier')).prompt.includes('照後者做的算通過'))
    assert.equal((await swarm(plan([{ each: 'abc', id: '{x}' }]))).out.started, false)
    assert.equal((await swarm(plan([{ id: 'a', owns: ['/w/src/a'] }, { id: 'b', owns: ['src/a'] }]))).out.started, false)
  },
  async '晚到的留言不佔用重做次數'() {
    let n = 0
    const { out } = await swarm(plan([{ id: 'a' }, { id: 'b' }]), (l) => {
      if (l === 'a') return { status: 'done', summary: 'ok', posts: [{ to: 'b', text: 'x' }] }
      n += 1
      return { status: n === 1 || n === 4 ? 'done' : 'failed', summary: 's' }
    }, (l) => (l === 'a' ? 5 : 30))
    assert.deepEqual([out.ok, n], [true, 4])
  },
  async '互相留言不會沒完沒了,給全體的留言不叫醒人'() {
    const { out, calls } = await swarm(plan([{ id: 'a' }, { id: 'b' }, { id: 'c' }]), (l) => ({
      status: 'done', summary: 'ok', posts: [{ to: l.startsWith('a') ? 'b' : 'a', text: '回你' }, { to: 'all', text: '大家好' }],
    }))
    assert.equal(out.ok, true)
    assert.ok(calls.length <= 9)
    assert.equal(calls.filter((c) => c.label.startsWith('c')).length, 1)
  },
  async '開工單有預估規模與看時間的方法'() {
    const { call } = await swarm(plan([{ id: 'a', size: 5 }]))
    assert.match(call('a').prompt, /預估規模:5.*date/)
  },
  async '500 張隨機任務表都會結束,每件都有結果,有先後的不會同時做'() {
    const one = async (seed) => {
      let state = seed + 1
      const rand = (n) => { state = (state * 48271) % 2147483647; return state % n }
      const ids = Array.from({ length: 2 + rand(9) }, (_, i) => `t${i}`)
      const tasks = ids.map((id, i) => ({
        id, owns: rand(4) ? [id] : undefined, check: rand(3) ? undefined : 'true', size: 1 + rand(5),
        after: ids.slice(0, i).filter(() => !rand(4)),
      }))
      const linked = (a, b) => a === b || tasks.find((t) => t.id === a).after.some((d) => linked(d, b))
      const args0 = rand(2) ? 'none' : 'pytest'
      const { out, calls } = await swarm(plan(tasks, { check: args0, width: 1 + rand(6) }), (l, prompt) => {
        if (l.startsWith('verifier')) {
          return rand(6) ? { verdicts: ids.filter((id) => prompt.includes(`@${id}\n要求`)).map((id) => { const ok = Boolean(rand(4)); return { id, ok, evidence: ok ? '通過' : '退件' } }) } : null
        }
        const status = ['done', 'done', 'done', 'blocked', 'failed'][rand(5)]
        const posts = rand(3) ? [] : [{ to: ids[rand(ids.length)], text: 'm' }]
        return rand(12) ? { status, summary: 's', posts, needs: status === 'blocked' ? [ids[rand(ids.length)], ids[rand(ids.length)]] : [] } : null
      }, () => rand(3)).catch((e) => { throw new Error(`seed ${seed}:${e.message}`) })
      assert.equal(out.results.length, ids.length)
      calls.forEach((a) => (((a.prompt.split('只修這個問題:\n上次停在:')[1] || '').split('\n\n')[0]).match(/@t\d+(?=:)/g) || []).forEach((n) => {
        if (a.label.startsWith('verifier')) return
        const clash = calls.find((b) => nameOf(b.label) === n.slice(1) && b.start < a.end && a.start < b.end)
        assert.ok(!clash, `seed ${seed}:${a.label} 說等完 ${n},其實還在做`)
      }))
      const jobs = calls.filter((c) => !c.label.startsWith('verifier'))
      jobs.forEach((a) => jobs.forEach((b) => {
        const [x, y] = [nameOf(a.label), nameOf(b.label)]
        assert.ok(a === b || a.start >= b.end || b.start >= a.end || !(linked(x, y) || linked(y, x)), `seed ${seed}:${a.label} 與 ${b.label} 同時做`)
      }))
      const again = jobs.filter((c) => !c.label.includes('#') && c.prompt.includes('這件已經交過')) // 交件後才被叫醒的
      again.forEach((a) => again.forEach((b) => assert.ok(a === b || !linked(a.label, b.label) || a.start >= b.end, `seed ${seed}:下游 ${a.label} 比上游 ${b.label} 先改`)))
      for (const v of out.results) {
        assert.ok(!(v.status === 'done' && /^退件/.test(v.verified || '')), `seed ${seed}:${v.id} 被退件卻算完成`)
      }
      const lastWork = (id) => Math.max(...jobs.filter((c) => nameOf(c.label) === id).map((c) => c.end))
      const firstCheck = Math.min(...calls.filter((c) => c.label.startsWith('verifier')).map((c) => c.start))
      assert.ok(ids.every((id) => !jobs.some((c) => nameOf(c.label) === id && !c.prompt.includes('你上次交件的內容') && c.start > firstCheck)), `seed ${seed}:還沒全部做完就開始驗`)
      if (args0 === 'none') ids.forEach((id, i) => { // 算完成的,每件最後一次動工之後都有驗過,不然就要列在 unverified(自己有 check 而且上游沒再改的除外)
        const t = tasks.find((x) => x.id === id)
        const need = Math.max(...ids.filter((x) => linked(id, x) && (x !== id || !t.check)).map(lastWork), 0)
        if (out.results[i].status !== 'done' || out.unverified.includes(id) || (t.check && need <= lastWork(id))) return
        assert.ok(calls.some((c) => c.label.startsWith('verifier') && c.start >= need && c.prompt.includes(`@${id}\n要求`)), `seed ${seed}:${id} 最後一版沒驗過`)
      })
      assert.ok(!out.ok || out.results.every((r) => r.status === 'done' && !r.missing), `seed ${seed}:沒驗到卻回報 ok`)
      assert.ok(out.results.every((r) => ['done', 'failed', 'skipped', 'paused'].includes(r.status)), `seed ${seed}`)
    }
    const count = Number(process.env.SEEDS || 500) // 放大重跑:SEEDS=30000 node 本檔
    for (let i = 0; i < count; i += 500) {
      await Promise.all(Array.from({ length: Math.min(500, count - i) }, (_, k) => one(i + k)))
    }
  },
  async '驗證者沒回覆時照實標成未驗證'() {
    const { out } = await swarm(plan([{ id: 'a', check: undefined }]), (l) => (l.startsWith('verifier') ? null : { status: 'done', summary: 'ok' }))
    assert.equal(out.results[0].verified, false)
  },
  async '額度中斷時停止派工,不會一直重試'() {
    const { out, calls } = await swarm(plan(Array.from({ length: 40 }, (_, i) => ({ id: `t${i}` }))), () => null)
    assert.equal(out.ok, false)
    assert.ok(calls.length <= 18, `呼叫了 ${calls.length} 次`)
    assert.ok(out.open.every((r) => r.status === 'paused'))
  },
  async '有上游的人不提早叫醒,上游先改、下游後改'() {
    const { out, calls } = await swarm(plan([{ id: 'a', owns: ['x'] }, { id: 'b', owns: ['x'], after: ['a'] }, { id: 'z' }], { check: 'pytest' }),
      (l) => ({ status: 'done', summary: 'ok', posts: l === 'z' ? [{ to: 'a', text: '改' }, { to: 'b', text: '改' }] : [] }),
      (l) => (l === 'z' ? 60 : 5))
    const [a2, b2] = ['a', 'b'].map((id) => calls.filter((c) => c.label === id)[1])
    assert.ok(out.ok && b2.start >= a2.end, '下游比上游先改')
  },
  async '絕對與相對路徑混用時不開工'() {
    for (const [a, b] of [['/repo/src', 'src/app.py'], ['/repo/src/app.py', 'src/'], ['C:\\repo', 'src/app.py']]) {
      assert.equal((await swarm(plan([{ id: 'a', owns: [a] }, { id: 'b', owns: [b] }]))).out.started, false, `${a} ${b}`)
    }
  },
  async '重做過的人,途中收到的留言也會先處理完才放行下游'() {
    const { out, calls } = await swarm(plan([{ id: 'a' }, { id: 'b', after: ['a'] }, { id: 'c' }]), (l) => {
      if (l === 'a') return { status: 'failed', summary: '壞了' }
      return { status: 'done', summary: 'ok', posts: l === 'c' ? [{ to: 'a', text: '介面改名' }] : [] }
    }, (l) => ({ a: 5, 'a#2': 60, c: 30 }[l] || 5))
    const told = calls.find((c) => nameOf(c.label) === 'a' && c.prompt.includes('介面改名'))
    assert.ok(out.ok && told.end <= calls.find((c) => c.label === 'b').start, '下游先開工了')
  },
  async '被叫醒的人看得到自己上次的結論,原結論也不會不見'() {
    const { out, calls } = await swarm(plan([{ id: 'audit', check: undefined }, { id: 'impl', owns: ['a'] }], { check: 'pytest' }), (l, prompt) => {
      if (l === 'impl') return { status: 'done', summary: 'ok', posts: [{ to: 'audit', text: '看一下' }] }
      return { status: 'done', summary: prompt.includes('看一下') ? '不需要改' : '完整調查報告' }
    }, (l) => (l === 'impl' ? 40 : 5))
    assert.match(calls.filter((c) => c.label === 'audit')[1].prompt, /完整調查報告/)
    assert.match(out.results[0].summary, /完整調查報告[^]*不需要改/)
  },
  async '額度中斷時,已經做完的那件照樣算完成'() {
    const { out } = await swarm(plan([...['t1', 't2', 't3', 't4'].map((id) => ({ id })), { id: 't5', after: ['t4'] }]),
      (l) => (l === 't4' ? { status: 'done', summary: '完成' } : null), (l) => (l === 't4' ? 40 : 5))
    assert.deepEqual(out.results.map((r) => r.status), ['paused', 'paused', 'paused', 'done', 'paused'])
  },
  async '驗證沒跑成時不能回報 ok'() {
    for (const answer of [null, { verdicts: [] }, {}]) {
      const { out } = await swarm(plan([{ id: 'a', check: undefined, owns: ['a'] }], { check: 'none' }),
        (l) => (l.startsWith('verifier') ? answer : { status: 'done', summary: 'ok' }))
      assert.deepEqual([out.ok, out.unverified], [false, ['a']])
    }
  },
  async '上游被叫醒後改壞了,下游不在壞掉的檔案上繼續改'() {
    const { out, calls } = await swarm(plan([{ id: 'a', owns: ['x'] }, { id: 'b', owns: ['x'], after: ['a'] }, { id: 'c', after: ['b'] }]), (l, prompt) => {
      if (l === 'c') return { status: 'done', summary: 'ok', posts: [{ to: 'a', text: '改' }, { to: 'b', text: '改' }] }
      return { status: nameOf(l) === 'a' && prompt.includes('給你的留言') ? 'failed' : 'done', summary: 's' }
    })
    assert.equal(calls.filter((c) => nameOf(c.label) === 'b').length, 1)
    assert.deepEqual([out.ok, out.unread.length], [false, 1])
  },
  async 'each 空名單不開工,只寫一個字串當清單也能用,空的 owns 當唯讀'() {
    assert.equal((await swarm(plan([{ id: 's' }, { each: [], id: '{x}', do: '做 {x}' }]))).out.started, false)
    const { out, call } = await swarm(plan([{ id: 'a', reads: 'specs/a.md', owns: 'a.py' }, { id: 'b', after: 'a', owns: [] }]))
    assert.equal(out.ok, true)
    assert.match(call('a').prompt, /先讀:specs\/a\.md/)
    assert.match(call('b').prompt, /唯讀任務/)
  },
  async '最後一次還回 blocked 時不白等'() {
    const { out, calls } = await swarm(plan([{ id: 'a' }, { id: 'slow' }, { id: 'next', after: ['a'] }]),
      (l) => (nameOf(l) === 'a' ? { status: 'blocked', summary: 's', needs: l === 'a#3' ? ['slow'] : [] } : { status: 'done', summary: 'ok' }),
      (l) => (l === 'slow' ? 150 : 5))
    assert.equal(out.results[0].status, 'failed')
    assert.equal(calls.filter((c) => nameOf(c.label) === 'a').length, 3)
  },
  async '收尾時回報要等的人,連他的上游在改也會等'() {
    const { calls } = await swarm(plan([{ id: 'u' }, { id: 'w', after: ['u'] }, { id: 'x' }, { id: 'q', after: ['x'] }, { id: 'z', after: ['q', 'w'] }]), (l, prompt) => {
      if (l === 'z') return { status: 'done', summary: 'ok', posts: [{ to: 'u', text: '改' }, { to: 'x', text: '改' }] }
      return l === 'x' && prompt.includes('給你的留言') ? { status: 'blocked', summary: 's', needs: ['w'] } : { status: 'done', summary: 'ok' }
    }, (l) => (l === 'u' ? 60 : 5))
    const u2 = calls.filter((c) => c.label === 'u')[1]
    assert.ok(calls.find((c) => c.label === 'x#2').start >= u2.end)
  },
  async '上游重做失敗後,下游不在壞掉的檔案上接著改'() {
    const { out, calls } = await swarm(plan([{ id: 'a', check: undefined, owns: ['x'] }, { id: 'b', check: undefined, owns: ['x'], after: ['a'] }], { check: 'none' }),
      (l, prompt, all) => {
        if (l.startsWith('verifier')) return { verdicts: ['a', 'b'].map((id) => ({ id, ok: false, evidence: '不對' })) }
        return { status: nameOf(l) === 'a' && all.some((c) => c.label.startsWith('verifier')) ? 'failed' : 'done', summary: 's' }
      })
    assert.equal(out.ok, false)
    assert.equal(calls.filter((c) => nameOf(c.label) === 'b').length, 1)
  },
  async '沒有總檢查時,上游事後改過,下游就算有自己的 check 也要重驗'() {
    let first = true
    const { out, calls } = await swarm(plan([{ id: 'a', check: undefined, owns: ['a'] }, { id: 'b', owns: ['b'], after: ['a'], check: 'pytest test_b.py' }], { check: 'none' }), (l, prompt) => {
      if (!l.startsWith('verifier')) return { status: 'done', summary: 'ok' }
      const verdicts = ['a', 'b'].filter((id) => prompt.includes(`@${id}\n要求`)).map((id) => ({ id, ok: !first, evidence: 'e' }))
      first = false
      return { verdicts }
    })
    const checks = calls.filter((c) => c.label.startsWith('verifier'))
    assert.ok(out.ok && !checks[0].prompt.includes('@b\n要求') && checks[1].prompt.includes('@b\n要求') && checks[1].prompt.includes('pytest test_b.py'))
  },
  async '長鏈的下游第一次被退件時還有重做機會'() {
    const seen = new Map()
    const { out } = await swarm(plan(['a', 'b', 'c'].map((id, i) => ({ id, check: undefined, after: i ? [['a', 'b'][i - 1]] : [] })), { check: 'none' }), (l, prompt) => {
      if (!l.startsWith('verifier')) return { status: 'done', summary: 'ok' }
      const ids = ['a', 'b', 'c'].filter((id) => prompt.includes(`@${id}\n要求`))
      const fail = ids.find((id) => !seen.has(id)) // 每輪只退一件,依 a、b、c 的順序
      seen.set(fail, 1)
      return { verdicts: ids.map((id) => ({ id, ok: id !== fail, evidence: 'e' })) }
    })
    assert.equal(out.ok, true)
  },
  async '額度中斷會寫在最外層,而且不洗掉已完成的結論'() {
    const late = await swarm(plan([{ id: 'a', check: undefined }, { id: 'b', after: ['a'] }, { id: 'c' }, { id: 'd' }, { id: 'e' }], { check: 'pytest' }), (l) => {
      if (l === 'a') return { status: 'done', summary: '完整調查報告' }
      return l === 'b' ? { status: 'done', summary: 'ok', posts: [{ to: 'a', text: '看一下' }] } : null
    }, (l) => ({ a: 5, b: 5 }[l] || 40))
    assert.equal(late.out.paused, true)
    assert.match(late.out.results[0].summary, /完整調查報告/)
    const check = await swarm(plan(Array.from({ length: 9 }, (_, i) => ({ id: `t${i}`, check: undefined })), { check: 'none' }),
      (l) => (l.startsWith('verifier') ? null : { status: 'done', summary: 'ok' }))
    assert.deepEqual([check.out.ok, check.out.paused], [false, true])
  },
  async '叫醒後重做失敗,原本的結論還在'() {
    const { out } = await swarm(plan([{ id: 'a', check: undefined }, { id: 'b', after: ['a'] }], { check: 'pytest' }), (l, prompt) => {
      if (l === 'b') return { status: 'done', summary: 'ok', posts: [{ to: 'a', text: '看一下' }] }
      return prompt.includes('看一下') ? { status: 'failed', summary: '改不動' } : { status: 'done', summary: '完整調查報告' }
    })
    assert.match(out.results[0].summary, /完整調查報告[^]*改不動/)
  },
  async '驗證者看得到規格路徑和收到的留言,斷線一次會再試'() {
    let n = 0
    const { out, calls } = await swarm(plan([{ id: 'a', size: 9 }, { id: 'b', check: undefined, reads: ['specs/b.md'], after: ['a'] }], { check: 'none' }), (l) => {
      if (l.startsWith('verifier')) { n += 1; return n === 1 ? null : { verdicts: [{ id: 'b', ok: true, evidence: 'e' }] } }
      return { status: 'done', summary: 'ok', posts: l === 'a' ? [{ to: 'b', text: '改用 user_id' }] : [] }
    })
    const p = calls.find((c) => c.label.startsWith('verifier')).prompt
    assert.ok(out.ok && n === 2 && p.includes('specs/b.md') && p.includes('改用 user_id'))
  },
  async '寫到工作目錄外、或混用磁碟代號與斜線開頭的路徑時不開工'() {
    for (const [a, b] of [['..', 'src/a'], ['../../x', '../x'], ['C:\\src\\a', '/src/a']]) {
      assert.equal((await swarm(plan([{ id: 'a', owns: [a] }, { id: 'b', owns: [b] }]))).out.started, false, `${a} ${b}`)
    }
  },
  async '有總檢查時,總檢查驗不到的那件寫 check none 就會派驗證者'() {
    const { out, calls } = await swarm(plan([{ id: 'code', check: undefined, owns: ['a.py'] }, { id: 'guide', check: 'none', owns: ['g.md'] }], { check: 'pytest' }),
      (l) => (l.startsWith('verifier') ? { verdicts: [{ id: 'guide', ok: true, evidence: 'e' }] } : { status: 'done', summary: 'ok' }))
    const checks = calls.filter((c) => c.label.startsWith('verifier'))
    assert.ok(out.ok && checks.length === 1 && checks[0].prompt.includes('@guide\n要求') && !checks[0].prompt.includes('@code\n要求'))
    assert.doesNotMatch(calls.find((c) => c.label === 'guide').prompt, /指令成功:none/)
  },
  async '退件後重做的人斷線或又失敗,下一個人仍看得到退件理由'() {
    for (const bad of [null, { status: 'failed', summary: '改不動' }]) {
      let works = 0, checks = 0
      const { out, calls } = await swarm(plan([{ id: 'a', check: undefined }], { check: 'none' }), (l) => {
        if (l.startsWith('verifier')) { checks += 1; return { verdicts: [{ id: 'a', ok: checks > 1, evidence: 'EVIDENCE123' }] } }
        works += 1
        return works === 2 ? bad : { status: 'done', summary: 'ok' }
      })
      const work = calls.filter((c) => nameOf(c.label) === 'a')
      assert.ok(out.ok && work.length === 3 && work[2].prompt.includes('EVIDENCE123'))
    }
  },
  async '驗收到一半斷線,已被退件的不能算完成'() {
    const { out } = await swarm(plan(Array.from({ length: 13 }, (_, i) => ({ id: `t${i}`, check: undefined })), { check: 'none' }), (l, prompt) => {
      if (!l.startsWith('verifier')) return { status: 'done', summary: 'ok' }
      return prompt.includes('@t0\n要求') ? { verdicts: ['t0', 't1', 't2', 't3'].map((id) => ({ id, ok: id !== 't0', evidence: '不對' })) } : null
    })
    assert.deepEqual([out.ok, out.paused, out.open.map((r) => r.id)], [false, true, ['t0']])
    assert.match(out.open[0].summary, /不對/)
  },
  async '退件後上游重做失敗,沒重做的下游不能算完成'() {
    const { out } = await swarm(plan([{ id: 'a', check: undefined }, { id: 'b', check: undefined, after: ['a'] }, { id: 'c', check: undefined, after: ['a'] }], { check: 'none' }), (l, prompt, all) => {
      if (l.startsWith('verifier')) return { verdicts: ['a', 'b', 'c'].map((id) => ({ id, ok: id === 'c', evidence: `EV-${id}` })) }
      return { status: nameOf(l) === 'a' && all.some((c) => c.label.startsWith('verifier')) ? 'failed' : 'done', summary: 's' }
    })
    const [a, b] = out.results
    assert.deepEqual([out.ok, a.status, b.status, b.verified, out.unverified], [false, 'failed', 'skipped', false, ['c']])
    assert.ok(a.summary.includes('EV-a') && b.summary.includes('EV-b'))
  },
  async '有自己 check 的下游,上游改過後還沒重驗就斷線,要列出來'() {
    const { out } = await swarm(plan([{ id: 'a' }, { id: 'b', after: ['a'] }], { check: 'none' }), (l) => {
      if (l.startsWith('verifier')) return null
      return { status: 'done', summary: 'ok', posts: l === 'b' ? [{ to: 'a', text: '改一下' }] : [] }
    })
    assert.deepEqual([out.ok, out.unverified], [false, ['b']])
  },
  async '驗收前就斷線時,沒驗到的都列出來'() {
    const { out } = await swarm(plan(['a', 'b', 'c', 'd'].map((id) => ({ id, check: undefined })), { check: 'none' }), (l) => (l === 'a' ? { status: 'done', summary: 'ok' } : null))
    assert.deepEqual([out.ok, out.paused, out.unverified], [false, true, ['a']])
  },
  async 'args 是 JSON 字串也能跑'() {
    assert.equal((await swarm(JSON.stringify(plan([{ id: 'a' }])))).out.ok, true)
  },
}
let failed = 0
for (const [name, fn] of Object.entries(tests)) {
  try { await fn(); console.log(`ok   ${name}`) } catch (e) { failed += 1; console.log(`FAIL ${name}\n     ${e.message}`) }
}
console.log(`${Object.keys(tests).length - failed}/${Object.keys(tests).length} 通過`)
process.exit(failed ? 1 : 0)
