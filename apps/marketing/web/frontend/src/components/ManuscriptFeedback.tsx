import { useState } from 'react'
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
    } catch(e) { setError(e instanceof Error?e.message:'请重新读取登记，查回原快照') }
    finally { setBusy(false) }
  }
  return <section style={{ overflowWrap:'anywhere' }}>
    <button className="sm-btn" type="button" disabled={busy} onClick={load}>
      {busy?'正在核对…':view?'重新读取日历登记':variant?'登记或查看复盘快照':'从日历登记作品快照'}
    </button>
    {error&&<p role="alert">{error}</p>}
    {view&&!row&&<p>当前账号与版本下没有日历人工登记。请在<a href="#/calendar">日历</a>核对已发状态、稿件和账号。渠道回执请关联原操作。</p>}
    {view&&row&&<>
      {view.entries.length>1&&<label>日历稿件 <select className="sm-field" disabled={busy} value={index}
        onChange={(e)=>{setIndex(Number(e.target.value));setSource('');setError('')}}>
        {view.entries.map((r,i)=><option value={i} key={r.manuscriptVariantId}>
          {r.actualTitle} · {r.manualPublishedOn} · v{r.manuscriptRevision}{r.publicationId?' · 已登记':''}
        </option>)}
      </select></label>}
      <p>{view.accountName} · 第 {generation} 代 · {row.manualPublishedOn} · <a href={'#/manuscripts/'+row.manuscriptId+'/'+row.manuscriptVariantId}>{row.actualTitle}</a>
        {row.reviewedRevision?' · 审核 v'+row.reviewedRevision:''} · 日历 v{row.manuscriptRevision}</p>
      <p>{row.workLink}</p>
      {row.publicationId?<a href={'#/improvements/publication/'+row.publicationId}>查看复盘、补记时间与指标</a>:
        row.reason?<p>{row.reason}。{!variant&&<a href={calendarManuscriptHref(row.manuscriptId,row.manuscriptVariantId)}>核对日历登记</a>}</p>:
          <form key={row.fingerprint} onSubmit={(e)=>{e.preventDefault();void confirm(String(new FormData(e.currentTarget).get('evidence')??'').trim())}}>
            {view.manualBlock&&<p>仅可演练。{view.manualBlock}。请在<a href="#/accounts">账号中心</a>核对身份授权。改绑后须另存新稿并重新审核。</p>}
            <label>登记类型 <select required className="sm-field" disabled={busy} value={source} onChange={e=>setSource(e.target.value)}>
              <option value="">请选择</option>
              <option value="simulation">本地演练 · 不计入实际表现</option>
              {!view.manualBlock&&<option value="manual">人工声明发表 · {view.subject} · 平台未核验</option>}
            </select></label>
            <label>核对依据 <input required className="sm-field" disabled={busy} name="evidence" maxLength={2000} pattern=".*\S.*"/></label>
            <p>确认该链接对应上述版本，标题、正文及素材与审核稿一致。登记后可补记时间和指标，类型不可切换。不会发稿或访问平台。</p>
            <button className="sm-btn sm-btn--primary" disabled={busy||!source}>{source==='simulation'?'确认登记演练快照':'确认登记作品快照'}</button>
          </form>}
    </>}
  </section>
}
