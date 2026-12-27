import { displayName, SKILL_DISPLAY_NAMES } from './skillDisplayNames'

export type Material = {
  label: string
  detail: string
  original: string
  file: boolean
}

export const fileIntro = '材料：请先按路径和摘要核对内容库接收件，发生变化时停止并提示。\n'

function isFile(value: unknown): value is { path: string; sha256: string } {
  if (!value || typeof value !== 'object' || !('path' in value) || !('sha256' in value)) return false
  return typeof value.path === 'string' && !!value.path && typeof value.sha256 === 'string' && /^[a-f0-9]{64}$/.test(value.sha256)
}

function readFile(line: string): Material | undefined {
  try {
    const data = JSON.parse(line)
    if (typeof data?.操作 !== 'string' || !/^[0-9a-f]{32}$/.test(data.操作) ||
      !isFile(data.接收件) || !data.接收件.path.startsWith('续作-' + data.操作 + '/') || !isFile(data.原件) ||
      typeof data.处理 !== 'string' || !Number.isSafeInteger(data.批次总数) || data.批次总数 < 1) return
    const source = data.原件.path.split('/').reverse()
    const name = source.shift()
    const folder = source.length ? '「' + source.reverse().join(' › ') + '」' : ''
    return {
      label: '接收文件 · ' + data.接收件.path.split('/').pop(),
      detail: '来自内容库' + folder + '的「' + name + '」。' + data.处理.split(' · ')[0] + '，本批共 ' + data.批次总数 + ' 件。',
      original: fileIntro + line,
      file: true,
    }
  } catch { return }
}

// New drafts record the exact number of appended materials. Never interpret an author's
// pasted example as a selection. Legacy skill drafts only had a serialized suffix.
export function splitTask(input: string, count = Infinity) {
  let text = input
  const records: Material[] = []
  while (text && records.length < count) {
    const start = text.lastIndexOf('\n') + 1
    const last = text.slice(start)
    const match = /^(?:材料：)?仅参考 skills\/builtin\/([a-z0-9_-]+)\/SKILL\.md 的方法，仍按主技能交付。$/.exec(last)
    if (match && Object.hasOwn(SKILL_DISPLAY_NAMES, match[1])) {
      records.unshift({ label: '参考方法 · ' + displayName(match[1]), original: last, file: false,
        detail: '只借鉴这项技能的做法，交稿要求沿用当前任务。' })
      text = text.slice(0, Math.max(0, start - 1))
      continue
    }
    const offset = start - fileIntro.length
    if (offset < 0 || text.slice(offset, start) !== fileIntro || (offset && !text.slice(0, offset).endsWith('\n\n'))) break
    const row = readFile(last)
    if (!row) break
    records.unshift(row)
    text = text.slice(0, Math.max(0, offset - 2))
  }
  return { text, records }
}

export function joinTask(text: string, records: Material[]) {
  return records.reduce((body, row) => body + (body ? row.file ? '\n\n' : '\n' : '') + row.original, text)
}

export function mergeTasks(left: ReturnType<typeof splitTask>, right: ReturnType<typeof splitTask>) {
  const text = !left.text || left.text === right.text || left.text.endsWith('\n\n' + right.text)
    ? left.text || right.text : [left.text, right.text].filter(Boolean).join('\n\n')
  const records = [...left.records]
  for (const row of right.records) {
    if (!records.some(item => item.original === row.original)) records.push(row)
  }
  return { input: joinTask(text, records), count: records.length }
}

export const checkFiles = '使用前先核对接收文件。文件有变化时，暂停处理并提醒我。'

export function readableTask(input: string, count: number) {
  const { text, records } = splitTask(input, count)
  return [text, ...records.map(row => row.label + '\n' + row.detail), records.some(row => row.file) && checkFiles]
    .filter(Boolean).join('\n\n')
}
