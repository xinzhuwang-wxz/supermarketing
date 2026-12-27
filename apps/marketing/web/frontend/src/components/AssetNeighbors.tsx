import { batchTitle } from './libraryModel'
import { useEffect, useState } from 'react'
import { ApiError, request } from '../lib/api'
import type { Knowledge } from './AssetKnowledge'
import './AssetNeighbors.css'

export type Neighbor = {
  id: string
  name: string
  mime: string
  sku: string
  variant: string
  use: string
  batch?: string
  comparison: { mode:'picture'|'evidence'; usage:'production'|'research'; method:string; sourceFragment:number|null; digest:string }
  assetVersion: number
  accessVersion: string
  score: number
  fragment: number | null
  colors?: number
  layout?: number
  exactBytes?: boolean
  sharedPurpose?: boolean
  position?: { region: number[] | null; seconds: number[] | null; text: string }
}

type Props = {
  detail: Knowledge & { asset: { name: string; sku: string; variant: string } }
  fragment?: number
  busy: boolean
  initial?: NeighborView
  purpose?: 'production' | 'research'
  actionLabel?: string
  onOpen: (row: Neighbor, view: NeighborView) => void
}
type Filters = {
  mode: 'picture' | 'evidence'
  usage: 'research' | 'production'
  sameVariant: boolean
  fragment: number | null
}
export type NeighborView = Filters & { cursors: string[] }
type Batch = Filters & {
  viewer: string | null
  generation: number | null
  assetId: string
  assetVersion: number
  accessVersion: string
  method: string
  compared: number
  skipped: number
  next: string | null
  rows: Neighbor[]
  reason?: string
}

function percentage(score: number) {
  return score.toLocaleString('zh-CN', { style: 'percent', maximumFractionDigits: 1 })
}

function points(score: number) {
  return (score * 100).toLocaleString('zh-CN', { maximumFractionDigits: 1 }) + ' 分'
}

function clues(item: Neighbor) {
  const { position } = item
  if (item.exactBytes) return '原始文件相同'
  return [
    item.colors != null && item.colors >= 0.93 && item.score < 0.8 && '同色，构图不同',
    item.colors != null && '颜色 ' + points(item.colors),
    item.layout != null && '构图 ' + points(item.layout),
    item.sharedPurpose && '本号采纳用途相同',
    item.fragment != null && '标注 v' + item.fragment,
    position?.seconds && position.seconds.join('–') + ' 秒',
    position?.region && '区域 ' + position.region.map(percentage).join('、'),
  ].filter(Boolean).join(' · ')
}

function Preview({ row, viewer, generation }: { row: Neighbor; viewer: string|null; generation:number|null }) {
  const [unavailable, failed] = useState(false)
  if (!row.mime?.startsWith('image/') || unavailable) {
    return <span className="neighbors-format" aria-hidden="true">{unavailable ? '无预览'
      : row.mime?.startsWith('video/') ? '视频' : row.mime?.startsWith('audio/') ? '音频' : '文件'}</span>
  }
  const params = new URLSearchParams({ accountId:viewer ?? '',assetVersion:String(row.assetVersion),accessVersion:row.accessVersion })
  if (generation !== null) params.set('bindingGeneration',String(generation))
  const path = window.location.pathname.replace(/\/index\.html$|\/$/g, '')
  return <img className="neighbors-thumb" loading="lazy" decoding="async" alt="" width={56} height={56}
    src={path+'/api/sku-library/assets/'+encodeURIComponent(row.id)+'/thumbnail?'+params}
    onError={() => failed(true)} />
}

export default function AssetNeighbors(props: Props) {
  const { detail, fragment } = props
  const { asset, viewer, generation, accessVersion } = detail
  if (!detail.readable) return <p role="alert">当前无法读取原件，请核对素材权限。</p>
  const scope = JSON.stringify([asset.id, asset.version, viewer, generation, accessVersion, fragment, props.purpose])
  return <Search key={scope} {...props} />
}

function Search({ detail, fragment, busy, onOpen, initial, purpose, actionLabel }: Props) {
  const { asset, evidence, viewer, generation, accessVersion } = detail
  const picture = asset.mime.startsWith('image/')
  const [mode, setMode] = useState<Filters['mode']>(initial?.mode ?? (picture && fragment == null ? 'picture' : 'evidence'))
  const [target, setTarget] = useState(initial ? initial.fragment : fragment ?? null)
  const [production, setProduction] = useState(initial?.usage === 'production')
  const [sameVariant, setSameVariant] = useState(initial?.sameVariant ?? false)
  const [cursors, setCursors] = useState<string[]>(initial?.cursors ?? [])
  const [attempt, setAttempt] = useState(0)
  const [result, setResult] = useState<Batch>()
  const [error, setError] = useState('')
  const cursor = cursors.at(-1)
  const usage = purpose ?? (production ? 'production' : 'research')
  const selected = mode === 'evidence' ? target : null
  const missing = selected !== null && !evidence.some(entry => entry.version === selected)
  const loading = !missing && !result && !error

  function search(next: string[] = []) {
    setCursors(next)
    setAttempt(n => n + 1)
    setResult(undefined)
    setError('')
  }

  useEffect(() => {
    if (missing) return
    const controller = new AbortController()
    const { signal } = controller
    const params = new URLSearchParams({
      accountId: viewer ?? '', assetVersion: String(asset.version), accessVersion,
      mode, usage, sameVariant: String(sameVariant),
    })
    if (generation != null) params.set('bindingGeneration', String(generation))
    if (selected != null) params.set('fragment', String(selected))
    if (cursor) params.set('cursor', cursor)
    const endpoint = '/api/sku-library/assets/' + encodeURIComponent(asset.id) + '/neighbors?'
    request<Batch>(endpoint + params, { signal }).then((batch) => {
      if (signal.aborted) return
      if (batch.viewer !== viewer || batch.generation !== generation || batch.assetId !== asset.id ||
          batch.assetVersion !== asset.version || batch.accessVersion !== accessVersion ||
          batch.mode !== mode || batch.usage !== usage || batch.sameVariant !== sameVariant ||
          batch.fragment !== selected || batch.rows.some(row =>
        (usage === 'production' && row.use !== 'production') ||
            (sameVariant && (row.sku !== asset.sku || row.variant !== asset.variant)))) {
        throw Error('检索结果与当前素材、权限或筛选条件不符，请重新打开原件。')
      }
      setResult(batch)
    }).catch((cause) => {
      if (signal.aborted) return
      if (cause instanceof ApiError && [401, 403, 404, 409].includes(cause.status)) {
        setError('账号、权限或素材版本可能已变化，请重新打开原件核对。')
      } else {
        setError(cause instanceof TypeError ? '暂时无法连接素材库。' :
          cause instanceof Error ? cause.message : '暂时无法检索相近素材。')
      }
    })
    return () => controller.abort()
  }, [asset.id, asset.version, asset.sku, asset.variant, accessVersion, viewer, generation, mode, usage,
    sameVariant, selected, cursor, attempt, missing])

  return <section className="asset-neighbors" aria-label="相近素材">
    {picture && <div className="neighbors-mode" role="group" aria-label="比较方式">
      <button type="button" aria-pressed={mode === 'picture'} disabled={busy}
        onClick={() => { if (mode !== 'picture') { setMode('picture'); search() } }}>画面相近</button>
      <button type="button" aria-pressed={mode === 'evidence'} disabled={busy}
        onClick={() => { if (mode !== 'evidence') { setMode('evidence'); search() } }}>标注相近</button>
    </div>}
    {mode === 'evidence' && <select className="sm-field" aria-label="比较范围" disabled={busy}
      value={target ?? ''} onChange={(event) => {
        setTarget(event.target.value ? Number(event.target.value) : null)
        search()
      }}>
      <option value="">整件素材</option>
      {missing && <option value={target ?? ''} disabled>原标注已失效</option>}
      {evidence.map(entry => <option key={entry.version} value={entry.version}>标注 v{entry.version} · {entry.text}</option>)}
    </select>}
    <div className="neighbors-filters">
      {purpose ? <span>{purpose === 'production' ? '仅可制作' : '研究范围'}</span> :
        <label><input type="checkbox" checked={production} disabled={busy}
          onChange={(event) => { setProduction(event.target.checked); search() }} />仅可制作</label>}
      <label><input type="checkbox" checked={sameVariant} disabled={busy}
        onChange={(event) => { setSameVariant(event.target.checked); search() }} />仅同变体</label>
    </div>
    <p className="neighbors-note">{mode === 'picture' ? '按颜色和构图比较' :
      viewer ? '按标注和本号采纳用途比较' : '按标注比较'}。本机按百分制评分，每批独立排序。</p>
    {missing && <p role="alert">原标注已失效，请重新选择比较范围。</p>}
    {loading && <p role="status">正在比较相近素材…</p>}
    {error && <div role="alert">{error} <button type="button" className="sm-btn"
      disabled={busy} onClick={() => search(cursors)}>重试检索</button>
    {cursor && <button type="button" className="sm-btn" disabled={busy} onClick={()=>search()}>从第一批开始</button>}
    </div>}
    {(cursor || result?.next) && <div className="neighbors-pages">
      <button type="button" className="sm-btn" disabled={busy || !cursor}
        onClick={() => search(cursors.slice(0, -1))}>上一批</button>
      <span>第 {cursors.length + 1} 批</span>
      <button type="button" className="sm-btn" disabled={busy || !result?.next}
        onClick={() => { if (result?.next) search([...cursors, result.next]) }}>下一批</button>
    </div>}
    {result && <>
      <div className="neighbors-summary">
        <span className="neighbors-count" role="status">找到 {result.rows.length} 件 · 比较 {result.compared} 件{result.skipped > 0 && ' · 跳过 ' + result.skipped + ' 件'}</span>
        <button className="sm-btn sm-btn--ghost" type="button" disabled={busy} onClick={()=>search(cursors)}>刷新比较</button>
      </div>
      {result.reason && <p>{result.reason}</p>}
      {!result.rows.length && !result.reason && <p>{result.next ? '本批没有匹配素材，可继续查看下一批。' :
        production || sameVariant ? '本批没有匹配素材，可放宽筛选条件。' : '当前范围内没有相近素材。'}</p>}
      {result.rows.map((item,index) => {
        const hint = clues(item)
        const peers = result.rows.filter(row=>row.name===item.name)
        const duplicateBatch = peers.some(row=>row.id!==item.id && row.batch===item.batch)
        return <button type="button" key={item.id} className="neighbors-row" disabled={busy}
          onClick={() => onOpen(item, { mode,usage,sameVariant,fragment:selected,cursors })}>
          <Preview key={item.accessVersion} row={item} viewer={viewer} generation={generation}/>
          <span className="neighbors-copy">
            <span className="neighbors-title"><strong>{item.name}</strong>
              {!item.exactBytes && <span>{points(item.score)}</span>}
            </span>
            {peers.length>1 && <span>{item.batch ? '批次 '+batchTitle(item.batch) : '素材'}{duplicateBatch && ' · 第 '+(index+1)+' 项'}</span>}
            <span>{[item.sku, item.variant, item.use === 'production' ? '可制作' : '仅内部研究'].filter(Boolean).join(' · ')}</span>
            {hint && <span>{hint}</span>}
            {item.position?.text && <span className="neighbors-excerpt">{item.position.text}</span>}
            <span className="neighbors-open">{actionLabel ?? (item.fragment == null ? '查看素材' : '定位标注')}</span>
          </span>
        </button>
      })}
    </>}
  </section>
}
