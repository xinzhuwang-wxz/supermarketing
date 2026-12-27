import { useEffect, useState } from 'react'
import { request } from '../lib/api'
import { assetChoices } from '../lib/accountOverview'

import { PackageExamples, ExamplePreview, type Example } from './PackageExamples'

export type StyleReference = Example | {
  step: 'cover' | 'opening'
  assetId: string
  assetVersion: number
  start?: number | null
  end?: number | null
}

type Asset = { id:string; version:number; name:string; mime:string; use:string; revoked:number }
const labels = { cover: '封面配色', opening: '视频开场时长' }

export function StylePreview({ account, reference, name }: {
  account:string
  reference:StyleReference
  name?:string
}) {
  const [failed, setFailed] = useState(false)
  if (reference.step === 'example') return <ExamplePreview item={reference}/>
  const { step, assetId, assetVersion, start, end } = reference
  const params = new URLSearchParams({ step, assetId, assetVersion:String(assetVersion) })
  if (start != null && end != null) {
    params.set('start', String(start))
    params.set('end', String(end))
  }
  const base = window.location.pathname.replace(/\/index\.html$/, '').replace(/\/$/, '')
  const src = `${base}/api/operating-accounts/${account}/package/style-preview?${params}`
  const label = `${labels[step]}参考`
  return <figure style={{ margin:'8px 0' }}>
    <figcaption>{label}{name && ' · ' + name} · v{assetVersion}
      {step === 'opening' && ` · ${start}–${end} 秒`}
    </figcaption>
    {failed ? <p>预览不可用，请检查素材版本、授权或时码。</p> : step === 'cover' ?
      <img src={src} alt={label} loading="lazy" onError={()=>setFailed(true)}
        style={{ maxWidth:'100%', maxHeight:240 }} /> :
      <video src={src} controls playsInline preload="none" aria-label={label}
        onError={()=>setFailed(true)} style={{ maxWidth:'100%', maxHeight:240 }} />}
  </figure>
}

export default function PackageStyleReferences({ account, references, onChange }: {
  account:string
  references:StyleReference[]
  onChange:(refs:StyleReference[])=>void
}) {
  const [assets, setAssets] = useState<Asset[]>([])
  const [step, setStep] = useState<keyof typeof labels>('cover')
  const [assetId, setAssetId] = useState('')
  const [start, setStart] = useState('0')
  const [end, setEnd] = useState('')
  const [error, setError] = useState('')
  const [generation, setGeneration] = useState<number>()
  const [refresh, setRefresh] = useState(0)

  useEffect(()=>{
    let live = true
    request<{ assets:Asset[]; viewer:string; generation:number }>('/api/sku-library').then((data)=>{
      if (live) {
        if (data.viewer !== account) throw new Error('当前账号已切换，请重新打开账号包')
        setGeneration(data.generation)
        setAssets(data.assets.filter(asset=>!asset.revoked && asset.use==='production'))
        setError('')
      }
    }).catch((cause)=>{ if (live) setError(cause instanceof Error ? cause.message : '读取素材失败') })
    return ()=>{ live = false }
  },[account,refresh])

  const available = assets.filter(asset=>asset.mime.startsWith(step==='cover' ? 'image/' : 'video/'))
  const selected = available.find(asset=>asset.id===assetId)
  const duration = Number(end) - Number(start)
  const valid = step==='cover' || (start.trim() && end.trim() && Number(start)>=0 && duration>=0.25 && duration<=30)

  const examples = references.filter(ref=>ref.step==='example')
  return <>
    <fieldset>
      <legend>本号正反例</legend>
      <p>案例用于制作、审核和复盘。添加后保存账号包版本，启用后应用于新任务。</p>
      {examples.map((item,i)=><div key={JSON.stringify([item,i,refresh])}>
        <ExamplePreview item={item}/>
        <button type="button" className="sm-btn" onClick={()=>onChange(references.filter(ref=>ref!==item))}>移除案例</button>
      </div>)}
      {generation!=null && (examples.length>=32 ? <p>本版已添加 32 个案例。</p> :
        <PackageExamples key={refresh} assets={assets} account={account} generation={generation}
          add={item=>onChange([...references,item])}/>)}
      {generation==null && !error && <p role="status">正在读取素材库…</p>}
      <button type="button" className="sm-btn" onClick={()=>{
        setGeneration(undefined); setAssets([]); setAssetId(''); setError(''); setRefresh(value=>value+1)
      }}>刷新可选素材</button>
      {error && <p role="alert">{error}</p>}
    </fieldset>
    <fieldset>
      <legend>封面与开场参考</legend>
      <p>从素材库选取可用于制作的原件。首图提取参考图主色作为边框，组版用参考片段时长限制第一段实拍视频。</p>
      {references.filter(ref=>ref.step!=='example').map(ref=><div key={JSON.stringify(ref)}>
        <StylePreview account={account} reference={ref} name={assets.find(asset=>asset.id===ref.assetId)?.name}/>
        <button type="button" className="sm-btn" onClick={()=>onChange(references.filter(item=>item.step!==ref.step))}>
          移除{labels[ref.step]}参考
        </button>
      </div>)}
      <label>制作步骤 <select aria-label="制作步骤" value={step} onChange={(event)=>{
        setStep(event.target.value as keyof typeof labels); setAssetId('')
      }}>
        <option value="cover">封面配色</option>
        <option value="opening">视频开场时长</option>
      </select></label>{' '}
      <label>风格参考素材 <select value={assetId} onChange={event=>setAssetId(event.target.value)}>
        <option value="">选择素材库中的{step==='cover' ? '图片' : '视频'}</option>
        {assetChoices(available).map(asset => <option key={asset.id} value={asset.id}>{asset.label}</option>)}
      </select></label>{' '}
      {step==='opening' && <>
        <label>开始（秒） <input type="number" min="0" step="any" value={start} onChange={event=>setStart(event.target.value)}/></label>{' '}
        <label>结束（秒） <input type="number" min="0" step="any" value={end} onChange={event=>setEnd(event.target.value)}/></label>{' '}
      </>}
      <button type="button" className="sm-btn" disabled={!selected || !valid} onClick={()=>{
        if (!selected) return
        onChange([...references.filter(ref=>ref.step!==step), {
          step, assetId:selected.id, assetVersion:selected.version,
          start:step==='opening' ? Number(start) : null,
          end:step==='opening' ? Number(end) : null,
        }])
      }}>{references.some(ref=>ref.step===step) ? '替换此步骤参考' : '添加风格参考'}</button>
    </fieldset>
  </>
}
