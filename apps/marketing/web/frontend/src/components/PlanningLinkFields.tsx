import { useEffect,useState } from 'react'
import { request,type PlanningLinks } from '../lib/api'
import { accountCaption,type PlanningAccount } from './planningAccount'
import './PlanningLinkFields.css'

interface Props {
  value: PlanningLinks
  account?: PlanningAccount
  onChange: (patch: PlanningLinks) => void
  readOnly?: boolean
  accountReadOnly?: boolean
}
type Directory={
  campaigns:{
    id:string
    title:string
    editable:boolean
  }[]
  works:{
    id:string
    title:string
    campaign:string
    account:string|null
  }[]
}

export default function PlanningLinkFields({ value, account, onChange, readOnly, accountReadOnly }: Props) {
  const [editing,setEditing]=useState(Boolean(value.campaignId||value.workId))
  const [manual,setManual]=useState(false)
  const [reload,setReload]=useState(0)
  const key=JSON.stringify([account?.accountId,account?.bindingGeneration,reload])
  const [result,resolve]=useState<{ key:string;directory?:Directory;error?:string }>()
  const directory=result?.key===key ? result.directory : undefined
  const error=result?.key===key ? result.error : undefined
  useEffect(()=>{
    if(!editing||manual)return
    const controller=new AbortController()
    const { signal }=controller
    request<Directory>('/api/marketing-signals',{ signal }).then((data)=>{
      if(!signal.aborted)resolve({ key,directory:data })
    }).catch(()=>{if(!signal.aborted)resolve({ key,error:'暂时无法查找活动，可直接填写编号。' })})
    return ()=>controller.abort()
  },[editing,manual,key])
  const choices=directory?.works.filter(w=>(!w.account||w.account===value.accountId)&&(!value.campaignId||
    w.campaign===value.campaignId))||[]
  const known=directory?.campaigns.some(c=>c.id===value.campaignId)
  const identified=choices.some(w=>w.id===value.workId)
  return <section className="planning-fields">
    <label className="field-label">经营账号
      <select className="field sm-field" value={value.accountId || ''} disabled={readOnly || accountReadOnly || !account}
        onChange={e => onChange({ accountId: e.target.value })}>
        <option value="">公共工作区 · 未分配账号</option>
        {value.accountId && account?.accountId !== value.accountId &&
          <option value={value.accountId}>{accountReadOnly&&!account?'当前经营账号':'原账号，待核对'}</option>}
        {account && <option value={account.accountId}>{accountCaption(account)}</option>}
      </select>
    </label>
    {!value.accountId && <p className="planning-visibility">未分配的内容在本工作区各账号下可见。</p>}
    {(!readOnly||value.campaignId||value.workId)&&<button type="button" className="sm-btn sm-btn--ghost" aria-expanded={editing}
      onClick={()=>{
        if(!editing && !manual)setReload(n=>n+1)
        setEditing(!editing)
      }}>{editing?'收起关联':value.campaignId||value.workId?'查看关联':'关联活动或作品（选填）'}</button>}
    {editing&&<>
      {error&&<p role="alert">{error}<button className="sm-btn" type="button" onClick={()=>setReload(n=>n+1)}>重试</button></p>}
      {!manual&&!directory&&!error&&<p role="status">正在查找活动…</p>}
      {(!directory&&!error&&!manual)?null:!manual && directory && !directory.campaigns.length ? <p>还没有可选活动，可先保存选题。</p>
        : !manual && directory ? <div className="planning-picker">
          <label className="field-label">活动
            <select className="sm-field" disabled={readOnly} value={value.campaignId||''} onChange={(e)=>{
              const campaignId=e.target.value
              if(value.workId&&campaignId!==value.campaignId&&!window.confirm('切换活动会解除当前作品关联，继续吗？'))return
              onChange({ campaignId,workId:'' })
            }}>
              <option value="">未关联</option>
              {value.campaignId&&!known&&<option value={value.campaignId}>原活动 · 待核对</option>}
              {directory.campaigns.map(c=><option value={c.id} key={c.id}>{c.title}</option>)}
            </select>
          </label>
          <label className="field-label">关联作品
            <select className="sm-field" disabled={readOnly||!choices.length&&!value.workId} value={value.workId||''} onChange={(e)=>{
              const work=choices.find(w=>w.id===e.target.value)
              onChange({ workId:e.target.value,campaignId:work?.campaign||value.campaignId||'' })
            }}>
              <option value="">{choices.length?'未关联':'暂无可关联作品'}</option>
              {value.workId&&!identified&&<option value={value.workId}>原作品 · 待核对</option>}
              {choices.map(w=><option value={w.id} key={w.id}>{w.title}</option>)}
            </select>
          </label>
        </div>:<div className="planning-picker">
          <label className="field-label">活动编号
            <input className="field sm-field" value={value.campaignId || ''} maxLength={128} readOnly={readOnly}
              onChange={e => onChange({ campaignId: e.target.value })} />
          </label>
          <label className="field-label">作品编号
            <input className="field sm-field" value={value.workId || ''} maxLength={128} readOnly={readOnly}
              onChange={e => onChange({ workId: e.target.value })} />
          </label>
        </div>}
      <button className="sm-btn sm-btn--ghost" type="button" onClick={()=>{
        if(manual)setReload(n=>n+1)
        setManual(!manual)
      }}>{manual?'按名称选择':'按编号查看或填写'}</button>
    </>}
  </section>
}
