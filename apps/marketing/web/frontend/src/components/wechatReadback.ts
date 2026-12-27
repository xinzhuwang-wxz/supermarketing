export const states = {
  unchecked: '未核实',
  present: '仍在草稿箱',
  changed: '草稿已改名',
  published: '平台已发表',
  sent: '有发送记录',
  deleted: '发表后已删除',
  not_found: '范围内未找到',
  unconfirmed: '未确认',
}

export const observations = {
  unchecked: ['本次绑定尚未核实', '可按原草稿号查询公众号后台。'],
  present: ['草稿箱有原草稿号', '未打开编辑器，正文和图片尚未比对。'],
  changed: ['原草稿标题已变化', '草稿号相同，标题与存稿时不同。正文和图片尚未比对。'],
  published: ['发表记录有原草稿号', '平台已记录发表成功，发表版本内容尚未比对。'],
  sent: ['后台有发送记录', '只确认了发送，发表结果待核实。'],
  deleted: ['平台标记作品已删除', '有成功发表记录，后续已标记删除。'],
  not_found: ['本次查询未找到原草稿号', '已查范围内未匹配，去向待核实。请勿重复存稿。'],
  unconfirmed: ['暂时无法确认原草稿去向', '请核对公众号登录和后台访问权限，保留原存稿回执。'],
}

const failures = {
  profile: '当前绑定的浏览器资料不可用',
  busy: '公众号后台正在使用，请稍后再核实',
  browser: '无法打开当前绑定的浏览器',
  session: '请重新核对公众号后台登录状态',
  identity: '公众号主体未能核实',
  drafts: '草稿箱列表未能读取',
  draft_id: '草稿箱缺少可核对的唯一编号',
  publications: '发表记录未能读取',
  publication_id: '发表记录缺少唯一编号或结果',
  sent_hint: '旧版发送记录含原草稿号，发表结果待核实',
  recheck: '读取后未能再次确认公众号主体',
  timeout: '查询超时，稍后再查',
  runner: '本机未返回有效核实结果',
}
export type Scope = { accountId: string; bindingGeneration: number }
type Observation = {
  observedAt: string | null
  status: keyof typeof states
  workId?: string | null
  publishedAt?: string | null
  sentAt?: string | null
  titleMatched?: boolean | null
  deleted?: boolean | null
}
export type Readback = Scope & Observation & {
  operationId: string
  originalGeneration: number
  originalSuccess: boolean
  originalTitle?: string
  originalAt?: string
  draftPages?: number[]
  publicationPages?: number[]
  reason?: string | null
  lastConfirmed?: Observation | null
}
export type Batch = Scope & { items: Readback[]; nextCursor: string | null; failedOperationIds: string[] }

function date(value: unknown): value is string {
  return typeof value === 'string' && /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)$/.test(value) &&
    Number.isFinite(Date.parse(value))
}

export function time(value?: string | null) {
  return date(value) ? new Date(value).toLocaleString('zh-CN', { timeZoneName: 'short' }) : ''
}

export function reason(value?: string | null) {
  return typeof value === 'string' && Object.hasOwn(failures, value) ? failures[value as keyof typeof failures] : ''
}

export function valid(result: Readback, reader: Scope, operationId: string, live: boolean) {
  return result.operationId === operationId && result.accountId === reader.accountId &&
    result.bindingGeneration === reader.bindingGeneration && result.originalSuccess === true &&
    Number.isSafeInteger(result.originalGeneration) && result.originalGeneration > 0 &&
    result.originalGeneration <= reader.bindingGeneration && typeof result.status === 'string' &&
    Object.hasOwn(states, result.status) && (result.status === 'unchecked'
      ? !live && result.observedAt === null : date(result.observedAt))
}

// Do not merge a partial response unless every requested operation is accounted for exactly once.
export function validBatch(batch: Batch, scope: Scope, requested?: string[]) {
  if (batch.accountId !== scope.accountId || batch.bindingGeneration !== scope.bindingGeneration) return false
  if (!Array.isArray(batch.items) || !Array.isArray(batch.failedOperationIds) ||
    (batch.nextCursor !== null && !/^[a-f0-9]{32}$/.test(batch.nextCursor))) return false
  const ids = [...batch.items.map(item => item.operationId), ...batch.failedOperationIds]
  if (ids.length > 50 || new Set(ids).size !== ids.length || ids.some(id => !/^[a-f0-9]{32}$/.test(id))) return false
  if (requested && (requested.length !== ids.length || ids.some(id => !requested.includes(id)))) return false
  return batch.items.every(item => valid(item, scope, item.operationId, Boolean(requested)) &&
    typeof item.originalTitle === 'string' && date(item.originalAt))
}
