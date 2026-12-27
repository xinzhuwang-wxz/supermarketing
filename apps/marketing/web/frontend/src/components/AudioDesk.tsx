import { useEffect, useMemo, useRef, useState } from 'react'
import { mediaUrl, request } from '../lib/api'
import { useWorkspaceScope } from '../lib/workspaceScope'
import './AudioDesk.css'

const endpoint = '/api/media-tasks/production/dialogue'
const labels: Record<string,string> = { text:'字幕', role:'角色', note:'意见', voice:'录音', start:'起点', end:'终点' }
type Stats = { ms:number; peak:number|null; full:number; first:number|null }
type Cue = { start:number; end:number; role:string; text:string; note:string; voice:string; voiceStats?:Stats }
type Delivery = {
  version:number
  id:string
  output:string
  cues:Cue[]
  duck:boolean
  original:string
  reviewer:string
  source:Stats
  mix:Stats
  mixSha256:string
  redo:number[]
  edits:{ segment:number; before:Record<string,string|number>; after:Record<string,string|number> }[]
}

function measurement(stats:Stats) {
  return stats.ms+' ms · '+(stats.peak == null ? '静音' : stats.peak+' dBFS')+' · 满幅 '+stats.full+' 点'+
    (stats.first == null ? '' : '，首次 '+stats.first+' ms，检查削波')
}

function voiceData(file:File) {
  return new Promise<string>((resolve,reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result))
    reader.onerror = () => reject(Error('无法读取录音'))
    reader.readAsDataURL(file)
  })
}

export default function AudioDesk({ path, version, player, onSaved }:{
  path:string
  version:string
  player:()=>HTMLMediaElement|null
  onSaved:()=>void
}) {
  const workspaceScope = useWorkspaceScope()
  const query = useMemo(()=>endpoint+'?'+new URLSearchParams({ path,version }),[path,version])
  const [delivery,setDelivery] = useState<Delivery|null>()
  const [original,setOriginal] = useState('')
  const [cues,setCues] = useState<Cue[]>([])
  const [index,setIndex] = useState(0)
  const [duck,setDuck] = useState(false)
  const [reviewer,setReviewer] = useState('')
  const [busy,setBusy] = useState(false)
  const [error,setError] = useState('')
  const mix = useRef<HTMLAudioElement>(null)
  const attempt = useRef('')
  const cancel = useRef<()=>void>(()=>{})
  const cue = cues[index]
  const dirty = !!cue && (cues !== delivery?.cues || duck !== delivery?.duck)
  const url = location.pathname.replace(/(\/index\.html|\/)$/,'')+query+'&key='+delivery?.id+'&part='

  function restore(result:Delivery|null) {
    setDelivery(result)
    setCues(result?.cues ?? [])
    setOriginal(result?.original ?? '')
    setDuck(!!result?.duck)
    setReviewer('')
    attempt.current = ''
  }
  useEffect(() => {
    const controller = new AbortController()
    request<Delivery|null>(query,{ signal:controller.signal }).then((result) => {
      if (!controller.signal.aborted) restore(result)
    }).catch((reason) => { if (!controller.signal.aborted) setError(reason instanceof Error?reason.message:'暂时无法读取录音版本，请重新打开。') })
    return () => { controller.abort(); cancel.current() }
  },[query])

  async function run(action:()=>Promise<void>) {
    setBusy(true)
    setError('')
    try { await action() }
    catch (reason) { setError(reason instanceof Error ? reason.message : '请重开原录音核对上次操作。') }
    finally { setBusy(false) }
  }
  function update(change:Partial<Cue>) {
    attempt.current = ''
    setCues(cues.map((item,i)=> i===index ? { ...item,...change } : item))
  }
  async function save(review:boolean) {
    const commandId = attempt.current ||= crypto.randomUUID()
    const body = JSON.stringify({ workspaceScope,path,revision:version,operation:'dialogue',commandId,
      parent:delivery?.id ?? '',original,duck,reviewer:review ? reviewer : '',
      cues:cues.map(({ start,end,text,role,voice,note })=>({ start,end,text,role,voice,note })) })
    if (body.length>32000000) throw Error('本次替换的录音较大，请分段保存。')
    await request(endpoint,{ method:'POST',headers:{ 'Content-Type':'application/json' },body })
    const result = await request<Delivery>(query)
    if (result?.id !== commandId.replaceAll('-','')) throw Error('版本已变化，请重开原件核对。')
    cancel.current()
    restore(result)
    onSaved()
  }
  async function listen(media:HTMLMediaElement|null) {
    cancel.current()
    if (!media || !Number.isFinite(media.duration) || cue.start<0 || cue.end<=cue.start || cue.end>media.duration*1000+1)
      throw Error('请等待音频加载，并核对本段起止时间。')
    player()?.pause()
    mix.current?.pause()
    media.currentTime = cue.start/1000
    await media.play()
    const timer = window.setInterval(()=>{
      if (media.paused || media.currentTime>=cue.end/1000) cancel.current()
    },20)
    cancel.current = ()=>{ window.clearInterval(timer); media.pause() }
  }

  return <details className="audio-desk" data-unsaved={dirty} data-saving={busy} onToggle={(e)=>{
    if(e.target===e.currentTarget && !e.currentTarget.open){cancel.current();mix.current?.pause()}
  }}>
    <summary>录音整理与分角色配音{delivery && ' · v'+delivery.version}</summary>
    {delivery === undefined && !error && <p role="status">核对录音版本…</p>}
    <fieldset disabled={busy}>
      {delivery === null && <label className="audio-file">导入 SRT 字幕
        <input type="file" accept=".srt" onChange={(event)=>{
          const file = event.target.files?.[0]
          event.target.value = ''
          if (file) void run(async()=>{
            if (file.size>600000) throw Error('请选择 600 KB 以内的字幕')
            const original = new TextDecoder('utf-8',{ fatal:true,ignoreBOM:true }).decode(await file.arrayBuffer())
            const rows = await request<Cue[]>(endpoint+'/parse',{ method:'POST',headers:{ 'Content-Type':'application/json' },body:JSON.stringify({ original }) })
            setOriginal(original); setCues(rows); setIndex(0); attempt.current=''
          })
        }} />
        <span className="sm-btn">{cues.length?'重新选择字幕':'选择字幕文件'}</span>
        <small>支持 UTF-8 字幕，录音最长 6 分钟，最多 300 段。</small>
      </label>}
      {cue && <>
        <div className="audio-navigate">
          <button type="button" className="sm-btn" disabled={index===0} onClick={()=>{cancel.current();setIndex(index-1)}}>上一段</button>
          <span aria-live="polite">第 {index+1} / {cues.length} 段</span>
          <button type="button" className="sm-btn" disabled={index+1>=cues.length}
            onClick={()=>{cancel.current();setIndex(index+1)}}>下一段</button>
        </div>
        <label>定位段落<select className="sm-field" value={index} onChange={(event)=>{ cancel.current(); setIndex(+event.target.value) }}>
          {cues.map((item,i)=><option key={i} value={i}>{i+1} · {item.role} · {item.text.slice(0,24)}</option>)}
        </select></label>
        <div className="audio-times">
          {(['start','end'] as const).map(field=><label key={field}>{labels[field]}（毫秒）
            <input className="sm-field" type="number" min="0" value={cue[field]} onChange={event=>update({ [field]:+event.target.value })}/>
          </label>)}
        </div>
        <div className="production-links">
          <button type="button" className="sm-btn" onClick={()=>void run(()=>listen(player()))}>回听原声</button>
          {delivery && <button type="button" className="sm-btn" disabled={dirty} onClick={()=>void run(()=>listen(mix.current))}>回听成品</button>}
        </div>
        <label>角色<input className="sm-field" maxLength={80} value={cue.role} onChange={event=>update({ role:event.target.value })}/></label>
        <label>修订字幕<textarea className="sm-field" rows={3} aria-label="修订字幕" value={cue.text} onChange={event=>update({ text:event.target.value })}/></label>
        <label className="audio-file">替换本段录音<input type="file" accept="audio/*" onChange={(event)=>{
          const file = event.target.files?.[0]
          event.target.value = ''
          if (file) void run(async()=>{
            if (file.size>11000000) throw Error('单段录音请控制在 11 MB 以内')
            update({ voice:await voiceData(file),voiceStats:undefined })
          })
        }} /><span className="sm-btn">{cue.voice?'更换录音':'选择本段录音'}</span></label>
        {cue.voice && <>
          {cue.voiceStats ? <small>角色音轨 · {measurement(cue.voiceStats)}</small> : <audio controls src={cue.voice} />}
          <button className="sm-btn" type="button" onClick={()=>update({ voice:'',voiceStats:undefined })}>本段恢复原声</button>
        </>}
        <label className="audio-duck"><input type="checkbox" checked={duck} onChange={(event)=>{setDuck(event.target.checked);attempt.current=''}}/>替换段保留原声并压低 24 dB</label>
        <label>本段审听意见<textarea className="sm-field" rows={2} aria-label="本段审听意见" value={cue.note} onChange={event=>update({ note:event.target.value })}/></label>
        {dirty && <small>尚未保存。离开前保存新版本，修改后需重新复核。</small>}
        <button type="button" className="sm-btn sm-btn--primary" disabled={!dirty} onClick={()=>void run(()=>save(false))}>保存新版本并混音</button>
      </>}
      {delivery && <>
        <strong>已保存 v{delivery.version} · {delivery.reviewer ? '复核登记 '+delivery.reviewer : '待复核'}</strong>
        <audio ref={mix} controls src={url+'mix'} aria-label="混合成品" />
        <details><summary>对照原声与成品音量</summary>
          <small>24 kHz 单声道 PCM · 采样峰值<br/>原声 {measurement(delivery.source)}<br/>成品 {measurement(delivery.mix)}</small></details>
        <details><summary>本版改动 · {delivery.redo.length ? '重混第 '+delivery.redo.join('、')+' 段' : '无音轨重做'}</summary>
          {delivery.edits.map(edit=><p key={edit.segment}>第 {edit.segment} 段 · {Object.keys(edit.after).map(key=>labels[key]+' '+(edit.before[key]||'空')+' → '+(edit.after[key]||'空')).join('，')}</p>)}
          <p>操作 {delivery.id}<br/>混音 SHA-256 {delivery.mixSha256}</p>
        </details>
        {!dirty && !delivery.reviewer && <>
          <label>复核人（自填）<input className="sm-field" value={reviewer} onChange={(event)=>{setReviewer(event.target.value);attempt.current=''}}/></label>
          <button className="sm-btn" type="button" disabled={!reviewer.trim()} onClick={()=>void run(()=>save(true))}>登记本版已回听</button>
        </>}
        <div className="production-links">
          <a className="sm-btn" download href={mediaUrl(delivery.output)}>下载 v{delivery.version} 整理包</a>
          <a className="sm-btn" download="revised.srt" href={url+'srt'}>修订字幕</a>
          <a className="sm-btn" download="mix.wav" href={url+'mix'}>混合成品</a>
        </div>
      </>}
    </fieldset>
    {busy && <p role="status">正在处理…</p>}
    {error && <p role="alert" className="notice-error">{error}</p>}
  </details>
}
