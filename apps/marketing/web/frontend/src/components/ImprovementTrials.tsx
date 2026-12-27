import { clearTrialDraft, trialKey } from './trialDraft'
import type { TrialDraft } from './trialDraft'
import { formatFen, formatMeanFen, parseYuan } from '../lib/money'
import { YuanInput } from './YuanInput'
import TrialDesigner from './TrialDesigner'
import { snapshotText } from './trialMaterials'
import { formText } from '../lib/inputText'
import { useEffect, useRef, useState } from 'react'
import { request } from '../lib/api'
import type { GapSeed } from './FeedbackLearning'
import SettingsSelect from './SettingsSelect'
import PackageRelease from './PackageRelease'

type Decision={
  decisionId:string
  experimentId:string
  state:string
  reason:string
  classification:string
  gradeCount:number
  standardSha256:string
  metrics:Record<'baseline'|'candidate',{ total:{ adopted:number;submitted:number;firstPassRate:number|null;minutesPerAdoption:number|null;costPerAdoption:number|null;factErrors:number;rightsErrors:number } }>
}
type Proposal={
  source?: {
    versionId:string
    observationBasis:string
    question?: {
      source:string
    }
  }
  evidenceIssue?:string
  proposalId:string
  publicationId:string
  reportId:string
  gap:string
  status:string
  author:string
  budgetFen:number
  stopCondition:string
  target:{
    field:string
    type:string
    baselineValue:string
    candidateValue:string
    baseVersion:number
  }
}
type Summary={
  experimentId:string
  experimentKey:string
  proposalId:string
  standardSha256:string
  classification:string
  decision:Decision|null
}
type Blind={
  packetId:string
  unit:string
  repeat:number
  brief:string
  material:string
  materialSha256:string
  artifactSha256:string
  draft:string
  arm?:string
  grade?:{
    reviewer:string
    evidence:string
    score:number
    firstPass:boolean
    adopted:boolean
    minutes:number
    costFen:number|null
    factErrors:number
    rightsErrors:number
  }|null
}
type Trial=Summary&{
  standard:{
    version:string
    criterion:string
    minimumIndependentUnits:number
    repeats:number
    window:string[]
  }
  model:string
  conditions:string
  packets:Blind[]
}
type Catalog={ accountId:string;proposals:Proposal[];experiments:Summary[] }
const points:Record<string,string>={ passed:'门槛通过',rejected:'拒绝',insufficient:'证据不足' }
const text=(f:FormData,k:string)=>formText(f,k).trim()
const options:Record<string,string>={ rules:'图文规则',audience:'受众',examples:'正例',counterexamples:'反例',preferences:'偏好',skills:'技能',delivery:'交付政策',limit:'交付上限',measurement:'度量窗口' }
const methodFields:Record<string,string>={ brief:'表达要求',example:'参考案例',manualCriterion:'人工验收要求' }
async function fileText(f:FormData,k:string){
  const file=f.get(k)
  if(!(file instanceof File)||!file.size||file.size>1_000_000)throw new Error('请选择 1 MB 以内的非空 JSON 文件')
  return file.text()
}
async function snapshot(f:FormData,k:string){
  return snapshotText(await fileText(f,k),'导入文件')
}
const post=(value:unknown)=>({ method:'POST',headers:{ 'Content-Type':'application/json' },body:JSON.stringify(value) })
export default function ImprovementTrials({ account,generation,publication,report,questions,seed }:{
  generation:number
  seed?:GapSeed
  account:string
  publication:string
  report:string
  questions:{
    questionId:string
    text:string
    publicationId:string
  }[]
}){
  const [catalog,setCatalog]=useState<Catalog|null>(null)
  const [page,show]=useState<'新提案'|'提案记录'|'冻结条件'|'盲评与裁决'>(seed?'新提案':'提案记录')
  const [gradeTab,setGradeTab]=useState('逐件盲评')
  const [formVersion,resetForm]=useState(0)
  const [proposal,setProposal]=useState(''),[trial,setTrial]=useState<Trial|null>(null),[packet,setPacket]=useState('')
  const [target,setTarget]=useState('package'),[busy,setBusy]=useState(false),[note,setNote]=useState('')
  const [refresh,setRefresh]=useState(0),[reading,setReading]=useState(true)
  const message=useRef<HTMLParagraphElement>(null)
  const [frozen,resetFreeze]=useState(0)
  useEffect(()=>{
    if(note)message.current?.scrollIntoView({block:'nearest'})
  },[note])
  const base='/api/improvements'
  useEffect(()=>{
    let live=true
    request<Catalog>(base).then((c)=>{
      if(!live)return
      if(c.accountId!==account){setCatalog(null);setNote('当前经营账号已切换，请切回原账号');return}
      setCatalog(c)
    }).catch((e)=>{if(live)setNote(e instanceof Error?e.message:String(e))})
      .finally(()=>{if(live)setReading(false)})
    return ()=>{live=false}
  },[account,refresh])
  async function act(fn:()=>Promise<string>){
    setBusy(true);setNote('')
    let result:string|undefined
    try{
      result=await fn()
      const updated=await request<Catalog>(base)
      if(updated.accountId!==account){
        setCatalog(null);setNote(result+'。当前经营账号已切换，请切回原账号');return
      }
      setCatalog(updated);setNote(result)
    }catch(e){
      if(result!==undefined){
        setCatalog(null);setNote(result+'。暂时无法读回，请重新读取改进记录。')
      }else{
        setNote(e instanceof Error?e.message:String(e))
      }
    }finally{setBusy(false)}
  }
  const proposals=catalog?.proposals.filter(row=>row.publicationId===publication&&row.reportId===report)??[]
  const p=proposals.find(row=>row.proposalId===proposal)??proposals[0]
  const measured=p?.source?.observationBasis==='observed'&&p.source.question?.source!=='simulation'
  const draftKey=p?trialKey(account,generation,report,p.proposalId,p.source?.versionId||publication,p.target.baseVersion,measured):''
  function freeze(build:()=>Promise<object>,draft?:TrialDraft){
    void act(async()=>{
      if(!p)throw new Error('请重新选择提案')
      const body=await build()
      const r=await request<Trial>(base+'/experiments',post({ accountId:account,proposalId:p.proposalId,...body }))
      const cleared=!draft||clearTrialDraft(draftKey,draft)
      setTrial(r);setPacket('');setGradeTab('逐件盲评');show('盲评与裁决');resetFreeze(n=>n+1)
      return '试验已冻结，稿件已随机混排。请由独立评审人评分。'+(cleared?'':'请核对是否另有未清除的暂存内容。')
    })
  }
  const selected=trial?.packets.find(v=>v.packetId===packet)??trial?.packets[0]
  async function grade(rows:unknown[],reviewer:string,evidence:string){
    if(!trial)throw new Error('请选择试验')
    const r=await request<Trial>(base+'/experiments/'+trial.experimentId+'/scores',post({ accountId:account,standardSha256:trial.standardSha256,reviewer,evidence,grades:rows }))
    setTrial(r);return '盲评记录已保存'
  }
  const stage = !p ? '新提案' : page
  const experiments = catalog?.experiments.filter(x=>x.proposalId===p?.proposalId)??[]
  return <section className="improvement-trials fw-stack" aria-label="方法改进与独立比较">
    <div className="fw-row">
      <h3>独立比较</h3>
      <div className="sm-actions">
        {p&&<button type="button" className="sm-btn" disabled={busy||reading}
          onClick={()=>show(stage==='新提案'?'提案记录':'新提案')}>{stage==='新提案'?'返回提案':'新建提案'}</button>}
        <button type="button" className="sm-btn sm-btn--ghost" disabled={busy||reading}
          onClick={()=>{setNote('');setReading(true);setRefresh(value=>value+1)}}>刷新试验</button>
      </div>
    </div>
    {note&&<p ref={message} role="status">{note}</p>}
    {(busy||reading)&&<p role="status">{busy?'正在提交并查回记录…':'正在读取比较记录…'}</p>}
    {catalog&&<fieldset disabled={busy||reading}><div className="fw-stack">
      {p&&stage!=='新提案'&&<>
        {proposals.length>1&&<SettingsSelect label="选择改进提案" value={p.proposalId}
          onChange={(value)=>{setProposal(value);setTrial(null);show('提案记录')}}
          options={proposals.map(row=>({ value:row.proposalId,label:row.gap+' · '+(row.status==='hypothesis'?'假设':'待比较') }))}/>}
        <div className="fw-row"><h4>{p.gap}</h4><span className="fw-tag">{p.status==='hypothesis'?'假设':'待比较'}</span></div>
        <div className="fw-options" role="group" aria-label="试验步骤">
          <button type="button" aria-pressed={stage==='提案记录'} onClick={()=>show('提案记录')}>提案记录</button>
          {!p.evidenceIssue&&p.status!=='hypothesis'&&<button type="button" aria-pressed={stage==='冻结条件'}
            onClick={()=>{setNote('');show('冻结条件')}}>冻结条件</button>}
          {!!experiments.length&&<button type="button" aria-pressed={stage==='盲评与裁决'} onClick={()=>show('盲评与裁决')}>盲评与裁决 · {experiments.length}</button>}
        </div>
        {p.evidenceIssue&&<p role="alert">依据已失效 · {p.evidenceIssue}。请从原证据核对更正，已有试验仅供查回和回退。</p>}
      </>}
      <div hidden={stage!=='新提案'} className="fw-stack">
        <p>从此作品报告提出改进。单次观察先保存为假设，启用前仍需独立比较。</p>
        <form className="fw-propose" key={formVersion} onSubmit={(e)=>{
          e.preventDefault();const f=new FormData(e.currentTarget);void act(async()=>{
            const proposalKey=text(f,'key')||(seed?'feedback-'+seed.id+'-v'+seed.revision:'')
            const r=await request<Proposal>(base+'/proposals',post({ accountId:account,proposalKey,
              memoryId:seed?.id,memoryRevision:seed?.revision,reportId:report,publicationId:publication,
              questionId:text(f,'question')||null,trigger:seed?(seed.rework?'edits':'single-observation'):text(f,'trigger'),gap:text(f,'gap'),author:text(f,'author'),targetType:target,field:text(f,'field'),
              candidateValue:text(f,'candidate'),budgetFen:parseYuan(text(f,'budget'),1e10),stopCondition:text(f,'stop') }))
            setProposal(r.proposalId);setTrial(null);show('提案记录');resetForm(n=>n+1);return r.status==='hypothesis'?(seed?'单篇观察已登记为假设':'一次曝光已登记为假设'):'提案已保存'
          })}}>
          <h4>明确问题</h4>
          {seed&&<p>短期经验 v{seed.revision} · 请核对差距并填写变更、预算和停止条件。</p>}
          <label>提案名称 <input className="sm-field" name="key"
            placeholder={seed?'留空时沿用原经验编号':'填写便于查找的唯一名称'} required={!seed}/></label>
          <label>差距来源 <select className="sm-field" name="trigger" disabled={!!seed} defaultValue={seed&&!seed.rework?'single-observation':'edits'}>
            {seed&&!seed.rework&&<option value="single-observation">单篇观察假设</option>}<option value="edits">反复改稿</option><option value="routing-miss">漏选账号</option><option value="shot-gap">缺少镜头</option><option value="single-exposure">一次曝光观察</option></select></label>
          {questions.some(q=>q.publicationId===publication)&&<label>关联读者问题 <select className="sm-field" name="question"><option value="">无</option>{questions.filter(q=>q.publicationId===publication).map(q=><option key={q.questionId} value={q.questionId}>{q.text}</option>)}</select></label>}
          <label>具体差距 <textarea className="sm-field" name="gap" defaultValue={seed?.gap} required/></label><label>提案执行者 <input className="sm-field" name="author" required/></label>
          <h4>比较方案</h4>
          <label>变更范围 <select className="sm-field" value={target} onChange={e=>setTarget(e.target.value)}><option value="package">当前账号包</option><option value="method">本作品采用的制作方法</option></select></label>
          <label>要改的内容 <select className="sm-field" name="field">
            {Object.entries(target==='package'?options:methodFields).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label>
          <label>建议改为 <textarea className="sm-field" name="candidate" required/></label>
          <label>候选费用上限（元） <YuanInput className="sm-field" name="budget" maxFen={1e10} required/></label>
          <label>停止条件 <input className="sm-field" name="stop" required/></label><button className="sm-btn sm-btn--primary">保存改进提案</button>
        </form>
      </div>
      {p&&<>
        <section className="fw-stack" hidden={stage!=='提案记录'}>
          <div className="fw-grid fw-compare">
            <div><p>基线 · v{p.target.baseVersion}</p><strong>{p.target.baselineValue||'尚未设置'}</strong></div>
            <div><p>候选 · {options[p.target.field]||methodFields[p.target.field]||
              p.target.field}</p><strong>{p.target.candidateValue}</strong></div>
          </div>
          <p>由 {p.author} 提出 · 预算上限 {formatFen(p.budgetFen)}</p><p>停止条件 · {p.stopCondition}</p>
          {p.status==='hypothesis'&&<p>单篇观察只保留假设，补齐独立样本后可再提出比较。</p>}
          <details><summary>原报告与提案编号</summary><p>报告 {report}</p><p>作品 {publication}</p><p>提案 {p.proposalId}</p></details>
        </section>
        {!p.evidenceIssue&&p.status!=='hypothesis'&&<section className="fw-stack"
          key={draftKey+':'+frozen} hidden={stage!=='冻结条件'}>
          <TrialDesigner draftKey={draftKey} measured={measured} budget={p.budgetFen} stop={p.stopCondition} submit={freeze}/>
          <details className="trial-import">
          <summary>高级导入 · 使用已有比较文件</summary>
          <form onSubmit={(e)=>{e.preventDefault();const f=new FormData(e.currentTarget);freeze(async()=>{
            const raw=await fileText(f,'candidate')
            let candidate
            try{candidate=JSON.parse(raw)}catch{throw new Error('候选稿文件无法读取，请检查文件格式。')}
            if(!candidate?.drafts||!candidate.materialDigests)
              throw new Error('请检查候选稿文件是否包含稿件和材料校验信息。')
            const [contract,allocation,packets,baselineScores]=await Promise.all(
              ['contract','allocation','packets','baselineScores'].map(k=>snapshot(f,k)))
            return {
              experimentKey:text(f,'key'),standardVersion:text(f,'standard'),group:text(f,'group'),
              classification:text(f,'classification'),baselineModel:text(f,'model'),candidateModel:text(f,'model'),
              baselineConditions:text(f,'conditions'),candidateConditions:text(f,'conditions'),
              contract,allocation,packets,baselineScores,candidateDrafts:candidate.drafts,materialDigests:candidate.materialDigests,
            }
          })}}>
            <label>试验名称 <input className="sm-field" name="key" required/></label>
            <label>标准版本 <input className="sm-field" name="standard" required/></label>
            <label>适用分组 <input className="sm-field" name="group" required/></label>
            <label>数据类别 <select className="sm-field" name="classification">
              <option value="synthetic">合成演练</option>{measured&&<option value="measured">实测样本</option>}</select></label>
            <label>两组共用模型版本 <input className="sm-field" name="model" required/></label><label>两组共用任务、材料与预算条件 <textarea className="sm-field" name="conditions" required/></label>
            <h4>比较材料</h4><p>每份 JSON 不超过 1 MB。两组按相同任务、材料和费用条件比较。</p>
            <label>质量要求 JSON <input className="sm-field" name="contract" type="file" accept=".json" required/></label>
            <label>校准稿和盲评稿分配 JSON <input className="sm-field" name="allocation" type="file" accept=".json" required/></label>
            <label>匿名任务材料 JSON <input className="sm-field" name="packets" type="file" accept=".json" required/></label>
            <label>原方法各轮数据 JSON <input className="sm-field" name="baselineScores" type="file" accept=".json" required/></label>
            <label>候选稿和材料校验信息 JSON <input className="sm-field" name="candidate" type="file" accept=".json" required/></label>
            <button className="sm-btn sm-btn--primary">冻结新试验</button>
          </form>
          </details>
        </section>}
        <section className="fw-stack" hidden={stage!=='盲评与裁决'}>
          {!!experiments.length&&<SettingsSelect label="查阅已冻结试验" value={trial?.experimentId||''}
            options={[...(!trial?[{ value:'',label:'选择试验' }]:[]),...experiments.map(x=>({ value:x.experimentId,label:x.experimentKey }))]}
            onChange={(id)=>{if(id)void act(async()=>{
              setTrial(await request<Trial>(base+'/experiments/'+id));setPacket('');setGradeTab('逐件盲评');return '已读取原试验'
            })}}/>}
          {trial&&<section className="fw-stack" aria-label="冻结试验">
            <p>{trial.classification==='synthetic'?'合成演练':'实测记录'} · {trial.standard.minimumIndependentUnits} 件独立作品 × {trial.standard.repeats} 次 · {trial.model}</p>
            <details><summary>评价标准与材料</summary>
              <p>{trial.standard.criterion} · {trial.standard.window.map(d=>new Date(d).toLocaleString('zh-CN')).join(' 至 ')}</p>
              <details><summary>核对标准版本</summary><p>校验值 {trial.standardSha256}</p></details>
              <a href={base+'/experiments/'+trial.experimentId+'/blind-packets'} download>下载匿名盲评材料</a>
            </details>
            {!trial.decision&&!p.evidenceIssue&&<div className="fw-options" role="group" aria-label="评分操作">
              {['逐件盲评','导入评分','锁定裁决'].map(label=><button key={label} type="button"
                aria-pressed={label===gradeTab} onClick={()=>setGradeTab(label)}>{label}</button>)}
            </div>}
            <div hidden={!trial.decision&&gradeTab!=='逐件盲评'} className="fw-stack">
              {selected&&<><SettingsSelect label="盲评包" value={selected.packetId} onChange={setPacket}
                options={trial.packets.map((x,index)=>({ label:'第 '+(index+1)+' 份 · '+(x.grade?'已评':'待评'),value:x.packetId }))}/>
              <p>{selected.brief} · 第 {selected.repeat} 轮</p>
              <pre>{selected.draft}</pre>
              <details><summary>{selected.arm?'揭盲 · '+(selected.arm==='candidate'?'候选':'基线'):'核对原材料'}</summary>
                <p>{selected.material}</p>
                <details><summary>核对文件</summary><p>材料校验值 {selected.materialSha256}</p>
                  {selected.arm&&<p>原件校验值 {selected.artifactSha256}</p>}
                </details>
              </details></>}
              {selected?.grade&&<details><summary>查看这份稿件的评分 · {selected.grade.score} 分</summary>
                <p>{selected.grade.reviewer} · {selected.grade.evidence}</p>
                <p>{selected.grade.firstPass?'一稿通过':'一稿未通过'} · {selected.grade.adopted?'已采用':'未采用'}
                  {' · '}返工 {selected.grade.minutes} 分钟 · 费用 {formatFen(selected.grade.costFen)}</p>
                <p>事实错误 {selected.grade.factErrors} 处 · 权利错误 {selected.grade.rightsErrors} 处</p>
              </details>}
              {!trial.decision&&!p.evidenceIssue&&selected&&!selected.grade&&
<form key={selected.packetId} onSubmit={(e)=>{e.preventDefault();const f=new FormData(e.currentTarget);void act(()=>grade([{
  packetId:selected.packetId,score:Number(text(f,'score')),firstPass:f.has('pass'),adopted:f.has('adopt'),
  minutes:Number(text(f,'minutes')),costFen:text(f,'cost')===''?null:parseYuan(text(f,'cost'),1e10),
  factErrors:Number(text(f,'fact')),rightsErrors:Number(text(f,'rights')),
}],text(f,'reviewer'),text(f,'evidence')))}}>
  <label>独立评审人 <input className="sm-field" name="reviewer" required/></label><label>评分依据 <input className="sm-field" name="evidence" required/></label>
  <label>盲评分（0–100） <input className="sm-field" type="number" name="score" min="0" max="100" required/></label>
  <label><input type="checkbox" name="pass"/>一稿通过</label><label><input type="checkbox" name="adopt"/>审后采用</label>
  <label>人工返工分钟 <input className="sm-field" type="number" name="minutes" min="0" step="any" required/></label>
  <label>费用（元，未知留空） <YuanInput className="sm-field" name="cost" maxFen={1e10}/></label>
  <label>事实硬错误数 <input className="sm-field" name="fact" type="number" min="0" required/></label><label>权利硬错误数 <input className="sm-field" name="rights" type="number" min="0" required/></label>
  <p>请由提案执行者以外的人独立评分。提交后无法修改。</p>
  <button className="sm-btn sm-btn--primary">提交此盲评</button>
</form>}
            </div>
            {!trial.decision&&!p.evidenceIssue&&<>
              <div hidden={gradeTab!=='导入评分'}><form onSubmit={(e)=>{e.preventDefault();const f=new FormData(e.currentTarget);void act(async()=>grade(JSON.parse(await fileText(f,'grades')),text(f,'reviewer'),text(f,'evidence')))}}>
                <label>评分文件 JSON <input className="sm-field" name="grades" type="file" accept=".json" required/></label><label>评分人 <input className="sm-field" name="reviewer" required/></label><label>评分来源 <input className="sm-field" name="evidence" required/></label>
                <button className="sm-btn sm-btn--primary">导入盲评分</button>
              </form></div>
              <div hidden={gradeTab!=='锁定裁决'}><p>已完成 {trial.packets.filter(r=>r.grade).length} / {trial.packets.length} 份盲评</p>
                {trial.packets.some(row=>!row.grade)&&<p role="alert">仍有稿件未评，锁定后将无法补评。建议先完成盲评。</p>}
                <form onSubmit={(e)=>{e.preventDefault();const f=new FormData(e.currentTarget);void act(async()=>{
                  const d=await request<Decision>(base+'/experiments/'+trial.experimentId+'/decision',post({ accountId:account,standardSha256:trial.standardSha256,actor:text(f,'actor') }))
                  setTrial(await request<Trial>(base+'/experiments/'+trial.experimentId));return points[d.state]
                })}}><label>裁决人 <input className="sm-field" name="actor" required/></label><button className="sm-btn sm-btn--primary">锁定评分并裁决</button></form>
              </div>
            </>}
            {trial.decision&&<DecisionComparison decision={trial.decision} synthetic={trial.classification==='synthetic'}/>}
            {trial.decision?.state==='passed'&&p&&<PackageRelease key={trial.experimentId} account={account}
              blocked={p.evidenceIssue} experimentId={trial.experimentId} decisionId={trial.decision.decisionId} target={p.target}/>}

          </section>}
        </section>
      </>}
    </div></fieldset>}
  </section>
}

function formatMetric(key:string,value:number|null|undefined){
  if(value==null)return '暂无数据'
  if(key==='costPerAdoption')return formatMeanFen(value)
  return key==='firstPassRate'?Number((value*100).toFixed(2))+'%':value.toLocaleString('zh-CN',{ maximumFractionDigits:2 })
}

function DecisionComparison({ decision,synthetic }:{ decision:Decision;synthetic:boolean }){
  const rows = [['firstPassRate','一稿率'],['minutesPerAdoption','每件返工（分钟）'],
    ['costPerAdoption','每件费用（元）'],['factErrors','事实错误'],['rightsErrors','权利错误']] as const
  return <div className="fw-stack" data-decision={decision.state}>
    <h4>{points[decision.state]} · 盲评 {decision.gradeCount} 条</h4><p>{decision.reason}</p>
    <table className="insight-table" aria-label="两组试验指标"><thead><tr><th>指标</th><th>基线</th><th>候选</th></tr></thead>
      <tbody>{rows.map(([key,label])=><tr key={key}><th>{label}</th>{(['baseline','candidate'] as const).map(arm=>
        <td key={arm}>{formatMetric(key,decision.metrics[arm].total[key])}</td>)}</tr>)}</tbody></table>
    <p>{synthetic?'合成演练，仅供本机验证。':'该裁决只覆盖所登记的样本、账号与观察窗。'}</p>
  </div>
}
