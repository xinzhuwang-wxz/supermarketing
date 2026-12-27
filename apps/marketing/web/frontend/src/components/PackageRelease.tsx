import { formatFen } from '../lib/money'
import { useEffect, useState } from 'react'
import { formText } from '../lib/inputText'
import { ApiError, request } from '../lib/api'

type Change = { field:string; baselineValue:string; candidateValue:string }
type Release = {
  evidenceIssue?:string
  releaseId:string
  decisionId:string
  state:string
  target:Change
  stopCondition:string
  baselineVersion:number
  candidateVersion:number|null
  budgetFen:number
  reservedFen:number
  budgetReached:boolean
  events:{ action:string; actor:string; evidence:string; revision:number }[]
}
type Catalog = { revision:number; active:number; fields:Record<string,string>; releases:Release[] }
const labels:Record<string,string> = { active:'试用中', paused:'已暂停新采用', rolled_back:'已回退', authority_required:'待有权主体确认' }
const actions:Record<string,string> = { approve:'批准试用', pause:'暂停试用', rollback:'回退试用' }

type Props = {
  blocked?:string
  account:string
  experimentId:string
  decisionId:string
  target:Change
}
export default function PackageRelease(props: Props) {
  return <ReleaseEditor key={JSON.stringify([props.account, props.experimentId, props.decisionId])} {...props} />
}
function ReleaseEditor({ account, experimentId, decisionId, target,blocked }: Props) {
  const [catalog,setCatalog] = useState<Catalog|null>(null)
  const [note,setNote] = useState('')
  const [busy,setBusy] = useState(false)
  const [refresh,setRefresh] = useState(0)
  const base = '/api/operating-accounts/'+account+'/package/releases'
  useEffect(()=>{
    let live = true
    request<Catalog>(base).then((value)=>{if(live)setCatalog(value)})
      .catch((error)=>{if(live){setCatalog(null);setNote(error instanceof Error ? error.message : String(error))}})
    return ()=>{live=false}
  },[base,refresh])

  const release = catalog?.releases.find(value=>value.decisionId===decisionId)
  const reviewable = release?.state==='active'||release?.state==='paused'
  async function decide(form:FormData, action:string) {
    if(!catalog || busy)return
    setBusy(true);setNote('')
    let accepted: Release | undefined
    try {
      const result = await request<{ release:Release }>(base,{
        method:'POST',headers:{ 'Content-Type':'application/json' },
        body:JSON.stringify({ commandId:crypto.randomUUID(), action, revision:catalog.revision,
          experimentId, releaseId:release?.releaseId, actor:formText(form, 'actor'),
          evidence:formText(form, 'evidence') }),
      })
      if (result.release.decisionId !== decisionId || (release && result.release.releaseId !== release.releaseId)) {
        setCatalog(null)
        setNote('返回的结果与试用决定不一致，请重新读取试用状态。')
        return
      }
      accepted = result.release
      const current = await request<Catalog>(base)
      const receipt = current.releases.find(row => row.releaseId === result.release.releaseId && row.decisionId === decisionId)
      if (!receipt) throw Error('未查到原试用记录')
      setCatalog(current)
      setNote(labels[receipt.state])
    } catch(error) {
      if(accepted){
        setCatalog(null)
        setNote((labels[accepted.state] || '试用决定已保存')+'。暂时无法读回，请重新读取试用状态。')
      } else if(error instanceof ApiError&&error.status===409){
        try { setCatalog(await request<Catalog>(base)) }
        catch(readError) { setCatalog(null);setNote(String(readError));return }
        setNote('未提交决定。已刷新生效版与字段差异，请复核。')
      } else setNote(error instanceof Error?error.message:String(error))
    } finally { setBusy(false) }
  }
  return <section aria-label="账号限域试用">
    {catalog&&<>
      <p>当前账号包 v{catalog.active} · 当前设置 {catalog.fields[target.field]||'—'}</p>
      <p>原值 {target.baselineValue} · 候选值 {target.candidateValue}</p>
      {release&&<>
        {(blocked||release.evidenceIssue)&&reviewable&&<p role="alert">试用输入已停止取用 · {blocked||release.evidenceIssue}。请复核后人工回退。</p>}
        <p>{release.state==='active'&&(blocked||release.evidenceIssue) ? '待回退到原版本'
          : release.state==='active'&&release.budgetReached?'预算已用尽 · 暂停新采用':labels[release.state]}
          · v{release.baselineVersion} → {release.candidateVersion===null?'待确认':`v${release.candidateVersion}`}</p>
        <p>预算预留 {formatFen(release.reservedFen)} / {formatFen(release.budgetFen)}</p>
        <details><summary>试用记录</summary>
          <p>试用编号 {release.releaseId} · 账号包修订 {catalog.revision}</p>
          <ul>{release.events.map(event=><li key={event.revision}>{actions[event.action]} · {event.actor} {event.evidence}</li>)}</ul>
        </details>
        <p>停止条件 {release.stopCondition}</p>
      </>}
      {((!release&&!blocked)||reviewable)&&<form onSubmit={(event)=>{
        event.preventDefault()
        const submitter = (event.nativeEvent as SubmitEvent).submitter
        if(submitter instanceof HTMLButtonElement)void decide(new FormData(event.currentTarget),submitter.value)
      }}>
        <label>试用操作人 <input name="actor" maxLength={120} required/></label>
        <label>确认依据 <textarea name="evidence" maxLength={4000} required={!!release}/></label>
        {!release&&<button className="sm-btn" value="approve" disabled={busy}>批准当前账号试用</button>}
        {release?.state==='active'&&<button className="sm-btn" value="pause" disabled={busy}>暂停新采用</button>}
        {reviewable&&<button className="sm-btn" value="rollback" disabled={busy}>回退至原版本</button>}
      </form>}
    </>}
    {!catalog&&<button className="sm-btn" type="button" disabled={busy} onClick={()=>{
      setNote('');setRefresh(value=>value+1)
    }}>重新读取试用状态</button>}
    {note&&<p role="status">{note}</p>}
  </section>
}
