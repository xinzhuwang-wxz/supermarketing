import { useRef, useState } from 'react'
import { mediaUrl, type OutputNode } from '../lib/api'
import { matchesSearch } from './libraryModel'
import './library.css'

const PAGE_SIZE = 40

function MediaOption({ file, order, onToggle }: {
  file: OutputNode
  order: number | undefined
  onToggle: (path: string) => void
}) {
  const [failed, setFailed] = useState(false)
  const selected = order !== undefined
  const url = mediaUrl(file.path)
  return <div className="library-option">
    <button type="button" className={selected ? 'media-cell sel' : 'media-cell'}
      aria-label={[file.path.split('/').at(-2),file.name].filter(Boolean).join(' · ')} aria-pressed={selected} title={file.path}
      onClick={() => onToggle(file.path)}>
      <span className="library-option-cover">
        {failed ? <span>缩略图不可用</span> : file.kind === 'image'
          ? <img src={url} alt="" loading="lazy" onError={() => setFailed(true)} />
          : <video src={url} muted playsInline preload="metadata" onError={() => setFailed(true)} />}
        {selected && <span className="media-check" aria-hidden="true">{order}</span>}
      </span>
      <span className="library-option-name">{file.name}</span>
      <span className="library-option-folder">{file.path.split('/').at(-2) || '内容库'}</span>
    </button>
    <a className="sm-btn sm-btn--ghost" href={url} target="_blank" rel="noreferrer"
      aria-label={'预览 ' + file.name}>{file.kind === 'image' ? '预览图片' : '预览视频'} ↗</a>
  </div>
}

export default function PublishMediaPicker({ files, selected, onToggle }: {
  files: OutputNode[]
  selected: string[]
  onToggle: (path: string) => void
}) {
  const [query, setQuery] = useState('')
  const [limit, setLimit] = useState(PAGE_SIZE)
  const [onlySelected, setOnlySelected] = useState(false)
  const list = useRef<HTMLDivElement>(null)
  const terms = query.trim().toLowerCase().split(/\s+/).filter(Boolean)
  const order = new Map(selected.map((path, i) => [path, i + 1]))
  const matches = files.filter(file => (!onlySelected || order.has(file.path)) && (!terms.length || matchesSearch(file, terms)))
  const reset = () => {
    setLimit(PAGE_SIZE)
    list.current?.scrollTo(0, 0)
  }

  return <div className="library-picker">
    <label className="field-label">
      搜索内容库素材
      <input className="sm-field" type="search" placeholder="按文件名、目录或标签搜索" value={query} onChange={(event) => {
        setQuery(event.target.value)
        reset()
      }} />
    </label>
    <div className="sm-actions">
      <span role="status">{matches.length} 个结果 · 已选 {selected.length}</span>
      <button className="sm-btn sm-btn--ghost" type="button" aria-pressed={onlySelected}
        onClick={() => { setOnlySelected(!onlySelected); reset() }}>{onlySelected ? '显示全部' : '只看已选'}</button>
    </div>
    {!matches.length && <p className="dash-empty">{terms.length ? '没有匹配的素材' : onlySelected
      ? '当前列表中没有已选素材' : '内容库暂无可选素材'}</p>}
    {matches.length > 0 && <div className="media-grid" ref={list}>
      {matches.slice(0, limit).map(file => <MediaOption file={file} key={file.path} order={order.get(file.path)} onToggle={onToggle} />)}
    </div>}
    {matches.length > limit && <button className="sm-btn" type="button" onClick={() => setLimit(previous => previous + PAGE_SIZE)}>
      显示更多素材（已显示 {limit} / {matches.length}）
    </button>}
  </div>
}
