import { YuanInput } from './YuanInput'
import { parseYuan } from '../lib/money'
import { useState, type FormEvent } from 'react'
import { request } from '../lib/api'
import { localStamp } from './signalView'

type Source={
  key:string
  kind:string
  label:string
  ref:string
  flowId?:string
  runId?:string
  version?:string
  simulation?:boolean
  publication?:string
  sku?:string
  variant?:string
  work?:string
  campaign?:string
}
type Work={ id:string;signal:string;campaign:string;title:string;deadline:string;gap?:string;state:string }
type Options={
  account:string
  generation:number
  sources:Source[]
  works:Work[]
  products:{ sku:string;variant:string }[]
  existing:{ source:string;work:string;shot:string;stale:boolean }[]
}
const labels:Record<string,string>={ comment:'社区评论',assessment:'素材用途评价',review:'作品退改',workflow:'工作流退改' }
function local(value:string){
  const date=new Date(value)
  return new Date(date.getTime()-date.getTimezoneOffset()*60000).toISOString().slice(0,16)
}
type Props={ account:string;generation:number;feedback?:string;comment?:string;version?:string;label?:string;refresh?:()=>Promise<void> }
export default function CaptureFollowup({ account,generation,feedback,comment,version,label='从此评论提出补拍',refresh }:Props){
  const [data,setData]=useState<Options>()
  const [chosen,setChosen]=useState('')
  const [target,setTarget]=useState('')
  const [busy,setBusy]=useState(false)
  const [error,setError]=useState('')
  const [shot,setShot]=useState('')
  const path='/api/capture/followups'
  async function load(){
    setError('');setBusy(true)
    try{
      const result=await request<Options>(path)
      if(result.account!==account||result.generation!==generation)throw new Error('账号或绑定已变化，请重新打开原记录')
      setData(result)
    }catch(e){setData(undefined);setError(e instanceof Error?e.message:String(e))}
    finally{setBusy(false)}
  }
  const available=data?.sources.filter(s=>(!feedback||s.kind==='workflow'&&s.ref===feedback)&&(!comment||s.kind==='comment'&&s.ref===comment)&&(!version||s.version===version))||[]
  const source=available.find(s=>s.key===chosen) || (!chosen?available[0]:undefined)
  const choices=data?.works.filter(w=>!source?.campaign||w.campaign===source.campaign)||[]
  const work=choices.find(w=>w.id===target) || (!target?choices.find(w=>w.id===source?.work):undefined)
  const previous=data?.existing.filter(r=>r.source===source?.key)||[]
  async function submit(e:FormEvent<HTMLFormElement>){
    e.preventDefault()
    if(!source||!work||busy)return
    const form=e.currentTarget
    const fields=Object.fromEntries(new FormData(form)) as Record<string,string>
    setBusy(true);setError('')
    try{
      const [sku,variant]=JSON.parse(fields.product)
      const result=await request<{ shots:{ shotId:string }[] }>(path,{ method:'POST',headers:{ 'Content-Type':'application/json' },
        body:JSON.stringify({ accountId:account,generation,source:source.key,work:work.id,sku,variant,owner:fields.owner,
          reviewer:fields.reviewer,
          start:new Date(fields.start).toISOString(),deadline:new Date(fields.deadline).toISOString(),costCents:parseYuan(fields.cost,1e12),
          action:fields.action,spec:fields.spec }) })
      delete form.dataset.edited
      setShot(result.shots[0].shotId)
      await Promise.all([load(),refresh?.()])
    }catch(e){setError(e instanceof Error?e.message:String(e))}
    finally{setBusy(false)}
  }
  return <details className="capture-return" onToggle={(e)=>{if(e.target===e.currentTarget&&e.currentTarget.open)void load()}}>
    <summary>{label}</summary>
    <button className="sm-btn" disabled={busy} type="button" onClick={()=>void load()}>刷新来源与工作</button>
    {busy&&<p role="status">正在核对来源与关联任务…</p>}
    {error&&<p role="alert">{error}</p>}
    {shot&&<p role="status"><a href={'#/outputs?shot='+shot}>已登记补拍，打开镜头与回传</a></p>}
    {data&&<>
      {!version&&!comment&&!feedback&&data.existing.filter(r=>r.stale).map(r=>
        <p key={r.shot}><a href={'#/outputs?shot='+r.shot}>补拍来源已变化，请复核原镜头</a></p>)}
      {!available.length?<p>当前没有可用的原记录，请核对账号、评论状态或素材权限。</p>:
        <label>补拍依据<select value={source?.key||''} onChange={(e)=>{setChosen(e.target.value);setTarget('');setShot('')}}>
          {!source&&<option value="">原依据已变化，请重新选择</option>}
          {available.map(s=><option key={s.key} value={s.key}>{s.simulation?'演练 · ':''}{labels[s.kind]} · {s.label.slice(0,80)}</option>)}
        </select></label>}
      {source&&<>
        <p>{source.simulation&&'演练来源 · '}{source.label}</p>
        {source.flowId&&source.runId&&<a href={'#/flows/'+source.flowId+'/'+source.runId}>查看原工作流运行</a>}
        {source.publication&&<a href={'#/improvements/publication/'+source.publication}>原作品与评论</a>}
        {source.version&&<a href={'#/ideas/campaign/'+source.campaign+'/'+source.work+'/'+source.version}>原作品与审核</a>}
        {previous.map(r=><p key={r.shot}><a href={'#/outputs?shot='+r.shot}>已有补拍 · {choices.find(w=>w.id===r.work)?.title}</a></p>)}
        {!choices.length?<p>请先在活动中给此账号分配工作。</p>:<label>关联任务
          <select value={work?.id||''} onChange={(e)=>{setTarget(e.target.value);setShot('')}}>
            <option value="">选择本号工作</option>{choices.map((w,i)=><option key={w.id} value={w.id}>{i+1}. {w.title} · {w.gap||'未登记缺口'}</option>)}
          </select></label>}
        {work&&<>
          <p><a href={'#/ideas/signal/'+work.signal+'/'+work.id}>回到关联任务</a> · 截止 {localStamp(work.deadline)}
            {work.state==='waiting'&&work.gap?' · '+work.gap:' · 当前未等待补拍，验收后保留素材，不自动启动制作。'}</p>
          <p>镜头说明在拍摄工作区共享。请只填写拍摄要求，避免写入私人评论和身份资料。</p>
          <form className="sku-form" key={source.key+work.id} onSubmit={e=>void submit(e)}>
            <label>商品规格<select name="product" required defaultValue={source.sku?JSON.stringify([source.sku,source.variant]):''}>
              <option value="">选择已登记规格</option>{data.products.filter(p=>!source.sku||p.sku===source.sku&&p.variant===source.variant)
                .map(p=><option key={JSON.stringify(p)} value={JSON.stringify([p.sku,p.variant])}>{p.sku} · {p.variant}</option>)}
            </select></label>
            <label>补拍动作<input name="action" maxLength={500} required/></label>
            <label>验收标准<input name="spec" maxLength={500} required/></label>
            <label>负责人<input required name="owner"/></label><label>验收人<input required name="reviewer"/></label>
            <label>开始时间<input type="datetime-local" required name="start"/></label>
            <label>补拍截止<input type="datetime-local" required name="deadline" defaultValue={local(work.deadline)} max={local(work.deadline)}/></label>
            <label>预计成本（元）<YuanInput name="cost" maxFen={1e12} required/></label>
            <button className="sm-btn sm-btn--primary" disabled={busy}>建立补拍镜头</button>
          </form>
        </>}
      </>}
    </>}
  </details>
}
