import { rememberLead } from '../lib/leadReturn'
import { useState } from 'react'
import { useWorkspaceScope } from '../lib/workspaceScope'
import { sendSignal } from '../lib/api'

type Source = 'idea' | 'batch' | 'radar' | 'trend' | 'rss'
type Props = {
  followOriginal?:boolean
  source: Source
  objectId:string
  producer?:string
  snapshot?:string
  disabled?:boolean
  label?:string
  title?:string
}

export default function SourceReference({ followOriginal,source,objectId,producer='',snapshot,disabled,label='登记选题线索',title }:Props) {
  const scope=useWorkspaceScope()
  const [owner,generation]=scope.split('_')
  const [busy,setBusy]=useState(false)
  const [error,setError]=useState('')
  const [receipt,setReceipt]=useState<{ id:string;revision:number;duplicate:boolean }>()
  async function register() {
    setBusy(true); setError('')
    try {
      const result = await sendSignal<{ id:string; revision:number; duplicate:boolean }>('/references',{
        source,objectId,producer,snapshot,followOriginal,
        accountId:scope==='local'?'':owner,bindingGeneration:scope==='local'?0:Number(generation) })
      if (source === 'radar') rememberLead(scope, result.id, objectId)
      setReceipt(result)
    } catch(e) { setError(e instanceof Error?e.message:'未能查回登记结果，请重试原来源') }
    finally { setBusy(false) }
  }
  return <>
    <button type="button" className={producer?'trend-save':'btn btn-sm'} disabled={disabled || busy}
      title="登记选题线索" aria-label={title?'登记选题线索：'+title:undefined} onClick={()=>void register()}>
      {busy?'核对中…':error&&followOriginal?'重试沿原批次登记':label}</button>
    {error && <small role="alert">{error}</small>}
    {receipt && <a href={'#/ideas/signal/'+receipt.id}>{receipt.duplicate?'查回原线索':'查看线索归属'} · v{receipt.revision}</a>}
  </>
}
