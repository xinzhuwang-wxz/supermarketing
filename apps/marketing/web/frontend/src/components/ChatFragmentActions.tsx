import { useEffect, useRef, useState } from 'react'
import { request, onAccountBindingChange, onAccountSelectionChange } from '../lib/api'

// Chat history carries opaque locators only. Even on a retry the server resolves the original slot.
const reference = /【取材:([a-f0-9-]{36}):(\d{1,12}):([a-f0-9-]{36}):(\d{1,4})】/g
type Receipt = { manifestId:string; ready:boolean; inputs:{ kind:string; value:string }[] }

function FragmentAction({ url }: { url:string }) {
  const [state,setState] = useState('正在核对片段权限…')
  const [ready,setReady] = useState(false)
  const [receipt,setReceipt] = useState<Receipt>()
  const [busy,setBusy] = useState(false)
  const pending = useRef<AbortController | null>(null)
  const [path,generation] = url.split('?bindingGeneration=')
  useEffect(() => {
    function check() {
      pending.current?.abort()
      setReceipt(undefined)
      setReady(false)
      setBusy(false)
      setState('正在核对片段权限…')
      if(document.hidden)return
      const controller = new AbortController()
      pending.current = controller
      const { signal } = controller
      request<{ version:number;branch:string }>(url,{ signal }).then((row) => {
        if(signal.aborted)return
        setState(row.branch+' · 片段 v'+row.version)
        setReady(true)
      }).catch((error) => { if(!signal.aborted)setState('暂停取用 · '+String(error.message)) })
    }
    const storage = (e:StorageEvent) => { if(e.key==='sm_material_rights_change')check() }
    const unbind = onAccountBindingChange(check)
    const unselect = onAccountSelectionChange(check)
    document.addEventListener('visibilitychange',check)
    window.addEventListener('focus',check)
    window.addEventListener('storage',storage)
    check()
    return () => {
      pending.current?.abort()
      document.removeEventListener('visibilitychange',check)
      window.removeEventListener('focus',check)
      window.removeEventListener('storage',storage)
      unbind()
      unselect()
    }
  },[url])
  async function select() {
    const signal = pending.current?.signal
    setBusy(true)
    try {
      const row = await request<Receipt>(path,{ signal, method:'POST', headers:{ 'Content-Type':'application/json' },
        body:JSON.stringify({ bindingGeneration:Number(generation) }) })
      if(!signal?.aborted)setReceipt(row)
    } catch(error) {
      if(!signal?.aborted){
        setReady(false)
        setState('暂停取用 · '+(error instanceof Error?error.message:'暂时无法核对原清单'))
      }
    } finally {
      if(!signal?.aborted)setBusy(false)
    }
  }
  return <div className="chat-discussion-actions" style={{ overflowWrap:'anywhere' }}>
    <span role="status">{state}</span>
    {ready&&!receipt&&<button type="button" className="sm-btn" disabled={busy} onClick={select}>
      {busy?'正在复核…':'复核并单独选材'}</button>}
    {receipt&&<details open><summary>{receipt.ready?'已生成选材清单':'清单待复核'}</summary>
      {receipt.ready&&<p>{receipt.inputs.find(row=>row.kind==='fragment')?.value}</p>}
      <p>原工作与分支不变。片段仅在本机显示，未写入对话。</p></details>}
  </div>
}

export default function ChatFragmentActions({ text }: { text:string }) {
  const urls = new Set<string>()
  for(const [,account,generation,manifest,index] of text.matchAll(reference)){
    urls.add('/api/operating-accounts/'+account+'/node-context/'+manifest+'/fragments/'+index+'?bindingGeneration='+generation)
    if(urls.size===16)break
  }
  return Array.from(urls,url=><FragmentAction key={url} url={url}/>)
}
