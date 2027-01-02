export const PUSH_MARKER = '〔推播〕💬'
export const MAX_OPTIONS = 4
const MAX_LABEL = 40

export type Decision =
  | { kind: 'none' }
  | { kind: 'too-many'; count: number }
  | { kind: 'ask'; question: string; options: string[]; hasPushMarker: boolean }

type OptionLine = { start: boolean; label: string; numbered: boolean }
type Block = { end: number; labels: string[]; numbered: boolean }
type Signal = { line: number; question: string; hasPushMarker: boolean }

const CHOICE_WORD = /哪|選|還是|或是|或者|which/i
const BULLET = /^(?:[-*+]\s+|>\s*)?/
const LETTER = /^\**\s*([A-Z]|\d{1,2})\s*[.)、:：]\s*\**\s*(.+)$/
const CIRCLED = /^\**\s*([①-⑳])\s*\**\s*(.+)$/
const BOLD_LETTER = /^\*\*([A-Z])\*\*\s*[.)、:：—-]?\s*(.*)$/
const PLAN = /^\**\s*(?:方案|選項|Option)\s*([A-Za-z0-9一二三四五六七八九十])\**\s*[.)、:：—-]?\s*(.*)$/i
const TABLE_HEAD = /^(選項|方案|option)$/i
const TABLE_DIVIDER = /^\s*\|?\s*:?-{2,}/

export function cleanLabel(text: string): string {
  const plain = text.replace(/\*\*|__|`/g, '').replace(/\s+/g, ' ').trim()
  return plain.length > MAX_LABEL ? plain.slice(0, MAX_LABEL) : plain
}

function endsWithQuestion(line: string): boolean {
  return /[?？]\s*(?:\*\*|__|`)*\s*$/.test(line)
}

/** 解析單行選項;start 表示這行是第一項(A/1/一/①),會開新區塊。不是選項行回傳 undefined。 */
function optionLine(raw: string): OptionLine | undefined {
  const line = raw.trim().replace(BULLET, '')
  let m = BOLD_LETTER.exec(line)
  if (m) return { start: m[1] === 'A', label: cleanLabel(m[2] || m[1] || ''), numbered: false }
  m = PLAN.exec(line)
  if (m) {
    const key = (m[1] ?? '').toUpperCase()
    return { start: key === 'A' || key === '1' || key === '一', label: cleanLabel(m[2] || line), numbered: false }
  }
  m = CIRCLED.exec(line)
  if (m) return { start: m[1] === '①', label: cleanLabel(m[2] ?? ''), numbered: true }
  m = LETTER.exec(line)
  if (m) return { start: m[1] === 'A' || m[1] === '1', label: cleanLabel(m[2] ?? ''), numbered: /^\d/.test(m[1] ?? '') }
  return undefined
}

function splitRow(line: string): string[] {
  return line.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(c => c.trim())
}

/** lines[i] 若是「選項/方案」表格的表頭(下一行為分隔列),回傳以第一欄為 label 的區塊。 */
function tableBlock(lines: readonly string[], i: number, limit: number): Block | undefined {
  const line = lines[i] ?? ''
  if (!line.trim().startsWith('|')) return undefined
  const head = (splitRow(line)[0] ?? '').replace(/\*\*/g, '')
  if (!TABLE_HEAD.test(head) || !TABLE_DIVIDER.test(lines[i + 1] ?? '')) return undefined
  const labels: string[] = []
  let j = i + 2
  while (j < limit && (lines[j] ?? '').trim().startsWith('|')) {
    const cell = cleanLabel(splitRow(lines[j] ?? '')[0] ?? '')
    if (cell) labels.push(cell)
    j++
  }
  return { end: j - 1, labels, numbered: false }
}

/** 找出 lines[0..limit) 之中最後一個選項區塊。 */
function lastBlock(lines: readonly string[], limit: number): Block | undefined {
  const blocks: Block[] = []
  let cur: Block | undefined
  let gap = 0
  for (let i = 0; i < limit; i++) {
    const table = tableBlock(lines, i, limit)
    if (table) {
      blocks.push(table)
      cur = undefined
      i = table.end
      continue
    }
    const line = lines[i] ?? ''
    const opt = optionLine(line)
    if (opt) {
      if (!cur || opt.start) {
        cur = { end: i, labels: [], numbered: opt.numbered }
        blocks.push(cur)
      }
      if (opt.label) cur.labels.push(opt.label)
      cur.end = i
      gap = 0
    } else if (cur) {
      gap += line.trim() === '' ? 1 : 2
      if (gap > 3 || /^#{1,6}\s/.test(line.trim())) cur = undefined
    }
  }
  return blocks[blocks.length - 1]
}

/** 找出提問行:優先取最後一個〔推播〕💬 行;沒有就取最後一行內文,且它必須以問號結尾。 */
function findSignal(lines: readonly string[]): Signal | undefined {
  for (let i = lines.length - 1; i >= 0; i--) {
    const line = lines[i] ?? ''
    const idx = line.indexOf(PUSH_MARKER)
    if (idx >= 0) {
      const question = cleanLabel(line.slice(idx + PUSH_MARKER.length)).replace(/^[:：\s]+/, '')
      return { line: i, question, hasPushMarker: true }
    }
  }
  for (let i = lines.length - 1; i >= 0; i--) {
    const line = (lines[i] ?? '').trim()
    if (line === '' || line.includes('〔推播〕')) continue
    if (!endsWithQuestion(line)) return undefined
    const question = line.replace(BULLET, '').replace(/\*\*|__/g, '').trim()
    return { line: i, question, hasPushMarker: false }
  }
  return undefined
}

export function parseDecision(answer: string): Decision {
  const lines = answer.replace(/\r/g, '').split('\n')
  const signal = findSignal(lines)
  if (!signal) return { kind: 'none' }
  const block = lastBlock(lines, signal.line)
  if (!block || block.labels.length < 2) return { kind: 'none' }
  if (block.numbered && !CHOICE_WORD.test(signal.question)) return { kind: 'none' }
  if (block.labels.length > MAX_OPTIONS) return { kind: 'too-many', count: block.labels.length }
  return { kind: 'ask', question: signal.question || '請選擇', options: block.labels, hasPushMarker: signal.hasPushMarker }
}
