import { useState } from 'react'
import { useWorkspaceScope } from '../lib/workspaceScope'
import { sendSignal } from '../lib/api'

type Source = 'idea' | 'batch' | 'radar' | 'trend' | 'rss'
type Props = {
  source: Source
  objectId:string
  producer?:string
  snapshot?:string
  disabled?:boolean
  label?:string
  title?:string
}

export default function SourceReference({source,objectId,producer='',snapshot,disabled,label='登记经营信号',title}:Props) {
  const scope=useWorkspaceScope()
  const [owner,generation]=scope.split('_')
  const [busy,setBusy]=useState(false)
  const [error,setError]=useState('')
  const [receipt,setReceipt]=useState<{id:string;revision:number;duplicate:boolean}>()
  async function register() {
    setBusy(true); setError('')
    try {
      setReceipt(await sendSignal('/references',{source,objectId,producer,snapshot,
        accountId:scope==='local'?'':owner,bindingGeneration:scope==='local'?0:Number(generation)}))
    } catch(e) { setError(e instanceof Error?e.message:'未能查回登记结果，请重试原来源') }
    finally { setBusy(false) }
  }
  return <>
    <button type="button" className={producer?'trend-save':'btn btn-sm'} disabled={disabled || busy}
      title="登记经营信号" aria-label={title?'登记经营信号：'+title:undefined} onClick={()=>void register()}>
      {busy?'核对中…':label}</button>
    {error && <small role="alert">{error}</small>}
    {receipt && <a href={'#/ideas/signal/'+receipt.id}>{receipt.duplicate?'查回原信号':'查看信号归属'} · v{receipt.revision}</a>}
  </>
}
