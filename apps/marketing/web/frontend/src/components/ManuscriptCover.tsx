import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { importMediaBatch } from '../lib/importMedia'
import { useWorkspaceScope } from '../lib/workspaceScope'
import { artPending, artScope, artwork } from '../lib/editorialArtwork'
import { mediaUrl, request } from '../lib/api'
import type { ManuscriptTools } from './ManuscriptStudio'
import CoverCrops from './CoverCrops'
import './ManuscriptCover.css'

const labels = { editorial: '杂志标题', focus: '画面特写', poster: '撞色海报', plain: '只用原图' }
type Style = keyof typeof labels
type Idea = { coverTitle: string; accent: string; visual: string; coverStyle: Style }
type Artwork = { media: string[]; square?: string }
type Preview = Partial<Record<Style, string>>
const picture = /\.(?:jpe?g|webp|png|gif|bmp)$/i
const isCard = (path: string) => /^carousel-[a-f0-9]{32}\/card-\d+\.jpg$/.test(path)
const post = <T,>(url: string, data: object, signal?: AbortSignal) => request<T>('/api/manuscripts/' + url, {
  method:'POST', headers:{ 'Content-Type':'application/json' }, body:JSON.stringify(data), signal,
})
const btn = 'sm-btn'

function Pair({ src, wide }: { src: string; wide: boolean }) {
  return <span className={wide ? 'mc-pair mc-wide' : 'mc-pair'}>
    <img src={src} alt={wide ? '横版头图' : '竖版封面'} />
    {wide && <img src={src} alt="居中方形裁切" />}
  </span>
}

/** Choose a cover independently from the headline and keep the original article images. */
export default function ManuscriptCover({ draft }: { draft: ManuscriptTools }) {
  const { title,body,platform,media,sourceMedia,apply } = draft
  const wide = platform === 'wechat-oa'
  const importScope = useWorkspaceScope()
  const { sourceId, variantId, revision, accountId, bindingGeneration } = draft
  const { key: ticketKey, scope } = useMemo(() => artScope({ sourceId, variantId, revision, accountId, bindingGeneration, platform }),
    [sourceId, variantId, revision, accountId, bindingGeneration, platform])
  const [pending, setPending] = useState(() => artPending(ticketKey, scope))
  const [open,setOpen] = useState(!!pending)
  const [oldResult, setOldResult] = useState('')
  useEffect(() => {
    const sync = () => setPending(artPending(ticketKey, scope))
    sync()
    window.addEventListener('storage', sync)
    return () => window.removeEventListener('storage', sync)
  }, [ticketKey, scope])
  const [headline,setHeadline] = useState('')
  const [accent,setAccent] = useState('')
  const [style,setStyle] = useState<Style>('plain')
  const [hero,setHero] = useState<string>()
  const [upload,setUpload] = useState('')
  const sourceKey = JSON.stringify([scope, title, body])
  const [suggestions,setSuggestions] = useState<{ key: string; ideas: Idea[] }>()
  const ideas = suggestions?.key === sourceKey ? suggestions.ideas : []
  const [busy,setBusy] = useState('')
  const [notice,setNotice] = useState('')
  const [preview,setPreview] = useState<{ key:string; items:Preview }>()
  const [result,setResult] = useState<{ key:string; art:Artwork; only:boolean }>()
  const abort = useRef<AbortController | null>(null)
  const originals = sourceMedia.filter(x => picture.test(x) && !isCard(x))
  const pool = [...new Set([upload, ...media, ...originals].filter(p => picture.test(p)))]
  const selected = hero ?? (draft.missingCover ? '' : pool[0]) ?? ''
  const finished = isCard(selected) || (!!upload && selected === upload)
  const background = finished ? originals[0] ?? '' : selected
  const heading = headline.trim() || title.trim()
  const plain = style === 'plain' && !!selected
  const [visual,setVisual] = useState('')
  const briefKey = JSON.stringify([sourceKey, heading, accent, style, visual, wide])
  const [instructions,setInstructions] = useState<{ key:string; prompt:string }>()
  const brief = instructions?.key === briefKey ? instructions.prompt : ''
  const activeBrief = useRef(briefKey)
  useLayoutEffect(() => { activeBrief.current = briefKey }, [briefKey])
  function copyBrief() {
    void run('正在准备出图要求…', async (signal) => {
      const prompt = (await post<{ imagePrompt:string }>('cover-brief', {
        ...scope, title, coverTitle:wide ? '' : heading, visual, accent, coverStyle:style,
      }, signal)).imagePrompt
      if (signal.aborted || activeBrief.current !== briefKey) return
      setInstructions({ key:briefKey, prompt })
      try { await navigator.clipboard.writeText(prompt);setNotice('已复制，可交给 Codex 的 ImageGen 制作。') }
      catch { setNotice('请选中下方要求复制。') }
    })
  }
  const key = JSON.stringify([sourceKey,heading,accent,selected,background])
  const stamp = JSON.stringify([key,style,media,visual,draft.missingCover])
  const invalid = !heading || heading.length > 42 || heading.split('\n').length > 4
    ? '请另写 42 字、4 行以内的封面短句。文章标题会原样保留。'
    : accent && !heading.includes(accent) ? '强调词须在封面短句中连续出现。' : ''
  const options = { ...scope, title:heading, coverTitle:heading, accent }
  const thumbs = preview?.key === key ? preview.items : undefined
  const currentStyle = !selected && style === 'plain' ? 'editorial' : style
  const square = media[0] && wide && media[0].endsWith('/card-01.jpg') && isCard(media[0]) ? media[0].replace(/card-01\.jpg$/, 'share-square.jpg') : ''
  useEffect(() => () => abort.current?.abort(), [])
  async function run(label: string, work: (signal: AbortSignal) => Promise<void>) {
    if (busy) return
    setBusy(label)
    setNotice('')
    const ctl = new AbortController()
    abort.current = ctl
    try { await work(ctl.signal) }
    catch (e) { if (!ctl.signal.aborted) setNotice(e instanceof Error ? e.message : '制作失败，原稿已保留') }
    finally { if (!ctl.signal.aborted) setBusy('') }
  }
  function compare() {
    void run('正在排版…', async (signal) => {
      const data = await post<{ previews:Preview }>('image/preview',{
        ...options,body:heading,media:background ? [background] : [],
      },signal)
      if (finished) data.previews.plain = mediaUrl(selected)
      setPreview({ key,items:data.previews })
    })
  }
  function make(only: boolean) {
    void run('正在制作…', async (signal) => {
      const inside = (media.some(isCard) ? originals : media).slice(draft.missingCover ? 0 : 1)
      const base = plain ? selected : background
      const paths = base ? [base] : []
      if (!only) paths.push(...inside.filter(x => x !== base && picture.test(x)))
      if (paths.length > 16) throw new Error('整组制卡最多 16 张配图，可改为只换封面')
      const art = await post<Artwork>('image/render',{ ...options,...(plain ? { title:'原图',coverTitle:'',accent:'' } : {}),body:only ? '封面' : body, media:paths,
        coverOnly:only,coverStyle:currentStyle },signal)
      setResult({ key:stamp,art,only })
    })
  }
  function submitArtwork(lookup: boolean, retryId?: string) {
    void run(lookup ? '正在查回出图结果…' : '正在绘制概念插图…', async (signal) => {
      try {
        const fields = { title, body, visual, coverTitle: wide ? '' : headline, accent: wide ? '' : accent }
        const { result: art, revision, lookupOnly, matches } = await artwork(ticketKey, scope, lookup ? undefined : fields, signal,
          retryId, fields)
        if (signal.aborted) return
        if (revision !== scope.revision || !matches) {
          setOldResult(art.media[0])
          setNotice('已查回旧版本的插图，请下载后核对。当前稿件保持原样')
          return
        }
        setResult({ key: stamp, art, only: true })
        setNotice((lookupOnly ? '已找回上次生成的插图。' : '') + 'Seedream 生成的示意图，未保存为封面。请核对画面再采用。')
      } finally {
        if (!signal.aborted) setPending(artPending(ticketKey, scope))
      }
    })
  }
  function choose(idea: Idea) {
    setHeadline(idea.coverTitle)
    setAccent(idea.accent)
    setVisual(idea.visual)
    setInstructions(undefined)
    setStyle(idea.coverStyle)
    setNotice(idea.visual)
  }
  return <details className="mc" open={open} onToggle={e => setOpen(e.currentTarget.open)}>
    <summary>制作封面 <small>{wide ? '横版头图与方形分享图' : '短标题、主图与图文排版'}</small></summary>
    {open && <div className="mc-work">
      {wide && !draft.missingCover && media[0] && <CoverCrops key={media[0]} path={media[0]} label="当前封面" />}
      {square && <a download href={mediaUrl(square)}>下载原制卡方图</a>}
      <details className="mc-create" open={!!pending || !!ideas.length || !!brief}>
        <summary>构思与生成插图</summary>
        <small>可直接描述画面，或先向写作模型征集角度。也可复制要求交给 ImageGen，再导入成品。</small>
        <label>构图要求（可选）<textarea className="field" rows={3} maxLength={1000}
          value={visual} disabled={!!busy} placeholder="描述主体、场景、色调或需要留白的位置"
          onChange={event => setVisual(event.target.value)} /></label>
        <div className="ms-row">
          {pending ? <>
            <span role="status">上次出图结果待核对</span>
            <button className={btn} disabled={!!busy} onClick={() => submitArtwork(true)}>查回出图结果</button>
            {pending.retry && <button className={btn} disabled={!!busy || !body.trim()}
              onClick={() => submitArtwork(false, pending.operationId)}>重试本次出图</button>}
          </> : <button className={btn+' sm-btn--primary'} disabled={!!busy || !body.trim()}
            onClick={() => submitArtwork(false)}>Seedream 制作封面</button>}
          {oldResult && <a href={mediaUrl(oldResult)} download>下载旧版插图</a>}
          <button className={btn} disabled={!!busy} onClick={copyBrief}>复制 ImageGen 要求</button>
          <button className={btn} disabled={!!busy || !body.trim()} onClick={() => run('正在构思…',async (signal) => {
            const data = await post<{ ideas:Idea[] }>('cover-ideas',{ ...scope,title,body },signal)
            setSuggestions({ key:sourceKey, ideas:data.ideas })
          })}>用写作模型提议 3 个角度</button>
          <small>出图会发送文稿线索和构图要求{accountId && '，含账号包的受众、图文规则、偏好和禁用语'}，可能计费。不会上传图片</small>
        </div>
        {brief && <textarea className="field" aria-label="ImageGen 创作要求" readOnly value={brief} onFocus={e=>e.target.select()}/>}
        {ideas.length > 0 && <div className="mc-ideas">{ideas.map(idea =>
          <button key={idea.coverStyle} disabled={!!busy} onClick={() => choose(idea)}>
            <strong>{idea.coverTitle}</strong><small>{idea.visual}</small>
          </button>)}</div>}
      </details>
      <fieldset disabled={!!busy}>
        <label>封面短句<textarea className="field" rows={2} maxLength={42} value={headline}
          placeholder={title || '可手动换行'} onChange={e=>setHeadline(e.target.value)} /></label>
        <label>强调词<input className="field" maxLength={16} value={accent} onChange={e=>setAccent(e.target.value)} placeholder="从短句中选一个词，可留空" /></label>
        <div className="ms-row"><strong>封面主图</strong>
          <label className="ms-upload">上传专用封面<input type="file" accept="image/jpeg,image/png,image/webp" onChange={(e)=>{
            const file = e.target.files?.[0]; e.target.value=''
            if (file) void run('正在导入…',async (signal)=>{
              const fd = new FormData(); fd.append('files',file)
              const data = await importMediaBatch(importScope, fd, signal)
              setHero(data.files[0].path); setUpload(data.files[0].path); setStyle('plain'); setNotice('已选用新图。点击只做封面即可生成排版预览。')
            })
          }}/></label>
        </div>
        <div className="mc-sources">
          <button aria-pressed={!selected} onClick={()=>setHero('')}>纯字</button>
          {pool.map((url,i)=><button key={url} aria-pressed={url===selected} onClick={()=>setHero(url)} title={'主图 '+(i+1)}>
            <img src={mediaUrl(url)} alt={'主图 '+(i+1)} loading="lazy"/></button>)}
        </div>
        {wide && selected && (draft.missingCover || selected !== media[0]) &&
          <CoverCrops key={selected} path={selected} label="所选主图" />}
        <div className="ms-row">
          <button className={btn} disabled={!!invalid} onClick={compare}>对比封面</button>
          <select className="field" aria-label="封面版式" value={currentStyle} onChange={e=>setStyle(e.target.value as Style)}>
            {(Object.keys(labels) as Style[]).filter(k=>selected || k!=='plain').map(k=><option key={k} value={k}>{labels[k]}</option>)}
          </select>
        </div>
        {!plain && invalid && <small role="alert">{invalid}</small>}
        {finished && (thumbs || !plain) && <small>原图保留成品封面，其他版式使用原稿素材，避免重复叠字。</small>}
        {thumbs && <div className={'mc-options'+(wide?' mc-rows':'')}>{(Object.keys(thumbs) as Style[]).map(k =>
          <button key={k} aria-pressed={currentStyle===k} onClick={()=>setStyle(k)}>
            <Pair src={thumbs[k]!} wide={wide}/>{labels[k]}</button>)}</div>}
        <div className="ms-row">
          <button className={btn+' sm-btn--primary'} disabled={!plain && !!invalid} onClick={()=>make(true)}>只做封面</button>
          {!wide && <button className={btn}
            disabled={(!plain && !!invalid) || !body.trim() || body.length>1200}
            onClick={()=>make(false)}>排整组图文</button>}
          {!wide && body.length>1200 && <small>整组图文限 1200 字，可单独制作封面。</small>}
        </div>
      </fieldset>
      {busy && <span role="status">{busy}</span>}
      {notice && <div role="status">{notice}</div>}
      {result && result.key===stamp && <div className="mc-result">
        {wide ? <CoverCrops key={result.art.media[0]} path={result.art.media[0]} label="待采用封面" /> :
          <Pair src={mediaUrl(result.art.media[0])} wide={false}/>}
        {result.art.media.length>1 && <div className="ms-card-strip">{result.art.media.slice(1).map((p,i)=>
          <a href={mediaUrl(p)} key={p} download><img src={mediaUrl(p)} alt={'内页 '+(i+1)}/></a>)}</div>}
        <div className="ms-row">
          <button className={btn+' sm-btn--primary'} disabled={!!busy} onClick={()=>{
            apply({ media:result.only ? [...result.art.media,...media.slice(draft.missingCover ? 0 : 1)] : result.art.media })
            setResult(undefined); setNotice('已放入编辑区，请保存平台稿并重新审核。')
          }}>{result.only ? (draft.missingCover ? '补上封面，保留正文图' : '替换首图，保留内页') : '采用整组图文'}</button>
          <a download href={mediaUrl(result.art.media[0])}>下载封面</a>
          {result.art.square && <a download href={mediaUrl(result.art.square)}>下载原制卡方图</a>}
        </div>
      </div>}
    </div>}
  </details>
}
