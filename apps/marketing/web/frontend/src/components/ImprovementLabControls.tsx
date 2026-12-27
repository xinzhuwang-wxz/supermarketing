import { YuanInput } from './YuanInput'
import { formatFen, parseYuan, yuanText } from '../lib/money'
import CaptureFollowup from './CaptureFollowup'
import { formText } from '../lib/inputText'
import { useState } from 'react'
import {
  baselineLabels, dimensions, feedbackKinds, levels, reviewActions, states, targets, value,
  runLabel, shortDate, when, type PanelProps, type Proposal, type Save,
} from '../lib/improvementLab'
import { syntheticRun } from '../lib/improvementLabRuns'
import { Form, History, RunSelect } from './ImprovementLabForm'

export function Permissions({ view, save, history }:PanelProps) {
  const { settings } = view
  const [allowed,setAllowed] = useState(settings.allowed)
  const [auto,setAuto] = useState(settings.auto)
  const [weight,setWeight] = useState(String(settings.valueWeight))
  return <fieldset disabled={history}>
    <Form submit={f => save('configure',{ settings:{
      allowed: [...allowed].sort((a,b) => a-b), auto: [...auto].sort((a,b) => a-b),
        budgetFen: parseYuan(value(f,'budgetFen'),1e10)!, valueWeight: Number(weight),
      trialDays: Number(value(f,'trialDays')), trialRuns: Number(value(f,'trialRuns')),
    } })}>
      <div className="il-row il-between"><h2>允许改动哪些内容</h2>
        <span>已选 {allowed.length} 类 · 自动试用 {auto.length} 类</span>
      </div>
      <p>仅影响本账号当前工作流版本的新任务。所有方法都须通过独立盲评。未选自动试用时，由你决定是否启用。</p>
      {[...new Set(view.options.map(o => o.level))].map(level => <div className="il-permission" key={level}>
        <div><strong>L{level} {levels[level]}</strong><p>{view.options.filter(o => o.level === level).map(o => o.label.split(' · ').at(-1)).join('、')}</p></div>
        <div className="il-row">
          <label className="il-check"><input type="checkbox" aria-label={'L' + level + ' 允许试验'}
            checked={allowed.includes(level)} onChange={(e) => {
              setAllowed(e.target.checked ? [...allowed,level] : allowed.filter(n => n !== level))
              if (!e.target.checked) setAuto(auto.filter(n => n !== level))
            }}/>允许试验</label>
          <label className="il-check"><input type="checkbox" aria-label={'L' + level + ' 自动试用'}
            disabled={!allowed.includes(level)} checked={auto.includes(level)} onChange={e =>
              setAuto(e.target.checked ? [...auto,level] : auto.filter(n => n !== level))}/>自动试用</label>
        </div>
      </div>)}
      <p>试用不会增加工具或发布权限。L5 系统能力和 L6 评价方法需在「系统与标准审批」中单独送审。</p>
      <h3 className="il-line">预算与试用期限</h3>
      <p>盲评与试用共用预算。达到截止时间或轮数上限后，新任务恢复原方法。</p>
      <div className="il-grid">
        <label>总预算（元）<YuanInput className="sm-field" maxFen={1e10} name="budgetFen"
          required defaultValue={yuanText(settings.budgetFen)}/></label>
        <label>试用天数<input className="sm-field" type="number" min="1" max="90" name="trialDays" required defaultValue={settings.trialDays}/></label>
        <label>试用轮数上限<input className="sm-field" type="number" min="1" max="100" name="trialRuns" required defaultValue={settings.trialRuns}/></label>
        <label>读者价值权重（%）<input className="sm-field" type="number" min="0" max="100" name="valueWeight" required value={weight} onChange={e => setWeight(e.target.value)}/></label>
      </div>
      <p>多样性权重 {weight === '' || Number(weight) > 100 || Number(weight) < 0 ? '待定' : 100 - Number(weight) + '%'}</p>
      {!history && view.experiments.length > 0 && <p className="il-note">更改设置会停止本版试用，保留原记录。新试验需重新确认条件。</p>}
      {!history && <button className="sm-btn sm-btn--primary">保存授权与预算</button>}
    </Form>
  </fieldset>
}

const changedFields: Record<string,string> = { title:'标题',body:'正文',media:'素材' }

export function Feedback({ view,save,runs,history }: PanelProps) {
  const { baseline, feedback } = view
  const [revision,setRevision] = useState(0)
  const [runId,setRunId] = useState('')
  const [origin,setOrigin] = useState('')
  const [cohort,setCohort] = useState('')
  const [filter,setFilter] = useState('all')
  const visible=feedback.filter(r=>filter==='all'||r.baselineStatus===filter||(!r.revoked&&r.classification===filter))
  const byId = new Map(feedback.map(item=>[item.id,item]))
  const trialsByFeedback = new Map<string,typeof view.experiments>()
  for(const row of view.experiments){
    if(row.state==='blind')continue
    for(const id of row.baselineSnapshot?.ids ?? row.feedbackIds ?? []){
      const list=trialsByFeedback.get(id)
      if(list)list.push(row)
      else trialsByFeedback.set(id,[row])
    }
  }
  const observed = view.experiments.find(e=>e.admission&&e.usage?.rows.some(r=>r.runId===runId&&r.flowId===view.flowId))
  const available = Object.keys(observed?.metrics?.baseline.byCohort??{})
  const selected = runs.find(run => run.id === runId)
  const locked = selected && syntheticRun(selected, feedback)
  return <div className="il-stack">
    <h2>近 {baseline.windowDays} 天的经营实测基线</h2>
    <dl className="il-stats">
      <div><dt>采纳 / 纳入</dt><dd>{baseline.adopted} / {baseline.count}</dd></div>
      <div><dt>已知费用</dt><dd>{baseline.count > baseline.missingCosts ? formatFen(baseline.costFen) : baseline.count ? '未知' : '暂无'}</dd></div>
      <div><dt>缺少费用</dt><dd>{baseline.missingCosts} 条</dd></div>
    </dl>
    {!baseline.count && <p className="il-note">暂无基线数据。请先核对本版运行记录，再登记有来源的反馈。</p>}
    <p>每轮只计最近一条有效经营反馈，排除读者意见和合成演练。</p>
    {!history && (runs.length ? <details className="il-create" key={revision}><summary>登记运行反馈</summary><Form submit={async (f) => {
      await save('feedback',{ classification:value(f,'classification'), runId:value(f,'runId'), kind:value(f,'kind'), note:value(f,'note'),
        source:value(f,'source'), costFen:parseYuan(value(f,'costFen'),1e10),
        quality:cohort ? { cohort,...Object.fromEntries(Object.keys(dimensions).map(k=>[k,Number(value(f,'quality-'+k))])) }:undefined })
      setRunId('');setCohort('')
      setOrigin('')
      setRevision(n => n + 1)
    }}>
      <RunSelect name="runId" runs={runs} choose={(id) => { setRunId(id); setOrigin('');setCohort('') }}/>
      <label>反馈口径<select className="sm-field" name="classification" required
        value={locked ? 'synthetic' : origin} onChange={event => setOrigin(event.target.value)}>
        <option value="" disabled>请选择反馈口径</option>
        <option value="synthetic">合成演练</option>
        <option value="operational" disabled={!!locked}>经营实测</option>
      </select></label>
      {(locked || origin === 'synthetic') && <p className="il-note" role="status">
        {locked ? '本轮已标记为合成演练。' : '登记后本轮将标记为合成演练。'}
        撤销反馈后也不能改为实测或用作实测样本。演练只影响合成试用的回退。
      </p>}
      <div className="il-grid">
        <label>反馈类型<select className="sm-field" name="kind" required defaultValue="">
          <option value="" disabled>请选择</option>
          {Object.entries(feedbackKinds).map(([id,label]) => <option key={id} value={id}>{label}</option>)}
        </select></label>
        <label>实际费用（元，未知留空）<YuanInput className="sm-field" name="costFen" maxFen={1e10}/></label>
      </div>
      {available.length>0&&<fieldset className="il-stack" key={runId}>
        <legend>试用质量复核</legend>
        <label>与哪个留出组比较<select className="sm-field" value={cohort} onChange={e=>setCohort(e.target.value)}>
          <option value="">本次不附分项评分</option>
          {available.map(c=><option key={c} value={c}>{c}</option>)}
        </select></label>
        {cohort&&<>
          <p>仅供编辑记录。按原分组填写 0–100 分，实测任一项低于原基线会停止本次试用。</p>
          <div className="il-grid">{Object.entries(dimensions).map(([k,label])=><label key={k}>{label}
            <input className="sm-field" name={'quality-'+k} type="number" min="0" max="100" required/>
          </label>)}</div>
        </>}
      </fieldset>}
      <label>来源或依据<input className="sm-field" name="source" required maxLength={2000}/></label>
      <label>反馈内容或编辑差异<textarea className="sm-field" name="note" required rows={3} maxLength={2000}/></label>
      <p>读者意见单列。经营实测发生退稿、异常、费用未知或超预算时，相关实测试用将停止并恢复原方法。</p>
      <button className="sm-btn sm-btn--primary">登记反馈</button>
    </Form></details> : <p>当前版本没有已完成的正式运行。<a href={'#/flows/' + view.flowId}>查看工作流</a></p>)}
    {!!feedback.length&&<div className="il-row il-between il-line">
      <h3>运行反馈 · {visible.length}</h3>
      <div className="il-switch" role="group" aria-label="反馈状态">
        {Object.entries({ all:'全部',included:'已纳入',superseded:'已更正',operational:'经营实测',synthetic:'合成演练',unverified:'读者意见',revoked:'已撤销' }).map(([value,name])=>
          <button key={value} type="button" aria-pressed={filter===value} onClick={()=>setFilter(value)}>{name}</button>)}
      </div>
    </div>}
    {!visible.length&&!!feedback.length&&<p>当前筛选下没有运行反馈。</p>}
    {visible.map((item) => {
      const run = runs.find(r => r.id === item.runId)
      const method = view.experiments.find(r => r.id === item.policyId)
      const current = item.currentFeedbackId && item.currentFeedbackId!==item.id ? byId.get(item.currentFeedbackId) : undefined
      const trials = trialsByFeedback.get(item.id) ?? []
      return <article key={item.id} className="il-line il-stack">
        <h3>{feedbackKinds[item.kind]} · {shortDate(item.at)} {item.revoked && '· 已撤销'}</h3>
        <p>{item.classification === 'synthetic' ? '合成演练 · ' : item.classification === 'unverified' ? '读者意见未核验 · ' : '经营实测 · '}{item.note}</p>
        {item.revoked && <p>撤销于 {item.revokedAt && when(item.revokedAt)} · {item.revokeReason}</p>}
        {item.baselineStatus&&<p>{baselineLabels[item.baselineStatus]}</p>}
        {current&&<p>本轮当前计入 · {feedbackKinds[current.kind]} · {when(current.at)} · {current.source} · {current.note}</p>}
        {trials.map(row=><p key={row.id}>
          <a href={'#/improvements/'+view.flowId+'/'+view.version+'/'+row.id}>查看关联试验 · {when(row.at)} · {states[row.state]}</a>
          {' · '}{row.feedbackIds?.includes(item.id)?'改进依据':'仅计入当时分母'}
        </p>)}
        {item.costFen===null&&item.reportedCostFen!=null&&<p>填报 {formatFen(item.reportedCostFen)}，原轮账单待核。</p>}
        {item.quality&&<p>{item.quality.cohort} · {(Object.keys(dimensions) as (keyof typeof dimensions)[]).map(k=>dimensions[k]+' '+item.quality![k]).join(' · ')}</p>}
        <p>来源 {item.source} · {item.costFen === null ? '费用未知' : formatFen(item.costFen)}</p>
        <p><a href={'#/flows/' + view.flowId + '/' + item.runId}>{run ? runLabel(run) : '查看原运行'}</a> · v{item.version} · {item.policyId ? '试用 ' + (view.options.find(o => o.key === method?.key)?.label ?? '') : '原方法'}</p>
        {!history && item.baselineStatus==='included' && ['edit','reject'].includes(item.kind) &&
          <CaptureFollowup account={view.accountId} generation={view.bindingGeneration} feedback={item.id}
            label="缺少画面，从本轮退改提出补拍"/>}
        <details><summary>输入、结果与素材记录</summary>
          <details><summary>核对任务编号和原件</summary>
            <p>任务 {item.runId} · {when(item.at)} · {item.policyId && '试用 ' + item.policyId}</p>
            <p>输入摘要 {item.inputDigest}</p>
            <p>结果摘要 {item.outputDigest}</p>
            {item.materials.map((m,i) => <p key={i}>素材操作 {typeof m === 'string' ? m : m.action + ' · 输入摘要 ' + m.inputDigest}</p>)}
          </details>
          {item.drafts?.map(d => <div key={d.variantId}>
            <a href={'#/manuscripts/' + d.manuscriptId + '/' + d.variantId}>{d.column || '关联稿件'} · 原稿 v{d.sourceVersion} → 平台稿 v{d.revision}</a>
            {Object.keys(d.diff).length ? Object.entries(d.diff).map(([field,delta]) =>
              <p key={field}>{changedFields[field] || field}摘要 {delta.before} → {delta.after}</p>,
            ) : <p>未记录标题、正文或素材差异</p>}
          </div>)}
        </details>
        {!item.revoked && !history && <details><summary>撤销反馈</summary>
          <Form submit={f => save('revoke',{ id:item.id, reason:value(f,'reason') })}>
            <label>撤销原因<input className="sm-field" name="reason" required maxLength={2000}/></label>
            <button className="sm-btn">确认撤销反馈</button>
          </Form>
        </details>}
      </article>
    })}
  </div>
}

function Propose({ save,previous }: { save:Save; previous?: Proposal }) {
  const [revision,setRevision] = useState(0)
  return <details className="il-create" key={revision}>
    <summary>{previous ? '提交修订版并作废原提案' : '提交系统或评价标准提案'}</summary>
    <Form submit={async (f) => {
      await save('propose',{
        author:value(f,'author'), target:value(f,'target'), diff:formText(f, 'diff'), validation:value(f,'validation'),
        impact:value(f,'impact'), rollback:value(f,'rollback'), previousId:previous?.id,
      })
      setRevision(n => n + 1)
    }}>
      <div className="il-grid">
        <label>提案人<input className="sm-field" name="author" maxLength={120} required/></label>
        <label>改动对象<select className="sm-field" name="target" defaultValue={previous?.target}>
          {Object.entries(targets).map(([key,label]) => <option key={key} value={key}>{label}</option>)}
        </select></label>
      </div>
      <label>具体改动<textarea className="sm-field" name="diff" required rows={6} defaultValue={previous?.diff}/></label>
      <label>隔离环境验证结果<textarea className="sm-field" name="validation" required rows={2}/></label>
      <label>影响范围<textarea placeholder="列出受影响的账号、流程和作品"
        className="sm-field" name="impact" required rows={2} defaultValue={previous?.impact}/></label>
      <label>回退方案<textarea placeholder="出现哪些问题时停止，如何恢复？"
        className="sm-field" name="rollback" required rows={2} defaultValue={previous?.rollback}/></label>
      <button className="sm-btn sm-btn--primary">{previous ? '重新提交审批' : '提交隔离提案'}</button>
    </Form>
  </details>
}

export function Proposals({ view,save,history }: PanelProps) {
  const [scope,setScope] = useState('all')
  const rows=view.proposals.filter(row=>scope==='all'||(scope==='pending'?row.state==='pending':row.state!=='pending'))
  return <div className="il-stack">
    <h2>系统能力与评价标准</h2>
    <dl className="il-decision">
      <div><dt>L5 · 系统能力</dt><dd>代码、数据模型、插件与权限变更</dd></div>
      <div><dt>L6 · 评价和试验</dt><dd>评审标准、试验设计和判断方法</dd></div>
    </dl>
    <p>每版都需另一位审批人决定。批准只记录意见，不会自动上线、执行代码或扩大权限。修订后须重审。</p>
    {!history && <Propose save={save}/>}
    {!view.proposals.length && <p>本版暂无提案。</p>}
    {view.proposals.length>0&&<div className="il-row il-between il-line">
      <h3>提案记录 · {rows.length}</h3>
      <div className="il-switch" role="group" aria-label="提案状态">
        {Object.entries({ all:'全部',pending:'待审批',resolved:'已处理' }).map(([value,name])=>
          <button key={value} type="button" aria-pressed={scope===value} onClick={()=>setScope(value)}>{name}</button>)}
      </div>
    </div>}
    {!rows.length&&!!view.proposals.length&&<p>当前筛选下没有提案。</p>}
    {rows.map((p) => {
      const actions = reviewActions(p)
      return <article className="il-stack il-line" key={p.id}>
        <div className="il-row">
          <h3>L{p.level} {targets[p.target]}</h3>
          <span className="il-state" data-state={p.state}>{states[p.state]}</span>
          <span>{p.author} · {shortDate(p.at)} · 工作流 v{p.scope.version} · {p.previousId ? '提案修订版' : '初始提案'}</span>
        </div>
        {p.previousId && <details><summary>修订来源</summary><p>原提案编号 {p.previousId}</p><p>本次修订编号 {p.id}</p></details>}
        <div className="il-text">{p.diff}</div>
        <dl className="il-facts"><dt>验证结果</dt><dd>{p.validation}</dd><dt>影响范围</dt><dd>{p.impact}</dd>
          <dt>回退方案</dt><dd>{p.rollback}</dd></dl>
        <History row={p}/>
        {!history && <>
          {p.state === 'pending' && !p.canReview && <p className="il-note">请另一位审批人从独立浏览器会话打开本账号和流程版本，核对影响与回退方案。</p>}
          {actions.length > 0 && <details key={p.state}><summary>{actions.includes('approve') ? '独立审批或撤回' : '撤回提案'}</summary><Form submit={f => save(value(f,'action'),{
            id:p.id, digest:p.digest, reviewer:value(f,'reviewer'), reason:value(f,'reason'),
          })}>
            <button type="submit" disabled hidden aria-hidden="true"/>
            <label>操作人姓名<input className="sm-field" name="reviewer" required maxLength={120}/></label>
            <label>审批意见或撤回原因<textarea className="sm-field" name="reason" required/></label>
            <div className="il-row">
              {actions.map(action => <button key={action} className="sm-btn" name="action" value={action}>
                {action === 'approve' ? '批准此版' : action === 'reject' ? '拒绝此版' : '撤回提案'}
              </button>)}
            </div>
          </Form></details>}
          {p.state !== 'withdrawn' && <Propose save={save} previous={p}/>}
        </>}
      </article>
    })}
  </div>
}
