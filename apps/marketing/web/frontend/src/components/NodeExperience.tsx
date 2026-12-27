import { localMoment } from '../lib/localMoment'
import { useState } from 'react'
import FeedbackLearning from './FeedbackLearning'

const kinds: Record<string,string> = { fact:'事实', episode:'情景经验', preference:'偏好规则', method:'方法参考', counterexample:'反例' }
const stages: Record<string,string> = { all:'全部内部阶段', routing:'路由分配', research:'研究与选材', production:'制作', review:'审核', evaluation:'复盘' }
const states: Record<string,string> = { candidate:'待确认', active:'已生效', suspended:'已隔离', withdrawn:'已撤回', replaced:'已替代', forgotten:'已遗忘' }
type Experience = {
  id:string
  bindingGeneration:number
  revision:number
  kind:string
  subject:string
  text:string
  status:string
  state:string
  blocked:string
  source:string
  evidence:string
  counterexample:string
  conditions:string
  exceptions:string
  flowId?:string
  workId:string
  branch:string
  purpose:string
  assetId?:string
  assetVersion?:number
  fragment?:number
  start:number
  end:number
  conflicts?:string[]
  supersedes?:string
  recovery?:{
    locator:{
      publicationId?:string
      reportId?:string
      versionId?:string
    }
    originalReportId?:string
    originalVersionId?:string
    reportVersion?:number
  }
  improvements:{
    proposalId:string
    revision:number
    experimentId?:string
    release?:{
      releaseId:string
      state:string
      candidateVersion:number|null
    }
  }[]|null
  feedbackRef?:{
    correctionOf?:string
    correctionRevision?:number
    campaignId?:string
    workId?:string
    reportId?:string
    publicationId?:string
    versionId?:string
    reviewIds:string[]
    gap:string
  }
  affected:{ manifestId:string;work:string;branch:string;revision:number }[]
  history:{ recorded:number; status:string; reason:string; command?:string; revision:number }[]
}
export type Knowledge = { accountId:string; bindingGeneration:number; records:Experience[] }
const date = (seconds:number)=>localMoment(seconds*1000)
const initial = { kind:'episode', subject:'', text:'', source:'', evidence:'', conditions:'', exceptions:'', counterexample:'',
  purpose:'all', start:'', end:'', scope:'account', supersedes:'', material:'' }

function Decision({ item,save }:{ item:Experience; save:(action:string,reason:string)=>Promise<void> }) {
  const [reason,setReason]=useState('')
  const [confirm,setConfirm]=useState(false)
  const action=(value:string,label:string)=><button type="button" className="sm-btn" disabled={!reason.trim()}
    onClick={()=>void save(value,reason)}>{label}</button>
  return <div>
    <label>决定依据 <input value={reason} maxLength={300} onChange={e=>setReason(e.target.value)}/></label>{' '}
    {!item.blocked&&['candidate','suspended'].includes(item.status)&&action('activate',item.supersedes?'确认替代并生效':'确认生效')}
    {item.status==='active'&&!item.blocked&&action('challenge','登记反例并隔离')}
    {item.status==='active'&&action('suspend','隔离')}
    {['candidate','active','suspended'].includes(item.status)&&action('withdraw','撤回')}
    {['withdrawn','replaced'].includes(item.status)&&<>
      <label><input type="checkbox" checked={confirm} onChange={e=>setConfirm(e.target.checked)}/>清除这条经验及历次备注，仅保留操作记录</label>
      {confirm&&action('forget','确认遗忘')}
    </>}
  </div>
}

export default function NodeExperience({ data,base,flowId,work,branch,asset,fragments,save,open }:{
  open:(id:string)=>void
  flowId:string
  data:Knowledge
  base:string
  work:string
  branch:string
  asset:string
  fragments:number[]
  save:(url:string,body:object,done?:()=>void)=>Promise<void>
}) {
  const [draft,setDraft]=useState(initial)
  const [filter,setFilter]=useState('')
  const [state,setState]=useState('')
  const matches=data.records.filter(r=>(!state||state===r.status)&&
    [r.subject,r.text,r.state,r.source,r.workId,r.id,r.evidence,r.conditions].join(' ').toLocaleLowerCase().includes(filter.trim().toLocaleLowerCase()))
  const [draftAsset,setDraftAsset]=useState(asset)
  if(draftAsset!==asset){
    setDraftAsset(asset)
    if(draft.material)setDraft({ ...draft,material:'' })
  }
  const field=(name:keyof typeof initial)=>({ value:draft[name],onChange:(e:{ target:{ value:string } })=>setDraft({ ...draft,
    [name]:e.target.value }) })
  const names=(id:string)=>data.records.find(r=>r.id===id)?.subject||'原经验'
  const options=(list:Record<string,string>)=>Object.entries(list).map(([v,label])=><option key={v} value={v}>{label}</option>)
  const scoped=draft.scope!=='account'
  const missing=!!draft.material&&draft.material!=='whole'&&!fragments.includes(Number(draft.material))
  function propose() {
    const { scope, material, ...fields }=draft
    void save(base+'/memories/proposals',{
      ...fields,flowId,bindingGeneration:data.bindingGeneration,workId:scoped?work.trim():'',branch:scope==='branch'?branch.trim():'',
      start:new Date(draft.start).toISOString(),end:new Date(draft.end).toISOString(),supersedes:draft.supersedes||null,
      assetId:material?asset:null,fragment:material&&material!=='whole'?Number(material):null,
    },()=>setDraft(initial))
  }
  return <details className="node-experience">
    <summary>本号经验与纠错 · {data.records.length} 条</summary>
    <p>确认后可供本号制作时参考，已发布的策略保持不变。</p>
    <details>
      <summary>登记候选经验</summary>
      <p><label>类型 <select value={draft.kind} onChange={e=>setDraft({ ...draft,kind:e.target.value,supersedes:'' })}>{options(kinds)}</select></label>{' '}
        <label>主题 <input {...field('subject')} maxLength={120}/></label></p>
      <label>经验内容 <textarea {...field('text')} maxLength={4000}/></label>
      <p><label>来源 <input {...field('source')} maxLength={240}/></label>{' '}
        <label>证据或版本出处 <input {...field('evidence')} maxLength={600}/></label></p>
      {asset&&<p><label>关联主素材 <select {...field('material')}>
        <option value="">不关联素材</option><option value="whole">整份素材</option>
        {fragments.map(v=><option key={v} value={v}>片段 v{v}</option>)}
      </select></label></p>}
      <p><label>适用范围 <select {...field('scope')}>
        <option value="account">{flowId?'当前栏目':'本账号'}</option><option value="work">当前工作</option><option value="branch">仅本篇（当前工作与分支）</option>
      </select></label>{' '}<label>阶段 <select {...field('purpose')}>{options(stages)}</select></label></p>
      {draft.kind==='preference'&&scoped&&<p>使用与默认偏好相同的主题即可优先采用。撤回或到期后，新清单恢复默认偏好。</p>}
      {flowId&&<p>仅用于所选栏目。复制流程不会带走这些经验。</p>}
      {scoped&&<p>{work.trim()?'当前工作':'请先选择工作'}{draft.scope==='branch'&&' / '+(branch.trim()||'请先填写分支')}</p>}
      <p><label>适用条件 <input {...field('conditions')} maxLength={400}/></label>{' '}
        <label>例外 <input {...field('exceptions')} maxLength={400}/></label>{' '}
        <label>反例依据 <input {...field('counterexample')} maxLength={600}/></label></p>
      <p><label>开始时间 <input type="datetime-local" {...field('start')}/></label>{' '}
        <label>截止时间 <input type="datetime-local" {...field('end')}/></label></p>
      <label>生效时替代 <select {...field('supersedes')}>
        <option value="">保留已有经验</option>
        {data.records.filter(r=>r.kind===draft.kind&&r.status==='active'&&!r.blocked&&
          (r.flowId||'')===flowId&&r.workId===(scoped?work.trim():'')&&r.branch===(draft.scope==='branch'?branch.trim():'')&&
          r.purpose===draft.purpose).map(r=>
          <option key={r.id} value={r.id}>{r.subject} · {r.text.slice(0,24)} · v{r.revision}</option>)}
      </select></label>{' '}
      {missing&&<p role="status">所选证据已不可用，请重新选择</p>}
      <button type="button" className="sm-btn" disabled={missing||!draft.subject.trim()||!draft.text.trim()||!draft.source.trim()||
        !draft.evidence.trim()||!draft.start||draft.end<=draft.start||(scoped&&!work.trim())||(draft.scope==='branch'&&!branch.trim())}
      onClick={propose}>保存候选</button>
    </details>
    <div className="node-find">
      <input type="search" aria-label="查找本号经验" placeholder="主题、条件、证据或编号" value={filter} onChange={e=>setFilter(e.target.value)}/>
      <select value={state} aria-label="经验状态" onChange={e=>setState(e.target.value)}><option value="">全部状态</option>{options(states)}</select>
    </div>
    {!matches.length&&<p role="status">{data.records.length?'没有匹配的经验':'尚未登记经验'}</p>}
    {matches.map(r=>
      <details key={r.id}>
        <summary>{r.state} · {r.subject||'未命名经验'} · v{r.revision}</summary>
        {!r.blocked&&<>
          <p>{kinds[r.kind]} · {r.flowId?'当前栏目':'本账号'} {r.workId&&' · 指定工作'} {r.branch} · {stages[r.purpose]} · {date(r.start)} 至 {date(r.end)}</p>
          <p>{r.text}</p><p>来源 {r.source} · 依据 {r.evidence}</p>
          {r.feedbackRef&&<div>
            {r.feedbackRef.correctionOf&&<p>更正自原反馈 v{r.feedbackRef.correctionRevision}</p>}
            <p>待核差距 · {r.feedbackRef.gap}</p>
            {r.feedbackRef.publicationId&&<p><a href={'#/improvements/publication/'+r.feedbackRef.publicationId}>回到作品反馈</a>{' '}
              <a href={'/api/feedback/reports/'+r.feedbackRef.reportId+'/reproduce'} target="_blank" rel="noreferrer">复算原报告</a></p>}
            {r.feedbackRef.versionId&&<p><a href={r.feedbackRef.campaignId?
              '#/ideas/campaign/'+r.feedbackRef.campaignId+'/'+r.feedbackRef.workId+'/'+r.feedbackRef.versionId:
              '/api/creatives/versions/'+r.feedbackRef.versionId}>打开原审稿版本</a> · {r.feedbackRef.reviewIds.length} 条返工意见</p>}
          </div>}
          {r.assetId&&<p>关联素材 v{r.assetVersion}{r.fragment&&' · 片段 v'+r.fragment}</p>}
          {r.conditions&&<p>适用条件 {r.conditions}</p>}{r.exceptions&&<p>例外 {r.exceptions}</p>}
          {r.counterexample&&<p>反例 {r.counterexample}</p>}
          {r.supersedes&&<p>替代对象 {names(r.supersedes)}</p>}
          {!!r.conflicts?.length&&<p>同主题冲突 · {r.conflicts.map(names).join('、')}</p>}
        </>}
        {r.bindingGeneration===data.bindingGeneration&&r.status!=='forgotten'&&<Decision key={r.revision} item={r} save={(action,reason)=>save(base+'/memories/'+r.id,{
          bindingGeneration:data.bindingGeneration,revision:r.revision,action,reason,
        })}/>}
        {r.recovery&&<div>
          {r.recovery.originalReportId&&<p><a href={'/api/feedback/reports/'+r.recovery.originalReportId+'/reproduce'} target="_blank" rel="noreferrer">复算原报告</a>
            {' · 新报告 v'+r.recovery.reportVersion} · <a href={'#/improvements/publication/'+r.recovery.locator.publicationId}>回到作品反馈</a></p>}
          {r.recovery.originalVersionId&&<p>原审稿依据已有新版</p>}
          <FeedbackLearning account={data.accountId} {...r.recovery.locator} correctionOf={r.id} correctionRevision={r.revision}/>
        </div>}
        <details><summary>操作记录 · {r.history.length} 次</summary>
          <details><summary>关联编号</summary><p>经验 {r.id} · 工作 {r.workId} · 素材 {r.assetId}</p>
            {r.feedbackRef&&<p>审稿 {r.feedbackRef.reviewIds.join('、')}</p>}</details>
          {r.history.map(h=><p key={h.revision}>{date(h.recorded)} · v{h.revision} {states[h.status]} · {h.reason}</p>)}
        </details>
        {r.improvements===null&&<p>暂时无法核对下游试验，稍后刷新重试</p>}
        {!!r.improvements?.length&&<details><summary>关联改进与试用</summary>
          {r.improvements.map(link=><div key={link.proposalId+':'+link.experimentId}>
            <p>引用经验 v{link.revision}{link.experimentId&&' · 已关联试验'}</p>
            {link.release&&<p>试用 · {link.release.state==='rolled_back'?'已回退':link.release.state==='paused'?'已暂停':
              link.release.candidateVersion?'账号包 v'+link.release.candidateVersion:'待授权'}</p>}
            {(link.revision!==r.revision||r.state!=='已生效')&&<p>原依据已失效。请核查受影响的工作，恢复试用须重新提交有效证据和独立评审。</p>}
          </div>)}
        </details>}
        {r.affected.length>0&&<details><summary>已用于 {r.affected.length} 份清单</summary>
          {r.affected.map(m=><p key={m.manifestId}><button type="button" className="sm-btn" onClick={()=>open(m.manifestId)}>
            查看 {m.branch} · 经验 v{m.revision}</button></p>)}
        </details>}
      </details>)}
  </details>
}
