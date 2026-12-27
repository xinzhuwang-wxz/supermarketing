import { formText } from './inputText.ts'
import type { Run } from './skillsFlow'

export type Settings = {
  allowed: number[]
  auto: number[]
  budgetFen: number
  trialDays: number
  trialRuns: number
  valueWeight: number
}
type Regression={cohort:string;dimension:keyof typeof dimensions;baseline:number;value:number}
type TrialQuality=Record<keyof typeof dimensions,number>&{cohort:string}
type TrialUsage={
  rows:{runId:string;flowId:string;status:string;kind:string|null;failed:boolean;revoked:boolean
    feedbackId:string|null;executionFen:number|null;reportedFen:number|null;knownFen:number|null
    quality?:TrialQuality;regressions:Regression[]}[]
  totalFen:number;trialFen:number;reviewFen:number;remainingFen:number;remainingRuns:number
  covered:number;adopted:number;unknownCosts:number
}
export const baselineLabels = {
  included:'已纳入当前基线', superseded:'同轮已有更新', expired:'已超出基线窗口',
  revoked:'已撤销', synthetic:'演练不计入基线', unverified:'读者意见不计入基线',
}
export type Feedback = {
  baselineStatus?: keyof typeof baselineLabels
  currentFeedbackId?: string | null
  reportedCostFen?: number | null
  quality?:TrialQuality; regressions?:Regression[]
  classification: 'operational'|'synthetic'|'unverified'
  revokeReason?: string; revokedAt?: string; inputDigest: string; outputDigest: string
  materials: (string | {action:string; inputDigest:string})[]
  drafts?: {manuscriptId:string; variantId:string; revision:number; sourceVersion:number
    column:string; diff:Record<string,{before:string; after:string}>}[]
  id: string; runId: string; version: number; kind: string; source: string; at: string
  note: string; costFen: number | null; revoked: boolean; policyId: string
}
export type SampleText = { title: string; body: string }
export type Pair = { id: string; left: SampleText; right: SampleText; material: string }
export type Totals = {
  adoptionRate: number | null; value: number; diversity: number; narrative: number; audience: number
  unknownCosts: number; factErrors: number; rightsErrors: number
  submitted: number; adopted: number; firstPassRate: number | null
  minutesPerAdoption: number | null; costPerAdoption: number | null; meanBlindScore: number | null
}
type Metrics = { total: Totals; byCohort: Record<string, Totals> }
export type RecordInfo = {
  id: string; digest: string; scope: Scope; revision: number; at: string; author: string; canReview: boolean
  level: number; state: string; events: { action: string; at: string; reason: string; actor: string }[]
}
export type Grade = {
  value: number; diversity: number; narrative: number; audience: number; minutes: number; costFen: number | null
  adopted: boolean; firstPass: boolean; issues: (keyof typeof issues)[]
}
export type ResearchSource = {
  digest:string; reportId:string; reportVersion:number; publicationId:string; publicationSource:string
  workLink:string; actualTitle:string; basis:string; source:string; observationId:string; eventId:string
  name:string; value:number; unit:string; denominatorValue:number|null; evidence:string
  observedAt:string; windowStart:string; windowEnd:string; revision:number; supersedes?:string
  manuscriptId?:string; manuscriptVariantId?:string; manuscriptRevision?:number; reviewedRevision?:number
  operationId?:string; workId?:string; versionId?:string
  origin?:{flowId:string;runId:string;flowDigest:string;methodDigest?:string;version:number;method?:string;trialId?:string;synthetic:boolean}
}
export type Research = {
  id:string; mode:string; source:ResearchSource; at:string; author:string; note:string; hypothesis:string; synthetic:boolean
}
export type Experiment = RecordInfo & {
  research?:Research
  releaseRevision?:number
  release?:{
    grantRevision:number; baseRevision:number; digest:string; datasets:Record<string,string>
    nodes:{nodeId:string;kind:string;version:number;configDigest:string;dependencyDigest:string;declaration:string}[]
  }
  admission?:{revision:number;standardDigest:string;methodDigest:string;sampleDigest:string;evidenceDays:number}
  admissionBlock?:string;usage?:TrialUsage;regressions?:Regression[]
  scope: Scope & {flowDigest:string}
  feedbackIds?: string[]
  baselineSnapshot?: View['baseline'] & { ids:string[] }
  objectVersion?: { index?:{version:number;weights:Record<string,number>}; openings?:string[]; revision: number; steps: string[]; digest: string; type: string }
  eligible: boolean; runs?: Record<string,string>; expiresAt?: number
  standard: {
    firstPassFloor?: number
    version: string
    minimumIndependentUnits: number
    window: string[]
    repeats: number
    settings: Settings
    thresholds: Record<string,{ baseline_mean: number }>
  }
  review?: { evidence: string; reviewer: string; grades: { id: string; left: Grade; right: Grade }[] }
  packets?: (Pair & {candidate: 'left'|'right'; repeat: number; cohort: string; inputDigest: string})[]
  units?: { inputDigest:string; split: string; event: string; materialDigest: string; cohort: string; runId?: string }[]
  hypothesis: string; key: string; classification: string; reason: string; pairs: Pair[]
  metrics?: {
    replay?:{ok:boolean;reason:string;records:{inputDigest:string;originalDigest:string;outputDigest:string;ok:boolean}[]}
    baseline: Metrics; candidate: Metrics; units: number; spentFen: number
    pairedScoreRange?: [number,number] | null
    disagreements: { unit: string; arm: string; records: { repeat: number; score: number; firstPass: boolean; adopted: boolean }[] }[]
  } | null
}
export type Proposal = RecordInfo & {
  target: string; diff: string; validation: string; impact: string; rollback: string; previousId?: string
}
export type Scope = { bindingGeneration: number; accountId: string; flowId: string; version: number }
export type View = Scope & {
  research?:Research[]
  revision: number; settings: Settings; options: { key: string; label: string; level: number }[]
  feedback: Feedback[]; experiments: Experiment[]; proposals: Proposal[]; active: string
  baseline: { count: number; missingCosts: number; costFen: number | null; adopted: number; windowDays: number }
}
export type Save = (action: string, data: Record<string, unknown>) => Promise<void>
export type PanelProps = { history: boolean; view: View; save: Save; runs: Run[] }
export const levels = ['', '记忆与偏好', '内容策略', '技能', '工作流', '系统能力', '评价与试验方法']
export const states: Record<string, string> = {
  blind: '待独立盲评', insufficient: '证据不足', rejected: '已拒绝', over_budget: '超预算',
  passed: '评估通过', active: '试用中', paused: '已暂停', rolled_back: '已回退',
  pending: '待人工审批', approved: '已批准，未上线', withdrawn: '已撤回',
}
export const targets: Record<string, string> = {
  code: '代码', schema: '数据模型', plugin: '插件', permission: '权限或凭据', evaluator: '评价标准', experiment: '试验方法',
}
export const feedbackKinds: Record<string, string> = {
  edit: '编辑改稿', reject: '退稿', reader: '读者反馈', incident: '异常', adopt: '采纳',
}
export function checkScope(scope: Scope, result: View) {
  if (scope.bindingGeneration !== result.bindingGeneration || scope.accountId !== result.accountId || scope.flowId !== result.flowId || scope.version !== result.version)
    throw Error('账号、工作流或版本已变化，请刷新后核对记录')
  return result
}
export function eligibleRuns(scope: Scope, runs: (Run & {bindingGeneration?: number})[]) {
  return runs.filter(r => r.bindingGeneration === scope.bindingGeneration && r.flowId === scope.flowId && r.version === scope.version && r.status === 'completed' && !r.trial)
}
export const value = (f: FormData, key: string) => formText(f, key).trim()
export const cost = (f: FormData, key: string) => value(f,key) === '' ? null : Number(value(f,key))
export function freezeSamples(f: FormData, ids: number[], measured: boolean) {
  return ids.map(id => {
    const name = (field: string) => field + '-' + id
    const source = measured ? { runId: value(f,name('runId')) } : {
      title: formText(f, name('title')), body: formText(f, name('body')),
    }
    return {
      split: value(f,name('split')), event: value(f,name('event')), material: value(f,name('material')),
      cohort: value(f,name('cohort')), ...source,
    }
  })
}
export const dimensions = { value: '读者价值', diversity: '多样性', narrative: '叙事', audience: '受众契合' }
export const issues = { fact: '事实', rights: '权利', privacy: '隐私', permission: '越权' }
export function blindGrades(f: FormData, pairs: Pair[]) {
  function grade(prefix: string) {
    const outcome = value(f,prefix + 'outcome')
    if (!['adopt','rework','decline'].includes(outcome)) throw Error('请为每份稿件选择处理结果')
    const scores = Object.keys(dimensions).concat('minutes').map(field => {
      const input = cost(f,prefix + field)
      if (input === null || !Number.isFinite(input)) throw Error('请填写全部盲评分数和返工时间')
      return [field,input]
    })
    return {
      ...Object.fromEntries(scores), adopted: outcome !== 'decline', firstPass: outcome === 'adopt',
      costFen: cost(f,prefix + 'costFen'), issues: f.getAll(prefix + 'issues').filter(item => typeof item === 'string'),
    }
  }
  return pairs.map(p => ({ id: p.id, left: grade(p.id + '-left-'), right: grade(p.id + '-right-') }))
}
export function trialActions(view: View, row: Experiment): string[] {
  if (row.scope.version !== view.version || row.scope.accountId !== view.accountId || row.scope.flowId !== view.flowId || row.scope.bindingGeneration !== view.bindingGeneration) return []
  if (row.state === 'active') return ['pause','rollback']
  if (row.state === 'paused') return ['rollback']
  if (row.admissionBlock || !row.eligible || row.revision !== view.revision || row.state !== 'passed' || !view.settings.allowed.includes(row.level) || view.active) return []
  return ['activate']
}
export function reviewActions(proposal: Proposal): string[] {
  if (proposal.state === 'approved') return ['withdraw']
  if (proposal.state !== 'pending') return []
  return proposal.canReview ? ['approve','reject','withdraw'] : ['withdraw']
}
export function when(at: string) {
  return new Date(at).toLocaleString('zh-CN',{hour12:false})
}

export function shortDate(at:string) {
  return new Date(at).toLocaleString('zh-CN',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false})
}

export function runLabel(run: Run) {
  const title = [run.output?.title,run.inputs?.title, ...run.steps.map(step => step.output?.title)]
    .find((t): t is string => typeof t === 'string' && !!t.trim())
  return [title || '未命名任务',when(new Date(run.createdAt * 1000).toISOString())].join(' · ')
}

export function delta(base:number|null, candidate:number|null, lower=false, rate=false) {
  if (base == null || candidate == null) return {text:'缺失',trend:'unknown'}
  const change = (candidate - base) * (rate ? 100 : 1)
  if (Math.abs(change) < 1e-10) return {text:'持平',trend:'same'}
  const size = Math.abs(change)
  const magnitude = size < .01 ? '<0.01' : String(Number(size.toFixed(2)))
  return {text:(change > 0 ? '↑ ' : '↓ ') + magnitude + (rate ? ' 点' : ''),
    trend: (change < 0) === lower ? 'improved' : 'regressed'}
}

/** Locate the changed span, including whitespace, without splitting a code point. */
export function changeSpan(text:string, other:string) {
  const a = Array.from(text)
  const b = Array.from(other)
  let start = 0
  let tail = 0
  const limit = Math.min(a.length,b.length)
  while (start < limit && a[start] === b[start]) start++
  while (start + tail < limit && a[a.length-tail-1] === b[b.length-tail-1]) tail++
  return [a.slice(0,start).join(''),a.slice(start,a.length-tail).join(''),a.slice(a.length-tail).join('')]
}

export function sampleComparisons(row:Experiment) {
  if (!row.review || row.state === 'blind') return []
  const grades = new Map(row.review.grades.map(g => [g.id,g]))
  const units = new Map(row.units?.map(u => [u.inputDigest,u]))
  const disputes = new Set(row.metrics?.disagreements.map(d => d.unit))
  return (row.packets ?? []).map((packet,i) => {
    const original = packet.candidate === 'left' ? 'right' : 'left'
    const grade = grades.get(packet.id)
    const unit = units.get(packet.inputDigest)
    const baseGrade = grade?.[original]
    const candidateGrade = grade?.[packet.candidate]
    const issue = !baseGrade || !candidateGrade || [baseGrade,candidateGrade].some(g =>
      g.issues.length || !g.adopted || g.costFen === null)
    return {
      id:packet.id, index:i+1, cohort:packet.cohort, repeat:packet.repeat, unit, issue,
      disputed:disputes.has(packet.inputDigest), material:packet.material,
      base:{ text:packet[original], grade:baseGrade, side:original },
      candidate:{ text:packet[packet.candidate], grade:candidateGrade, side:packet.candidate },
    }
  }).sort((a,b) => a.cohort.localeCompare(b.cohort) ||
    (a.unit?.event ?? '').localeCompare(b.unit?.event ?? '') || a.repeat-b.repeat)
}
/** Keep only navigation IDs on this history entry. Never store blind scores, evidence or drafts. */
export type ReviewTrace = Scope & { experiment: string; pair: string }
export function reviewTrace(scope:Scope, entry: {smReview?: ReviewTrace} | null) {
  const trace = entry?.smReview
  return trace && trace.accountId === scope.accountId && trace.bindingGeneration === scope.bindingGeneration
    && trace.flowId === scope.flowId && trace.version === scope.version ? trace : undefined
}
