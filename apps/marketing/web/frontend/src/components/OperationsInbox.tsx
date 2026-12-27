/** Inspect scoped tasks. Only the owning screen can run an operation. */
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { mediaUrl } from '../lib/api'
import { pageKey, type Feed as Data } from '../lib/attention'
import { useAttentionFeed, type WatchControl } from './useAttentionFeed'
import { AttentionControls, AttentionList } from './InboxAttention'
import { pushPage } from '../lib/pageNavigation'
import {
  blankInbox, checkAction, checks, domains, loadPreview, priority, queues, rowSummary, states,
  taskAction, taskKey, taskTitle, taskNext, taskSource, taskVersion, type InboxView, type Preview, type Queue, type Task,
} from '../lib/operationsInbox'
import { PLATFORMS } from '../lib/publicationPlatforms'
import { IconAlgorithmUpdates, IconArchive, IconBookmark, IconCalendar, IconChart, IconChevron, IconEdit, IconFile, IconIdea, IconLayers, IconPublish, IconRefresh, IconSearch } from './icons'
import { rememberInbox, resumeInbox, type Reading } from './inboxResume'
import './OperationsInbox.css'

function moment(value: string, short = false) {
  if (!value || !value.includes('T') || !Number.isFinite(Date.parse(value))) return value
  const at = new Date(value)
  if (!short) return at.toLocaleString('zh-CN', { month:'long', day:'numeric', hour:'2-digit', minute:'2-digit', hour12:false, year:at.getFullYear() !== new Date().getFullYear() ? 'numeric' : undefined })
  const now = new Date()
  if (at.toDateString() === now.toDateString()) return at.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false })
  return at.toLocaleDateString('zh-CN', { year: at.getFullYear() === now.getFullYear() ? undefined : 'numeric', month: 'numeric', day: 'numeric' })
}

const platformName = (key: string) => PLATFORMS.find(item => item.key === key)?.label || key

function accountLabel(data: Data) {
  const account = data.selected
  if (!account) return '本地工作区'
  return account.displayName || platformName(account.platform)
}

function source(task: Task, account?: string) {
  const label = task.draftReceipt ? '历史存稿' : domains[task.kind]
  const origin = taskSource(task)
  return [origin && task.kind === 'schedule' ? '' : label, origin, account ? '' : platformName(task.platform),
    taskVersion(task)].filter(Boolean).join(' · ')
}

function ReceiptClues({ clues }: { clues: Data['receiptClues'] }) {
  if (!clues) return null
  return Object.entries(clues).map(([platform, counts]) => <small key={platform}>
    {platformName(platform)} · {[
      counts.withWorkId && `有作品号 ${counts.withWorkId} 条，核对原账号和作品`,
      counts.withoutWorkId && `无作品号 ${counts.withoutWorkId} 条，找回原账号和平台凭证`,
    ].filter(Boolean).join(' · ')}
  </small>)
}

function TaskRow({ task, account, active, open }: { task: Task; account: string; active: boolean; open?: () => void }) {
  const { state, result } = rowSummary(task)
  const title = taskTitle(task)
  const activity = task.context?.活动名称
  const Mark = task.kind==='feedback' ? IconChart : ['version','manuscript','art'].includes(task.kind) ? IconFile :
    ['signal','decision','radar','capture'].includes(task.kind) ? IconIdea :
      ['calendar','schedule'].includes(task.kind) ? IconCalendar :
        ['publication','delivery','creative'].includes(task.kind) ? IconPublish : IconLayers
  return <li>
    <button className="oi-read" type="button" disabled={!open} data-selected={active} aria-current={active ? 'true' : undefined} onClick={open}>
      <span className="oi-row-icon" data-kind={task.kind}><Mark size={17}/></span>
      <span className="oi-line">{task.followed && <span title={task.attentionDue ? '关注有更新' : '已关注'}
        className="oi-mark" data-changed={!!task.attentionDue}><IconBookmark size={15}/></span>}
      <span className="oi-heading">{title}</span>
      {task.at && <time dateTime={task.at} title={moment(task.at)}>{moment(task.at, true)}</time>}</span>
      <span className="oi-line">
        <span className="oi-row-result">
          <span className="oi-state" data-state={task.status}>{state}</span>
          <span className="oi-sub">{source(task, account)}
            {activity && !title.includes(activity) && ' · ' + activity}</span>
        </span>
        <IconChevron size={15} />
      </span>
      {task.kind === 'publication' && task.context?.作品线索
        ? <span className="oi-row-note">{task.context.作品线索} · {task.context.历史观测}</span>
        : result && <span className="oi-row-note">{result}</span>}
    </button>
  </li>
}

function ManuscriptExcerpt({ data, task }: { data: Data; task: Task }) {
  const [preview, setPreview] = useState<Preview>()
  const [error, setError] = useState('')
  const [failedImage, setFailedImage] = useState(false)
  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    loadPreview(data, task, signal).then((value) => {
      if (signal.aborted) return
      setError('')
      setPreview(value)
    })
      .catch(() => { if (!signal.aborted) setError('这版稿件暂时无法预览，请刷新任务核对。') })
    return () => controller.abort()
  }, [data, task])
  if (error) return <p role="status">{error}</p>
  if (!preview) return <p role="status">正在读取这版稿件…</p>
  return <section className="oi-excerpt" aria-label="当前版本摘录">
    <h3 className="sm-section-title">正文摘录</h3>
    {preview.image && !failedImage && <figure>
      <img src={mediaUrl(preview.image)} onError={() => setFailedImage(true)} alt={preview.role} />
      <figcaption>{preview.role}</figcaption>
    </figure>}
    {preview.excerpt && <p>{preview.excerpt}{preview.truncated && '…'}</p>}
    {(preview.imageIssue || failedImage) && <p role="status">{preview.imageIssue || '配图暂不可用，请到工作室核对。'}</p>}
  </section>
}

function Receipts({ task }: { task: Task }) {
  const ids = [
    ['记录编号', task.id], ['线索版本', task.kind === 'signal' ? task.revision : undefined], ['操作编号', task.operationId], ['请求编号', task.requestId],
    ['原版标识', task.revision && !/^[1-9]\d*$/.test(task.revision) ? task.revision : undefined],
    ['关联对象', task.reference], ['账号授权版本', task.generation], ...Object.entries(task.context ?? {}),
    ['流程曾用名', task.aliases?.join('、')],
  ].filter(([, value]) => value !== null && value !== undefined && value !== '')
  return <details className="oi-receipts">
    <summary><IconChevron size={15} />查看操作记录</summary>
    <dl>{ids.map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}</dl>
    {task.deliveries?.map((d, index) => <p key={index}>
      原定 {moment(d.scheduledAt)} · {d.deliveredAt ? '投递于 ' + moment(d.deliveredAt) : '尚未确认投递'}
      <br />调度 {d.scheduleId} · 消息 {d.messageId || '待核对'}
    </p>)}
  </details>
}

function DraftReceipt({ receipt, pending, named }: {
  receipt: NonNullable<Task['draftReceipt']>
  pending: boolean
  named: boolean
}) {
  const [feedback, setFeedback] = useState('')
  async function copy() {
    if (!receipt.number) return
    try {
      await navigator.clipboard.writeText(receipt.number)
      setFeedback('已复制草稿编号')
    } catch {
      setFeedback('请选中草稿编号复制')
    }
  }
  return <>
    <section className="oi-checks">
      <h3 className="sm-section-title">存草稿回执</h3>
      <p>平台当时已确认存稿。{pending && '本地记录仍待补记。'}</p>
      <dl>
        {receipt.recordedAt && <div><dt>本地记录时间</dt>
          <dd><time dateTime={receipt.recordedAt}>{moment(receipt.recordedAt)}</time></dd></div>}
        {receipt.number && <div><dt>草稿编号</dt><dd className="sm-actions">
          <span>{receipt.number}</span>
          <button className="sm-btn sm-btn--ghost" type="button" onClick={copy}>复制编号</button>
          {feedback && <span role="status">{feedback}</span>}
        </dd></div>}
      </dl>
    </section>
    <section className="oi-checks">
      <h3 className="sm-section-title">当前线上状态 · 未核实</h3>
      <p>文章发表后可能不再出现在草稿箱。请到{named ? '本账号' : '原存稿账号'}后台，按标题查找草稿箱和发表记录，核对实际发表的版本。</p>
    </section>
  </>
}

function TaskPanel({ data, task, close, find, embedded, control, stale }: {
  stale: boolean
  control: WatchControl
  data: Data
  task: Task
  close?: () => void
  find: (value: string, relation?: string) => void
  embedded: boolean
}) {
  const context = task.context ?? {}
  const related = ['活动', '工作', '选题', '运行'].filter(key => context[key] && !context[key].includes('、'))
  const facts = Object.entries(task.checks ?? {})
  const actionable = !!task.checks?.approval
  const display = rowSummary(task)
  const showReason = task.status === 'unknown' || (task.result !== states[task.status] &&
    !facts.some(([, text]) => text === task.result))
  const trail = context.活动名称 || context.流程名称 || context.选题名称
  const account = data.selected
  const timeLabel = ['creative', 'calendar', 'capture'].includes(task.kind) ? '计划日期' : '更新于'
  const title = useRef<HTMLHeadingElement>(null)
  const target = taskAction(task)
  const href = target.startsWith('#/publish/receipt/') ? target + '?from=' +
    (embedded ? 'dashboard' : 'tasks') + (close ? '-detail' : '') : target
  const action = stale ? <button type="button" disabled className="sm-btn sm-btn--primary">{taskNext(task)}</button>
    : <a className="sm-btn sm-btn--primary" data-resume="action" href={href}>{taskNext(task)}<IconChevron size={16} /></a>
  useLayoutEffect(() => {
    if (close) title.current?.focus({ preventScroll: true })
  }, [close])
  return <article className="oi-panel" aria-labelledby="oi-title">
    <header className="oi-line">
      {close ? <button className="sm-btn sm-btn--ghost oi-back" type="button" onClick={close}>
        <IconChevron size={16} />{embedded ? '任务总览' : '任务收件箱'}
      </button> : <span className="oi-sub">{source(task)}</span>}
      <div className="sm-actions">
        {actionable ? close && <span className="oi-sub">{source(task)}</span>
          : <span className="oi-state" data-state={task.status}>{display.state}</span>}
        {!close && action}
      </div>
    </header>
    <div className="oi-detail">
      <div className="oi-intro">
        {close && !actionable && <p className="oi-sub">{source(task)}</p>}
        <h2 id="oi-title" tabIndex={-1} ref={title}>{taskTitle(task)}</h2>
        <dl className="oi-properties">
          <div><dt>账号</dt><dd>{accountLabel(data)}</dd></div>
          {trail && task.title !== trail && <div><dt>{context.活动名称 ? '所属活动' : context.流程名称 ? '工作流' : '选题'}</dt><dd>{trail}</dd></div>}
          {task.at && !task.draftReceipt && <div><dt>{timeLabel}</dt><dd><time dateTime={task.at}>{moment(task.at)}</time></dd></div>}
          {context.截止 && <div><dt>截止时间</dt><dd>{moment(context.截止)}</dd></div>}
        </dl>
      </div>
      {task.draftReceipt ? <DraftReceipt receipt={task.draftReceipt} pending={task.status === 'waiting'} named={!!account} />
        : showReason && <section className="oi-reason" data-urgent={priority(task) < 2}>
          <p>{display.result || task.result}</p>
          {task.kind === 'publication' && context.作品线索 && <>
            <p>历史观测 · {context.历史观测}（{context.观测来源}，{context.观测时间 === '未记录' ? '时间未记录' : moment(context.观测时间)}）</p>
            <p>{context.作品线索} · {context.查回条件}</p>
            <p>{context.下一步}</p>
          </>}
          {task.status === 'unknown' && <p>请先查明上次提交的结果，避免重复提交或计费。</p>}
        </section>}
      {stale ? control.issue && <p role="alert">{control.issue}</p> :
        <AttentionControls data={data} task={task} control={control}/>}
      {!!facts.length && <section className="oi-checks">
        <h3 className="sm-section-title">稿件检查</h3>
        <dl>{facts.map(([key, text]) => {
          const name = checks[key as keyof typeof checks]
          const href = !stale && checkAction(task, key)
          return <div key={key}>
            <dt>{name}</dt>
            <dd>{href ? <a href={href} aria-label={name + '，' + text}>{text}<IconChevron size={15} /></a> : text}</dd>
          </div>
        })}</dl>
      </section>}
      {task.kind === 'manuscript' && <ManuscriptExcerpt data={data} task={task} />}
      {!stale && !!task.outputs?.length && <section className="oi-links"><h3 className="sm-section-title">入库稿件</h3>
        {task.outputs.map(o => <a key={o.id} href={o.target}>{o.title}<IconChevron size={15}/></a>)}</section>}
      {!stale && task.origin && <a data-resume="origin" href={task.origin}>
        查看来源工作流{context.流程名称 && ' · ' + context.流程名称}</a>}
      {!stale && related.length > 0 && <div className="oi-related">
        <span>相关任务</span>
        {related.map(key => <button key={key} type="button" className="sm-btn sm-btn--ghost"
          onClick={() => find(context[key], key)}>同一{key === '工作' ? '作品' : key}<IconChevron size={14}/></button>)}
      </div>}
      <Receipts task={task} />
    </div>
    {close && <footer className="sm-action-bar">{action}</footer>}
  </article>
}

type Filters = Pick<InboxView, 'kind' | 'status' | 'platform'>
const emptyFilters: Filters = { kind: '', status: '', platform: '' }

function FilterFields({ data, value, change }: {
  data?: Data
  value: Filters
  change: (next: Filters) => void
}) {
  const platforms = data?.platforms ?? []
  const { kind, status, platform } = value
  return <>
    <label><span>任务来源</span>
      <select className="sm-field" aria-label="任务来源" value={kind} onChange={event => change({ kind: event.target.value, status, platform })}>
        <option value="">全部来源</option>
        {data?.sources.map(source => <option key={source} value={source}>{domains[source]}</option>)}
      </select>
    </label>
    <label><span>任务状态</span>
      <select className="sm-field" aria-label="任务状态" value={status} onChange={event => change({ kind, status: event.target.value, platform })}>
        <option value="">全部状态</option>
        {Object.entries(states).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </select>
    </label>
    <label><span>发布平台</span>
      <select className="sm-field" aria-label="发布平台" value={platform} onChange={event => change({ kind, status, platform: event.target.value })}>
        <option value="">全部平台</option>
        {platforms.map(key => <option key={key} value={key}>{platformName(key)}</option>)}
      </select>
    </label>
  </>
}

function FilterSheet({ data, value, close, apply }: {
  data?: Data
  value: Filters
  close: () => void
  apply: (next: Filters) => void
}) {
  const [draft, setDraft] = useState<Filters>({ kind: value.kind, status: value.status, platform: value.platform })
  const ref = useRef<HTMLDialogElement>(null)
  useLayoutEffect(() => {
    const dialog = ref.current!
    dialog.showModal()
    return () => dialog.close()
  }, [])
  return <dialog className="oi-sheet" id="oi-filters" ref={ref} aria-label="筛选任务" onCancel={close}
    onClick={(event) => { if (event.target === event.currentTarget) close() }}>
    <div>
      <header className="oi-line">
        <h2 className="sm-section-title">筛选任务</h2>
        <button type="button" className="sm-btn sm-btn--ghost" onClick={close}>取消</button>
      </header>
      <FilterFields data={data} value={draft} change={setDraft} />
      <footer className="sm-actions">
        <button type="button" className="sm-btn" onClick={() => setDraft(emptyFilters)}>重置</button>
        <button type="button" className="sm-btn sm-btn--primary" onClick={() => { apply(draft); close() }}>查看结果</button>
      </footer>
    </div>
  </dialog>
}

export default function OperationsInbox({ embedded = false }: { embedded?: boolean } = {}) {
  const [view, setView] = useState<Reading>(blankInbox)
  const [sheet, setSheet] = useState(false)
  const [narrow, setNarrow] = useState(() => window.innerWidth < 800)
  const page = embedded ? 'dashboard' : 'tasks'
  const base = '#/' + page
  const detailHash = base + '/detail'
  const [detail, setDetail] = useState(() => location.hash === detailHash)
  const root = useRef<HTMLElement>(null)
  const list = useRef<HTMLDivElement>(null)
  const reading = useRef<Reading>(blankInbox)
  const returning = useRef(true)
  const reveal = useRef(false)
  const historyFocus = useRef(false)
  const search = useRef<HTMLInputElement>(null)
  const { query, kind, status, platform, filters, queue, limit } = view

  useLayoutEffect(() => {
    if (!root.current) return
    setNarrow(root.current.clientWidth < 780)
    const observer = new ResizeObserver(([entry]) => {
      const compact = entry.contentRect.width < 780
      setNarrow(compact)
      if (!compact) setSheet(false)
    })
    observer.observe(root.current)
    return () => observer.disconnect()
  }, [])

  const { data, error, loading, checkedAt, watchControl, loadedKey, refresh } =
    useAttentionFeed(embedded, (next) => {
      reading.current = next.view
      setDetail(next.detail)
      setView(next.view)
    }, () => {
      setSheet(false)
      reveal.current = false
      reading.current = blankInbox
      setView(blankInbox)
    }, reading, view)
  const save = useCallback((next: Reading, scrolling = false) => {
    if (!data || !([base, base + '/', detailHash].includes(location.hash) || embedded && ['', '#/'].includes(location.hash))) return
    reading.current = next
    rememberInbox(data, embedded, next, location.hash === detailHash, scrolling)
  }, [base, data, detailHash, embedded])
  useEffect(() => {
    const visit = () => {
      setSheet(false)
      setDetail(location.hash === detailHash)
      if (data) setView(resumeInbox(data, embedded).view)
    }
    window.addEventListener('hashchange', visit)
    return () => window.removeEventListener('hashchange', visit)
  }, [data, detailHash, embedded])

  // Close a stale filter sheet before the previous selection can be painted again.
  if (error && sheet) setSheet(false)

  const inSync = !!data && pageKey(view) === loadedKey
  const found = inSync ? data.items : []
  const index = view.selected ? found.findIndex(item => taskKey(item) === view.selected) : -1
  const missing = inSync && !!view.selected && index < 0
  const outside = missing && data.outside
  const selected = view.selected ? found[index] : !narrow ? found[0] : undefined
  const visibleLimit = Math.max(limit, index + 1)
  const showDetail = !!selected && (!narrow || detail)
  const showList = !narrow || !showDetail
  const noTasks = !error && data && !missing && !data.total && !data.follows.length && !data.unavailable.length && !query && !kind &&
    !status && !platform
  const older = inSync ? data.olderReceipts : null
  const filterCount = [kind, status, platform].filter(Boolean).length
  const expanded = narrow ? sheet : filters
  const relationLabel = view.relation === '工作' ? '作品' : view.relation
  const setFilters = (next: Filters) => {
    if (next.kind !== kind || next.status !== status || next.platform !== platform) {
      update({ ...next, queue: next.status !== status ? 'all' : queue })
    }
  }
  const update = (patch: Partial<Reading>) => setView(previous =>
    ({ ...previous, top: 0, limit: 40, selected: '', detailTop: 0, receipts: false, fromList: false,
      cursor:'', branch: patch.queue && patch.queue !== 'followed' ? '' : previous.branch,
      updatesOnly: patch.queue ? false : previous.updatesOnly, receiptHistory: patch.queue ? false : previous.receiptHistory, ...patch }))
  const open = (task: Task) => {
    if (showDetail && task === selected) return
    const next = { ...view, selected: taskKey(task), detailTop: 0, receipts: false, top: list.current?.scrollTop ?? 0 }
    save(next)
    if (narrow) {
      next.fromList = location.hash !== detailHash
      if (!pushPage(page, detailHash)) return
      setDetail(true)
    }
    setView(next)
  }
  const back = useCallback(() => {
    if (view.fromList && history.length > 1) history.back()
    else if (pushPage(page, base)) setDetail(false)
  }, [base, page, view.fromList])
  // A pending follow change can disable the focused button and return focus to the body.
  useEffect(() => {
    if (!showDetail || !narrow) return
    const escape = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented || event.target !== document.body ||
        document.querySelector('dialog[open], [aria-modal="true"], .settings-overlay, .overlay')) return
      event.preventDefault()
      back()
    }
    window.addEventListener('keydown', escape)
    return () => window.removeEventListener('keydown', escape)
  }, [showDetail, narrow, back])
  const find = (value: string, relation?: string) => {
    if (detail && !pushPage(page, base)) return
    setDetail(false)
    setView({ ...blankInbox, query: value, relation })
    requestAnimationFrame(() => (relation ? root.current?.querySelector<HTMLButtonElement>('.oi-scope') : search.current)?.focus())
  }
  useLayoutEffect(() => {
    const sameVersion = selected && taskKey(selected) === view.selected && selected.revision === view.detailRevision
    save({ ...view, selected: selected ? taskKey(selected) : view.selected, limit: visibleLimit,
      detailRevision: selected?.revision, detailTop: sameVersion ? view.detailTop : 0, receipts: sameVersion && view.receipts })
    if (historyFocus.current && inSync) {
      historyFocus.current = false
      const target = root.current?.querySelector<HTMLElement>(view.receiptHistory ? '.oi-history-head button' : '.oi-past')
      if (document.activeElement === document.body) (target ?? search.current)?.focus()
    }
    if (returning.current && inSync) {
      returning.current = false
      if (sameVersion && view.resume && showDetail) {
        root.current?.querySelector<HTMLElement>('[data-resume="' + view.resume + '"]')?.focus({ preventScroll: true })
      } else if (view.selected && showList) {
        list.current?.querySelector<HTMLElement>('[data-selected=true]')?.focus({ preventScroll: true })
      }
    }
    if (list.current && showList) {
      list.current.scrollTop = view.top
      if (narrow && view.selected && !detail && document.activeElement === document.body) {
        list.current.querySelector<HTMLElement>('[data-selected=true]')?.focus({ preventScroll: true })
      }
      if (reveal.current && index >= 0) {
        reveal.current = false
        list.current.querySelector<HTMLElement>('[data-selected=true]')?.scrollIntoView({ block: 'nearest' })
      }
    }
    const panel = root.current?.querySelector<HTMLElement>('.oi-detail')
    if (!panel) return
    const receipts = panel.querySelector<HTMLDetailsElement>('.oi-receipts')
    const toggle = () => save({ ...reading.current, receipts: receipts?.open }, true)
    receipts?.addEventListener('toggle', toggle)
    const detach = () => receipts?.removeEventListener('toggle', toggle)
    if (!sameVersion) return detach
    if (receipts) receipts.open = !!view.receipts
    const top = view.detailTop ?? 0
    if (!top) return detach
    // The manuscript preview can extend the panel after the initial layout.
    const observer = new ResizeObserver(() => {
      panel.scrollTop = top
      if (panel.scrollTop >= top - 1) observer.disconnect()
    })
    panel.scrollTop = top
    for (const child of Array.from(panel.children)) observer.observe(child)
    const stop = () => observer.disconnect()
    panel.addEventListener('wheel', stop)
    panel.addEventListener('touchstart', stop)
    panel.addEventListener('keydown', stop)
    return () => {
      stop()
      detach()
      panel.removeEventListener('wheel', stop)
      panel.removeEventListener('touchstart', stop)
      panel.removeEventListener('keydown', stop)
    }
  }, [data, showList, view, narrow, detail, selected, visibleLimit, save, index, inSync, showDetail])
  return <section ref={root} onKeyDown={(event) => {
    if (event.defaultPrevented) return
    const node = event.target as HTMLElement
    if (event.key === 'Escape' && node.closest('.oi-panel') && !node.closest('dialog, input, textarea, select')) {
      event.preventDefault()
      if (narrow) back()
      else list.current?.querySelector<HTMLElement>('[data-selected=true]')?.focus()
    }
    if (!narrow && event.key === 'Enter' && node.matches('.oi-read:enabled')) {
      event.preventDefault()
      node.click()
      requestAnimationFrame(() => root.current?.querySelector<HTMLElement>('.oi-panel [data-resume="action"]')?.focus())
    }
  }} onScrollCapture={(event) => {
    const node = event.target as HTMLElement
    if (node === list.current) save({ ...reading.current, top: node.scrollTop }, true)
    if (node.classList?.contains('oi-detail')) save({ ...reading.current, detailTop: node.scrollTop }, true)
  }} onClickCapture={(event) => {
    const link = (event.target as HTMLElement).closest<HTMLElement>('a, [data-resume]')
    if (link) save({ ...reading.current, top: list.current?.scrollTop ?? reading.current.top,
      resume: link.dataset.resume, detailTop: root.current?.querySelector('.oi-detail')?.scrollTop })
  }} className="oi" data-stale={!!error} data-embedded={embedded} data-narrow={narrow} aria-label={embedded ? '任务总览' : '任务收件箱'}>
    {error && <div className="oi-line oi-connection">
      <div role="alert">{error}
        {!!checkedAt && <div className="oi-sub">上次同步 <time dateTime={new Date(checkedAt*1000).toISOString()}>{moment(new Date(checkedAt*1000).toISOString())}</time></div>}
      </div>
      <button type="button" className="sm-btn" disabled={loading} onClick={refresh}>{loading ? '核对中…' : '重新核对'}</button>
    </div>}
    {noTasks && <div className="oi-start">
      <IconEdit size={24} />
      <h2>{data.selected ? '「' + accountLabel(data) + '」暂无任务' : '本地工作区暂无任务'}</h2>
      <p>从选题开始写稿，或直接打开稿件工作室。待审核的稿件和需要你确认的任务会显示在这里。</p>
      <div className="sm-actions">
        <a className="sm-btn sm-btn--primary" href="#/manuscripts">打开稿件工作室</a>
        {!data.selected && <a className="sm-btn" href="#/accounts">添加经营账号</a>}
        <a className="sm-btn" href={embedded ? '#/dashboard/content' : '#/ideas'}>{embedded ? '创作工具' : '打开选题库'}</a>
      </div>
      <button type="button" className="sm-btn sm-btn--ghost" disabled={loading} onClick={refresh}>
        <IconRefresh size={16} />{loading ? '正在刷新…' : '刷新任务'}
      </button>
    </div>}
    {showList && !noTasks && <div className="oi-board">
      {!data && loading && <p className="oi-initial" role="status">正在核对任务记录…</p>}
      <div className="oi-controls" inert={!!error || !data}>
        <header className="oi-line">
          {!embedded && <h1 className="page-title sm-mobile-title">任务收件箱</h1>}
          <div className="oi-queues" role="group" aria-label="任务队列">
            {(Object.keys(queues) as Queue[]).map(key => <button type="button" key={key} aria-pressed={queue === key}
              data-alert={key === 'followed' && data?.follows.some(f=>f.alert)}
              onClick={() => update({ ...(view.receiptHistory ? emptyFilters : {}), queue: key, branch:'' })}>{queues[key]} <span>{data?.counts[key] ?? '–'}</span></button>)}
          </div>
        </header>
        <div className="oi-search">
          {view.relation ? <button type="button" className="sm-btn oi-scope" onClick={() => find('')}
            aria-label={'清除同一' + relationLabel + '筛选'}>
            同一{relationLabel} <span aria-hidden="true">×</span></button> :
            <label><IconSearch size={16} /><input type="search" ref={search} aria-label="搜索任务"
              placeholder={view.receiptHistory?'在待核记录中搜索':'搜索任务、稿件或编号'} maxLength={256} value={query}
              onChange={event => update(view.receiptHistory ? { query:event.target.value }
                : { query:event.target.value, queue: 'all' })} /></label>}
          {view.receiptHistory ? <select className="sm-field oi-history-platform" aria-label="待核平台"
            value={platform} onChange={e=>update({ platform:e.target.value })}>
            <option value="">全部平台</option>
            {data?.receiptPlatforms?.map(p=><option key={p} value={p}>{platformName(p)}</option>)}
          </select> : <button type="button" className="sm-btn sm-btn--ghost" disabled={!data} aria-controls={expanded ? 'oi-filters' : undefined}
            aria-expanded={expanded} aria-haspopup={narrow ? 'dialog' : undefined} data-filtered={filterCount > 0}
            onClick={() => narrow ? setSheet(true) : setView({ ...reading.current, filters: !filters, top: list.current?.scrollTop ?? 0 })}>
            <IconAlgorithmUpdates size={16} />筛选{filterCount > 0 && ' ' + filterCount}
          </button>}
          <button className="sm-btn sm-btn--ghost oi-icon" type="button" disabled={loading} aria-label="刷新任务" title="刷新任务" onClick={refresh}>
            <IconRefresh size={17} />
          </button>
        </div>
        {narrow ? sheet && <FilterSheet data={data} value={view} close={() => setSheet(false)} apply={setFilters} />
          : filters && <div className="oi-filters" id="oi-filters">
            <FilterFields data={data} value={view} change={setFilters} />
            <button type="button" className="sm-btn sm-btn--ghost" onClick={() => setFilters(emptyFilters)}>重置</button>
          </div>}
        {view.receiptHistory && <div className="oi-history-head">
          <button type="button" className="sm-btn sm-btn--ghost oi-back" onClick={() => {
            historyFocus.current = true
            update({ ...emptyFilters,receiptHistory:false,query:'',filters:false })
          }}><IconChevron size={15}/>返回任务</button>
          <span>较早的待核操作{inSync ? ' · '+data.resultCount : ''}</span>
        </div>}
        {!older && inSync && <ReceiptClues clues={data.receiptClues} />}
        {missing && <p role="status">上次查看的任务已不在当前列表。
          {outside ? <button type="button" className="sm-btn sm-btn--ghost" onClick={() => {
            const fromList = narrow && !detail
            if (fromList && !pushPage(page, detailHash)) return
            if (fromList) setDetail(true)
            reveal.current = true
            setView({ ...blankInbox, selected: view.selected, fromList })
          }}>在全部任务中查看</button>
            : <button type="button" className="sm-btn sm-btn--ghost" onClick={() => find('')}>查看全部任务</button>}
        </p>}
        {data && loading && <p role="status">正在核对任务记录…</p>}
        {!!checkedAt && !loading && !error && <div className="oi-line oi-stamp">
          <span>已同步 {moment(new Date(checkedAt*1000).toISOString(),true)}</span>
          {!!data?.due && queue !== 'followed' &&
            <button type="button" onClick={()=>setView({ ...blankInbox,queue:'followed',updatesOnly:true })}>{data.due} 条关注更新</button>}
          {data && queue === 'followed' && (data.matchingUpdates>0 || view.updatesOnly) &&
            <button type="button" aria-pressed={!!view.updatesOnly} onClick={()=>update({ updatesOnly:!view.updatesOnly })}>
              {view.updatesOnly ? '查看全部关注' : '只看更新 · ' + data.matchingUpdates}
            </button>}
        </div>}
        {!!data?.unavailable.length && <p role="alert">{data.unavailable.map(key => domains[key]).join('、')}部分记录无法读取，请刷新核对</p>}
      </div>
      <div className="oi-results" ref={list}>
        {older && <button type="button" className="oi-past" disabled={!!error} onClick={() => {
          historyFocus.current = true
          update({ receiptHistory:true,filters:false })
        }}>
          <IconArchive size={17}/>
          <span>
            <strong>较早的待核发布 · {older.total} 条</strong>
            <small>超过 {older.days} 天</small>
          </span>
          <IconChevron size={16}/>
        </button>}
        {data && queue === 'followed' && <div inert={!!error}>
          <AttentionList data={data} control={watchControl} select={branch=>update({ branch })}/>
        </div>}
        {!error && data && inSync && !found.length && (queue !== 'followed' || !!data.follows.length) && <div className="oi-empty" role="status">
          {view.receiptHistory ? '当前范围没有匹配的待核操作。' : view.updatesOnly ? '此范围暂无新的提醒。' : query || kind || status || platform ? <>没有匹配的任务。<button className="sm-btn sm-btn--ghost" onClick={() => find('')}>清除筛选</button></>
            : queue !== 'all' ? <>当前队列为空。<button className="sm-btn sm-btn--ghost" onClick={() => update({ queue: 'all' })}>查看全部</button></>
              : '暂时无法确认全部任务，请刷新后核对'}
        </div>}
        <ul aria-label={queues[queue]} onKeyDown={(event) => {
          if (event.key !== 'ArrowUp' && event.key !== 'ArrowDown') return
          const row = (event.target as HTMLElement).closest('li')
          const next = event.key === 'ArrowDown' ? row?.nextElementSibling : row?.previousElementSibling
          if (next) {
            event.preventDefault()
            next.querySelector('button')?.focus()
          }
        }}>{found.slice(0, visibleLimit).map(task => <TaskRow key={taskKey(task)}
            task={task} account={data?.selected?.displayName || ''}
            active={narrow ? taskKey(task) === view.selected : task === selected} open={error ? undefined : () => open(task)} />)}</ul>
        {data && inSync && (data.next || data.previous) && <div className="oi-pagination">
          <button type="button" className="sm-btn" disabled={!data.previous || loading || !!error}
            onClick={() => update({ cursor:data.previous })}>上一页</button>
          <span>{data.offset+1}–{data.offset+found.length} / {data.resultCount}</span>
          <button type="button" className="sm-btn" disabled={!data.next || loading || !!error}
            onClick={() => update({ cursor:data.next })}>下一页</button>
        </div>}
      </div>
    </div>}
    {data && selected && showDetail && <TaskPanel
      key={JSON.stringify([data.accountId,data.bindingGeneration,taskKey(selected),selected.revision])} data={data} task={selected}
      close={narrow ? back : undefined} find={find} embedded={embedded} control={watchControl} stale={!!error} />}
    {!narrow && !selected && !noTasks && !error && <div className="oi-empty">{loading ? '正在读取任务…' : '选择任务查看详情'}</div>}
  </section>
}
