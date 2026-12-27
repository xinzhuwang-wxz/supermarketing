/** Only the public summary and account-scoped checks belong in the browser. */
export const requirementNames = {
  length: '正文字数', summary: '分享摘要', required: '必须出现', forbidden: '禁止出现',
  images: '图片数量', videos: '视频数量', audio: '音频数量', sources: '来源数量',
  placements: '正文图位', role: '素材用途', file: '交付文件', review: '人工核对',
} as const

export type RequirementKind = keyof typeof requirementNames
export type Requirement = {
  kind: RequirementKind
  platform?: string
  mode?: 'hard' | 'reference'
  min?: number
  max?: number
  value?: string
  metric?: 'visible' | 'characters'
  role?: string
  evidence?: ('source' | 'caption' | 'license')[]
  rework?: string
}
export const inputLabels = {
  account: '经营账号', package: '账号包', skills: '技能', preferences: '偏好',
  request: '本次指令', workflow: '工作流',
}
export type Readiness = { ready: boolean; issues: string[] }
export type GenerationCapability = {
  name: string
  layer: string
  mode: 'delivery' | 'staged' | 'report' | 'operations'
  output: string
  authority: string
  checks: string[]
  stages: string[]
  stage?: string
}
export type GenerationContract = {
  readiness?: Readiness
  gaps?: string[]
  schema?: number
  digest: string
  accountId?: string
  bindingGeneration?: number | null
  platform?: string
  packageVersion?: number | null
  skills?: {
    name: string
    status: string
    digest?: string
    files?: { path: string; digest: string }[]
    capability?: GenerationCapability
  }[]
  inputs?: Partial<Record<keyof typeof inputLabels, string>>
  conflicts?: string[]
  requirements?: (Requirement & { id: string; source: string })[]
}
export type ReviewVerdict = 'pass' | 'rework' | 'accept_deviation'
export type GenerationReview = {
  actor: string
  evidence: string
  digest: string
  exceptions: Record<string, string>
  findings?: Record<string, string>
  verdicts?: Record<string, ReviewVerdict>
  revision?: number
  at?: string
  created?: string
}
export type GenerationCheck = {
  imageIssues?: {
    number: number
    fields: ('position' | 'source' | 'caption' | 'license')[]
  }[]
  id: string
  kind: string
  source: string
  status: 'passed' | 'blocked' | 'review' | 'exception'
  message: string
  mode?: string
  actual?: unknown
  expected?: unknown
  verdict?: ReviewVerdict
}
export type GenerationReport = {
  status: 'passed' | 'blocked' | 'review' | 'unconfigured'
  digest: string
  contractDigest?: string
  checks: GenerationCheck[]
  counts?: Record<string, number>
  artifacts?: { name: string; role?: string; digest?: string; kind: string; size: number }[]
  review?: GenerationReview | null
  reviewState?: 'not_started' | 'incomplete' | 'rework' | 'accepted' | 'stale'
}
export type GenerationResult = {
  directConfirmation?: boolean
  generationReviewHistory?: GenerationReview[]
  generationUnavailable?: boolean
  generationContract?: GenerationContract | null
  generationReport?: GenerationReport | null
}

export const isBounded = (kind: string) => ['length', 'images', 'videos', 'audio', 'sources', 'placements'].includes(kind)

export const metricUnits: Partial<Record<RequirementKind, string>> = {
  length: '字', images: '张', videos: '段', audio: '段', sources: '条', placements: '处',
}
export const evidenceLabels = { source: '来源', caption: '图注', license: '许可说明' }

export function ruleValue(rule: Requirement) {
  if (rule.kind === 'summary') return '提供分享摘要'
  if (rule.kind === 'review') return [rule.value, rule.rework && '未通过时 · ' + rule.rework].filter(Boolean).join(' / ')
  const target = bounds(rule) + (metricUnits[rule.kind] || '')
  return [target, rule.metric === 'visible' && '净正文', rule.role && '用途 ' + rule.role,
    rule.evidence?.map(key => evidenceLabels[key]).join('、')].filter(Boolean).join(' · ')
}

function bounds(rule: Requirement) {
  if (rule.value !== undefined) return rule.value
  if (rule.min != null && rule.max != null) return rule.min === rule.max ? String(rule.min) : rule.min + ' 至 ' + rule.max
  if (rule.min != null) return '至少 ' + rule.min
  if (rule.max != null) return '最多 ' + rule.max
  return '未填写'
}

export function requirementIssue(rule: Requirement) {
  if (rule.platform !== undefined && (!rule.platform.trim() || rule.platform.length > 80)) return '请核对适用平台'
  if (rule.role !== undefined && (!rule.role.trim() || rule.role.length > 80)) return '请核对媒体用途'
  if (rule.rework !== undefined && (!rule.rework.trim() || rule.rework.length > 1000)) return '请填写具体返工方式'
  if (rule.kind === 'summary') return ''
  if (!isBounded(rule.kind)) {
    if (!rule.value?.trim() || rule.value.length > 1000) return '请填写 1 到 1000 字的要求'
    if (rule.kind === 'file' && (/[\\/]/.test(rule.value) || ['.', '..'].includes(rule.value))) return '请只填文件名，去掉目录'
    return ''
  }
  if (rule.min == null && rule.max == null) return '请至少填写一个界限'
  if ([rule.min, rule.max].some(value => value != null && (!Number.isSafeInteger(value) || value < 0 || value > 10000000))) return '请使用 0 到 10000000 之间的整数'
  if (rule.min != null && rule.max != null && rule.min > rule.max) return '下限不能高于上限'
  return ''
}

export function generationStatus(result: GenerationResult, stale = false) {
  const { generationReport: report, generationContract: contract } = result
  if (result.generationUnavailable) return 'unavailable'
  if (stale || (contract && report?.contractDigest && contract.digest !== report.contractDigest)) return 'stale'
  if (contract?.gaps?.length || contract?.conflicts?.length ||
    report?.checks?.some(row => row.status === 'blocked' || (row.status === 'exception' && row.mode !== 'reference'))) return 'blocked'
  if (report?.status === 'blocked') return 'blocked'
  if (report?.reviewState === 'rework' || report?.checks?.some(row => row.status === 'review' || row.verdict === 'rework') ||
    Object.values(report?.review?.verdicts ?? {}).includes('rework')) return 'review'
  if (report && (report.reviewState === 'incomplete' || report.reviewState === 'stale' ||
    report.checks?.some(row => {
      if (row.kind !== 'review' && row.status !== 'exception') return false
      const required = row.kind === 'review' ? 'pass' : 'accept_deviation'
      return report.reviewState !== 'accepted' || report.review?.digest !== report.digest ||
        report.review?.verdicts?.[row.id] !== required || (row.verdict && row.verdict !== required)
    }))) return 'stale'
  if (report && !(report.status === 'unconfigured' && contract?.requirements?.length)) return report.status
  return contract ? 'pending' : 'unconfigured'
}

export function permitsDelivery(result: GenerationResult) {
  const status = generationStatus(result)
  return status === 'passed' || status === 'unconfigured'
}

/** Rework replaces a complete decision, including any earlier affirmative choices. */
export function reviewItems(report: GenerationReport) {
  const items = report.checks.filter(row => row.kind === 'review' ||
    row.mode === 'reference' && (row.status === 'review' || row.status === 'exception'))
  return items.some(row => row.status === 'review') ? items : []
}

export function specificEvidence(reason: string, minimum = 4) {
  const text = reason.trim()
  const words = text.normalize('NFKC').toLowerCase().replace(/[^\p{L}]/gu, '')
  if (/(?:给自己|自评|自打|自我评分).{0,10}(?:满分|分|[0-9])/.test(text.normalize('NFKC'))) return false
  return text.length <= 4000 && Array.from(words).length >= minimum && new Set(words).size >= 3 &&
    !/^(?:已|同意|人工|审核|审校|复核|通过|很好|合格|没有问题|没问题|符合要求|全部|无需修改|同意例外|满分|自评|ok|pass)+$/.test(words)
}

export function reviewDraft(report: GenerationReport, actor: string, evidence: string, reasons: Record<string, string>,
  notes: Record<string, string> = {}, choices: Record<string, ReviewVerdict> = {}) {
  const items = reviewItems(report)
  const gaps = new Map<string, string>()
  if (!actor.trim() || actor.length > 120 || /^(模型|agent|ai|机器人|系统|自动审校|自评)$/i.test(actor.trim().normalize('NFKC'))) {
    gaps.set('actor', '填写实际审核人的姓名')
  }
  const findings: Record<string, string> = {}
  const exceptions: Record<string, string> = {}
  const verdicts: Record<string, ReviewVerdict> = {}
  const seen = new Set<string>()
  items.forEach(({ id, kind }, index) => {
    const verdict = choices[id]
    const affirmative = kind === 'review' ? 'pass' : 'accept_deviation'
    if (verdict !== affirmative && verdict !== 'rework') gaps.set('choice-' + index, '请选择本项结论')
    const note = ((verdict === 'accept_deviation' ? reasons : notes)[id] ?? '').trim()
    const normalized = note.normalize('NFKC').replace(/[^\p{L}\p{N}]/gu, '').toLowerCase()
    if (!specificEvidence(note)) gaps.set('note-' + index, '请写至少 4 个文字，说明具体核对结果')
    else if (seen.has(normalized)) gaps.set('note-' + index, '请为本项填写不同的依据')
    else if (verdict === affirmative && contradictsApproval(note)) gaps.set('note-' + index, '依据与结论不符，请核对或选择返工')
    else seen.add(normalized)
    verdicts[id] = verdict
    if (verdict === 'accept_deviation') exceptions[id] = note
    else findings[id] = note
  })
  const summary = items.length === 1 ? findings[items[0].id] ?? exceptions[items[0].id] : evidence.trim()
  const rework = Object.values(verdicts).includes('rework')
  if (items.length > 1) {
    if (!specificEvidence(summary)) gaps.set('evidence', '请填写具体的整体审校依据')
    else if (!rework && contradictsApproval(summary)) gaps.set('evidence', '总评与逐项结论不符，请核对')
  }
  const review = items.length && !gaps.size && report.digest && report.status === 'review' &&
    generationStatus({ generationReport: report }) === 'review'
    ? { actor: actor.trim(), digest: report.digest, evidence: summary, findings, exceptions, verdicts } : undefined
  return { items, gaps, review, rework }
}

// Prompt for an explicit correction. Only the server certifies a decision.
function contradictsApproval(note: string) {
  return /(?:建议|须|需|要求|请|应当)(?:先|立即)?(?:退回|返工|退修|重写)|(?:不同意|不接受偏离|未通过审核|未获授权|未获得授权|禁止发布)/.test(note.replace(/(?:无需|无须|不用|不再|不必)返工/g, ''))
}

export function prepareReview(...args: Parameters<typeof reviewDraft>) {
  return reviewDraft(...args).review
}

export function describeRequirements(rules: Requirement[], platformName = (platform: string) => platform) {
  return rules.map(rule => [
    rule.platform ? platformName(rule.platform) : '全部平台',
    rule.mode === 'reference' ? '参考' : '必须',
    requirementNames[rule.kind] ?? rule.kind, ruleValue(rule),
  ].join(' · ')).join('\n') || '未配置'
}

/** Advisory only. The server checks all rules together before activating a candidate. */
export function activationHint(rule: Requirement, platform: string) {
  if (rule.platform && rule.platform !== platform) return '此项不适用于当前平台，无法作为本平台的启用条件。'
  if (rule.mode === 'reference') return '参考目标不计入启用所需的硬指标或独立审校项。'
  if (rule.kind === 'review') {
    if (!specificEvidence(rule.value ?? '', 6)) return '请写明具体核对对象和标准，至少 6 个文字。'
    if (!specificEvidence(rule.rework ?? '', 6) || rule.value?.trim() === rule.rework?.trim()) {
      return '请单独说明未达标时的返工办法，至少 6 个文字。'
    }
  }
  if (rule.kind === 'length' && Math.max(rule.min ?? 0, rule.max ?? 0) <= 1) {
    return '仅要求 0 或 1 字无法作为启用指标，请按实际文章篇幅设置范围。'
  }
  if (['images', 'videos', 'audio', 'placements'].includes(rule.kind) && !(rule.min && rule.min > 0)) {
    return '要将此项作为启用指标，请设置至少为 1 的下限。'
  }
  if (rule.kind === 'file' && !/^.+\.[^.]+$/.test(rule.value?.trim() || '')) return '请填写包含扩展名的交付文件名。'
  return ''
}

/** Compare effective declarations without flattening the author’s original fields or order. */
export function packageAdditions(current: Requirement[], incoming: Requirement[], skills: string, names: string[], platform: string) {
  const identity = (rule: Requirement) => JSON.stringify([
    rule.kind, rule.mode ?? 'hard', rule.platform ?? platform, rule.min, rule.max,
    rule.metric ?? 'characters', rule.role, [...(rule.evidence ?? [])].sort(), rule.value?.trim(), rule.rework?.trim(),
  ])
  const existing = new Set(current.map(identity))
  const additions = incoming.filter(rule => {
    const key = identity(rule)
    if (existing.has(key)) return false
    existing.add(key)
    return true
  })
  const configured = new Set(skills.split(/[，,、;；\n\r]+/).map(name => name.trim().replace(/^\//, '')))
  const missing = [...new Set(names)].filter(name => !configured.has(name))
  const updated = missing.length ? [skills, ...missing].filter(Boolean).join('\n') : skills
  return { additions, missing, updated }
}
