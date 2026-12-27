/** Read-only projections. Actions link to the owner of the underlying operation. */
import { request } from './api'
import type { OperatingAccount } from '../components/OperatingAccounts'

export const domains = {
  decision: '经营决定',
  schedule: '定时投递', flow: '工作流', media: '媒体任务', art: '稿件出图', radar: '潜客雷达',
  signal: '经营信号', allocation: '逐号分配', capture: '拍摄', run: '制作运行', version: '作品版本', feedback: '作品反馈',
  manuscript: '平台稿件', calendar: '内容日历', creative: '已审排期', delivery: '人工交付', publication: '历史发布',
}
export const states = {
  unknown: '待核实', waiting: '待处理', failed: '失败', running: '执行中',
  queued: '已登记', done: '已完成', stopped: '已停止',
}
export const checks = {
  copy: '正文', video: '成片', cover: '封面', body: '正文配图', images: '配图', requirements: '交稿要求',
  review: '独立审校', approval: '内容审核', receipt: '出图回执', scope: '账号',
}
type Origin = keyof typeof domains
type Outcome = keyof typeof states
export type Task = {
  changeId?: string; followed?: boolean; attentionDue?: boolean; discussable?: boolean
  domain?: 'operations' | 'knowledge' | 'decision' | 'execution' | 'improvement'
  branches?: { id: string; name: string; kind: string }[]
  kind: Origin; id: string; title: string; status: Outcome; result: string; next: string; target: string
  operationId: string; revision: string; requestId: string; at: string; platform: string; reference: string
  generation: number | null
  context?: Record<string, string>
  draftReceipt?: { number?: string; recordedAt?: string }
  observations?: { practice:boolean; known:number; missing:number; simulated:number; simulatedMissing:number }
  checks?: Partial<Record<keyof typeof checks, string>>
  focus?: 'cover' | 'body-images' | 'review'
  aliases?: string[]
  sourceLabel?: string
  origin?: string
  outputs?: { title: string; id: string; target: string }[]
  deliveries?: { scheduleId: string; messageId?: string; scheduledAt: string; deliveredAt?: string }[]
}
type Scope = { accountId: string; bindingGeneration: number | null }
type Inbox = Scope & { items: Task[]; unavailable: Origin[]; sources: Origin[]; platforms?: string[] }
export type Preview = Scope & {
  id: string; revision: number; excerpt: string; truncated: boolean; image?: string; role?: string; imageIssue?: string
}

/** Drop stale replies if a different account was selected or rebound while the query ran. */
export async function inboxOwner(signal: AbortSignal) {
  const directory = await request<{ active: string | null; accounts: OperatingAccount[] }>('/api/operating-accounts', { signal })
  const id = directory.active || ''
  const selected = directory.accounts.find(row => row.accountId === id)
  if (id && !selected) throw Error('经营账号已变化，请刷新后重试')
  return {accountId: id, bindingGeneration: selected?.bindingGeneration ?? null, selected}
}

export async function loadInbox(signal: AbortSignal) {
  const {accountId: id, selected} = await inboxOwner(signal)
  const data = await request<Inbox>('/api/operations-inbox?accountId=' + encodeURIComponent(id), { signal })
  if (data.accountId !== id || data.bindingGeneration !== (selected?.bindingGeneration ?? null)) {
    throw Error('经营账号或绑定已变化，请刷新任务')
  }
  return { ...data, selected }
}

export function taskKey(task: Task) { return task.kind + ':' + task.id }

export function taskAction(task: Task) {
  if (task.kind === 'publication' && task.target === '#/publish' &&
      typeof task.platform === 'string' && typeof task.operationId === 'string' &&
      /^[a-z][a-z0-9-]{0,63}$/.test(task.platform) && /^[0-9a-f]{32}$/.test(task.operationId)) {
    return '#/publish/receipt/' + task.platform + '/' + task.operationId
  }
  if (!/^#\/manuscripts\/[0-9a-f]{32}\/[0-9a-f]{32}$/.test(task.target)) return task.target
  if (task.kind === 'manuscript' && task.status === 'queued' && task.context?.日历) {
    return task.target.replace('#/manuscripts/', '#/calendar/manuscript/')
  }
  return task.focus ? task.target + '?focus=' + task.focus : task.target
}

/** Only the current, actionable draft carries an approval step. Never derive a missing asset from a count. */
export function checkAction(task: Task, key: string) {
  if (task.kind !== 'manuscript' || task.status !== 'waiting' || !task.focus || !task.checks?.approval ||
    !Object.hasOwn(task.checks, key) ||
    task.target !== '#/manuscripts/' + task.reference + '/' + task.id ||
    !/^#\/manuscripts\/[0-9a-f]{32}\/[0-9a-f]{32}$/.test(task.target)) return
  if (key === 'cover') return task.target + '?focus=cover'
  if (key === 'body' || key === 'images') return task.target + '?focus=body-images'
  if (key === 'review' || key === 'requirements' || key === 'approval') return task.target + '?focus=review'
}

export function rowSummary(task: Task) {
  const readings = task.observations
  if (readings) {
    const {practice,known,missing,simulated,simulatedMissing} = readings
    if (practice) return {
      state: '本机演练', result: simulated ? '已录入 ' + (simulated-simulatedMissing) + ' 项' +
        (simulatedMissing ? ' · ' + simulatedMissing + ' 项缺失' : '') : '尚未录入演练指标',
    }
    const result = known || missing ? '已记录 ' + known + ' 项' + (missing ? ' · ' + missing + ' 项缺失' : '') : '等待读取实际指标'
    return { state: states[task.status], result }
  }
  const state = task.checks?.approval || states[task.status]
  const body = task.checks?.body
  const result = task.focus === 'cover' && task.checks?.approval && body?.startsWith('缺正文图')
    ? [task.result, body].join(' · ') : task.result
  return { state, result: result === state ? '' : result }
}

export async function loadPreview(scope: Scope, task: Task, signal: AbortSignal) {
  const url = '/api/operations-inbox/manuscripts/' + encodeURIComponent(task.reference) + '/' + encodeURIComponent(task.id)
  const params = new URLSearchParams({ accountId: scope.accountId, revision: task.revision })
  const data = await request<Preview>(url + '?' + params, { signal })
  if (data.accountId !== scope.accountId || data.bindingGeneration !== scope.bindingGeneration ||
    data.id !== task.id || String(data.revision) !== task.revision) throw Error('稿件或账号已变化，请刷新任务')
  return data
}

export function matchesTask(task: Task, search: string, kind: string, status: string) {
  if (kind && task.kind !== kind || status && task.status !== status) return false
  const term = search.trim().toLowerCase()
  return !term || [task.title, task.id, task.operationId, task.requestId, task.reference, task.revision,
    task.next, task.result, task.platform, task.sourceLabel, domains[task.kind], states[task.status], task.at,
    ...Object.values(task.context ?? {}), ...Object.values(task.checks ?? {}), ...task.aliases ?? [],
    ...task.outputs?.flatMap(o => [o.title, o.id]) ?? [], ...task.deliveries?.flatMap(d => [d.messageId, d.scheduleId]) ?? []]
    .some(value => value?.toLowerCase().includes(term))
}

export const queues = { action: '待我处理', followed: '关注', all: '全部', done: '已完成' }
export type Queue = keyof typeof queues

export function priority(task: Task) {
  if (task.status === 'unknown') return 0
  if (task.status === 'failed') return 1
  if (task.status !== 'waiting') return 5
  if (task.context?.截止 || task.result?.includes('冲突')) return 2
  if (task.focus && task.focus !== 'review') return 3
  return 4
}

export function taskQueues(items: Task[], query: string, kind: string, status: string, platform = '') {
  const all = items.filter(row => (!platform || row.platform === platform) && matchesTask(row, query, kind, status))
  all.sort((a, b) => priority(a) - priority(b) || (priority(a) === 2
    ? (Date.parse(a.context?.截止 || '') - Date.parse(b.context?.截止 || '') || 0) : 0))
  return {
    action: all.filter(row => ['unknown', 'waiting', 'failed'].includes(row.status)),
    followed: all.filter(row => row.followed),
    all,
    done: all.filter(row => row.status === 'done'),
  }
}

export type InboxView = {
  branch?: string; cursor?: string; updatesOnly?: boolean; receiptHistory?: boolean
  kind: string; platform: string; status: string; query: string; queue: Queue; filters: boolean
  limit: number; selected: string; top: number; fromList: boolean
}
export const blankInbox: InboxView = {
  kind: '', platform: '', status: '', query: '', queue: 'all', filters: false, limit: 40, selected: '', top: 0, fromList: false,
}

/** Browser history contains only navigation state. Never revive a task or preview from it. */
export function restoreInbox(saved: Partial<InboxView & Scope> | null, data: Inbox, embedded: boolean): InboxView {
  if (!saved || saved.accountId !== data.accountId || saved.bindingGeneration !== data.bindingGeneration) {
    return { ...blankInbox, queue: embedded && data.items.some(task => priority(task) < 5) ? 'action' : 'all' }
  }
  return {
    kind: data.sources.find(source => source === saved.kind) || '',
    status: saved.status && Object.hasOwn(states, saved.status) ? saved.status : '',
    query: typeof saved.query === 'string' ? saved.query.slice(0, 256) : '',
    queue: saved.queue && Object.hasOwn(queues, saved.queue) ? saved.queue : 'all',
    platform: saved.platform && (data.platforms?.includes(saved.platform) || data.items.some(row => row.platform === saved.platform)) ? saved.platform : '',
    branch: saved.queue === 'followed' && typeof saved.branch === 'string' ? saved.branch.slice(0,640) : '',
    updatesOnly: saved.queue === 'followed' && saved.updatesOnly === true,
    receiptHistory: (saved.queue === 'action' || saved.queue === 'all') && saved.receiptHistory === true,
    cursor: typeof saved.cursor === 'string' ? saved.cursor.slice(0,128) : '',
    filters: saved.filters === true,
    selected: typeof saved.selected === 'string' ? saved.selected : '',
    limit: Number.isSafeInteger(saved.limit) ? Math.max(40, Math.min(saved.limit!, data.items.length)) : 40,
    top: Number.isFinite(saved.top) ? Math.max(0, saved.top!) : 0,
    fromList: saved.fromList === true,
  }
}
