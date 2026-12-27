import { YuanInput } from './YuanInput'
import { formatFen, formatMeanFen, parseYuan, savedYuan } from '../lib/money'
import { ResearchRecord } from './PublicationResearch'
import { useLayoutEffect, useRef, useState } from 'react'
import {
  baselineLabels, blindGrades, runLabel, cost, dimensions, feedbackKinds, freezeSamples, issues, states, trialActions, value,
  reviewTrace, shortDate, when, type Experiment, type PanelProps, type SampleText, type Save,
} from '../lib/improvementLab'
import { Form, History, RunSelect } from './ImprovementLabForm'
import Results, { DraftText } from './ImprovementLabResults'

import { classification, measuredSource, objectTypes, relatedRuns, stepLabels, type MethodTimeline } from '../lib/improvementLabRuns'
import { readReview, saveReview, clearReview, lastReview, completePair, reviewKey, type Scores } from '../lib/improvementLabDraft'
import type { Run } from '../lib/skillsFlow'

function ArrangeSteps({ steps,change }: { steps:string[]; change:(next:string[])=>void }) {
  return <fieldset className="il-stack">
    <legend>采编顺序</legend>
    <p>导读和重点摘录二选一，另选至少一个整理步骤。按下列顺序执行。</p>
    {steps.map((key,index) => <div className="il-row" key={key}>
      <span>{index+1} · {stepLabels[key]}</span>
      {['lead','abstract'].includes(key) && <button type="button" className="sm-btn" onClick={() =>
        change(steps.map(s => s === key ? key === 'lead' ? 'abstract' : 'lead' : s))
      }>改用{key === 'lead' ? '重点摘录' : '导读'}</button>}
      {index > 0 && <button type="button" className="sm-btn" onClick={() => {
        const next = [...steps]
        next.splice(index,1)
        next.splice(index-1,0,key)
        change(next)
      }}>上移</button>}
      {steps.length > 2 && ['spacing','paragraph'].includes(key) &&
        <button type="button" className="sm-btn" onClick={() => change(steps.filter(s => s !== key))}>移除</button>}
    </div>)}
    {['spacing','paragraph'].filter(k => !steps.includes(k)).map(k =>
      <button type="button" className="sm-btn" key={k} onClick={() => change([...steps,k])}>添加{stepLabels[k]}</button>)}
  </fieldset>
}

function Freeze({ view,save,runs,done }: PanelProps & { done:()=>void }) {
  const [method,setMethod] = useState('auto')
  const [researchId,setResearchId]=useState('')
  const candidate=view.research?.find(r=>r.id===researchId)
  const [steps,setSteps] = useState(['spacing','lead','paragraph'])
  const [measured,setMeasured] = useState(true)
  const [ids,setIds] = useState([0,1,2])
  const { settings } = view
  const sources = runs.filter(run => measuredSource(run, view.feedback))
  return <details className="il-create">
    <summary>新建试验与冻结条件</summary>
    <Form submit={async (f) => {
      await save('freeze',{
        researchId:researchId||undefined,
        steps: method === 'editorial' ? steps : undefined,
        author:value(f,'author'), key:method, hypothesis:value(f,'hypothesis'),
        classification:measured ? 'measured' : 'synthetic', samples:freezeSamples(f,ids,measured),
        baselineMinutes:cost(f,'baselineMinutes'), baselineFen:parseYuan(value(f,'baselineFen'),1e10),
      })
      done()
    }}>
      <h3>方法与基线</h3>
      {!!view.research?.length&&<label>作品研究依据<select className="sm-field" value={researchId} onChange={(e)=>{
        const next=view.research?.find(r=>r.id===e.target.value)
        setResearchId(e.target.value)
        if(next?.synthetic)setMeasured(false)
      }}>
        <option value="">不使用作品研究</option>
        {view.research.map(r=><option key={r.id} value={r.id}>{r.synthetic?'演练 · ':''}{r.source.actualTitle} · {r.source.name} · 报告 v{r.source.reportVersion} · {shortDate(r.at)}</option>)}
      </select></label>}
      {candidate&&<>
        <ResearchRecord item={candidate}/>
        <p>{candidate.synthetic&&'演练仅可用合成样本。'}原作品仅提供研究问题，不能当作独立留出。选择具体方法可编辑带入的假设。</p>
      </>}
      <div className="il-grid">
        <label>提议人<input className="sm-field" name="author" maxLength={120} required/></label>
        <label>改进方法<select className="sm-field" value={method} onChange={e => setMethod(e.target.value)}>
          <option value="auto">根据改稿意见和样稿推荐</option>
          {view.options.map(o => <option key={o.key} value={o.key} disabled={!settings.allowed.includes(o.level)}>
            L{o.level} {o.label}{!settings.allowed.includes(o.level) && ' · 未授权'}
          </option>)}
        </select></label>
      </div>
      {method === 'tutorial' && <p>按本篇原稿中的操作词匹配度选出一个段落，摘录最多两句。没有命中时保持原文。缺少操作画面可从「反馈与基线」安排补拍。</p>}
      {method === 'direct' && <p>仅删除首段开头的「大家好，欢迎回来。」「大家好，欢迎来到本期节目。」或「大家好，欢迎阅读。」保留独立成段的寒暄和引文。</p>}
      {method === 'editorial' && <ArrangeSteps steps={steps} change={setSteps}/>}
      <div hidden={method === 'auto'}><label>待验证的假设<textarea className="sm-field" name="hypothesis" key={researchId} defaultValue={candidate?.hypothesis} required={method !== 'auto'} maxLength={2000}/></label></div>
      <p>填写原方法每篇采纳稿的平均返工时间和费用。与盲评中的原方法不符时，试验将判为证据不足。</p>
      <div className="il-grid">
        <label>基线返工（分钟）<input className="sm-field" name="baselineMinutes" type="number" min="0" step="any" required/></label>
        <label>基线费用（元）<YuanInput className="sm-field" name="baselineFen" maxFen={1e10} required/></label>
      </div>
      <h3 className="il-line">选择对照稿</h3>
      <label>样本来源<select className="sm-field" disabled={candidate?.synthetic} value={measured ? 'measured' : 'synthetic'} onChange={e => setMeasured(e.target.value === 'measured')}>
        <option value="measured">离线实测 · 本版正式运行</option>
        <option value="synthetic">合成演练 · 离线评估</option>
      </select></label>
      {measured && <p>选近 30 天未使用试用方法的运行，每次须有唯一文案或采编初稿。采编以原稿保存的事件与材料为准。</p>}
      <p>用至少 1 篇校准稿选方法，另留至少 2 篇独立稿件做盲评。可另加选方法用的样稿。每篇的事件、材料和正文均须独立，材料须获授权并去除隐私。</p>
      {measured && !sources.length && <p className="il-note">暂无可选的原始运行。已试用或标记为合成演练的轮次不参与实测。可<a href={'#/flows/' + view.flowId}>打开工作流</a>或选择合成演练。</p>}
      <fieldset className="il-stack" hidden={measured && !sources.length} disabled={measured && !sources.length}>
        {ids.map((id,index) => <details key={id} className="il-sample" open={id === 0 || id >= 3}>
          <summary>样本 {index + 1}</summary>
          <fieldset className="il-stack">
            <div className="il-grid">
              <label>用途<select className="sm-field" name={'split-' + id} defaultValue={id === 0 ? 'calibration' : 'holdout'}>
                <option value="calibration">校准</option><option value="selection">方法选择</option><option value="holdout">独立留出</option>
              </select></label>
              <label>分组<input className="sm-field" placeholder="如教程、访谈" name={'cohort-' + id} maxLength={80} required/></label>
            </div>
            <label>事件名称<input className="sm-field" name={'event-' + id} maxLength={180} required/></label>
            <label>原始材料<textarea className="sm-field" name={'material-' + id} maxLength={50000} required/></label>
            <div hidden={!measured}><fieldset disabled={!measured}><RunSelect runs={sources} name={'runId-' + id}/></fieldset></div>
            <div hidden={measured}><fieldset disabled={measured} className="il-stack">
              <label>原稿标题<input className="sm-field" name={'title-' + id} maxLength={2000} required/></label>
              <label>原稿正文<textarea className="sm-field" name={'body-' + id} maxLength={50000} rows={3} required/></label>
            </fieldset></div>
            {ids.length > 1 && <button type="button" className="sm-btn" onClick={() => setIds(ids.filter(n => n !== id))}>移除样本 {index + 1}</button>}
          </fieldset></details>)}
        <button className="sm-btn" type="button" disabled={ids.length >= 100}
          onClick={() => setIds([...ids,Math.max(...ids) + 1])}>添加样本</button>
        <h3 className="il-line">冻结条件 · 预算 {formatFen(settings.budgetFen)}</h3>
        <ul className="il-rules">
          <li>由独立编辑交换顺序盲评两轮。一稿通过率至少 80%，且不低于原方法。</li>
          <li>每篇采纳稿至少节省 1 分钟返工时间或 0.01 元，另一项不能增加。盲评和试用共用预算。</li>
          <li>各组的读者价值、多样性、叙事和受众契合均不得下降。事实、权利、隐私或越权问题会阻止试用。</li>
          <li>实测样稿和反馈须持续符合近 30 天要求。合成演练只用于离线评估。</li>
        </ul>
        <button className="sm-btn sm-btn--primary">冻结条件并生成盲评</button>
      </fieldset>
    </Form>
  </details>
}

function Side({ prefix,name,text,scores }: { prefix:string; name:string; text:SampleText; scores:Scores }) {
  const [errors,setErrors] = useState<Record<string,string>>({})
  function validate(field: EventTarget, invalid:boolean) {
    if (!(field instanceof HTMLInputElement || field instanceof HTMLSelectElement)) return
    const key = field.name.slice(prefix.length)
    if (!invalid && !errors[key]) return
    const message = field instanceof HTMLSelectElement ? '请选择处理结果'
      : key === 'minutes' ? '请输入 0–100000 分钟'
        : key === 'costFen' ? '请填 0 至 1 亿元，最多两位小数，未知可留空'
          : '请输入 0–100 的整数'
    setErrors(previous => ({ ...previous, [key]:field.validity.valid ? '' : message }))
  }
  function attributes(key:string) {
    return {
      name: prefix + key, defaultValue:scores[prefix + key] ?? '',
      'aria-invalid': errors[key] ? true : undefined,
      'aria-describedby': errors[key] ? prefix + key + '-error' : undefined,
    }
  }
  function error(key:string) {
    return errors[key] && <span id={prefix + key + '-error'} role="alert">{errors[key]}</span>
  }
  return <fieldset className="il-stack" onInvalid={event => validate(event.target,true)}
    onInput={event => validate(event.target,false)}>
    <legend>{name}稿</legend>
    <DraftText text={text}/>
    <div className="il-grid">
      {Object.entries(dimensions).map(([key,label]) => <label key={key}>{label}
        <input className="sm-field" {...attributes(key)} type="number" min="0" max="100" required/>
        {error(key)}
      </label>)}
      <label>返工（分钟）<input className="sm-field" {...attributes('minutes')} type="number" min="0" max="100000" step="any" required/>{error('minutes')}</label>
      <label>费用（元）<YuanInput className="sm-field" {...attributes('costFen')} maxFen={1e10}
        defaultValue={savedYuan(scores[prefix+'costFen'])}/>{error('costFen')}</label>
    </div>
    <label>处理结果<select className="sm-field" {...attributes('outcome')} required>
      <option value="" disabled>请独立判断</option><option value="adopt">一稿通过</option>
      <option value="rework">返工后采纳</option><option value="decline">不采纳</option>
    </select>{error('outcome')}</label>
    <div className="il-row">发现问题
      {Object.entries(issues).map(([key,label]) => <label className="il-check" key={key}>
        <input type="checkbox" name={prefix + 'issues'} value={key} defaultChecked={scores[prefix+'issues:'+key] === '1'}/>{label}</label>)}
    </div>
  </fieldset>
}

function BlindReview({ row,save }: { row:Experiment; save:Save }) {
  const [restored] = useState(() => readReview(row))
  const [page,setPage] = useState(restored?.page ?? 0)
  const [initialScores] = useState<Scores>(() => restored?.scores ?? {})
  const scores = useRef<Scores>(initialScores)
  const [revision,setRevision] = useState(0)
  const [message,setMessage] = useState(restored ? '已恢复本标签页评分' : '')
  const [completed,setCompleted] = useState(() => row.pairs.filter(p => completePair(p.id,initialScores)).length)
  const [opened,setOpened] = useState(!!restored)
  const currentPair = useRef<HTMLElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  const focusAfterMove = useRef(false)
  useLayoutEffect(() => {
    if (!focusAfterMove.current) return
    focusAfterMove.current = false
    heading.current?.focus({ preventScroll:true })
    heading.current?.scrollIntoView({ block:'start' })
  }, [page])
  if (!row.canReview) return <p className="il-note">请由另一位编辑在独立浏览器会话中打开相同账号与流程版本，完成盲评。</p>
  const last = page === row.pairs.length-1
  function persist(form:HTMLFormElement, next:number) {
    const ok = saveReview(row,next,scores.current)
    if (ok && reviewTrace(row.scope, history.state)?.experiment !== row.id) {
      const { accountId,bindingGeneration,flowId,version } = row.scope
      history.replaceState({ ...history.state,smReview:{ accountId,bindingGeneration,flowId,version,experiment:row.id,pair:'' } },'')
    }
    setMessage(ok ? '评分已暂存到本标签页' : '暂存不可用，请勿离开页面')
    const privateInput = form.querySelector<HTMLInputElement>('[name=reviewer]')?.value ||
      form.querySelector<HTMLTextAreaElement>('[name=evidence]')?.value
    if (ok && !privateInput) delete form.dataset.edited
    else form.dataset.edited = 'true'
    setCompleted(row.pairs.filter(p => completePair(p.id,scores.current)).length)
  }
  function move(direction:number) {
    if (direction > 0) {
      if (!currentPair.current) return
      const invalid = currentPair.current.querySelector<HTMLInputElement | HTMLSelectElement>('input:invalid, select:invalid')
      if (invalid) {
        invalid.checkValidity()
        invalid.focus()
        invalid.scrollIntoView({ block:'center' })
        return
      }
    }
    const form = currentPair.current?.closest('form')
    if (form) persist(form,page+direction)
    focusAfterMove.current = true
    setPage(n => n+direction)
  }
  return <details className="il-create il-blind" open={opened} onToggle={(event) => {
    if (event.target === event.currentTarget) setOpened(event.currentTarget.open)
  }} onInput={(event) => {
    const field = event.target
    if (!(field instanceof HTMLInputElement || field instanceof HTMLSelectElement || field instanceof HTMLTextAreaElement) ||
      !field.form) return
    if (field.name === 'reviewer' || field.name === 'evidence') {
      field.form.dataset.edited = 'true'
      return
    }
    if (field instanceof HTMLInputElement && field.type === 'checkbox') {
      scores.current = { ...scores.current, [field.name + ':' + field.value]: field.checked ? '1' : '' }
    } else if (field.name.endsWith('-costFen')) {
      const fen = parseYuan(field.value,1e10)
      scores.current = { ...scores.current, [field.name]: String(fen ?? '') }
      if (field.value && fen === null) {
        field.form.dataset.edited = 'true'
        setMessage('请核对费用后再暂存')
        return
      }
    } else scores.current = { ...scores.current, [field.name]: field.value }
    persist(field.form,page)
  }}>
    <summary>开始成对盲评 · 共 {row.pairs.length} 对</summary>
    <Form key={revision} submit={f => {
      for (const [name,raw] of f) {
        if (!name.endsWith('-costFen') || !raw) continue
        const fen = parseYuan(String(raw),1e10)
        if (fen === null) throw Error('请检查盲评费用，最多两位小数')
        f.set(name,String(fen))
      }
      return save('grade',{ id:row.id, digest:row.digest, reviewer:value(f,'reviewer'),
      evidence:value(f,'evidence'), grades:blindGrades(f,row.pairs) })
    }}>
      <div className="il-row il-between">
        <span role="status">{message || '评分自动暂存到本标签页'}</span>
        <button type="button" className="sm-btn sm-btn--ghost" onClick={() => {
          if (!window.confirm('清除本次盲评的评分、姓名和说明，回到第一对？')) return
          if (!clearReview(row)) { setMessage('暂存清除失败，请检查浏览器设置'); return }
          scores.current = {}
          setRevision(n => n+1)
          setCompleted(0)
          setPage(0)
          setMessage('已清除本次暂存')
        }}>清除本次暂存</button>
      </div>
      <h3 tabIndex={-1} ref={heading}>第 {page+1} / {row.pairs.length} 对 · 原始材料</h3>
      <p>四项各 0–100 分，费用未知留空。姓名与说明不暂存。</p>
      <div>
        {row.pairs.map((pair,i) => <section ref={page === i ? currentPair : null} hidden={page !== i} className="il-stack" key={pair.id} aria-label={'第 ' + (i + 1) + ' 对'}>
          <p className="il-material">{pair.material}</p>
          {/* Future pairs are disabled until reached. All earlier grades stay in the final FormData. */}
          <fieldset className="il-sides" disabled={i > page}>
            <Side scores={revision ? {} : initialScores} prefix={pair.id + '-left-'} name="甲" text={pair.left}/>
            <Side scores={revision ? {} : initialScores} prefix={pair.id + '-right-'} name="乙" text={pair.right}/>
          </fieldset>
        </section>)}
      </div>
      <fieldset className="il-stack il-line" hidden={!last} disabled={!last}>
        <label>独立编辑姓名<input className="sm-field" name="reviewer" autoComplete="off" required maxLength={120}/></label>
        <label>评审依据及分歧说明<textarea className="sm-field" name="evidence" autoComplete="off" required maxLength={2000}/></label>
        <p>提交后评分锁定，系统按冻结条件裁决。</p>
      </fieldset>
      <div className="sm-action-bar">
        <span>已评 {completed}/{row.pairs.length}</span>
        <button type="button" className="sm-btn" disabled={!page} onClick={() => move(-1)}>上一对</button>
        {last ? <button key="submit" className="sm-btn sm-btn--primary">提交全部盲评</button> :
          <button key="next" type="button" className="sm-btn sm-btn--primary" onClick={() => move(1)}>下一对</button>}
      </div>
    </Form>
  </details>
}

const actionLabels: Record<string,string> = { activate:'仅在本版试用',pause:'暂停试用',rollback:'回退原方法' }
const runStates: Record<string,string> = { running:'运行中',waiting:'等待确认',failed:'失败',completed:'已完成',cancelled:'已取消' }
type RecordProps = {
  row:Experiment
  source:Pick<PanelProps['view'],'options'|'feedback'>
  allRuns:Run[]
  timeline:MethodTimeline
  edit?:Pick<PanelProps,'view'|'save'>
}

function RunLinks({ row,allRuns,timeline }: Pick<RecordProps,'row'|'allRuns'|'timeline'>) {
  if (!row.events.some(e => e.action === 'activate')) return null
  const { trials,restored } = relatedRuns(allRuns,row.scope,row,timeline)
  return <section className="il-linked" aria-label="试用与恢复记录">
    <h3>受影响的任务 · {trials.length} 次试用</h3>
    {!trials.length && <p>暂无试用任务。</p>}
    {[...trials,...(restored ? [restored] : [])].map((run,index) => {
      const at = new Date(run.createdAt*1000).toISOString()
      return <a key={run.id} href={'#/flows/'+run.flowId+'/'+run.id}>
        <span>{run === restored ? '恢复原方法后的首轮' : (run.flowId === row.scope.flowId ? '试用方法' : '子流程试用') + (trials.length > 1 ? ' · ' + (index + 1) : '')}</span>
        <time dateTime={at} title={when(at)}>{runLabel(run)} · {runStates[run.status] ?? '状态待核对'}</time>
      </a>
    })}
  </section>
}

function TrialMonitor({ row,source }:Pick<RecordProps,'row'|'source'>){
  const usage=row.usage
  if(!usage)return null
  return <section className="il-stack il-line" aria-label="试用用量与质量">
    <h3>试用用量与质量</h3>
    <dl className="il-stats">
      <div><dt>已用 / 上限（轮）</dt><dd>{usage.rows.length} / {row.standard.settings.trialRuns}</dd></div>
      <div><dt>有效反馈 / 采纳</dt><dd>{usage.covered} / {usage.adopted}</dd></div>
      <div><dt>已知费用 / 预算</dt><dd>{formatFen(usage.totalFen)} / {formatFen(row.standard.settings.budgetFen)}</dd></div>
    </dl>
    <p>{row.admission?'盲评 '+formatFen(usage.reviewFen)+'，':''}试用 {formatFen(usage.trialFen)}。{usage.unknownCosts?
      '有 '+usage.unknownCosts+' 轮费用待核。':'账面余量 '+formatFen(usage.remainingFen)+'。'}
    {row.state==='active'?'最多还可运行 '+usage.remainingRuns+' 轮。':'新运行已恢复原方法。'}
    {row.expiresAt&&'原定截止 '+when(new Date(row.expiresAt*1000).toISOString())}</p>
    {usage.rows.length>usage.covered&&<p className="il-note">在「反馈与基线」核对已完成轮次，补记同口径反馈。未收到反馈的轮次仍计入试用上限。</p>}
    {usage.rows.map((run,i)=><div key={run.runId}>
      <p><a href={'#/flows/'+run.flowId+'/'+run.runId}>第 {i+1} 轮 · {runStates[run.status]??run.status}</a> · {run.kind?feedbackKinds[run.kind]:run.revoked?'反馈已撤销':'未取得有效反馈'}
        {' · 执行 '+(run.executionFen===null?'未知':formatFen(run.executionFen))
          +' · 填报 '+(run.reportedFen===null?'待核':formatFen(run.reportedFen))}</p>
      {source.feedback.filter(f=>f.id===run.feedbackId).map(f=><details key={f.id}>
        <summary>本轮反馈依据 · {shortDate(f.at)}</summary>
        <p>{f.source} · {f.note}</p><details><summary>操作记录</summary><p>{f.id} · 输出校验值 {f.outputDigest}</p></details>
      </details>)}
      {run.quality&&<p>{run.quality.cohort} · {(Object.keys(dimensions) as (keyof typeof dimensions)[]).map(k=>dimensions[k]+' '+run.quality![k]).join(' · ')}</p>}
      {run.regressions.map(r=><p key={r.dimension} className="il-risk">{r.cohort} · {dimensions[r.dimension]}从基线 {r.baseline} 降至 {r.value}</p>)}
    </div>)}
    <p>同轮执行回执和有效反馈按较高的已知总额计一次。试用反馈不证明发表后的经营收益。</p>
  </section>
}

function FrozenFeedback({ row,source }:Pick<RecordProps,'row'|'source'>) {
  const snapshot = row.baselineSnapshot
  const byId = new Map(source.feedback.map(item=>[item.id,item]))
  const ids = snapshot?.ids ?? row.feedbackIds ?? []
  return <section className="il-stack il-line" aria-label="冻结时的经营反馈">
    <h4>冻结时的经营反馈</h4>
    {snapshot ? <>
      <p>采纳 {snapshot.adopted} / 纳入 {snapshot.count} 轮 · 已知费用 {snapshot.costFen==null?'暂无':formatFen(snapshot.costFen)}
        {' · '}缺少费用 {snapshot.missingCosts} 轮</p>
      <p>按冻结时各轮最后一条有效反馈统计。后续更正保留原分母。经营反馈与盲评样本、试用采纳分别统计。</p>
    </> : <p>旧版仅记录改进依据，未冻结完整分母。</p>}
    {ids.map((id)=>{
      const item=byId.get(id)
      if(!item)return <p key={id}>未找到原反馈，请核对原任务</p>
      const current=item.currentFeedbackId && item.currentFeedbackId!==id ? byId.get(item.currentFeedbackId) : undefined
      return <details key={id}>
        <summary>{row.feedbackIds?.includes(id)?'改进依据':'仅计入当时分母'} · {feedbackKinds[item.kind]} · {shortDate(item.at)}
          {item.baselineStatus&&' · '+baselineLabels[item.baselineStatus]}</summary>
        <p><a href={'#/flows/'+row.scope.flowId+'/'+item.runId}>反馈来源 · {item.source}</a> · {when(item.at)} · {item.note}</p>
        <p>{item.costFen===null?'费用未知':formatFen(item.costFen)}</p>
        {item.revoked&&<p>撤销原因 · {item.revokeReason}</p>}
        {current&&<p>本轮当前计入 · {feedbackKinds[current.kind]} · {when(current.at)}
          {' · '}{current.source} · {current.note} · {current.costFen===null?'费用未知':formatFen(current.costFen)}</p>}
      </details>
    })}
  </section>
}

export function ExperimentRecord({ row,source,allRuns,timeline,edit }: RecordProps) {
  const actions = edit ? trialActions(edit.view,row) : []
  const blind = row.state === 'blind' && row.canReview
  const standard = row.standard
  const [section,setSection] = useState('结果对照')
  const hasUsage = !!row.usage || row.events.some(e=>e.action==='activate')
  const tabs = [...(row.review?['结果对照']:[]), ...(hasUsage?['试用记录']:[]), '冻结依据']
  const current = tabs.includes(section) ? section : tabs[0]
  return <article className="il-stack il-record">
    <div className="il-row il-between">
      <h3>{blind ? '待评稿件' : 'L' + row.level + ' ' + (source.options.find(o => o.key === row.key)?.label ?? '原试验方法')}</h3>
      <span className="il-state" data-state={row.state}>{states[row.state]}</span>
      <span>{classification(row.classification)} · <time dateTime={row.at} title={when(row.at)}>{shortDate(row.at)}</time></span>
    </div>
    {!blind && <>
      <p className="il-hypothesis">{row.hypothesis}</p>
      <div className="il-row il-credit">
        <span>提议人 · {row.author}</span>
        {row.review&&<span>独立评审 · {row.review.reviewer}</span>}
      </div>
      <p className="il-reason">{row.reason==='独审通过，按事先授权限域试用'&&row.events.at(-1)?.actor==='系统'
        ?'独立评审已通过，按本版授权自动开始试用。':row.reason}</p>
    </>}
    {!blind&&row.research&&<p>依据作品 · <a href={'#/improvements/publication/'+row.research.source.publicationId}>
      {row.research.source.actualTitle}
    </a> · {row.research.source.name}</p>}
    {row.admissionBlock&&<p className="il-risk">暂时无法试用 · {row.admissionBlock}</p>}
    {row.regressions?.map(r=><p className="il-risk" key={r.cohort+':'+r.dimension}>{r.cohort} · {dimensions[r.dimension]}从基线 {r.baseline} 降至 {r.value}</p>)}
    {edit&&actions.length>0&&<details className="il-manage" key={row.state}>
      <summary>{row.state==='passed'?'选择是否启用试用':row.state==='active'?'暂停或回退试用':'回退原方法'}</summary>
      <Form submit={f=>edit.save(value(f,'action'),{ id:row.id,digest:row.digest,reason:value(f,'reason') })}>
        <p>仅本账号当前工作流第 {row.scope.version} 版的新任务会采用此方法。最长 {standard.settings.trialDays} 天，
          最多 {standard.settings.trialRuns} 轮。暂停或回退后新任务恢复原方法，已开始的任务需单独核对。</p>
        <button type="submit" disabled hidden aria-hidden="true"/>
        <label>操作原因<input className="sm-field" name="reason" maxLength={2000} required/></label>
        <div className="il-row">{actions.map(action=><button key={action} name="action" value={action}
          className={'sm-btn'+(action==='activate'?' sm-btn--primary':'')}>{actionLabels[action]}</button>)}</div>
      </Form>
    </details>}
    {!blind && row.review&&<div role="group" className="il-switch" aria-label="试验记录">
      {tabs.map(tab=><button key={tab} type="button" aria-pressed={current===tab} onClick={()=>setSection(tab)}>{tab}</button>)}
    </div>}
    {hasUsage&&<div hidden={!!row.review&&current!=='试用记录'} className="il-stack">
      <TrialMonitor row={row} source={source}/>
    </div>}
    {hasUsage&&<RunLinks row={row} allRuns={allRuns} timeline={timeline}/>}
    {row.review && <div hidden={current!=='结果对照'} className="il-stack"><Results row={row}/></div>}
    {row.state === 'blind' && edit && <BlindReview key={reviewKey(row) + ':' + row.canReview + ':' + row.pairs.map(p => p.id).join(',')} row={row} save={edit.save}/>}
    {!blind && <div className="il-stack" hidden={!!row.review&&current!=='冻结依据'}>
      <details className="il-line" open={!!row.review}><summary>冻结条件与材料来源</summary>
        {row.objectVersion && <p>{objectTypes[row.objectVersion.type]}第 {row.objectVersion.revision} 版 ·{' '}
          {row.objectVersion.steps.map(k => stepLabels[k] || '原步骤').join(' → ')}</p>}
        {row.metrics?.replay&&<details style={{ overflowWrap:'anywhere' }}>
          <summary>留出稿本地重放 · {row.metrics.replay.ok ? row.metrics.replay.records.length+' 件两轮一致' : '待核查'}</summary>
          <p>已按当时的材料复核原稿、候选稿和两轮顺序。</p>
          {row.metrics.replay.reason&&<p className="il-risk">{row.metrics.replay.reason}</p>}
          {row.metrics.replay.records.map(record=><div key={record.inputDigest}>
            <h4>{row.units?.find(u=>u.inputDigest===record.inputDigest)?.event} · {record.ok?'一致':'待核查'}</h4>
            <details><summary>核对文件</summary>
              <p>原稿校验值 {record.originalDigest}</p>
              <p>重做稿校验值 {record.outputDigest}</p>
            </details>
          </div>)}
        </details>}
        {row.objectVersion?.index&&<p>教程动作索引 v{row.objectVersion.index.version} · 词权重 {Object.entries(row.objectVersion.index.weights).map(([term,weight])=>term+' '+weight).join('、')}</p>}
        {row.objectVersion?.openings&&<p>固定开场 {row.objectVersion.openings.map(phrase=>'「'+phrase+'」').join('、')}</p>}
        {row.release&&<details style={{ overflowWrap:'anywhere' }}>
          <summary>试用发布清单 · 工作流 v{row.scope.version} · {row.releaseRevision ? '曾采用第 '+row.releaseRevision+' 版' : '候选'}</summary>
          <p>授权第 {row.release.grantRevision} 版 · 涉及 {row.release.nodes.length} 个步骤。回退后，本工作流的新任务使用原方法。</p>
          <details><summary>核对清单与版本</summary>
            <p>清单校验值 {row.release.digest}</p>
            <p>画布 {row.scope.flowId} · {row.scope.flowDigest}</p>
            {row.release.nodes.map(node=><div key={node.nodeId}>
              <h4>{node.nodeId} · {node.kind} v{node.version}</h4>
              <p>配置与提示摘要 {node.configDigest}</p>
              <p>依赖摘要 {node.dependencyDigest}</p>
              <p>能力声明 {node.declaration}</p>
            </div>)}
            {Object.entries(row.release.datasets).map(([key,hash])=><p key={key}>数据集 {key} · {hash}</p>)}
          </details>
        </details>}
        {row.admission&&<div style={{ overflowWrap:'anywhere' }}>
          <p>试用准入 v{row.admission.revision} · 证据有效窗 {row.admission.evidenceDays} 天</p>
          <details><summary>校验标准与样稿</summary>
            <p>评价标准 {row.admission.standardDigest}</p><p>样稿 {row.admission.sampleDigest}</p>
          </details>
        </div>}
        <p>至少 {standard.minimumIndependentUnits} 件独立留出 · {standard.repeats} 轮 · 预算 {formatFen(standard.settings.budgetFen)}</p>
        <p>参考窗口 {standard.window.map(when).join(' 至 ')}</p>
        <p>每件采用基线 {standard.thresholds.minutes_per_adopted.baseline_mean} 分钟
          {' · '}{formatMeanFen(standard.thresholds.fen_per_adopted.baseline_mean)}</p>
        <p>读者价值 {standard.settings.valueWeight}% · 多样性 {100 - standard.settings.valueWeight}%</p>
        {row.research&&<ResearchRecord item={row.research}/>}
        <FrozenFeedback row={row} source={source}/>
        {row.units?.map((u,i) => <p key={i}>{u.split === 'holdout' ? '留出' : u.split === 'selection' ? '方法选择' : '校准'} ·{' '}
          {u.cohort} · {u.event}
          {u.runId && <> · <a href={'#/flows/' + row.scope.flowId + '/' + u.runId}>查看原运行</a></>}</p>)}
      </details>
      <History row={row}/>
    </div>}
    {row.state === 'passed' && !row.admissionBlock && edit && !actions.length && <p className="il-note">
      {!row.eligible ? '合成样本仅供离线评估。' : edit.view.active ? '当前已有试用，先核查其状态。' : '授权范围或版本已变化，请重新冻结。'}
    </p>}
    {!row.usage && row.state === 'active' && row.expiresAt && <p>试用截止 {when(new Date(row.expiresAt * 1000).toISOString())} · 已使用 {Object.keys(row.runs ?? {}).length} 轮</p>}
  </article>
}

function ExperimentPicker({ rows,current,select }: {
  rows:Experiment[]
  current:Experiment
  select:(row:Experiment)=>boolean
}) {
  const list = useRef<HTMLDetailsElement>(null)
  const [search,setSearch] = useState('')
  const labels = rows.map((row,i) => {
    const blind = row.state === 'blind' && row.canReview
    const title = blind ? '待评稿件' : row.hypothesis
    const method = blind ? '' : ' · ' + (stepLabels[row.key] ?? '原试验方法')
    const subtitle = '试验 ' + (rows.length-i) + ' · ' + states[row.state] + method + ' · ' + shortDate(row.at)
    return { row,title,subtitle }
  })
  const results = labels.filter(option => (option.title + ' ' + option.subtitle).includes(search.trim()))
  return <details className="il-experiments" ref={list}>
    <summary>切换试验 · 当前第 {rows.length-rows.indexOf(current)} 项</summary>
    {rows.length > 5 && <input className="sm-field" type="search" aria-label="搜索试验" placeholder="搜索方法、状态或假设"
      value={search} onChange={e => setSearch(e.target.value)}/>}
    <div className="il-choices">
      {results.map(({ row,title,subtitle }) => <button type="button" key={row.id} aria-pressed={current === row}
        onClick={() => {
          if (!list.current || (current !== row && !select(row))) return
          list.current.open = false
          list.current.querySelector('summary')?.focus()
          setSearch('')
        }}>
        <span>{subtitle}</span>
        <span>{title}</span>
      </button>)}
      {!results.length && <p>没有匹配的试验。</p>}
    </div>
  </details>
}

export default function Trials(props:PanelProps & { authorize:()=>void; allRuns:Run[] }) {
  const { view,history,authorize } = props
  const { settings,experiments } = view
  const [created,setCreated] = useState(0)
  const [selected,setSelected] = useState(() => reviewTrace(view,window.history.state)?.experiment ??
    (history ? '' : reviewTrace(view,{ smReview:lastReview(view) })?.experiment ?? ''))
  const record = useRef<HTMLDivElement>(null)
  const current = experiments.find(e => e.id === selected) ?? experiments[0]
  return <div className="il-stack">
    <div className="il-row il-between">
      <h2>方法试验</h2>
      <span>{experiments.length} 项 · 待盲评 {experiments.filter(x=>x.state==='blind').length} · 预算 {formatFen(settings.budgetFen)}</span>
    </div>
    {!!view.research?.length&&<details className="il-line">
      <summary>作品研究与返工记录 · {view.research.length}</summary>
      {view.research.map(item=><div key={item.id}>
        <ResearchRecord item={item}/>
        {experiments.filter(e=>e.research?.id===item.id).map(e=><p key={e.id}>
          <a href={'#/improvements/'+view.flowId+'/'+view.version+'/'+e.id}>关联试验 · {states[e.state]} · {when(e.at)}</a>
        </p>)}
      </div>)}
    </details>}
    {!history && (!settings.allowed.length ? <div className="il-row il-note">
      本版尚未授权试验
      <button className="sm-btn" onClick={authorize}>配置授权与预算</button>
    </div> : <>
      <p>已授权 {settings.allowed.map(n => 'L' + n).join('、')} · {settings.auto.length ? '通过后自动试用 ' + settings.auto.map(n => 'L' + n).join('、') : '通过后手动启用'} · {settings.trialDays} 天内最多 {settings.trialRuns} 轮</p>
      <Freeze key={created} {...props} save={(action,data) => {
        if (record.current?.querySelector('form[data-edited]')) throw Error('请先提交当前试验的输入，再冻结新试验')
        return props.save(action,data)
      }} done={() => { setSelected(''); setCreated(n => n + 1) }}/>
    </>)}
    {!experiments.length&&<div className="il-start">
      <h3>先选一个值得改的地方</h3>
      <p>从改稿或退稿意见中找问题。用独立稿件对照新旧方法，通过盲评后再决定是否试用。</p>
      <div className="il-row">
        <span>本版已完成 {props.runs.length} 次任务</span>
        <span>近 {view.baseline.windowDays} 天有 {view.baseline.count} 条经营反馈</span>
        <a href={'#/flows/'+view.flowId}>查看工作流</a>
      </div>
    </div>}
    {experiments.length > 1 && <ExperimentPicker rows={experiments} current={current} select={(row) => {
      if (record.current?.querySelector('form[data-edited]') && !window.confirm('此试验还有未提交的内容，确定放弃并切换？')) return false
      const { accountId,bindingGeneration,flowId,version } = view
      const smReview = { accountId,bindingGeneration,flowId,version,experiment:row.id,pair:'' }
      window.history.replaceState({ ...window.history.state,smReview },'')
      setSelected(row.id)
      return true
    }}/>}
    {current && <div ref={record}>
      <ExperimentRecord key={current.id} row={current} source={view} allRuns={props.allRuns}
        timeline={experiments} edit={history ? undefined : props}/>
    </div>}
  </div>
}
