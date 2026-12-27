import { useEffect, useRef, useState } from 'react'
import { mediaUrl } from '../lib/api'
import { paragraphs } from '../lib/articleLayout'
import { importMediaBatch } from '../lib/importMedia'
import { isVideo, type Draft } from '../lib/manuscripts'
import { useWorkspaceScope } from '../lib/workspaceScope'

async function renderPage(canvas: HTMLCanvasElement, text: string, index: number, photo: string, dark: boolean) {
  const ctx = canvas.getContext('2d')!
  const ink = dark ? '#fffaf0' : '#103e3d'
  const accent = dark ? '#ffca7e' : '#a14023'
  ctx.fillStyle = dark ? '#103e3d' : '#faf6eb'
  ctx.fillRect(0,0,1080,1440)
  ctx.fillStyle = accent
  ctx.font = 'bold 42px system-ui'
  ctx.fillText(index ? 'STEP   '+String(index).padStart(2,'0') : '操作指南',80,128)
  ctx.fillRect(80,168,920,4)
  if (photo) {
    const image = new Image()
    image.src = mediaUrl(photo)
    await image.decode()
    const scale = Math.min(920/image.width,540/image.height)
    const w=image.width*scale, h=image.height*scale
    ctx.drawImage(image,(1080-w)/2,1370-h,w,h)
  }
  // Prefer a large, balanced text block. Never crop or ellipsise a long step.
  const bottom = photo ? 790 : 1340
  const segments = new Intl.Segmenter('zh',{ granularity:'grapheme' })
  for (const size of (index ? [88,74,62,54] : [106,90,74,62])) {
    ctx.font = 'bold '+size+'px system-ui'
    const lines:string[] = []
    for (const part of text.split('\n')) {
      let line=''
      for (const { segment } of segments.segment(part)) {
        if (ctx.measureText(line+segment).width>920) {
          // Prefer sentence breaks and avoid stranded Chinese closing punctuation.
          const stop=Math.max(line.lastIndexOf('。'),line.lastIndexOf('，'),line.lastIndexOf('；'))
          if (stop>=line.length/2) {
            lines.push(line.slice(0,stop+1))
            line=line.slice(stop+1)
          } else {
            lines.push(line)
            line=''
          }
          if (lines.length>16) break
        }
        line+=segment
      }
      lines.push(line)
      if (lines.length>16) break
    }
    const height = Math.round(size*1.42)
    if (lines.length*height>bottom-215 || lines.some(line=>ctx.measureText(line).width>920)) continue
    if (size>62 && lines.some(line=>/^[。，；：、！？）]/.test(line))) continue
    ctx.fillStyle=ink
    const top = 215 + (bottom-215-lines.length*height)/2
    lines.forEach((line,i)=>ctx.fillText(line,80,top+size+i*height))
    return
  }
  throw Error((index?'第 '+index+' 步':'封面')+'文字过多，请缩短或拆段后再排版。')
}

export default function ManuscriptCards({ draft, pictures, submit, editBody }: {
  draft: Draft
  pictures: string[]
  editBody?: (body:string)=>void
  submit: (job:()=>Promise<string[]>)=>void
}) {
  const scope=useWorkspaceScope()
  const canvas=useRef<HTMLCanvasElement>(null)
  const [open,setOpen]=useState(false)
  const [selected,setSelected]=useState(0)
  const [target,setTarget]=useState(-1)
  const [photo,setPhoto]=useState('')
  const [dark,setDark]=useState(false)
  const [error,setError]=useState('')
  const pages=[draft.title,...paragraphs(draft.body)]
  const page=Math.min(selected,pages.length-1)
  const text=pages[page]
  const path=pictures.includes(photo)?photo:''
  useEffect(()=>{
    if(!open)return
    let current=true
    setError('')
    const buffer=document.createElement('canvas')
    buffer.width=1080;buffer.height=1440
    renderPage(buffer,text,page,path,dark).then(()=>{
      if(current)canvas.current?.getContext('2d')?.drawImage(buffer,0,0)
    }).catch(()=>{if(current)setError('本页排版失败，请检查图片或缩短文字。')})
    return ()=>{current=false}
  },[open,text,page,path,dark])
  function make(all:boolean){
    submit(async()=>{
      const body=new FormData()
      for(const index of all?pages.keys():[page]){
        const sheet=document.createElement('canvas')
        sheet.width=1080;sheet.height=1440
        await renderPage(sheet,pages[index],index,index===page?path:'',dark)
        const png=await new Promise<Blob>((resolve,reject)=>sheet.toBlob(blob=>blob?resolve(blob):reject(Error('图片导出失败'))))
        body.append('files',png,'step-'+index+'.png')
      }
      const result=await importMediaBatch(scope,body)
      const paths=result.files.map(row=>row.path)
      if(paths.length!==(all?pages.length:1))throw Error('导入页数不完整，请核对内容库。')
      const media=draft.media.slice()
      if(all || target<0)media.push(...paths)
      else media[target]=paths[0]
      if(new Set(media).size!==media.length)throw Error('存在重复页面，请检查图组。')
      return media
    })
  }
  return <details className="ms-fold ms-card-layout" onToggle={e=>setOpen(e.currentTarget.open)}>
    <summary>教程图卡<small>1080 × 1440</small></summary>
    {open && <>
      <small>标题作封面，正文按空行分步。单换行保留在同一页。改稿后请重排对应页。</small>
      <label>排版内容<select className="sm-field" value={page} onChange={e=>setSelected(+e.target.value)}>
        {pages.map((part,i)=><option key={i} value={i}>{i?'步骤 '+i:'封面'} · {part.slice(0,24)}</option>)}
      </select></label>
      {editBody && page>1 && !draft.media.length && <button className="sm-btn" onClick={()=>{
        const sections=pages.slice(1)
        sections.splice(page-2,2,pages[page-1]+'\n'+pages[page])
        editBody(sections.join('\n\n'))
        setSelected(page-1)
      }}>并入上一步，减少一页</button>}
      <label>版式<select className="sm-field" value={Number(dark)} onChange={e=>setDark(e.target.value==='1')}>
        <option value="0">米白底 · 墨绿字</option><option value="1">墨绿底 · 米白字</option>
      </select></label>
      <label>本页原图<select className="sm-field" value={path} onChange={e=>setPhoto(e.target.value)}>
        <option value="">纯文字</option>
        {pictures.filter(p=>!isVideo(p)).map((p,i)=><option key={p} value={p}>原图 {i+1}</option>)}
      </select></label>
      {error && <p role="alert">{error}</p>}
      <canvas ref={canvas} width="1080" height="1440" aria-label="本页预览" style={{ display:error?'none':undefined }}/>
      {draft.media.length>0 && <label>放入图组<select className="sm-field" value={target} onChange={e=>setTarget(+e.target.value)}>
        <option value="-1">追加到末尾</option>
        {draft.media.map((p,i)=><option key={p} value={i}>仅替换第 {i+1} 页</option>)}
      </select></label>}
      {!draft.media.length && pages.length>32 && <small>每组最多 32 页，请先合并步骤。</small>}
      <div className="ms-row">
        {!draft.media.length && <button className="sm-btn sm-btn--primary"
          disabled={!!error || !draft.title.trim() || pages.length<2 || pages.length>32}
          onClick={()=>make(true)}>生成全部 {pages.length} 页</button>}
        <button className="sm-btn" disabled={!!error || !text.trim() || (target<0 && draft.media.length>=32)}
          onClick={()=>make(false)}>{target<0?'追加本页':'替换第 '+(target+1)+' 页'}</button>
      </div>
    </>}
  </details>
}
