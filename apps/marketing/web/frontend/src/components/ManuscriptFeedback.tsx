import { useEffect, useRef, useState } from 'react'
import './ManuscriptFeedback.css'
import { request } from '../lib/api'
import { calendarManuscriptHref } from '../lib/calendarNavigation'

type Entry = {
  manuscriptId:string
  manuscriptVariantId:string
  manuscriptRevision:number
  reviewedRevision:number|null
  actualTitle:string
  workLink:string
  manualPublishedOn:string
  fingerprint:string
  reason:string
  publicationId?:string
}
type View = { entries:Entry[]; manualBlock:string; accountName:string; subject:string }
type Props = { account:string; generation:number; variant?:string; revision?:number }

export default function ManuscriptFeedback({ account,generation,variant,revision }:Props) {
  const [view,setView] = useState<View>()
  const [busy,setBusy] = useState(false)
  const [error,setError] = useState('')
  const [index,setIndex] = useState(0)
  const [source,setSource] = useState('')
  const row=view?.entries[index]
  const panel=useRef<HTMLElement>(null)
  useEffect(()=>{
    if(view||error)panel.current?.scrollIntoView({ block:'nearest' })
  },[view,error])
  async function load() {
    if(busy)return
    setError('');setBusy(true);setSource('');setIndex(0);setView(undefined)
    try {
      const data=await request<View>('/api/manuscripts/calendar-feedback?accountId='+account+'&generation='+generation)
      const entries=data.entries.filter(r=>!variant||r.manuscriptVariantId===variant&&r.manuscriptRevision===revision)
      setView({ ...data,entries })
    } catch(e) { setError(e instanceof Error?e.message:'无法读取日历登记') }
    finally { setBusy(false) }
  }
  async function confirm(evidence:string) {
    if(busy||!row||!source)return
    setError('');setBusy(true)
    try {
      const result=await request<{ publicationId:string }>('/api/manuscripts/'+row.manuscriptId+'/variants/'+row.manuscriptVariantId+'/calendar-feedback',{
        method:'POST',headers:{ 'Content-Type':'application/json' },
        body:JSON.stringify({ accountId:account,bindingGeneration:generation,revision:row.manuscriptRevision,
          fingerprint:row.fingerprint,source,evidence,confirmed:true }),
      })
      window.dispatchEvent(new CustomEvent('sm:feedback-change',{ detail:{ owner:account } }))
      try { localStorage.setItem('sm:feedback-change',account+':'+crypto.randomUUID()) } catch { /* Same-tab listeners still refresh. */ }
      window.location.hash='#/improvements/publication/'+result.publicationId
    } catch(e) { setError(e instanceof Error?e.message:'请重新读取登记，查回原记录') }
    finally { setBusy(false) }
  }
  return <section className="ms-feedback" ref={panel} aria-label="登记作品复盘">
    <header>
      {view&&<h3>作品复盘</h3>}
      <button className={'sm-btn'+(view?' sm-btn--ghost':'')} type="button" disabled={busy} onClick={load}>
        {busy?'正在核对…':view?'重新读取日历登记':variant?'登记或查看复盘记录':'从日历登记作品记录'}
      </button>
    </header>
    {error&&<p role="alert">{error}</p>}
    {view&&!row&&<p>当前账号与版本下没有日历人工登记。请在<a href="#/calendar">日历</a>核对已发状态、稿件和账号。渠道回执请关联原操作。</p>}
    {view&&row&&<>
      {view.entries.length>1&&<label>日历稿件 <select className="sm-field" disabled={busy} value={index}
        onChange={(e)=>{setIndex(Number(e.target.value));setSource('');setError('')}}>
        {view.entries.map((r,i)=><option value={i} key={r.manuscriptVariantId}>
          {r.actualTitle} · {r.manualPublishedOn} · 第 {r.manuscriptRevision} 版{r.publicationId?' · 已登记':''}
        </option>)}
      </select></label>}
      {!variant&&<p>{view.accountName} · {row.manualPublishedOn} ·{' '}
        <a href={'#/manuscripts/'+row.manuscriptId+'/'+row.manuscriptVariantId}>{row.actualTitle}</a>
      </p>}
      <p>{row.reviewedRevision?'审核稿第 '+row.reviewedRevision+' 版 · ':''}日历登记第 {row.manuscriptRevision} 版</p>
      {!variant&&row.workLink&&<details><summary>核对登记链接</summary><p>{row.workLink}</p></details>}
      {row.publicationId?<a href={'#/improvements/publication/'+row.publicationId}>查看复盘、补记时间与指标</a>:
        row.reason?<p>{row.reason}。{!variant&&<a href={calendarManuscriptHref(row.manuscriptId,row.manuscriptVariantId)}>核对日历登记</a>}</p>:
          <form key={row.fingerprint} onSubmit={(e)=>{e.preventDefault();void confirm(String(new FormData(e.currentTarget).get('evidence')??'').trim())}}>
            {view.manualBlock&&<p>{view.manualBlock}，仅可演练。请在<a href="#/accounts">账号中心</a>核对授权。换绑后须另存新稿并重新审核。</p>}
            <label>登记类型 <select required className="sm-field" disabled={busy} value={source} onChange={e=>setSource(e.target.value)}>
              <option value="">请选择</option>
              <option value="simulation">本地演练 · 不计入实际表现</option>
              {!view.manualBlock&&<option value="manual">人工声明发表 · {view.subject} · 平台未核验</option>}
            </select></label>
            <label>核对依据 <input required className="sm-field" disabled={busy} name="evidence"
              placeholder="如交接清单与平台记录" maxLength={2000} pattern=".*\S.*"/></label>
            <p>请确认链接对应审核稿，标题、正文和素材一致。登记后类型固定，不会访问平台或发布。</p>
            <button className="sm-btn sm-btn--primary" disabled={busy||!source}>
              {source==='simulation'?'确认登记演练记录':source?'确认登记作品记录':'请选择登记类型'}</button>
          </form>}
    </>}
  </section>
}
