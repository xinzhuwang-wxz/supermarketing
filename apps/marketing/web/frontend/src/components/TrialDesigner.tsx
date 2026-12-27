import { clearTrialDraft, readTrialDraft, saveTrialDraft } from './trialDraft'
import type { TrialDraft } from './trialDraft'
import { formatFen, formatMeanFen } from '../lib/money'
import { YuanInput } from './YuanInput'
import { useLayoutEffect, useRef, useState } from 'react'
import { blankSample, checkPlan, prepareTrial } from './trialMaterials'
import type { Fields, Issue } from './trialMaterials'
import './TrialDesigner.css'

const steps = ['比较标准', '配对作品', '核对与冻结']
const display = (n: number) => n.toLocaleString('zh-CN', { maximumFractionDigits: 5 })
type Props = {
  measured: boolean
  budget: number
  stop: string
  draftKey: string
  submit: (build: () => Promise<object>, draft: TrialDraft) => void
}
export default function TrialDesigner({ draftKey, measured, budget, stop, submit }: Props) {
  const [initial] = useState(() => readTrialDraft(draftKey))
  const saved = initial?.draft
  const [confirmClear, setConfirmClear] = useState(false)
  const [status, setStatus] = useState(!initial ? 'empty' : initial.temporary ? 'temporary' : 'restored')
  const [form, setForm] = useState<Fields>(saved?.form ?? { repeats: '1' })
  const [samples, setSamples] = useState(saved?.samples ?? [blankSample()])
  const [index, setIndex] = useState(saved?.index ?? 0)
  const [step, setStep] = useState(saved?.step ?? 0)
  const [checking, setChecking] = useState(false)
  const [remove, setRemove] = useState(false)
  const [classification, setClassification] = useState(saved?.classification ?? 'synthetic')
  const editing = useRef(false)
  useLayoutEffect(() => {
    if (!editing.current) return
    const stored = saveTrialDraft(draftKey, { form, samples, index, step, classification })
    setStatus(stored ? 'saved' : 'temporary')
  }, [draftKey, form, samples, index, step, classification])
  function discard() {
    editing.current = false
    setStatus(clearTrialDraft(draftKey) ? 'empty' : 'blocked')
    setConfirmClear(false)
    setForm({ repeats: '1' })
    setSamples([blankSample()])
    setClassification('synthetic')
    go(0, 0)
  }
  const root = useRef<HTMLDivElement>(null)
  const sample = samples[index]
  const { issues, minutes, cost, ready, repeats } = checkPlan(form, samples)
  const current = issues.filter(issue => issue.step === step && (issue.index === undefined || issue.index === index))
  const synthetic = !measured || classification === 'synthetic'
  const shown = step === 2 ? issues : checking ? current : []
  function go(to: number, item = index, issue?: Issue) {
    if (status !== 'empty' && !confirmClear) editing.current = true
    setChecking(!!issue)
    setRemove(false)
    setIndex(item)
    setStep(to)
    requestAnimationFrame(() => {
      const target = root.current?.querySelector<HTMLElement>(issue ? '[name="' + issue.field + '"]' : 'h4')
      target?.focus({ preventScroll: true })
      target?.scrollIntoView({ block: issue ? 'center' : 'start' })
    })
  }
  function bind(field: string, row = -2) {
    const source = row === -2 ? form : row === -1 ? sample.work : sample.rounds[row] || {}
    const name = row < 0 ? field : field + row
    const invalid = shown.some(i => i.field === name && i.step === step && (i.index === undefined || i.index === index))
    return {
      name, className: 'sm-field', value: source[field] || '', 'aria-invalid': invalid,
      onChange: (e: { target: { value: string } }) => {
        editing.current = true
        const updated = { ...source, [field]: e.target.value }
        if (row === -2) return setForm(updated)
        const rounds = sample.rounds.slice()
        while (rounds.length < row) rounds.push({})
        if (row >= 0) rounds[row] = updated
        setSamples(samples.map((s, i) => i !== index ? s : row === -1 ? { ...s, work: updated } : { ...s, rounds }))
      },
    }
  }
  const number = (field: string, label: string, row = -2, integer = false) =>
    field === 'cost' || field.startsWith('fee') ? <label>{label}<YuanInput {...bind(field, row)} maxFen={1e10}/></label> :
    <label>{label}<input type="number"  min="0" step={integer ? 1 : 'any'} {...bind(field, row)}/></label>
  const yesNo = (field: string, label: string, row: number) =>
    <label>{label}<select {...bind(field, row)}><option value="">请选择</option>
      <option value="yes">是</option><option value="no">否</option></select></label>
  const issueLink = (i: Issue) => <button key={i.field + i.message} type="button" onClick={() => go(i.step, i.index, i)}>
    {i.message}</button>
  return <div className="trial-design fw-stack" ref={root}>
    <div className="trial-head">
      <h4 tabIndex={-1}>{steps[step]}</h4>
      <span className="fw-tag">{synthetic ? '合成演练' : '实测样本'} · {step + 1} / 3</span>
    </div>
    <div className="trial-progress" aria-hidden="true">{steps.map((s, i) => <i key={s} data-on={i <= step}/>)}</div>
    <div className="fw-row">
      {status === 'temporary' ? <p role="alert">浏览器限制、敏感内容或篇幅过长，仅在当前页面保留。请勿刷新或关闭。</p> :
        status === 'blocked' ? <p role="alert">已清空表单，浏览器未允许删除暂存。请关闭当前标签页。</p> :
          <p>{status === 'restored' ? '已恢复上次填写。' : status === 'saved' ? '已暂存。' : ''}
            仅在此标签页暂存本提案的填写内容，刷新可继续。文件不暂存。</p>}
      {status !== 'empty' && !confirmClear && <button className="sm-btn sm-btn--ghost" type="button"
        onClick={() => setConfirmClear(true)}>清除暂存</button>}
    </div>
    {confirmClear && <div className="fw-row">
      <p>清空本提案的比较标准、作品和逐轮记录？</p>
      <div className="sm-actions">
        <button className="sm-btn" type="button" onClick={() => setConfirmClear(false)}>取消</button>
        <button className="sm-btn" type="button" onClick={discard}>确认清空</button>
      </div>
    </div>}
    {step === 0 && <>
      <p>准备校准任务、未用于校准的作品和原方法逐轮记录。</p>
      <div className="fw-grid">
        <label>试验名称<input {...bind('key')} maxLength={120} placeholder="例如，冬季课堂标题比较"/></label>
        <label>标准版本<input {...bind('standard')} maxLength={120} placeholder="例如，课堂短稿第一版"/></label>
        <label>适用分组<input {...bind('group')} maxLength={100} placeholder="例如，入门课程"/></label>
        <label>数据类别<select className="sm-field" value={classification} disabled={!measured}
          onChange={e => { editing.current = true; setClassification(e.target.value) }}>
          <option value="synthetic">合成演练</option>{measured && <option value="measured">实测样本</option>}
        </select></label>
      </div>
      <p>{!measured ? '本次来源不满足实测条件，只能演练。' : synthetic ? '演练记录不计入实际成效。' :
        '仅使用可核实的实际记录。比较结果只适用于本组样本。'}</p>
      <div className="fw-grid">
        <label>共用模型版本<input {...bind('model')} maxLength={180}/></label>
        {number('repeats', '每件重复轮次（1 至 20）', -2, true)}
        <label>观察开始（本地时间）<input type="datetime-local" {...bind('start')}/></label>
        <label>观察结束（本地时间）<input type="datetime-local" {...bind('end')}/></label>
      </div>
      <label>共用条件<textarea {...bind('conditions')} maxLength={4000} placeholder="写明两组一致的任务、材料和预算"/></label>
      <label>评价标准<textarea {...bind('rubric')} placeholder="独立评审人如何判断内容合格？"/></label>
      {number('floor', '一稿通过率下限（%）')}
      <label>校准任务名称 · 每行一项<textarea {...bind('calibration')} placeholder="仅列已用于校准的任务，不参加盲评"/></label>
    </>}
    {step === 1 && <>
      <div className="trial-picker">
        <label>独立作品<select value={index} onChange={e => go(1, Number(e.target.value))}>
          {samples.map((s, i) => <option value={i} key={i}>作品 {i + 1} · {s.work.task || '未命名'}</option>)}
        </select></label>
        {samples.length > 1 && <button className="sm-btn sm-btn--ghost" type="button"
          onClick={() => setRemove(!remove)}>{remove ? '取消移除' : '移除这件'}</button>}
      </div>
      {remove && <div className="fw-row"><p>将同时移除本件两份稿件和所有轮次。</p>
        <button className="sm-btn" type="button" onClick={() => {
          editing.current = true; setSamples(samples.filter((_, i) => i !== index)); go(1, Math.max(0, index - 1))
        }}>确认移除</button></div>}
      <p>每项任务只算一件独立作品。先去掉姓名和方法标记，保留核对事实所需的原文。</p>
      <div className="fw-grid">
        <label>匿名任务名称<input {...bind('task', -1)} maxLength={120}/></label>
        <label>样本类别<input {...bind('cohort', -1)} maxLength={100} placeholder="例如，图文教程"/></label>
      </div>
      {checking && current.find(i => i.field === 'task') &&
        <p role="alert">请用独立任务名称，勿与校准任务或其他作品同名。</p>}
      <label>匿名要求<textarea {...bind('brief', -1)}/></label>
      <label>两稿共用材料 · 去掉首尾空白后核对版本<textarea {...bind('material', -1)} rows={4} placeholder="粘贴实际材料全文"/></label>
      <div className="fw-grid">
        <label>原方法稿<textarea {...bind('draft', -1)} rows={6}/></label>
        <label>候选方法稿<textarea {...bind('candidate', -1)} rows={6} maxLength={100000}/></label>
      </div>
      <p>按原方法的逐轮记录填写，费用未知时请先核实。候选稿由独立评审人另行评分。</p>
      {Array.from({ length: repeats }, (_, r) => <div className="trial-round fw-stack" key={r}>
        <strong>原方法 · 第 {r + 1} 轮</strong>
        <div className="trial-metrics">
          {yesNo('pass', '一稿通过', r)}{yesNo('adopt', '审后采用', r)}
          {number('minutes', '返工（分钟）', r)}{number('cost', '费用（元）', r, true)}
          {number('fact', '事实错误数', r, true)}{number('rights', '权利错误数', r, true)}
        </div>
      </div>)}
      {samples.length < 500 && <button type="button" className="sm-btn" onClick={() => {
        editing.current = true; setSamples([...samples, blankSample()]); go(1, samples.length)
      }}>添加另一件作品</button>}
    </>}
    {step === 2 && <>
      <div className="trial-round fw-stack">
        <strong>{form.key} · {form.group}</strong>
        <p>{samples.length} 件作品 × {repeats} 轮 × 两组，共 {samples.length * repeats * 2} 份盲评。</p>
        <p>候选总预算 {formatFen(budget)} · {stop}</p>
        <details><summary>查看标准与校准任务</summary>
          <p>{form.standard} · {form.model} · 一稿通过率至少 {form.floor}%</p>
          <p>{form.start?.replace('T', ' ')} 至 {form.end?.replace('T', ' ')}（本地时间）</p>
          <p>{form.conditions}</p><p>{form.rubric}</p><p>校准任务</p><p>{form.calibration}</p>
        </details>
        {samples.map(({ work, rounds }, i) => <details key={i}>
          <summary>作品 {i + 1} · {work.task} · {work.cohort}</summary>
          <p>{work.brief}</p><p>共用材料</p><p>{work.material?.trim()}</p>
          <strong>原稿</strong><p>{work.draft}</p><strong>候选稿</strong><p>{work.candidate?.trim()}</p>
          {rounds.slice(0, repeats).map((r, n) => <p key={n}>第 {n + 1} 轮 · {r.pass === 'yes' ? '一稿通过' : '未通过'}
            {' · '}{r.adopt === 'yes' ? '采用' : '未采用'} · {r.minutes} 分钟 · {r.cost} 元 · 事实 {r.fact} 处 · 权利 {r.rights} 处</p>)}
          <button type="button" className="sm-btn" onClick={() => go(1, i)}>编辑作品 {i + 1}</button>
        </details>)}
      </div>
      <p>每轮总量除以采用件数，再对各轮取平均。候选两项均须在上限内，至少一项达到最少改善量。</p>
      {([['time', '返工', '分钟', minutes], ['fee', '费用', '元', cost]] as const).map(([key, label, unit, mean]) =>
        <div className="fw-stack" key={key}>
          <strong>每件{label} · 原方法 {ready ? key === 'fee' ? formatMeanFen(mean) : display(mean) + ' ' + unit : '待补齐'}</strong>
          <div className="fw-grid">{number(key + 'Max', label + '上限（' + unit + '）')}
            {number(key + 'Gain', '最少减少（' + unit + '）')}</div>
        </div>)}
      <p>冻结后将随机混排两组稿件。请交给提案执行者以外的人独立盲评。修改条件须另建试验。</p>
    </>}
    {!!shown.length && <div className="trial-issues" role="alert">
      <strong>请核对 {shown.length} 项</strong>{shown.slice(0, 6).map(issueLink)}
    </div>}
    <div className="fw-row">
      {step > 0 && <button className="sm-btn" type="button" onClick={() => go(step - 1)}>上一步</button>}
      {step < 2 ? <button className="sm-btn sm-btn--primary" type="button" onClick={() => {
        if (current.length) go(step, index, current[0])
        else go(step + 1)
      }}>{step === 0 ? '准备配对作品' : '核对标准与费用'}</button> :
        <button type="button" disabled={!!issues.length} className="sm-btn sm-btn--primary"
          onClick={() => submit(() => prepareTrial(form, samples, synthetic ? 'synthetic' : 'measured'),
            { form, samples, index, step, classification })}>
          {synthetic ? '冻结演练试验' : '冻结实测试验'}</button>}
    </div>
  </div>
}
