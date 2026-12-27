import { useState } from 'react'
import {
  generationStatus, inputLabels, reviewDraft, reviewItems, requirementNames, ruleValue,
  type GenerationCapability, type GenerationCheck, type GenerationContract, type GenerationReport, type GenerationResult, type GenerationReview, type ReviewVerdict,
} from '../lib/generationContract'
import { PLATFORMS } from '../lib/publicationPlatforms'
import './RequirementsCheck.css'

type Props = GenerationResult & {
  label?: string
  stale?: boolean
  onEditBody?: () => void
  onCheck?: (review?: GenerationReview) => Promise<void>
  disabled?: boolean
  defaultOpen?: boolean
  preview?: boolean
}

const statusText = {
  passed: '已核对', blocked: '需修正', review: '待确认', exception: '已记录例外',
  unavailable: '账号待核对', stale: '内容已变更', pending: '待检查', unconfigured: '未配置',
}
const nextStep = {
  unavailable: '请切换到稿件所属的经营账号，并核对账号绑定。',
  passed: '本版检查已完成。修改后要重新核对，发布需另行确认。',
  blocked: '请先修正以下项目，再保存并重新检查。',
  review: '请逐项核对本版内容和实物。提交审校不会触发发布。',
  stale: '以下为上次记录。请保留当前修改，并重新检查本版。',
  pending: '已取得要求，尚未收到本版检查结果。',
  unconfigured: '尚无可核对的要求。可在逐号账号包中配置交稿要求。',
}
const inputStatus: Record<string, string> = { loaded: '已载入', missing: '缺失', unset: '未指定' }
const kindLabels: Record<string, string> = { ...requirementNames, structure: '交付结构', image: '图片', video: '视频', audio: '音频', invalid: '文件不可用', snapshot: '快照', missing: '缺少配置', conflict: '规则冲突', artifact: '实物检查' }
const formatValue = (value: unknown): string => {
  if (value == null || value === '') return '无'
  if (typeof value === 'boolean') return value ? '是' : '否'
  if (Array.isArray(value)) return value.map(formatValue).join('、') || '无'
  if (typeof value === 'object') return Object.entries(value).filter(([, v]) => v != null)
    .map(([key, v]) => (({ min: '下限', max: '上限', value: '要求' } as Record<string,string>)[key] ?? key) + ' ' + formatValue(v)).join('，') || '无'
  return typeof value === 'string' || typeof value === 'number' ? String(value) : '无'
}

function ContractRules({ contract }: { contract: GenerationContract }) {
  return contract.requirements?.map(rule => <div className="req-rule" key={rule.id}>
    <p>{kindLabels[rule.kind] || rule.kind} · {ruleValue(rule)}</p>
    <small>{rule.mode === 'reference' ? '参考目标' : '必须满足'} · {rule.source}</small>
  </div>)
}

function previewLine(contract: GenerationContract) {
  const rules = contract.requirements ?? []
  const hard = rules.filter(rule => rule.mode !== 'reference' && rule.kind !== 'review')
  const keyRules = hard.filter(rule => ['length', 'images', 'videos', 'audio', 'placements', 'file', 'required', 'forbidden'].includes(rule.kind))
  const items = keyRules.length ? keyRules : hard
  const version = contract.inputs?.package === 'missing' ? '账号包缺失'
    : contract.inputs?.package === 'unset' ? '未配置账号包'
      : contract.packageVersion != null ? '账号包 v' + contract.packageVersion : ''
  const counts = [version, rules.length + ' 项要求', hard.length + ' 项硬指标'].filter(Boolean).join(' · ')
  const metrics = items.slice(0, 3).map(rule => (kindLabels[rule.kind] ?? rule.kind) + ' ' + ruleValue(rule))
  return { counts, metrics: metrics.join('，') }
}

const modeNames: Record<GenerationCapability['mode'], string> = {
  delivery: '内容交付', staged: '分阶段制作', report: '报告', operations: '操作记录',
}

function SkillSource({ skill }: { skill: NonNullable<GenerationContract['skills']>[number] }) {
  const capability = skill.capability
  const title = skill.name + ' · ' + (inputStatus[skill.status] || skill.status)
  const files = skill.files ?? []
  return <div className="req-skill">
    <p>{title}</p>
    {capability && <dl>
      <div><dt>本次阶段</dt><dd>{capability.stage || modeNames[capability.mode]}</dd></div>
      <div><dt>{capability.stage === '参考方法' ? '方法产物' : '交付目标'}</dt><dd>{capability.output}</dd></div>
      <div><dt>核对依据</dt><dd>{capability.authority}</dd></div>
    </dl>}
    {(skill.digest || !!files.length || !!capability?.checks.length) && <details>
      <summary>{capability?.checks.length ? '检查项与文件版本' : '文件版本'}{skill.digest && ' · ' + skill.digest.slice(0, 10)}</summary>
      {capability && capability.stages.length > 1 && <p>阶段 · {capability.stages.join(' → ')}</p>}
      {capability && !!capability.checks.length && <ul>{capability.checks.map(item => <li key={item}>{item}</li>)}</ul>}
      {files.map(file => <p key={file.path}>{file.path}<br /><code>{file.digest}</code></p>)}
    </details>}
  </div>
}

function ContractSources({ contract, preview, report }: {
  contract: GenerationContract; preview?: boolean; report?: GenerationReport | null
}) {
  const platform = PLATFORMS.find(p => p.key === contract.platform)?.label || contract.platform
  const gaps = contract.gaps ?? []
  const conflicts = contract.conflicts ?? []
  const problems = [...gaps, ...conflicts].filter(reason => !report?.checks?.some(row => row.message?.includes(reason)))
  return <div className="req-sources">
    {!preview && <p>{[platform, contract.packageVersion != null && '账号包 v' + contract.packageVersion,
      contract.bindingGeneration != null && '绑定代次 ' + contract.bindingGeneration].filter(Boolean).join(' · ')}</p>}
    {problems.map((problem, index) => <p role="alert" key={index}>{problem}</p>)}
    {preview ? <ContractRules contract={contract} /> : !!contract.requirements?.length && <details>
      <summary>本次要求 · {contract.requirements.length} 项</summary>
      <ContractRules contract={contract} />
    </details>}
    <details>
      <summary>来源与版本{contract.skills?.length ? ' · ' + contract.skills.length + ' 个技能' : ''}</summary>
      {contract.accountId && <p>账号 {contract.accountId}</p>}
      {preview && <p>{[platform, contract.bindingGeneration != null && '绑定代次 ' + contract.bindingGeneration].filter(Boolean).join(' · ')}</p>}
      {contract.inputs && <dl>{(Object.keys(inputLabels) as (keyof typeof inputLabels)[]).map(key => {
        const state = contract.inputs?.[key]
        return state && <div key={key}><dt>{inputLabels[key]}</dt><dd>{inputStatus[state] || state}</dd></div>
      })}</dl>}
      {contract.skills?.map(skill => <SkillSource key={skill.name} skill={skill} />)}
      <small>要求快照 <code>{contract.digest}</code></small>
    </details>
  </div>
}

function CheckRow({ check, review }: { check: GenerationCheck; review?: GenerationReview | null }) {
  const message = check.message || formatValue(check.expected)
  return <div className="req-rule">
    <p><span className="req-status" data-state={check.verdict ?? check.status}>{check.verdict ? verdictNames[check.verdict] : statusText[check.status] || check.status}</span>
      {kindLabels[check.kind] || check.kind}</p>
    <p>{message.replace(/。请修正后重新核对$/, '')}</p>
    {check.actual != null && !message.includes(formatValue(check.actual)) &&
      (typeof check.actual === 'object' || typeof check.actual === 'number' || typeof check.actual === 'string') &&
      <small>实际 · {formatValue(check.actual)}</small>}
    {review?.findings?.[check.id] && !message.includes(review.findings[check.id]) && <p>本项依据 · {review.findings[check.id]}</p>}
    {review?.exceptions?.[check.id] && !message.includes(review.exceptions[check.id]) && <p>本项例外 · {review.exceptions[check.id]}</p>}
    <small>{check.source}</small>
  </div>
}

const verdictNames = { pass: '符合', rework: '返工', accept_deviation: '接受偏离' }

function revealError(element: HTMLParagraphElement | null) {
  element?.scrollIntoView({ block: 'center' })
}

function ReviewHistory({ records, contract }: { records: GenerationReview[]; contract?: GenerationContract | null }) {
  return <details className="req-history">
    <summary>历次审校意见 · {records.length} 条</summary>
    <p>可对照过去的依据。当前结论见本版交稿检查。</p>
    {records.map((record, index) => <div key={index} className="req-rule">
      <p>{[record.actor, record.revision && '版本 ' + record.revision, record.at || record.created].filter(Boolean).join(' · ')}</p>
      {!Object.keys(record.verdicts ?? {}).length && <small>旧记录未逐项确认</small>}
      <p>{record.evidence}</p>
      {Object.entries({ ...record.findings, ...record.exceptions }).map(([id, note]) => {
        const rule = contract?.requirements?.find(row => row.id === id)
        const verdict = record.verdicts?.[id]
        return <p key={id}>{verdict && verdictNames[verdict] + ' · '}{rule ? ruleValue(rule) : '原审校项'}<br />{note}</p>
      })}
    </div>)}
  </details>
}

function Review({ report, contract, submit }: {
  report: GenerationReport; contract?: GenerationContract | null; submit: (review: GenerationReview) => Promise<boolean>
}) {
  const [actor, setActor] = useState('')
  const [evidence, setEvidence] = useState('')
  const [notes, setNotes] = useState<Record<string, string>>({})
  const [choices, setChoices] = useState<Record<string, ReviewVerdict>>({})
  const [locating, setLocating] = useState(false)
  const { items, gaps, review, rework } = reviewDraft(report, actor, evidence, notes, notes, choices)
  const first = gaps.keys().next().value
  const issue = (field: string) => locating && gaps.has(field) && <small role={first === field ? 'alert' : undefined}
    className="req-issue">{gaps.get(field)}</small>
  const done = items.filter((_, i) => !gaps.has('choice-' + i) && !gaps.has('note-' + i)).length
  function locate(button: HTMLButtonElement) {
    setLocating(true)
    const target = button.closest('.req-review')?.querySelector<HTMLElement>('[data-field="' + first + '"]')
    target?.focus({ preventScroll: true })
    target?.scrollIntoView({ block: 'center' })
  }
  async function send() {
    if (!review || !await submit(review)) return
    setActor('')
    setEvidence('')
    setNotes({})
    setChoices({})
    setLocating(false)
  }
  if (!items.length) return null
  return <details className="req-review" open={report.reviewState !== 'rework'}>
    <summary>{report.reviewState === 'rework' ? '重新审校本版' : '逐项审校'} · {done} / {items.length}</summary>
    <label>审核人<input className="sm-field" data-field="actor" maxLength={120} value={actor}
      onChange={e => setActor(e.target.value)} placeholder="填写本人姓名" />{issue('actor')}</label>
    {items.map((row, index) => {
      const deviation = row.kind !== 'review'
      const affirmative = deviation ? 'accept_deviation' : 'pass'
      const selected = choices[row.id]
      const reworkHint = contract?.requirements?.find(rule => rule.id === row.id)?.rework
      const prompt = deviation ? '参考偏离 · ' + (kindLabels[row.kind] || row.kind) : formatValue(row.expected)
      return <section key={row.id} className="req-decision">
        <p>{index + 1}. {prompt}</p>
        {deviation && <p>{row.message || formatValue(row.expected)}</p>}
        <small>{row.source}</small>
        <div className="req-choices" role="group" aria-label={prompt}>
          {([affirmative, 'rework'] as const).map(verdict => <button key={verdict} type="button" className="sm-btn"
            data-field={verdict === affirmative ? 'choice-' + index : undefined} data-verdict={verdict}
            aria-pressed={selected === verdict} onClick={() => setChoices({ ...choices, [row.id]: verdict })}>
            {verdictNames[verdict]}
          </button>)}
        </div>
        {issue('choice-' + index)}
        {selected === 'rework' && reworkHint && <p>返工要求 · {reworkHint}</p>}
        <label>{selected === 'rework' ? '返工意见' : deviation ? '偏离理由' : '本项依据'}
          <textarea className="sm-field" data-field={'note-' + index} rows={2} maxLength={4000} value={notes[row.id] ?? ''}
            placeholder={selected === 'rework' ? '指出需要修改的内容和原因' : deviation ? '说明本版偏离目标的原因' : '写明核对的段落、素材和结果'}
            onChange={e => setNotes({ ...notes, [row.id]: e.target.value })} />
          {issue('note-' + index)}
        </label>
      </section>
    })}
    {items.length > 1 && <label>整体审校依据<textarea className="sm-field" data-field="evidence" rows={2} maxLength={4000}
      placeholder="写明核对的原始材料和整体判断" value={evidence} onChange={e => setEvidence(e.target.value)} />{issue('evidence')}</label>}
    <p>{rework ? '已选返工。提交后本版仍需修改和复审。' : '每条依据至少 4 个文字，请分别写明具体结果。'}</p>
    <div className="sm-actions">
      {!review && first && <button type="button" className="sm-btn" onClick={e => locate(e.currentTarget)}>定位待补项</button>}
      <button type="button" disabled={!review} className="sm-btn sm-btn--primary" onClick={send}>
        {rework ? '提交返工意见' : '提交依据并重验'}
      </button>
    </div>
  </details>
}

export default function RequirementsCheck({ label = '交稿检查', generationContract: contract, generationReport: report,
  generationUnavailable, generationReviewHistory = [], stale, onCheck, onEditBody, disabled, defaultOpen, preview = false }: Props) {
  const [checking, setChecking] = useState(false)
  const [error, setError] = useState<{ message: string; digest?: string }>()
  const status = generationStatus({ generationContract: contract, generationReport: report, generationUnavailable }, stale)
  const items = report && status === 'review' && report.status === 'review' && onCheck ? reviewItems(report) : []
  const editing = report?.reviewState === 'rework' ? [] : items
  const history = report?.review && !report.review.verdicts && !generationReviewHistory.includes(report.review)
    ? [...generationReviewHistory, report.review] : generationReviewHistory
  const returned = report?.reviewState === 'rework' && status === 'review'
  const active = report?.checks?.filter(item => item.status !== 'passed' && !editing.includes(item))
    .sort((a, b) => Number(b.status === 'blocked') - Number(a.status === 'blocked')) || []
  const passed = report?.checks?.filter(item => item.status === 'passed') || []
  async function run(review?: GenerationReview) {
    if (!onCheck || checking || disabled) return false
    setChecking(true)
    setError(undefined)
    try { await onCheck(review); return true }
    catch (cause) {
      const message = cause instanceof TypeError ? '未收到检查结果，请恢复连接后先重新检查本版'
        : cause instanceof Error ? cause.message : '检查失败，请重新核对'
      setError({ message, digest: report?.digest })
      return false
    }
    finally { setChecking(false) }
  }
  if (generationUnavailable) return <details className="requirements-check" open>
    <summary>{label} · {statusText.unavailable}</summary>
    <p role="alert">{nextStep.unavailable}</p>
  </details>
  if (preview && contract && !report) {
    const { counts, metrics } = previewLine(contract)
    const missing = contract.gaps?.length || Object.values(contract.inputs ?? {}).filter(state => state === 'missing').length
    const conflicts = contract.conflicts?.length || 0
    const firstIssue = contract.gaps?.[0] || contract.conflicts?.[0] ||
      (missing ? '部分要求未能载入，请核对来源与版本' : '')
    return <details className="requirements-check req-preview" open={defaultOpen}>
      <summary>
        <span>{label}</span>
        <span className="req-counts">{counts}</span>
        {!!(missing || conflicts) && <span className="req-problems">
          {[missing && missing + ' 项缺失', conflicts && conflicts + ' 项冲突'].filter(Boolean).join(' · ')}
        </span>}
        {metrics && <span className="req-metrics">{metrics}</span>}
        {firstIssue && <span className="req-metrics req-warning">{firstIssue}</span>}
      </summary>
      <ContractSources contract={contract} preview />
    </details>
  }
  return <details className="requirements-check" open={defaultOpen ?? (status === 'blocked' || status === 'review')}>
    <summary>{label}<span className="req-status" data-state={returned ? 'rework' : status}>{returned ? '需返工' : statusText[status]}</span></summary>
    <p>{returned ? '本版有返工意见，请修改后再审。提交审校不会触发发布。' : nextStep[status]}</p>
    {status === 'review' && report?.reviewState === 'incomplete' && <p>原记录缺少完整的逐项结论，请重新核对。</p>}
    {status === 'review' && report?.reviewState === 'stale' && <p>原审校对应的内容已变化，本版需要重新审校。</p>}
    {onEditBody && active.some(row => ['length', 'sources', 'required', 'forbidden'].includes(row.kind)
      && ['blocked', 'review'].includes(row.status)) &&
      <button type="button" className="sm-btn sm-btn--ghost" onClick={onEditBody}>去编辑正文</button>}
    {contract && <ContractSources contract={contract} report={report} />}
    {active.map(check => <CheckRow key={check.id} check={check} review={report?.review} />)}
    {!!passed.length && <details><summary>已核对 · {passed.length} 项</summary>
      {passed.map(check => <CheckRow key={check.id} check={check} review={report?.review} />)}
    </details>}
    {!!report?.artifacts?.length && <details><summary>交付实物 · {report.artifacts.length} 件</summary>
      {report.artifacts.map((file, i) => <div key={i} className="req-rule">
        <p>{file.name}</p>
        <small>{kindLabels[file.kind] || file.kind}{file.role && ' · ' + file.role} · {file.size} 字节</small>
        {file.digest && <code>{file.digest}</code>}
      </div>)}
    </details>}
    {report?.digest && <details><summary>检查记录{report.review?.actor && ' · ' + report.review.actor}</summary>
      {report.review && <p>审校依据 · {report.review.evidence}</p>}
      {report.counts && <dl>{Object.entries(report.counts).map(([kind, count]) => <div key={kind}>
        <dt>{kindLabels[kind] || kind}</dt><dd>{formatValue(count)}</dd>
      </div>)}</dl>}
      <small>结果摘要 <code>{report.digest}</code></small>
    </details>}
    {!!history.length && <ReviewHistory records={history} contract={contract} />}
    {onCheck && <fieldset disabled={disabled || checking}>
      {report && !!items.length && <Review key={report.digest}
        contract={contract} report={report} submit={run} />}
      <button type="button" className="sm-btn" onClick={() => run()}>{checking ? '正在检查…' : '重新检查'}</button>
    </fieldset>}
    {error && error.digest === report?.digest && <p ref={revealError} role="alert">{error.message}</p>}
  </details>
}
