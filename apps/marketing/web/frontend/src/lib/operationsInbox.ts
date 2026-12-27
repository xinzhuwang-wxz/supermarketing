/** Read-only projections. Actions link to the owner of the underlying operation. */
import { request } from './api'
import type { OperatingAccount } from '../components/OperatingAccounts'

export const domains = {
  decision: '经营决定',
  schedule: '定时投递', flow: '工作流', media: '媒体任务', art: '稿件出图', radar: '潜客雷达',
  signal: '选题线索', allocation: '账号分工', capture: '拍摄', run: '作品制作', version: '作品版本', feedback: '作品反馈',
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
  if (task.kind === 'delivery' && task.target?.startsWith('#/ideas/campaign/')) {
    const parts = task.target.slice('#/ideas/campaign/'.length).split('/')
    if (parts.length === 3 && parts.every(id => /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(id))) {
      return task.target + '?focus=delivery'
    }
  }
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

const signalTitles = new Map([
  ['热点信号', '热点线索'], ['RSS信号', '订阅更新'], ['雷达信号', '潜客线索'], ['导入信号', '导入的线索'],
  ['素材批次信号', '新一批素材'], ['回复信号', '收到的回复'], ['作品反馈信号', '作品反馈'], ['经营信号', '活动线索'],
])

export function taskVersion(task: Pick<Task, 'kind' | 'revision'>) {
  return task.kind !== 'signal' && /^[1-9]\d*$/.test(task.revision) ? 'v' + task.revision : ''
}

// Only replace generated placeholders. A user title may itself contain technical terms.
export function taskTitle(task: Pick<Task, 'kind' | 'id' | 'title'> & Partial<Pick<Task,'reference' | 'next'>>) {
  if (task.kind === 'signal' && (!task.next || task.next === '查看信号归属')) {
    return signalTitles.get(task.title) || task.title || domains.signal
  }
  if (task.kind === 'radar' && task.title === '雷达目标 ' + task.id) {
    return /^\d{1,6}$/.test(task.id) ? '监控目标 ' + task.id : '潜客监控目标'
  }
  if ((task.kind === 'flow' || task.kind === 'schedule') && task.reference && task.title === '工作流 ' + task.reference) {
    return task.kind === 'schedule' ? '工作流投递' : '工作流执行'
  }
  return task.title || domains[task.kind]
}

export function taskSource(task: Task) {
  if (task.kind === 'schedule') {
    if (task.sourceLabel === 'DSH 定时投递') return '定时投递'
    if (task.sourceLabel === '手动开轮') return '手动启动'
  }
  return task.sourceLabel
}

export function taskNext(task: Task) {
  if (task.kind === 'signal' && task.next === '查看信号归属') {
    return task.result.includes('待确认活动归属') ? '确认所属活动' : '查看线索'
  }
  if (task.kind === 'delivery' && task.next === '查看逐号作品与交付') {
    if (task.result === '已交接，待确认') return '核对交接结果'
    if (task.result.includes('待补')) return '补充作品链接'
    return '查看作品交付'
  }
  if (task.kind === 'publication' && task.next === '用操作编号核对原回执') return '核对原回执'
  if (task.kind === 'schedule' && task.next === '核对原时段与运行结果') return '核对投递与运行'
  if (task.kind === 'creative' && task.next === '核查排期及原操作') return '查看排期与发布结果'
  if (task.kind === 'run' && task.next === '查看执行节点') return '查看制作进度'
  if (task.kind === 'allocation' && task.next === '核对分配') return '查看账号分工'
  if (task.kind === 'art' && task.next === '核对原图和出图回执') return '核对配图与生成结果'
  return task.next
}

export function rowSummary(task: Task) {
  if (task.kind === 'signal' && task.context?.记录类型 === '本地演练') {
    return { state: '演练', result: task.result }
  }
  if (task.kind === 'delivery' && task.context?.记录类型 === '本地演练') {
    if (task.result === '演练已登记，待补演练链接') return { state:'演练', result:'已登记交付，请补充作品链接' }
    if (task.result === '演练已回填，不计入实绩') return { state:'演练', result:'已补充作品链接，不计入实绩' }
  }
  if (task.kind === 'signal' && task.next === '查看信号归属') {
    const result = task.result.replace('待确认活动归属', '请确认这条线索属于哪个活动')
      .replace('已登记研究机会', '已加入待研究的选题')
    return { state: states[task.status], result }
  }
  const readings = task.observations
  if (readings) {
    const {practice,known,missing,simulated,simulatedMissing} = readings
    if (practice) return {
      state: '演练', result: simulated ? '已录入 ' + (simulated-simulatedMissing) + ' 项' +
        (simulatedMissing ? ' · ' + simulatedMissing + ' 项缺失' : '') : '请补充作品表现数据',
    }
    const result = known || missing ? '已记录 ' + known + ' 项' + (missing ? ' · ' + missing + ' 项缺失' : '') : '等待读取实际指标'
    return { state: states[task.status], result }
  }
  const state = task.checks?.approval || states[task.status]
  const body = task.checks?.body
  const result = task.focus === 'cover' && task.checks?.approval && body?.startsWith('缺正文图')
    ? [task.result, body].join(' · ') : task.result
  if (task.kind === 'schedule' || task.kind === 'flow') {
    return { state, result: result.replace('历史记录，绑定代次未登记', '历史账号授权待核对')
      .replace('暂无稿库回执', '尚未确认入库').replace('稿库回执 ', '入库 ') }
  }
  if (task.kind === 'allocation' && result === '已分配，执行前核对资源窗口') {
    return { state, result: '已分配，开工前请确认人员和设备时间' }
  }
  if (task.kind === 'version' && result === '已记录整稿通过，交付前复核权利') {
    return { state, result: '审稿已通过，交付前请确认素材许可' }
  }
  if (task.kind === 'creative') {
    return { state, result: result.replace('已错过时间窗', '已错过计划发布时间')
      .replace('原始回执缺失或不一致', '发布记录缺失或不一致，请核对平台结果')
      .replace('渠道回执待核对', '请核对平台的处理结果') }
  }
  if (task.kind === 'run') {
    return { state, result: result.replace('节点执行中', '正在制作').replace('待领取或继续节点', '等待接手或继续制作')
      .replace('节点已采用，作品审稿另查', '制作结果已采用，请另行核对审稿状态')
      .replace('节点结果待采用', '请确认是否采用制作结果').replace('已取消，保留原产物', '已取消，已完成的内容仍保留')
      .replace('节点失败，先核对原请求', '制作失败，请先核对上次提交的结果')
      .replace('原请求、停止结果或费用待核实', '请核对上次提交、停止结果和费用')
      .replace(/(\d+) 份节点产物$/, '$1 份制作成果') }
  }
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

export const queues = { action: '待我处理', active: '进行中', followed: '关注', all: '全部', done: '已完成' }
export type Queue = keyof typeof queues

export function priority(task: Task) {
  if (task.status === 'unknown') return 0
  if (task.status === 'failed') return 1
  if (task.status !== 'waiting') return 5
  if (task.context?.截止 || task.context?.优先处理 || task.result?.includes('冲突')) return 2
  if (task.focus && task.focus !== 'review') return 3
  return 4
}

export function taskQueues(items: Task[], query: string, kind: string, status: string, platform = '') {
  const all = items.filter(row => (!platform || row.platform === platform) && matchesTask(row, query, kind, status))
  all.sort((a, b) => priority(a) - priority(b) || (priority(a) === 2
    ? (Date.parse(a.context?.截止 || '') - Date.parse(b.context?.截止 || '') || 0) : 0))
  return {
    action: all.filter(row => ['unknown', 'waiting', 'failed'].includes(row.status)),
    active: all.filter(row => ['running', 'queued'].includes(row.status)),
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
