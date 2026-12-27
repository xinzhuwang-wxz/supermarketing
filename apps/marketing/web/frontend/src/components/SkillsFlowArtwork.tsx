import { scalarText } from '../lib/inputText'
import { useEffect, useState } from 'react'
import { request } from '../lib/api'
import type { Fields } from '../lib/skillsFlow'

type Asset = { id:string; name:string; source:string; use:string; mime:string; version:number; digest:string; revoked:number }
type Props = { story:Fields; update:(next:Fields)=>void }

function AddImage({ add }:{ add:(next:Fields)=>void }) {
  const [assets,set]=useState<Asset[]>()
  const [error,fail]=useState('')
  const [id,select]=useState('')
  const [purpose,choose]=useState('evidence')
  const [caption,describe]=useState('')
  const [after,move]=useState(1)
  const asset=assets?.find(r=>r.id===id)
  useEffect(()=>{
    let current=true
    request<{ assets:Asset[] }>('/api/sku-library').then((data)=>{
      if(current) set(data.assets.filter(a=>a.use==='production' && !a.revoked && ['image/jpeg','image/png','image/webp'].includes(a.mime)))
    }).catch((e)=>{if(current) fail(e.message)})
    return ()=>{current=false}
  },[])
  if(error) return <p role="alert">{error}</p>
  if(!assets) return <p role="status">正在读取本账号制作素材…</p>
  if(!assets.length) return <p>请先在<a href="#/outputs">内容库</a>登记获准制作的原图和来源。也可以从这篇的原文数据制作图表。</p>
  return <section className="sf-fields">
    <label>选择正文图<select value={id} onChange={e=>select(e.target.value)}>
      <option value="">本账号获准制作的原图</option>
      {assets.map(a=><option key={a.id} value={a.id}>{a.name} · v{a.version}</option>)}
    </select></label>
    {asset && <>
      <img style={{ maxWidth:'100%' }} src={'/api/sku-library/assets/'+encodeURIComponent(asset.id)+'/original'} alt={asset.name}/>
      <small>图源 · {asset.source} · 内容库授权制作</small>
      <label>图片作用<select value={purpose} onChange={e=>choose(e.target.value)}>
        <option value="evidence">原始证据图 · 图源须匹配本篇原链</option>
        <option value="illustration">示意图 · 请在图注说明</option>
      </select></label>
      <label>图注<input value={caption} onChange={e=>describe(e.target.value)} maxLength={500}/></label>
      <label>放在第几段后<input type="number" min={1} value={after} onChange={e=>move(Number(e.target.value))}/></label>
      <button className="btn btn-sm" type="button" disabled={!caption.trim() || !Number.isInteger(after) || after<1}
        onClick={()=>add({ assetId:asset.id,assetDigest:asset.digest,assetVersion:asset.version,role:'body',purpose,caption,after })}>使用此图</button>
    </>}
  </section>
}

export function Artwork({ story,update }:Props) {
  const [open,toggle]=useState(false)
  const images:Fields[]=Array.isArray(story.images) ? story.images.filter(item=>item && typeof item==='object' && !Array.isArray(item)) : []
  const chart=story.chart as Fields|undefined
  return <>
    {chart && <label>图表放在第几段后<input type="number" min={1} value={Number(chart.after ?? 1)}
      onChange={e=>update({ ...story,chart:{ ...chart,after:Number(e.target.value) } })}/></label>}
    {images.map((image,i)=><div key={i} className="sf-row">
      <span>{image.role==='cover'?'封面':'第 '+(scalarText(image.after) || '?')+' 段后'} · {scalarText(image.caption) || '待补图注'}</span>
      <button className="btn btn-sm" type="button" onClick={()=>update({ ...story,images:images.filter((_,j)=>i!==j) })}>移除</button>
    </div>)}
    <button type="button" aria-expanded={open} className="btn btn-sm" onClick={()=>toggle(!open)}>{open?'取消选图':'从内容库补正文图'}</button>
    {open && <AddImage add={(image)=>{update({ ...story,images:[...images,image] });toggle(false)}}/>}
  </>
}

export function SummaryFields({ draft,update }:{ draft:Fields;update:(d:Fields)=>void }) {
  const visual=(draft.visual_review || {}) as Fields
  return <>
    <label>分享摘要<textarea rows={2} value={scalarText(draft.summary)} onChange={e=>update({ ...draft,summary:e.target.value })}/></label>
    <label>正文图类型<select value={scalarText(visual.kind)} onChange={e=>update({ ...draft,visual_review:{ ...visual,kind:e.target.value } })}>
      <option value="">请选择</option><option value="source">原始资料</option>
      <option value="chart">图表</option><option value="illustration">示意图</option>
    </select></label>
    <label>这张图帮读者看懂什么<textarea rows={2} value={scalarText(visual.reason)}
      onChange={e=>update({ ...draft,visual_review:{ ...visual,reason:e.target.value } })}/></label>
  </>
}

export function Suggestions({ draft }:{ draft:Fields }) {
  const plans:Fields[]=Array.isArray(draft.imagePlan)?draft.imagePlan.filter(p=>p && typeof p==='object'):[]
  return <>
    {!!scalarText(draft.summary) && <p>分享摘要 · {scalarText(draft.summary)}</p>}
    {!!plans.length && <details><summary>配图建议 · {plans.length} 条，另需核对实物</summary>
      {plans.map((plan,i)=><p key={i}>第 {scalarText(plan.after) || '?'} 段后 · {scalarText(plan.visual)}<br/>
        {scalarText(plan.caption)} · {typeof plan.source==='number'?'来源 '+(plan.source+1):'待核来源'}</p>)}
    </details>}
  </>
}
