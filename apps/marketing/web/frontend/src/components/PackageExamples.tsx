import { useEffect, useRef, useState, type PointerEvent } from 'react'
import { request } from '../lib/api'
import { assetChoices } from '../lib/accountOverview'
import './PackageExamples.css'

type Source = { accountId:string; bindingGeneration:number; assetId:string; assetVersion:number; accessVersion?:string }
type Details = { kind:'image'|'text'|'audio'|'video'; accessVersion:string; name:string; duration?:number; paragraphs?:string[] }
export type Example = Source & {
  step:'example'
  kind:Details['kind']
  polarity:'positive'|'negative'
  purpose:string
  reason:string
  region?:number[] | null
  paragraph?:number | null
  seconds?:number[] | null
}
type Asset = { id:string; version:number; name:string; mime:string; sku?:string; variant?:string }

const kindLabel = { image: '图片', video: '视频', audio: '音频', text: '文本' }

const base = window.location.pathname.replace(/\/index\.html$/, '').replace(/\/$/, '')

function sourceUrl(pin:Source) {
  const params = new URLSearchParams({
    assetId:pin.assetId, assetVersion:String(pin.assetVersion), bindingGeneration:String(pin.bindingGeneration),
  })
  if (pin.accessVersion) params.set('accessVersion', pin.accessVersion)
  return '/api/operating-accounts/'+pin.accountId+'/package/example-source?'+params
}

function useSource(pin:Source) {
  const url = sourceUrl(pin)
  const [details, setDetails] = useState<Details>()
  const [error, setError] = useState('')
  useEffect(()=>{
    let live = true
    request<Details>(url).then((result)=>{ if (live) setDetails(result) })
      .catch((cause)=>{ if (live) setError(cause instanceof Error ? cause.message : '案例读取失败') })
    return ()=>{ live = false }
  },[url])
  return { details, error, src:details ? base+sourceUrl({ ...pin,accessVersion:details.accessVersion })+'&media=true' : '' }
}

function Picture({ src, region, onChange }: { src:string; region:number[]; onChange?:(next:number[])=>void }) {
  const origin = useRef<number[] | null>(null)
  function point(e:PointerEvent) {
    const box = e.currentTarget.getBoundingClientRect()
    return [(e.clientX-box.left)/box.width, (e.clientY-box.top)/box.height]
      .map(n=>Math.min(1,Math.max(0,Math.round(n*1000)/1000)))
  }
  function draw(e:PointerEvent) {
    if (!origin.current || !onChange) return
    const [x,y] = origin.current, [a,b] = point(e)
    onChange([Math.min(x,a),Math.min(y,b),Math.max(x,a),Math.max(y,b)])
  }
  const [x,y,r,b] = region
  return <div className="example-picture" style={onChange ? { touchAction:'none', cursor:'crosshair' } : undefined}
    onPointerDown={(e)=>{
      if (!onChange || !e.isPrimary) return
      e.currentTarget.setPointerCapture(e.pointerId)
      origin.current = point(e)
    }} onPointerMove={draw} onPointerUp={(e)=>{ draw(e); origin.current = null }} onPointerCancel={()=>{ origin.current = null }}>
    <img src={src} draggable={false} alt="案例图片"/>
    {r>x && b>y && <span style={{ left:x*100+'%', top:y*100+'%', width:(r-x)*100+'%', height:(b-y)*100+'%' }}/>}
  </div>
}

function Player({ kind, src, seconds }: { kind:string; src:string; seconds?:number[] | null }) {
  const Tag = kind==='audio' ? 'audio' : 'video'
  const [failed,setFailed] = useState(false)
  return failed ? <p role="alert">浏览器无法播放此原件，请检查授权和媒体编码。</p> :
    <Tag controls playsInline preload="metadata" src={seconds ? src+'#t='+seconds.join(',') : src}
      onError={()=>setFailed(true)} onPlay={(e)=>{
        const media = e.currentTarget
        if (seconds && (media.currentTime < seconds[0] || media.currentTime >= seconds[1])) media.currentTime = seconds[0]
      }} onTimeUpdate={(e)=>{
        if (seconds && e.currentTarget.currentTime >= seconds[1]) e.currentTarget.pause()
      }}/>
}

export function ExamplePreview({ item }: { item:Example }) {
  const { details,error,src } = useSource(item)
  return <figure className="package-example">
    <figcaption><strong>{item.polarity==='positive' ? '正例 · 借鉴' : '反例 · 避免'}</strong> · {item.purpose}
      <small>{details?.name || kindLabel[item.kind]} · v{item.assetVersion}
        {item.paragraph && ' · 第 '+item.paragraph+' 段'}
        {item.seconds && ' · '+item.seconds.join('–')+' 秒'}
        {item.region && ' · 左上至右下 '+item.region.map(n=>Number((n*100).toFixed(1))+'%').join('、')}
      </small>
    </figcaption>
    {error ? <p role="alert">{error}。请核对素材授权，或选择其他可用原件。</p> : !details ? <p>正在核对原件…</p> :
      item.paragraph ? <blockquote>{details.paragraphs?.[item.paragraph-1]}</blockquote> :
        item.region ? <Picture src={src} region={item.region}/> : <Player kind={item.kind} src={src} seconds={item.seconds}/>}
    <p>{item.reason}</p>
  </figure>
}

function Annotation({ pin, add }: { pin:Source; add:(item:Example)=>void }) {
  const { details,src,error } = useSource(pin)
  const [positive,setPositive] = useState(true)
  const [reason,setReason] = useState('')
  const [purpose,setPurpose] = useState('')
  const [paragraph,setParagraph] = useState(1)
  const [coords,setCoords] = useState(['0','0','100','100'])
  const [times,setTimes] = useState(['0',''])
  if (!details) return <p role="status">{error || '正在核对原件…'}</p>
  const { kind,paragraphs,duration,accessVersion } = details
  const region = coords.map(x=>Number(x)/100)
  const seconds = times.map(Number)
  const valid = kind==='text' || (kind==='image' ?
    coords.every(x=>x!=='' && Number(x)>=0 && Number(x)<=100) && region[0]<region[2] && region[1]<region[3] :
    times.every(x=>x!=='' && Number(x)>=0) && seconds[0]<seconds[1] && seconds[1]<=(duration??0))
  return <div className="package-example">
    {paragraphs ? <>
      <label>原文段落<select value={paragraph} onChange={e=>setParagraph(Number(e.target.value))}>
        {paragraphs.map((s,i)=><option key={i} value={i+1}>第 {i+1} 段 · {s.slice(0,40)}</option>)}
      </select></label>
      <blockquote>{paragraphs[paragraph-1]}</blockquote>
    </> : kind==='image' ? <>
      <p>在图上拖动框选，或填写四边相对图片的百分比。</p>
      <Picture src={src} region={region} onChange={next=>setCoords(next.map(x=>String(Math.round(x*1000)/10)))}/>
      <div className="example-location">{['左','上','右','下'].map((name,i)=><label key={name}>{name}（%）
        <input type="number" min="0" max="100" step="any" value={coords[i]}
          onChange={e=>setCoords(coords.map((x,j)=>i===j?e.target.value:x))}/></label>)}</div>
      {!valid && <p>坐标须在 0–100 之间，右边和下边须大于左边和上边。</p>}
    </> : <>
      <Player kind={kind} src={src}/>
      <p>原件时长 {duration} 秒</p>
      <div className="example-location">{['片段开始','片段结束'].map((name,i)=><label key={name}>{name}（秒）
        <input type="number" min="0" max={duration} step="any" value={times[i]}
          onChange={e=>setTimes(times.map((x,j)=>i===j?e.target.value:x))}/></label>)}</div>
      {!valid && <p>起止时间须在原件内，结束时间须晚于开始时间。</p>}
    </>}
    <label>案例评价<select value={positive?'positive':'negative'} onChange={e=>setPositive(e.target.value==='positive')}>
      <option value="positive">正例 · 借鉴</option><option value="negative">反例 · 避免</option>
    </select></label>
    <label>案例用途<input value={purpose} maxLength={240} placeholder="例如，新手教程开场" onChange={e=>setPurpose(e.target.value)}/></label>
    <label>理由与修改建议<textarea rows={2} maxLength={1000} value={reason} onChange={e=>setReason(e.target.value)}
      placeholder={positive?'说明值得借鉴的细节':'说明要避免的做法和改法'}/></label>
    <button className="sm-btn sm-btn--primary" type="button" disabled={!valid || !purpose.trim() || !reason.trim()} onClick={()=>{
      add({ ...pin,accessVersion,kind,step:'example',polarity:positive?'positive':'negative',purpose:purpose.trim(),reason:reason.trim(),
        ...(kind==='image'?{ region }:kind==='text'?{ paragraph }:{ seconds }) })
    }}>添加到本号案例</button>
  </div>
}

export function PackageExamples({ assets, account, generation, add }: {
  assets:Asset[]
  account:string
  generation:number
  add:(item:Example)=>void
}) {
  const [id,setId] = useState('')
  const available = assets.filter(a=>/^(image|audio|video)\//.test(a.mime) || /\.(txt|md)$/i.test(a.name))
  const selected = available.find(a=>a.id===id)
  return <>
    <label>案例素材<select value={id} onChange={e=>setId(e.target.value)}>
      <option value="">选择文本、图片、视频或音频</option>
      {assetChoices(available).map(a => <option key={a.id} value={a.id}>{a.label}</option>)}
    </select></label>
    {!available.length && <p>请先在素材库添加允许制作的 TXT、Markdown、图片、视频或音频。</p>}
    {selected && <Annotation key={id} pin={{ accountId:account,bindingGeneration:generation,assetId:id,assetVersion:selected.version }}
      add={(item)=>{ add(item); setId('') }}/>}
  </>
}
