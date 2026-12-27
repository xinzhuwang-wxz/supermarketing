import type { Account, Manuscript, Variant } from './manuscripts'
import { useState } from 'react'
import {
  generationStatus, requirementNames, reviewDraft, type GenerationCheck, type GenerationReport, type GenerationResult, type ReviewVerdict,
} from './generationContract'

type Answers = {
  scope: string
  actor: string
  evidence: string
  notes: Record<string, string>
  choices: Record<string, ReviewVerdict>
}

export function useReviewForm(report?: GenerationReport | null, context = '') {
  const scope = context + ':' + report?.digest
  const empty: Answers = { scope, actor: '', evidence: '', notes: {}, choices: {} }
  const [saved, setSaved] = useState<Answers>()
  const values = saved?.scope === scope ? saved : empty
  const { actor, evidence, notes, choices } = values
  const progress = report?.status === 'review' ? reviewDraft(report, actor, evidence, notes, notes, choices) : undefined
  return { values, progress, update: (data: Partial<Answers>) => setSaved({ ...values, ...data }), reset: () => setSaved(undefined) }
}

const imageLabels = { position: '图位', source: '来源', caption: '图注', license: '许可' }
export function imageTasks(row: GenerationCheck) {
  const tasks = row.imageIssues?.flatMap(issue => {
    if (!Number.isSafeInteger(issue.number) || issue.number < 1 || !Array.isArray(issue.fields)) return []
    return issue.fields.filter(field => Object.hasOwn(imageLabels, field)).map(field => ({
      target: '[data-image-number="' + issue.number + '"] [data-image-field="' + field + '"]',
      label: '正文图 ' + issue.number + ' · ' + imageLabels[field],
    }))
  })
  return tasks?.length ? tasks : [{ target: '.ms-media > summary', label: '核对封面与配图' }]
}

type Progress = ReturnType<typeof reviewDraft>
type ApprovalContext = {
  result: GenerationResult
  progress?: Progress
  needsRecheck: boolean
  needsCreator: boolean
  needsRevision: boolean
  needsCover: boolean
  mediaIssue: string
  targetChanged: boolean
  targetValid: boolean
  bindingChanged: boolean
  missing: 'title' | 'body' | 'skill' | ''
  requestOnly?: boolean
  stale: boolean
  dirty: boolean
  hold: boolean
  pending: boolean
  locked: boolean
  passed: boolean
}

const checks = '.ms-inspector > .requirements-check:last-of-type'
const check = checks + ' > summary'
const recheck = checks + ' [data-recheck]'
const save = '.ms-tools [data-save-variant]'

function step(reason: string, label: string, target: string) {
  return { reason, label, target }
}

function reviewStep({ items, gaps, review, rework }: Progress) {
  const first = gaps.keys().next().value
  const remaining = items.filter((_, i) => gaps.has('choice-' + i) || gaps.has('note-' + i))
  const count = remaining.filter(row => row.kind === 'review').length
  const different = remaining.length - count
  const details = [count && count + ' 项独立审校', different && different + ' 项参考差异'].filter(Boolean).join('、')
  if (first) {
    const position = Number(first.split('-')[1]) + 1
    const label = first === 'actor' ? '填写审核人' : first === 'evidence' ? '补整体依据' : '去核对第 ' + position + ' 项'
    const reason = details ? '还差 ' + details + '。' : '各项已填完。'
    return step(reason + gaps.get(first) + '。', label, checks + ' .req-review [data-field="' + first + '"]')
  }
  if (!review) return step('本版检查记录不完整，请重新检查。', '查看检查', recheck)
  return step(rework ? '已选返工，提交后需修改并复审。' : '依据已填完，提交重验通过后可继续。',
    rework ? '核对返工意见' : '去提交审校', checks + ' [data-submit-review]')
}

export function approvalStep(c: ApprovalContext) {
  if (c.stale) return step('已有新版，请先对照本机暂存。', '查看暂存', '.ms-cache summary')
  if (c.hold) return step(c.pending ? '上次写入结果待查回，请勿重复提交。' : '请先核对协作记录和最新版本。',
    '查看协作状态', '.ms-alerts')
  if (c.needsCreator) return step('平台稿缺少创作账号，关联并保存后才能审校。', '去关联账号', '.ms-creator button')
  if (c.requestOnly) return step('请先完成改写并保存。', '查看改写', '.ms-rewrite > summary')
  if (c.missing === 'skill') return step('尚未选择写作技能。', '去选技能', '.ms-rewrite select:last-child')
  if (c.missing) return step(c.missing === 'title' ? '请补齐标题。' : '请补齐正文。', '去补齐', '.ms-' + c.missing)
  if (c.locked) return step('正文已锁定，请先核对协作记录。', '查看协作改稿', '.ms-collab.ms-fold > summary')
  if (c.dirty || c.needsRevision) return step(c.dirty ? '本机修改尚未保存，保存后需重新审校。' : '请补齐内容，保存新修订后再检查。',
    '查看保存操作', save)
  if (c.targetChanged) return step(c.bindingChanged ? '账号已重新绑定，请重新确认发布目标。' : '发布目标变更尚未确认。',
    '核对发布目标', c.targetValid ? '.ms-handoff .ms-row > button' : '.ms-handoff select')
  if (c.needsCover || c.mediaIssue) return step(c.mediaIssue || '缺少可用的封面图。', '查看素材', '.ms-media > summary')
  if (c.passed) return
  const { generationReport: report, generationContract: contract } = c.result
  const status = generationStatus(c.result, c.needsRecheck)
  if (status === 'unavailable') return step('请切回稿件所属的经营账号并核对绑定。', '查看账号要求', check)
  if (status === 'blocked') {
    const blocked = report?.checks.filter(row => row.status === 'blocked' || row.status === 'exception' && row.mode !== 'reference') ?? []
    const kind = blocked[0]?.kind
    const name = requirementNames[kind as keyof typeof requirementNames] || '交稿要求'
    if (kind === 'placements') {
      const task = imageTasks(blocked[0])[0]
      const next = blocked[0].imageIssues?.length ? '请补齐正文图资料。' : '请核对图位后重新检查。'
      return step(blocked.length + ' 项未达标，' + next, task.label, task.target)
    }
    if (kind === 'summary') return step(blocked.length + ' 项未达标，请补齐分享摘要。', '去补摘要', '.ms-summary-edit textarea')
    return blocked.length
      ? step(blocked.length + ' 项未达标，先核对' + name + '。', '查看未达标项', checks + ' > [data-blocked]')
      : step('交稿要求有缺失或冲突，请先核对。', '查看要求', check)
  }
  if (!contract) return step('未取得本版交稿要求，请核对创作账号和账号包。', '查看交稿检查', check)
  if (status === 'review' && report?.reviewState === 'rework') {
    return step('已退回，请按意见修改并保存，再重新审校。', '查看返工意见', checks + ' > [data-returned]')
  }
  if (status === 'review' && report?.status === 'review' && c.progress?.items.length && report.digest) {
    return reviewStep(c.progress)
  }
  return step(c.needsRecheck ? '上次检查未取得结果，请重新检查本版。'
    : status === 'stale' ? '上次检查已失效，请重新核对本版。' : '本版尚无完整的检查结果。', '去重新检查', recheck)
}

export function focusApproval(root: HTMLElement, selector: string) {
  const media = selector.startsWith('[data-image-number') ? '.ms-media > summary' : check
  const element = root.querySelector<HTMLElement>(selector) ?? root.querySelector<HTMLElement>(media)
  if (!element) return
  for (let parent = element.parentElement; parent && parent !== root; parent = parent.parentElement) {
    if (parent instanceof HTMLDetailsElement) parent.open = true
  }
  if (element.tabIndex < 0) element.tabIndex = -1
  element.focus({ preventScroll: true })
  element.scrollIntoView({ block: 'center', inline: 'nearest' })
}


// Only a current server projection may replace the second, item-by-item review.
export function directlyReviewed(result?: GenerationResult) {
  const report = result?.generationReport
  if (result?.directConfirmation !== true || !report?.digest || report.reviewState === 'rework' ||
    report.checks.some(row => row.verdict === 'rework') || Object.values(report.review?.verdicts ?? {}).includes('rework')) return false
  const status = generationStatus(result)
  return status === 'passed' || status === 'review' && report.status === 'review'
}

type SaveState = {
  direct: boolean
  targetNeeded: boolean
  reconfirm: boolean
  store: boolean
  blocked: boolean
  status: ReturnType<typeof generationStatus>
  returned: boolean
}

// Attach advice only to the matching live revision, never the pre-save snapshot.
export function savedAdvice(state: SaveState) {
  if (state.returned) return '请查看返工意见'
  if (state.status === 'unavailable') return '请核对创作账号'
  if (state.status === 'blocked') return '请补齐交稿要求'
  if (state.blocked) return '请查看交稿检查'
  if (!state.direct) return state.status === 'review' ? '请完成本版审校' : '请核对本版审核状态'
  if (state.targetNeeded) return state.reconfirm ? '请核对发布目标' : '请先选择发布目标'
  return state.store ? '可确认定稿' : '可仅确认审核，不会存入公众号草稿箱'
}


// Presentation only. An ownerless source may lead to target selection, never to confirmation.
export function reviewedBeforeBinding(source: Manuscript, row: Variant, account?: Account, result: GenerationResult = row) {
  if (!account?.accountId || account.platform !== row.platform || row.platform !== 'wechat-oa' || row.format !== 'article' ||
    row.status !== 'draft' || row.requestOnly || row.accountId || row.creationAccountId || row.editorialGeneration != null ||
    row.publishTargetGeneration != null || row.publishTargetChosen || row.manualOnly || row.ownerEpoch ||
    row.generationNeedsRevision || row.generationUnavailable || source.generationUnavailable || source.sourceBlock ||
    source.latestId && source.latestId !== source.id || !row.generationContract || !result.generationContract ||
    !directlyReviewed(result)) return false
  return [source.metadata, source.creationReceipt, source.generationContract, row.generationContract, result.generationContract]
    .every(record => !record || (!record.accountId && record.bindingGeneration == null &&
      (!record.platform || record.platform === row.platform)))
}
