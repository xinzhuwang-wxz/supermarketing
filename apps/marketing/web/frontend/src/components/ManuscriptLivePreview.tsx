import { useRef, useState } from 'react'
import { mediaUrl } from '../lib/api'
import { captionsFor, lacksCover } from '../lib/articleLayout'
import { renderArticleText } from './articleReading'
import ArticleCanvas, { type ArticleEdit } from './ArticleCanvas'
import { channels, formats, channelHint, publicationCopy, sourceChannel, isVideo, missingSourceCover, textWithTags,
  type Draft, type Manuscript } from '../lib/manuscripts'
import { PLATFORMS } from '../lib/publicationPlatforms'
import CoverCrops from './CoverCrops'
import './ManuscriptLivePreview.css'

type Props = {
  draft: Draft
  edit?: ArticleEdit
  undo?: () => void
  save?: () => void
  dirty?: boolean
  stateLabel: string
  onBack: () => void
  returnLabel?: string
  readingInfo?: string
  readback?: boolean
  uploadError?: string
  clean?: boolean
  source: Manuscript
  placements: Record<string, number>
  sourcePlacements: Record<string, number>
  author?: string
  setCover?: (i: number) => void
}

type ImageInfo = { path: string; label: string; caption: string }
type Inspect = (image: ImageInfo) => void

function Download({ image, text = '下载原图' }: { image: ImageInfo; text?: string }) {
  const ext = image.path.match(/\.[a-z0-9]+$/i)?.[0] ?? ''
  return <a className="mlp-download" href={mediaUrl(image.path)} download={image.label + ext}
    aria-label={'下载' + image.label}>{text}</a>
}

function Picture({ image, inspect }: { image: ImageInfo; inspect: Inspect }) {
  const [failed, setFailed] = useState(false)
  if (failed) return <span className="mlp-missing" role="alert">{image.label}加载失败，请检查素材
    <button type="button" className="sm-btn" onClick={() => setFailed(false)}>重新加载{image.label}</button>
  </span>
  return <button type="button" className="mlp-picture" aria-label={'放大查看' + image.label}
    onClick={() => inspect(image)}>
    <img alt={image.caption || image.label} src={mediaUrl(image.path)} onError={() => setFailed(true)} />
  </button>
}

function Gallery({ media, setCover, inspect, missing }: {
  media: string[]
  setCover?: Props['setCover']
  inspect: Inspect
  missing: boolean
}) {
  const [index, setIndex] = useState(0)
  const strip = useRef<HTMLDivElement>(null)
  const images = media.map((path, i) => ({ path, caption: '', label: i === 0 && !missing ? '封面' : '配图 ' + (i + 1) }))
  function show(i: number) {
    const el = strip.current
    if (el) el.scrollLeft = i * el.clientWidth
    setIndex(i)
  }
  return <div className="mlp-gallery">
    <div className="mlp-strip" ref={strip} onScroll={(e) => {
      const el = e.currentTarget
      if (el.clientWidth) setIndex(Math.min(media.length - 1, Math.max(0, Math.round(el.scrollLeft / el.clientWidth))))
    }}>
      {images.map(image => isVideo(image.path)
        ? <video key={image.path} controls preload="metadata" src={mediaUrl(image.path)} />
        : <Picture key={image.path} image={image} inspect={inspect} />)}
    </div>
    {media.length > 1 && <span className="mlp-counter" aria-live="polite">{index + 1} / {media.length}</span>}
    <div className="mlp-gallery-controls">
      {media.length > 1 && <>
        <button type="button" disabled={!index} onClick={() => show(index - 1)}>上一张</button>
        <button type="button" disabled={index === media.length - 1} onClick={() => show(index + 1)}>下一张</button>
      </>}
      {setCover && index > 0 && <button type="button" onClick={() => setCover(index)}>设为封面</button>}
      {isVideo(media[index]) ? <a className="mlp-download" href={mediaUrl(media[index])} download>下载视频</a> : <Download image={images[index]} text={index || missing ? '下载原图' : '下载封面'} />}
    </div>
  </div>
}

function Reading({ draft, edit, clean, source, placements, sourcePlacements, author, setCover,
  compare, inspect, statistics, readingInfo }: Props & {
  statistics?: string
  compare: boolean
  inspect: Inspect
}) {
  const viewport = useRef<HTMLElement>(null)
  const item = compare ? source : draft
  const longForm = !compare && draft.format === 'article' && draft.platform !== 'wechat-oa'
  const article = compare || draft.format === 'article'
  const missing = article && !longForm && lacksCover(source, item)
  const after = compare ? sourcePlacements : placements
  const cover = article && !missing && item.media[0] && !isVideo(item.media[0]) ? item.media[0] : ''
  const inline = article && !longForm ? item.media.filter(path => path !== cover && !isVideo(path)).map(path => ({
    path,
    after: after[path] ?? 0,
  })) : []
  const heading = compare ? (source.source === 'manual' ? '手动录入' : source.source) : author || channels[draft.platform].label
  function jump(i: number) {
    const view = viewport.current
    const target = view?.querySelector<HTMLElement>('[data-inline="' + i + '"]')
    if (view && target) {
      view.scrollTop += target.getBoundingClientRect().top - view.getBoundingClientRect().top - 16
      target.focus({ preventScroll: true })
    }
  }
  const articleDraft = compare ? { ...draft, title:source.title, body:source.body, media:source.media, captions:undefined, tags:'' } : draft
  const captions = captionsFor(source,articleDraft,after)
  const tags = compare ? '' : textWithTags(draft).slice(draft.body.length).trim()
  return <>
    {!readingInfo && !clean && inline.length > 0 && <nav className="mlp-jumps" aria-label="正文配图位置">
      {inline.map((image, index) => <button type="button" key={image.path} onClick={() => jump(index)}
        title={captions[image.path] || '定位正文图 ' + (index + 1)}>
        <img src={mediaUrl(image.path)} alt="" />图 {index + 1} · {image.after ? '第 ' + image.after + ' 段后' : '正文前'}
      </button>)}
    </nav>}
    <article ref={viewport} data-original={compare} tabIndex={0}
      aria-label={compare ? '原稿对照' : channels[draft.platform].label + '完整预览'}
      className={'ms-device mlp-device mlp-' + (article ? 'article' : draft.platform)}>
      {compare && source.media.filter(isVideo).map(path =>
        <video key={path} controls preload="metadata" style={{ maxWidth: '100%' }} src={mediaUrl(path)} />)}
      {longForm ? <>
        <header><h3>{item.title}</h3><span className="mlp-author">{heading}</span></header>
        <div className="mlp-paragraph" dangerouslySetInnerHTML={{ __html: renderArticleText(item.body) }} />
        {tags && <p className="mlp-tags">{tags}</p>}
        {item.media.length > 0 && <>
          <p>随稿素材 · 请在平台编辑器中核对图位</p>
          <Gallery key={JSON.stringify(item.media)} media={item.media} inspect={inspect} missing={true} />
        </>}
      </> : article ? <ArticleCanvas draft={articleDraft} cover={cover} layout={after} captions={captions} author={heading} tags={tags}
        edit={compare || clean ? undefined : edit} clean={clean} documentMode={!!readingInfo}
        picture={(path,label,caption)=><Picture key={path} image={{ path,label,caption }} inspect={inspect}/>}
        download={(path,label)=><Download image={{ path,label,caption:'' }} text={'下载'+label}/>}/>
        : <>
          {draft.platform === 'xiaohongshu' && <header><span className="mlp-author">{heading}</span></header>}
          {item.media.length > 0 && <Gallery key={JSON.stringify(item.media)} media={item.media}
            setCover={setCover} inspect={inspect} missing={missingSourceCover(source, item.media)} />}
          <section className="mlp-social">
            {draft.platform !== 'xiaohongshu' && <span className="mlp-author">{author ? '@' : ''}{heading}</span>}
            {draft.platform === 'twitter-x' ? <p>{[item.title, item.body].filter(Boolean).join('\n')}</p> : <>
              <h3>{item.title || '未命名稿件'}</h3>
              <p>{item.body}</p>
            </>}
            {tags && <p className="mlp-tags">{tags}</p>}
          </section>
        </>}
      {statistics && <footer className="mlp-counts">{statistics}</footer>}
    </article>
    {missing && <p className="ms-warning">待补封面 · 正文图已按段落展示</p>}
  </>
}

type PreviewMode = 'proof' | 'layout' | 'source'

export function ManuscriptLivePreview(props: Props) {
  const { draft, source } = props
  const direct = !props.readback && !!props.readingInfo && draft.platform === 'wechat-oa' && draft.format === 'article'
  const [mode, setMode] = useState<PreviewMode>(direct ? 'layout' : 'proof')
  const lastMode = useRef<PreviewMode>(mode)
  const [readerMode, setReaderMode] = useState<PreviewMode>()
  const openReader = useRef<HTMLButtonElement>(null)
  const positions = useRef({ inline: { source: 0, draft: 0 }, reader: { source: 0, draft: 0 } })
  const comparing = mode === 'source'
  const [image, setImage] = useState<ImageInfo>()
  const expanded = useRef<HTMLDialogElement>(null)
  const viewer = useRef<HTMLDialogElement>(null)
  const channel = PLATFORMS.find(p => p.key === draft.platform)
  const length = textWithTags(draft).length
  const publishedLength = Array.from(publicationCopy(draft)).length
  const hint = channelHint(draft.platform, draft.format)
  const tooLong = !!channel && ((channel.titleLimit && draft.title.length > channel.titleLimit)
    || (draft.platform !== 'douyin' && publishedLength > channel.bodyLimit))
  const canArrange = !!props.edit && draft.format === 'article'
  const compare = (readerMode ?? mode) === 'source'
  const inspect = (next: ImageInfo) => { setImage(next); viewer.current?.showModal() }

  function controls(active: PreviewMode, setActive: (value: PreviewMode) => void, full = false) {
    function select(next: PreviewMode) {
      if (next === active) return
      const host = full ? expanded.current : openReader.current?.closest('.ms-preview')
      const scroll = positions.current[full ? 'reader' : 'inline']
      const view = host?.querySelector<HTMLElement>(':scope > article')
      if (view) scroll[active === 'source' ? 'source' : 'draft'] = view.scrollTop
      if (!full && next === 'source') lastMode.current = active
      setActive(next)
      requestAnimationFrame(() => {
        const article = host?.querySelector<HTMLElement>(':scope > article')
        if (article && article !== view) article.scrollTop = scroll[next === 'source' ? 'source' : 'draft']
      })
    }
    return <>
      {draft.format === 'article' && <button type="button" className="sm-btn sm-btn--ghost"
        aria-pressed={active === 'proof'} onClick={() => select('proof')}>发布预览</button>}
      {canArrange && <button type="button" className="sm-btn sm-btn--ghost"
        aria-pressed={active === 'layout'} onClick={() => select('layout')}>{direct ? '编辑文档' : '编辑排版'}</button>}
      <button type="button" className="sm-btn sm-btn--ghost" aria-pressed={active === 'source'}
        onClick={() => select(active === 'source' ? (full ? 'proof' : lastMode.current) : 'source')}>
        {active === 'source' ? '看目标版本' : '对照原稿'}
      </button>
    </>
  }

  const item = comparing ? source : draft
  const hasCover = !!draft.media[0] && !isVideo(draft.media[0]) && !lacksCover(source, draft)
  const statistics = (comparing ? '原稿对照' : channels[draft.platform].label + ' · ' + formats[draft.format] + ' · ' + props.stateLabel)
    + (!comparing && draft.platform === 'twitter-x' ? ' · 合计 ' + publishedLength + '/280 字' : '')
    + ' · 标题 ' + item.title.length + ' 字 · 正文 ' + (comparing ? source.body.length : length) + ' 字 · 素材 ' + item.media.length + ' 项'
  function content(active: PreviewMode, full = false) {
    const arrange = active === 'layout' && canArrange
    return <Reading key={active === 'source' ? 'source' : draft.format}
      {...props} statistics={full ? undefined : statistics} clean={!arrange} edit={arrange ? props.edit : undefined}
      compare={active === 'source'} inspect={inspect} />
  }

  function editTools(active: PreviewMode) {
    if (!props.dirty && (active !== 'layout' || !canArrange)) return null
    return <div className="ac-status">
      <span>{props.dirty ? props.stateLabel : '点击文字编辑 · 拖动 ⠿ 排序'}</span>
      {active === 'layout' && props.undo && <button className="sm-btn" onClick={props.undo}>撤销操作</button>}
      {props.save && <button className="sm-btn sm-btn--primary" onClick={props.save}>保存修改</button>}
    </div>
  }

  return <aside className="ms-preview mlp" data-document={direct && mode === 'layout'}>
    <div className="mlp-tools mlp-nav" role="group" aria-label="预览方式">
      {!props.readingInfo && <button type="button" className="sm-btn sm-btn--ghost mlp-return"
        onClick={props.onBack}>{props.returnLabel ?? '返回编辑'}</button>}
      {controls(mode, setMode)}
      <button type="button" className="sm-btn sm-btn--ghost" ref={openReader} onClick={() => {
        const pane = openReader.current?.closest('.ms-preview')?.querySelector<HTMLElement>(':scope > article')
        const progress = pane ? pane.scrollTop / Math.max(1, pane.scrollHeight - pane.clientHeight) : 0
        positions.current.reader = { source: 0, draft: 0 }
        setReaderMode(comparing ? 'source' : 'proof')
        expanded.current?.showModal()
        requestAnimationFrame(() => {
          const reader = expanded.current?.querySelector('article')
          if (!reader) return
          reader.scrollTop = progress * (reader.scrollHeight - reader.clientHeight)
          reader.focus({ preventScroll: true })
        })
      }}>全屏阅读</button>
    </div>
    {props.readingInfo && <small className="mlp-context">{channels[draft.platform].label} · {props.readingInfo}</small>}
    {!props.readingInfo && !comparing && draft.format === 'article' && draft.platform === 'wechat-oa' && <small className="mlp-summary">
      {channels[draft.platform].label} · {props.stateLabel} · {hasCover ? '封面 1 张' : '待补封面'} · 正文图 {draft.media.filter((path, i) => (i > 0 || !hasCover) && !isVideo(path)).length} 张
    </small>}
    {content(mode)}
    {!direct && editTools(mode)}
    {props.uploadError && <small role="alert">{props.uploadError}</small>}
    {!comparing && hint && <small>{hint}</small>}
    {!comparing && tooLong && <p className="ms-warning">超出平台参考字数，请核对并按需精简。原文未截断。</p>}
    <dialog className="mlp-dialog mlp-reader" ref={expanded} aria-label="全屏阅读" onClose={() => {
      setReaderMode(undefined)
      openReader.current?.focus({ preventScroll: true })
    }}>
      <div className="mlp-tools mlp-nav" role="group" aria-label="阅读方式">
        {controls(readerMode ?? 'proof', setReaderMode, true)}
        <button type="button" className="sm-btn sm-btn--ghost" onClick={() => expanded.current?.close()}>关闭</button>
      </div>
      {readerMode && content(readerMode, true)}
      {readerMode === 'layout' ? editTools(readerMode) : props.dirty && <small>{props.stateLabel}</small>}
      {props.uploadError && <small role="alert">{props.uploadError}</small>}
    </dialog>
    <dialog className="mlp-dialog mlp-viewer" ref={viewer} aria-label="查看原图" onClose={() => setImage(undefined)}>
      <div className="mlp-tools"><strong>{image?.label}</strong>{image && <Download image={image} />}
        <button type="button" className="sm-btn" onClick={() => viewer.current?.close()}>关闭</button>
      </div>
      {image?.label === '封面' && (compare ? sourceChannel(source) ?? draft.platform : draft.platform) === 'wechat-oa' &&
        <details key={image.path} className="mc-crop-check">
          <summary>核对裁切 · 横幅与分享方图</summary>
          <CoverCrops path={image.path} label={compare ? '原稿封面' : '当前封面'} />
        </details>}
      {image && <a href={mediaUrl(image.path)} target="_blank" rel="noreferrer" title="新窗口查看原始尺寸">
        <img alt={image.caption || image.label} src={mediaUrl(image.path)} />
      </a>}
      {image?.caption && <p>{image.caption}</p>}
    </dialog>
  </aside>
}
