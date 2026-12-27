import { formatFen } from '../lib/money'
import { useRef, useState } from 'react'
import { request } from '../lib/api'
import { when, type Research, type ResearchSource, type View } from '../lib/improvementLab'
import { stepLabels } from '../lib/improvementLabRuns'
import { originLabels } from './insightMetrics'

type Target = { id:string;name:string;version:number }
type Preview = { source:ResearchSource;flows:Target[] }
type Props = {
  account:string
  generation:number
  publicationId:string
  reportId:string
  inputs:{ observationId:string;eventId:string;source:string }[]
  openStudy:(id:string,version:number)=>void
}

function Source({ source:s }:{ source:ResearchSource }) {
  const origin=s.origin
  return <div className="il-stack">
    <p>{s.basis==='simulation'?'演练':'作品观察'} · {s.actualTitle} · 报告 v{s.reportVersion}</p>
    <p>{s.name} {s.unit==='分'?formatFen(s.value):s.value+(s.denominatorValue!=null?' / '+s.denominatorValue+' 曝光':s.unit)}
      {' · '}{when(s.windowStart)} 至 {when(s.windowEnd)}</p>
    <p>{s.source==='platform'?'平台本人采集':originLabels[s.source]??s.source} · {s.evidence} · {when(s.observedAt)} 观察</p>
    <p>观察记录 · 第 {s.revision} 版{s.supersedes&&' · 已更正'}</p>
    {s.manuscriptId&&<p><a href={'#/manuscripts/'+s.manuscriptId+'/'+s.manuscriptVariantId}>定位原平台稿</a> · 登记 v{s.manuscriptRevision} · 审核 v{s.reviewedRevision}</p>}
    {origin?<p><a href={'#/flows/'+origin.flowId+'/'+origin.runId}>查看原运行 · 工作流 v{origin.version}</a> · {origin.method?stepLabels[origin.method]??origin.method:'原方法'}
      {origin.trialId&&<> · <a href={'#/improvements/'+origin.flowId+'/'+origin.version+'/'+origin.trialId}>原试验</a></>}</p>
      :<p>未核实创建本稿的工作流运行。可独立研究此问题，保留作品来源。</p>}
    <details><summary>作品链接与凭据</summary>
      <p>{originLabels[s.publicationSource]??s.publicationSource} · {s.workLink}</p>
      {s.versionId&&<p>工作 {s.workId} · 作品版本 {s.versionId}</p>}
      {s.operationId&&<p>发布编号 {s.operationId}</p>}
      <p>观察 {s.observationId} · 事件 {s.eventId}{s.supersedes&&' · 更正 '+s.supersedes}</p>
      {origin&&<p>工作流摘要 {origin.flowDigest}{origin.methodDigest&&' · 试验摘要 '+origin.methodDigest}</p>}
      <a href={'/api/feedback/reports/'+s.reportId+'/reproduce'} target="_blank" rel="noreferrer">用原始数据复算报告</a>
    </details>
  </div>
}

export function ResearchRecord({ item }:{ item:Research }) {
  return <details>
    <summary>{item.synthetic?'演练 · ':''}{item.mode==='linked'?'原运行返工研究':'独立研究'} · {item.source.actualTitle} · {item.source.name} v{item.source.reportVersion}</summary>
    <p>{item.author} · {when(item.at)} · {item.note}</p>
    <p>假设 · {item.hypothesis}</p>
    <Source source={item.source}/>
    <a href={'#/improvements/publication/'+item.source.publicationId}>返回原作品复盘</a>
  </details>
}

export default function PublicationResearch({ account,generation,publicationId,reportId,inputs,openStudy }:Props) {
  const [preview,setPreview]=useState<Preview>()
  const [id,setId]=useState('')
  const [observationId,setObservationId]=useState(inputs[0].observationId)
  const [notice,setNotice]=useState('')
  const [busy,setBusy]=useState(false)
  const [saved,setSaved]=useState<Research>()
  const pending=useRef({ key:'',requestId:'' })
  const target=preview?.flows.find(f=>f.id===id)
  const origin=preview?.source.origin
  const linked=!!target&&target.id===origin?.flowId&&target.version===origin.version
  const ref={ publicationId,reportId,observationId }
  async function check(){
    setBusy(true);setNotice('')
    try{
      const query=new URLSearchParams({ ...ref,accountId:account,bindingGeneration:String(generation) })
      const result=await request<Preview>('/api/rsi/work-source?'+query)
      setPreview(result)
      const original=result.source.origin
      setId(result.flows.find(f=>f.id===original?.flowId&&f.version===original.version)?.id??'')
    }catch(e){setNotice((e as Error).message)}finally{setBusy(false)}
  }
  async function save(form:FormData){
    if(!target||!preview)return
    const body={ ...ref,action:'research',bindingGeneration:generation,version:target.version,
      sourceDigest:preview.source.digest,mode:linked?'linked':'study',
      author:form.get('author'),note:form.get('note'),hypothesis:form.get('hypothesis') }
    const key=JSON.stringify([id,body])
    if(pending.current.key!==key)pending.current={ key,requestId:crypto.randomUUID() }
    setBusy(true);setNotice('')
    try{
      const result=await request<View>('/api/rsi?'+new URLSearchParams({ accountId:account,flowId:id }),{
        method:'POST',headers:{ 'Content-Type':'application/json' },body:JSON.stringify({ ...body,requestId:pending.current.requestId }),
      })
      const candidate=result.research?.find(r=>r.source.digest===preview.source.digest)
      if(!candidate||result.accountId!==account||result.bindingGeneration!==generation||result.version!==target.version||result.flowId!==id)
        throw Error('请回原流程核对研究记录')
      setSaved(candidate)
    }catch(e){setNotice((e as Error).message)}finally{setBusy(false)}
  }
  return <details className="fw-stack"><summary>从作品观察提出工作流改进</summary>
    <fieldset disabled={busy} className="fw-stack">
      {!preview&&<>
        {inputs.length>1&&<label>选择作品观察<select className="sm-field" value={observationId} onChange={e=>setObservationId(e.target.value)}>
          {inputs.map((i,index)=><option key={i.observationId} value={i.observationId}>
            第 {index+1} 条 · {originLabels[i.source]??'作品观察'}
          </option>)}
        </select></label>}
        <button className="sm-btn" type="button" onClick={()=>void check()}>核对作品、窗口与原运行</button>
      </>}
      {preview&&!saved&&<>
        <Source source={preview.source}/>
        {(preview.source.basis==='simulation'||origin?.synthetic)&&<p>演练来源仅可用于合成试验。</p>}
        <p>研究只提出问题，不计入运行采纳、费用或经营效果。冻结后仍需独立盲评和试用授权。</p>
        {!preview.flows.length?<a href="#/flows">启用包含整理文案或采编写稿的工作流</a>:
          <form className="fw-stack" onSubmit={(event)=>{event.preventDefault();void save(new FormData(event.currentTarget))}}>
            <label>研究所用工作流<select className="sm-field" value={id} onChange={e=>setId(e.target.value)} required>
              <option value="">选择本号已启用版本</option>
              {preview.flows.map(f=><option key={f.id} value={f.id}>{f.name} · v{f.version}</option>)}
            </select></label>
            {target&&<p>{linked?'已核实原运行及工作流版本。':'将在所选版本另建研究，不关联为本稿的原运行。'}</p>}
            <label>研究提议人<input required name="author" className="sm-field" maxLength={120}/></label>
            <label>返工问题与反例<textarea required name="note" className="sm-field" maxLength={2000}/></label>
            <label>拟验证的改进假设<textarea required name="hypothesis" className="sm-field" maxLength={2000}/></label>
            <button className="sm-btn sm-btn--primary" disabled={!target}>{linked?'登记原运行返工研究':'登记独立研究候选'}</button>
          </form>}
      </>}
      {saved&&target&&<>
        <p role="status">已登记研究，尚未冻结试验。</p>
        <ResearchRecord item={saved}/>
        <button className="sm-btn" type="button" onClick={()=>openStudy(target.id,target.version)}>进入本版试验与盲评</button>
      </>}
      {busy&&<p role="status">正在核对…</p>}
      {notice&&<p role="alert">{notice}</p>}
    </fieldset>
  </details>
}
