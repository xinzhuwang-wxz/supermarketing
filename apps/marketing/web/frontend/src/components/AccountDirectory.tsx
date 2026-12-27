import { Fragment, useEffect, useId, useRef, useState, type CSSProperties, type ReactNode } from 'react'
import { IconAccounts, IconChevron, IconMusic, IconPlus, IconSearch, IconSend, IconVideo } from './icons'
import xhs from '../assets/platform/xiaohongshu.svg'
import zhihu from '../assets/platform/zhihu.svg'
import wechat from '../assets/platform/wechat.svg'
import bilibili from '../assets/platform/bilibili.svg'
import kuaishou from '../assets/platform/kuaishou.svg'

const marks: Record<string, [string, string]> = {
  xiaohongshu: [xhs, '#e82747'], zhihu: [zhihu, '#1274eb'], 'wechat-oa': [wechat, '#079d5b'],
  'weixin-channels': [wechat, '#df7519'], bilibili: [bilibili, '#0788be'], kuaishou: [kuaishou, '#ed5228'],
}

export function PlatformMark({ platform }: { platform: string }) {
  const [image, color] = marks[platform] ?? []
  const Icon = platform === 'douyin' || platform === 'tiktok' ? IconMusic
    : platform === 'youtube' ? IconVideo : platform === 'twitter-x' ? IconSend : IconAccounts
  return <span className="ac-mark" aria-hidden="true" style={{ '--brand': color } as CSSProperties}>
    {image ? <span style={{ maskImage: 'url("' + image + '")' }} /> : <Icon size={20} />}
  </span>
}

export function VerificationTime({ ts }: { ts?: number }) {
  return ts ? new Date(ts).toLocaleString('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' })
    : '本页尚未核验'
}

type Row = { id: string; platform: string; title: string; subtitle: string; preview?: string; status: ReactNode }
type Props = {
  label: string
  searchLabel: string
  placeholder: string
  filterLabel: string
  query: string
  onQuery: (q: string) => void
  filter: string
  onFilter: (f: string) => void
  options: Record<string, string>
  rows: Row[]
  current?: string
  onChoose: (id: string) => void
  detailOpen: boolean
  onBack: () => void
  children: ReactNode
  disabled?: boolean
  extraFilters?: ReactNode
  facetLabels?: string[]
  total?: number
  matched?: number
  paging?: ReactNode
  pageStatus?: ReactNode
  onReset?: () => void
  groupHeader?: (platform: string) => string
  onCreate?: (platform: string) => void
}

export default function AccountDirectory(props: Props) {
  const { label, rows, current, detailOpen, onBack, onQuery, onFilter } = props
  const list = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const stateSelect = useRef<HTMLSelectElement>(null)
  const panelId = useId()
  const [expanded, setExpanded] = useState(false)
  const applied = [props.filter !== 'all' && props.options[props.filter], ...(props.facetLabels ?? [])].filter(Boolean)
  function reset() {
    onFilter('all')
    props.onReset?.()
    if (expanded) stateSelect.current?.focus()
    else trigger.current?.focus()
  }
  function closeFilters() {
    setExpanded(false)
    trigger.current?.focus({ preventScroll: true })
  }
  const stateField = <div className="ac-filter">
    <select ref={stateSelect} className="sm-field" aria-label={props.filterLabel} value={props.filter}
      onChange={e => onFilter(e.target.value)}>
      {Object.entries(props.options).map(([key, text]) => <option value={key} key={key}>{text}</option>)}
    </select>
    <IconChevron size={14} />
  </div>
  const detail = useRef<HTMLElement>(null)
  useEffect(() => {
    if (detail.current) detail.current.scrollTop = 0
  }, [current])
  const previous = useRef(false)
  useEffect(() => {
    if (detailOpen === previous.current) return
    previous.current = detailOpen
    if (!window.matchMedia('(max-width: 768px)').matches) return
    const node = detailOpen ? detail.current : list.current?.querySelector<HTMLElement>('[aria-current=true]') ??
      list.current?.querySelector('input')
    node?.focus({ preventScroll: true })
    if (detailOpen) {
      const page = node?.closest('.accounts-page')
      page?.scrollTo({ top:0 })
      node?.closest('.ac-center')?.scrollIntoView({ block:'start' })
    } else node?.scrollIntoView({ block:'nearest' })
  }, [detailOpen])
  return <div className={'ac-workspace' + (detailOpen ? ' ac-open' : '')}>
    <div className="ac-directory" ref={list} onKeyDown={(e)=>{
      if (e.nativeEvent.isComposing || e.defaultPrevented) return
      if (expanded && e.key === 'Escape') {
        e.preventDefault()
        e.stopPropagation()
        closeFilters()
        return
      }
      if (props.disabled) return
      const field = e.target as HTMLElement
      if(!field.matches('.ac-row,input[type=search]'))return
      if(e.key==='Enter'&&field.matches('input')&&props.query.trim()&&rows.length===1&&(props.matched??1)===1){
        e.preventDefault()
        props.onChoose(rows[0].id)
        return
      }
      if(!['ArrowDown','ArrowUp'].includes(e.key))return
      const choices=Array.from(list.current?.querySelectorAll<HTMLButtonElement>('.ac-row:enabled')??[])
      if(!choices.length)return
      e.preventDefault()
      const start=choices.findIndex(choice=>choice===field)
      const next=start<0?(e.key==='ArrowUp'?choices.length-1:0):start+(e.key==='ArrowUp'?-1:1)
      const destination=choices[next]??list.current?.querySelector<HTMLInputElement>('input[type=search]')
      destination?.focus()
    }}>
      <div className="ac-controls">
        <div className="ac-search"><IconSearch size={16} />
          <input className="sm-field" type="search" aria-label={props.searchLabel} placeholder={props.placeholder}
            maxLength={props.paging ? 240 : undefined} value={props.query} onChange={e => onQuery(e.target.value)} />
        </div>
        {props.extraFilters ? <button type="button" className="sm-btn ac-filter-toggle" aria-label="筛选"
          ref={trigger} aria-expanded={expanded} aria-controls={panelId}
          aria-describedby={applied.length ? panelId + '-description' : undefined}
          onClick={() => {
            if (expanded) closeFilters()
            else {
              setExpanded(true)
              requestAnimationFrame(() => stateSelect.current?.focus({ preventScroll: true }))
            }
          }}>
          筛选{!!applied.length && <span>{applied.length}</span>}<IconChevron size={14}/>
        </button> : stateField}
      </div>
      {props.extraFilters && <>
        <div id={panelId} role="group" aria-label="账号筛选条件" hidden={!expanded} className="ac-filter-panel">
          <div className="ac-facets">{stateField}{props.extraFilters}</div>
          <div className="ac-filter-actions">
            <button className="sm-btn sm-btn--ghost" type="button" disabled={!applied.length} onClick={reset}>重置筛选</button>
            <button className="sm-btn" type="button" onClick={closeFilters}>收起筛选</button>
          </div>
        </div>
        {(!!applied.length || props.query.trim()) && <div className="ac-filter-report">
          <span role="status" id={panelId + '-description'}>
            {applied.length ? '已选 ' + applied.length + ' 项 · ' + applied.join('、') + ' · ' : ''}
            {!props.pageStatus && <>匹配 {props.matched ?? rows.length} / {props.total ?? rows.length}</>}
          </span>
          {!expanded && !!applied.length && <button type="button" className="sm-btn sm-btn--ghost" onClick={reset}>重置筛选</button>}
        </div>}
      </>}
      <div className="ac-items" role="group" aria-label={label}>
        {rows.map((row, index) => <Fragment key={row.id}>
          {props.groupHeader && rows[index - 1]?.platform !== row.platform && <div className="ac-group">
            <span>{props.groupHeader(row.platform)}</span>
            {props.onCreate && <button className="sm-btn sm-btn--ghost" disabled={props.disabled}
              aria-label={'新增' + props.groupHeader(row.platform) + '账号'} onClick={() => props.onCreate?.(row.platform)}>
              <IconPlus size={14} />新增
            </button>}
          </div>}
          <button className="ac-row" aria-current={current === row.id}
            disabled={props.disabled} onClick={() => props.onChoose(row.id)} title={row.title + ' · ' + row.id}>
            <PlatformMark platform={row.platform} />
            <span className="ac-name"><strong>{row.title}</strong><span>{row.subtitle}</span>
              {row.preview && <span className="ac-preview" title={row.preview}>{row.preview}</span>}</span>
            {row.status}
            <IconChevron className="ac-more" size={15} />
          </button>
        </Fragment>)}
        {props.pageStatus}
        {!props.pageStatus && !rows.length && <div className="ac-empty" role="status">
          没有匹配的{label}
          <button className="sm-btn" onClick={() => { onQuery(''); onFilter('all'); props.onReset?.(); list.current?.querySelector('input')?.focus() }}>清除筛选</button>
        </div>}
      </div>
      {props.paging}
    </div>
    <section tabIndex={-1} className="ac-detail" aria-label={label + '详情'} ref={detail}>
      <button className="ac-back sm-btn sm-btn--ghost" onClick={onBack}><IconChevron size={15} /> 返回{label}列表</button>
      {props.children}
    </section>
  </div>
}
