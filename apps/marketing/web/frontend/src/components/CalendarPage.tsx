// Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
import { openSavedIdea } from './discovery'
import { ZoneChoice } from './IdeaTimeZone'
import { scheduleStamp } from './zonedDeadline'
import ManuscriptFeedback from './ManuscriptFeedback'
import CalendarFeedback, { type FeedbackEntry } from './CalendarFeedback'
import CreativeCalendar, { type CreativeEntry } from './CreativeCalendar'
import type { CalendarManuscriptTarget, CalendarTarget } from '../lib/calendarNavigation'
import PlanningLinkFields from './PlanningLinkFields'
import { planPlatform, type PlanningAccount } from './planningAccount'
import ScheduleIdeaSource from './ScheduleIdeaSource'
import { Fragment, type DragEvent, useState, useEffect, useCallback, useMemo, useRef } from 'react'
import { fetchSchedule, createSchedule, updateSchedule, deleteSchedule, fetchScheduleContext, fetchScheduleHandoff, onAccountBindingChange, onAccountSelectionChange, request } from '../lib/api'
import type { ScheduleItem, ScheduleInput, ScheduleContext } from '../lib/api'
import { moveRestriction, moveSchedule } from './CalendarPageSchedule'
import './CalendarPage.css'
import { IconCalendar, IconTrash, IconChevron } from './icons'

const STATUS_META: Record<string, { label: string; color: string }> = {
  idea: { label: '选题', color: 'var(--text-tertiary)' },
  draft: { label: '草稿', color: 'var(--layer-plan)' },
  scheduled: { label: '待发', color: 'var(--layer-attribute)' },
  published: { label: '已发', color: 'var(--layer-publish)' },
}
function entryStatus(item: ScheduleItem) {
  if (item.kind === 'event') return '平台活动'
  if (item.status === 'published' && item.source === 'manual-receipt') return '人工登记 · 平台未核验'
  return STATUS_META[item.status]?.label
}
const REVIEW_COLORS = { pending: 'var(--cal-review-pending)', approved: 'var(--cal-review-approved)' }
const EVENT_COLOR = 'var(--layer-discover)'
const EVENT_TYPES = ['节日', '电商', '平台活动', '行业']
const SOURCE_LABEL: Record<string, string> = {
  chat: '对话页', 'publish-page': '发布页', manual: '手动', scheduler: '排期', 'manuscript-studio': '稿件工作室',
}
const PLATFORMS = ['小红书', '抖音', 'B站', '视频号', '快手', '公众号', '微博', '知乎', '今日头条', '掘金', '推特 X']
const SHARED = 'shared'
const scopeMatches = (id: string | undefined, choice: string) => !choice || (choice === SHARED ? !id : id === choice)
const WEEKDAYS = ['一', '二', '三', '四', '五', '六', '日']
type Filter = 'all' | 'content' | 'event'

function ymd(d: Date): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

function calendarDate(value?: string): string | undefined {
  const parts = typeof value === 'string' && value.match(/^(\d{4})([-/])(\d{1,2})\2(\d{1,2})$/)
  if (!parts || parts[1] === '0000') return undefined
  const date = `${parts[1]}-${parts[3].padStart(2, '0')}-${parts[4].padStart(2, '0')}`
  const utc = new Date(`${date}T00:00:00Z`)
  return Number.isFinite(utc.getTime()) && utc.toISOString().startsWith(date) ? date : undefined
}

const kindOf = (it: ScheduleItem) => (it.kind === 'event' ? 'event' : 'content')
const reviewLabel = (it: ScheduleItem) => it.manuscriptReviewPassed ? '审核已通过' : '待审核'
const calendarColor = (it: ScheduleItem) => (
  it.status === 'draft' && it.manuscriptReviewPassed !== undefined
    ? REVIEW_COLORS[it.manuscriptReviewPassed ? 'approved' : 'pending']
    : STATUS_META[it.status]?.color || 'var(--text-tertiary)'
)
const MAX_VISIBLE = 3   // 每格最多显示几条，超出折叠成「+N 更多」→ 点开当天详情
const EMPTY: ScheduleInput = {
  title: '', date: '', platform: '', time: '', status: 'idea', note: '',
  kind: 'content', url: '', source: 'manual', event_type: '', end_date: '',
}

function scheduleForm(item: ScheduleItem): ScheduleInput {
  return { ...EMPTY, ...item, date: calendarDate(item.date) ?? item.date,
    end_date: kindOf(item) === 'event' ? calendarDate(item.end_date) ?? item.end_date : item.end_date }
}

function manuscriptVersion(item: ScheduleItem, id: string): ScheduleItem | undefined {
  const version = item.manuscriptVersions?.find(option => option.id === id)
  if (!version) return item.manuscriptVariantId === id ? item : undefined
  return {
    ...item,
    manuscriptVariantId: id,
    manuscriptPublicationVariantId: id,
    manuscriptRevision: version.revision,
    manuscriptReviewPassed: version.reviewed,
    manuscriptStatusEditable: version.editable,
    title: version.title,
    platform: version.platform,
    accountId: version.accountId,
    status: version.status,
    date: version.date || item.date,
    url: version.url || '',
  }
}

function workHost(url: string) {
  try {
    const parsed = new URL(url)
    if (parsed.protocol === 'https:' && !parsed.username && !parsed.password) return parsed.hostname
  } catch { /* Incomplete link while editing. */ }
  return ''
}

export default function CalendarPage({ target, onTargetHandled, onResumeDraft, initialDay, manuscriptTarget }: {
  initialDay?: string
  target?: CalendarTarget
  manuscriptTarget?: CalendarManuscriptTarget
  onTargetHandled: () => void
  onResumeDraft: (item: ScheduleItem) => void
}) {
  const today = useMemo(() => new Date(), [])
  const openingDay = calendarDate(initialDay)
  const [cursor, setCursor] = useState(() => {
    const opened = openingDay ? new Date(openingDay + 'T00:00:00') : today
    return opened
  })
  const [filtersOpen, setFiltersOpen] = useState(false)
  const [selectedDay, setSelectedDay] = useState(openingDay || ymd(today))
  const [week, setWeek] = useState(false)
  const [allHours, setAllHours] = useState(false)
  const [dropTarget, setDropTarget] = useState('')
  const dragging = useRef<ScheduleItem | null>(null)
  const editor = useRef<HTMLDialogElement>(null)
  const [pane,setPane]=useState<'dates'|'planner'|'feedback'>(target?'planner':'dates')
  const [inspect,setInspect]=useState('')
  const showPlanner=pane==='planner'||!!target
  const calendarHome=useRef<HTMLDivElement>(null)
  const changePane=(view:typeof pane)=>{
    if(view!=='planner')setInspect('')
    setPane(view)
    calendarHome.current?.scrollTo({ top:0 })
  }
  const [previousTarget, setPreviousTarget] = useState(target)
  if (target !== previousTarget) {
    setPreviousTarget(target)
    if (target) {setInspect('');setPane('planner')}
  }
  const [feedbackItems, setFeedbackItems] = useState<FeedbackEntry[]>([])
  const [creativeItems,setCreativeItems]=useState<CreativeEntry[]>([])
  const [items, setItems] = useState<ScheduleItem[]>([])
  const [editing, setEditing] = useState<ScheduleItem | null>(null)   // 现有项
  const [form, setForm] = useState<(ScheduleInput & { id?: string }) | null>(null) // 弹窗表单（null=关闭）
  const [saving, setSaving] = useState(false)
  const [pendingCheck, setPendingCheck] = useState<'update' | 'delete'>()
  const [loadError, setLoadError] = useState('')
  const [formError, setFormError] = useState('')
  const [filter, setFilter] = useState<Filter>('all')
  const [accountFilter, selectFilter] = useState('')
  const [account, setAccount] = useState<PlanningAccount>()
  const [manuscriptQuery, setManuscriptQuery] = useState('')
  const [scheduleLoaded, setScheduleLoaded] = useState(false)
  const [openedManuscript, setOpenedManuscript] = useState(false)

  const [ctx, setCtx] = useState<ScheduleContext | null>(null)
  const [contextError, setContextError] = useState('')
  const [downloadingHandoff, setDownloadingHandoff] = useState(false)
  const [handoffError, setHandoffError] = useState('')
  const loadSequence = useRef(0)
  const [showSuggest, setShowSuggest] = useState(true)
  const [dayView, setDayView] = useState<string | null>(openingDay ?? null)   // 展开查看某天全部（date，null=关闭）
  const [returnDay, setReturnDay] = useState<string | null>(null)

  const setAccountFilter = (value: string) => {
    if (value !== accountFilter) {
      setCtx(null)
      setContextError('')
      selectFilter(value)
    }
  }
  const activeScope = useRef('')
  const epoch = useRef(0)
  const [visit, setVisit] = useState(0)
  const suspended = useRef(new Map<string, { editing: typeof editing; form: NonNullable<typeof form>; check?: typeof pendingCheck }>())
  useEffect(() => {
    const invalidate = () => {
      if (activeScope.current && form) suspended.current.set(activeScope.current, {
        editing, form, check: pendingCheck ?? (saving && editing && !editing.manuscriptId ? 'update' : undefined),
      })
      activeScope.current = ''
      setOpenedManuscript(false)
      dragging.current = null
      setReturnDay(null)
      setVisit(++epoch.current)
      setForm(null); setEditing(null); setFormError(''); setSaving(false); setPendingCheck(undefined)
      setItems([]); setAccount(undefined); setCtx(null); setContextError(''); setCreativeItems([]); setFeedbackItems([]); setScheduleLoaded(false)
      setDayView(null); selectFilter(''); setManuscriptQuery(''); setDropTarget('')
      setDownloadingHandoff(false); setHandoffError(''); setLoadError('')
    }
    const selection = onAccountSelectionChange(invalidate)
    const binding = onAccountBindingChange(invalidate)
    return () => { selection(); binding() }
  }, [editing, form, pendingCheck, saving])
  const cancelLoad = useCallback(() => { loadSequence.current += 1 }, [])
  const load = useCallback(() => {
    if (visit !== epoch.current) return
    const sequence = ++loadSequence.current
    Promise.all([
      request<{ accounts: PlanningAccount[]; active?: string | null }>('/api/operating-accounts'),
      fetchSchedule(true),
    ]).then(([directory, rows]) => {
      if (sequence !== loadSequence.current || visit !== epoch.current) return
      const active = directory.accounts.find(a => a.accountId === directory.active)
      if (directory.active && !active) throw Error('当前账号无法核对，请刷新日历')
      const scope = active ? active.accountId + ':' + active.bindingGeneration : 'unselected'
      activeScope.current = scope
      setAccount(active)
      const saved = suspended.current.get(scope)
      if (saved) {
        const before = saved.editing
        const row = before && rows.find(item => item.id === before.id)
        const latest = row && before?.manuscriptVariantId && row.manuscriptVariantId !== before.manuscriptVariantId
          ? manuscriptVersion(row, before.manuscriptVariantId) : row
        if (!before || latest && JSON.stringify(latest) === JSON.stringify(before)) {
          setEditing(before)
          setForm(saved.form)
          setPendingCheck(saved.check)
          setFormError(saved.check ? '请先确认上次排期是否已保存' : '已恢复本账号未保存的内容，请核对后保存')
          setOpenedManuscript(true)
        } else {
          // Keep the typed text available under its original owner without rebasing it.
          setEditing(before)
          setForm(saved.form)
          setPendingCheck(saved.check)
          setFormError('原记录已变化，已保留手改内容。请复制需要的内容后打开最新记录。')
          setOpenedManuscript(true)
        }
        suspended.current.delete(scope)
      }
      setItems(rows)
      setScheduleLoaded(true)
      setLoadError('')
    }).catch((error) => {
      if (visit === epoch.current && sequence === loadSequence.current) setLoadError(error instanceof Error ? error.message : '无法读取日历')
    })
    fetchScheduleContext(14, accountFilter).then((result) => {
      if (visit === epoch.current && sequence === loadSequence.current) {
        setContextError('')
        setCtx(result)
      }
    }).catch((error) => {
      if (visit === epoch.current && sequence === loadSequence.current) {
        setCtx(null)
        setContextError(error instanceof Error ? error.message : '无法读取日历建议')
      }
    })
  }, [accountFilter, visit])
  useEffect(() => {
    load()
    window.addEventListener('focus', load)
    window.addEventListener('manuscripts-changed', load)
    return () => {
      cancelLoad()
      window.removeEventListener('focus', load)
      window.removeEventListener('manuscripts-changed', load)
    }
  }, [load, cancelLoad])

  const visible = useMemo(
    () => items.filter(item => (filter === 'all' || kindOf(item) === filter) &&
      scopeMatches(item.accountId, accountFilter)),
    [items, filter, accountFilter])
  const ownerLabel = (id?: string) => id
    ? id === account?.accountId ? account.displayName : '原经营账号'
    : '公共工作区'
  const manuscriptTerm = manuscriptQuery.trim().toLowerCase()
  const manuscriptResults = useMemo(() => {
    if (!manuscriptTerm) return []
    const results = new Map<string, ScheduleItem>()
    for (const item of items) {
      if (filter !== 'all' && kindOf(item) !== filter) continue
      const rows = [item, ...(item.manuscriptVersions || []).flatMap((version) => {
        const row = manuscriptVersion(item, version.id)
        return row ? [row] : []
      })]
      for (const row of rows) {
        if (!scopeMatches(row.accountId, accountFilter)) continue
        const searchable = [row.title, row.platform, planPlatform(row.platform)].join(' ')
        const key = row.manuscriptId ? row.manuscriptId + '/' + (row.manuscriptVariantId || '') : row.id
        if (!results.has(key) && searchable.toLowerCase().includes(manuscriptTerm)) results.set(key, row)
      }
    }
    return [...results.values()].sort((a, b) => b.date.localeCompare(a.date)).slice(0, 12)
  }, [items, manuscriptTerm, accountFilter, filter])

  // 构造当月网格（周一开头）
  const cells = useMemo(() => {
    const first = week ? cursor : new Date(cursor.getFullYear(), cursor.getMonth(), 1)
    const startOffset = (first.getDay() + 6) % 7  // 周一=0
    const start = new Date(first); start.setDate(first.getDate() - startOffset)
    return Array.from({ length: week ? 7 : 42 }, (_, i) => {
      const d = new Date(start); d.setDate(start.getDate() + i); return d
    })
  }, [cursor, week])

  // 活动可跨日，只在当前网格的日期范围内展开。
  const byDate = useMemo(() => {
    const dates = cells.map(ymd)
    const entries: Record<string, { events: ScheduleItem[]; content: ScheduleItem[] }> = {}
    for (const it of visible) {
      const start = calendarDate(it.date)
      if (!start) continue
      const end = kindOf(it) === 'event' ? calendarDate(it.end_date) : undefined
      if (end && end > start) {
        for (const date of dates) {
          if (date >= start && date <= end) {
            (entries[date] ||= { events: [], content: [] }).events.push(it)
          }
        }
      } else {
        const bucket = (entries[start] ||= { events: [], content: [] });
        (kindOf(it) === 'event' ? bucket.events : bucket.content).push(it)
      }
    }
    return entries
  }, [visible, cells])

  const selectDate = (day: string) => {
    setSelectedDay(day)
    setCursor(new Date(day + 'T00:00:00'))
  }
  const openNew = (date: string, hour = -1) => {
    if (!scheduleLoaded || !activeScope.current) return
    selectDate(date)
    setReturnDay(dayView)
    setDayView(null)
    setFormError('')
    setEditing(null)
    setForm({
      ...EMPTY,
      date, time: hour < 0 ? '' : String(hour).padStart(2, '0') + ':00',
      kind: filter === 'event' ? 'event' : 'content',
      ...(account && accountFilter !== SHARED ? { accountId: account.accountId,
        bindingGeneration: account.bindingGeneration, platform: planPlatform(account.platform) } : {}),
    })
  }
  const openEdit = useCallback((it: ScheduleItem, preview?: ScheduleItem) => {
    const day = calendarDate(preview?.date ?? it.date)
    if (day) selectDate(day)
    setReturnDay(dayView)
    setDayView(null)
    setFormError('')
    setEditing(it)
    setForm(preview ?? scheduleForm(it.manuscriptId && it.status !== 'published' ? { ...it, status: 'draft' } : it))
  }, [dayView])
  if (manuscriptTarget && scheduleLoaded && !openedManuscript && !form) {
    const { manuscriptId, variantId } = manuscriptTarget
    const rows = items.filter(item => item.manuscriptId === manuscriptId)
    const exact = rows.find(item => item.manuscriptVariantId === variantId)
      ?? rows.map(item => manuscriptVersion(item, variantId)).find(item => item !== undefined)
    if (exact) {
      setOpenedManuscript(true)
      openEdit(exact)
    }
  }
  const close = () => {
    setPendingCheck(undefined)
    setForm(null)
    setEditing(null)
    setDayView(returnDay)
    setReturnDay(null)
  }

  const dialogOpen = !!form || !!dayView
  useEffect(() => {
    const dialog = editor.current
    if (!dialogOpen || !dialog) return
    const previous = document.activeElement
    dialog.showModal()
    return () => {
      dialog.close()
      if (previous instanceof HTMLElement && previous.isConnected) previous.focus({ preventScroll: true })
    }
  }, [dialogOpen])

  function dragProps(item: ScheduleItem) {
    const reason = moveRestriction(item)
    const enabled = !reason && !dialogOpen
    return {
      draggable: enabled,
      'aria-description': reason || '拖到目标日期，或打开后修改日期并保存',
      onDragStart(event: DragEvent<HTMLButtonElement>) {
        if (!enabled) { event.preventDefault(); return }
        dragging.current = item
        event.dataTransfer.effectAllowed = 'move'
        event.dataTransfer.setData('text/plain', item.id)
      },
      onDragEnd() {
        dragging.current = null
        setDropTarget('')
      },
    }
  }

  function dropProps(date: string, hour?: number) {
    const id = date + '/' + (hour ?? '')
    return {
      'data-drop': dropTarget === id,
      onDragOver(event: DragEvent) {
        if (!dragging.current) return
        event.preventDefault()
        event.dataTransfer.dropEffect = 'move'
        setDropTarget(id)
      },
      onDrop(event: DragEvent) {
        const row = dragging.current
        if (!row || saving || moveRestriction(row)) return
        event.preventDefault()
        dragging.current = null
        setDropTarget('')
        const next = moveSchedule({ ...row, ...scheduleForm(row) }, date, hour)
        if (next.date === row.date && next.time === row.time) return
        openEdit(row, next)
      },
    }
  }

  // 单条 chip（活动=色条，内容=按状态上色的圆点），日历格与当天详情共用
  const renderChip = (it: ScheduleItem) => {
    if (kindOf(it) === 'event') {
      return (
        <button type="button" key={it.id} {...dragProps(it)} className="cal-event is-event"
          title={[it.event_type, it.title, ownerLabel(it.accountId)].filter(Boolean).join(' · ')}
          style={{ ['--ev' as string]: EVENT_COLOR }}
          onClick={(e) => { e.stopPropagation(); openEdit(it) }}>
          <span className="cal-event-dot" />
          <span className="cal-event-title">{it.title}</span>
          <span className="cal-src">{ownerLabel(it.accountId)}</span>
        </button>
      )
    }
    return (
      <button type="button" key={it.id} {...dragProps(it)} className="cal-event"
        title={[it.title, ownerLabel(it.accountId), entryStatus(it), it.manuscriptReviewPassed === undefined ? '' : reviewLabel(it), it.sourceBlock].filter(Boolean).join(' · ')}
        style={{ ['--ev' as string]: calendarColor(it) }}
        onClick={(e) => { e.stopPropagation(); openEdit(it) }}>
        <span className="cal-event-dot" />
        <span className="cal-event-title">{it.time && <time>{it.time} {it.timeZone || ''} </time>}{it.platform ? `[${it.platform}] ` : ''}{it.title}</span>
        <span className="cal-src">{ownerLabel(it.accountId)} · {entryStatus(it)}</span>
        {it.manuscriptReviewPassed !== undefined && <span className="cal-src cal-review">{reviewLabel(it)}</span>}
        {it.sourceBlock && <span className="cal-src">待复核</span>}
        {it.status === 'published' && it.source && SOURCE_LABEL[it.source]
          && <span className="cal-src">{SOURCE_LABEL[it.source]}</span>}
      </button>
    )
  }

  const changedDate = !!editing && !editing.manuscriptId && !!form &&
    (form.date !== calendarDate(editing.date) || form.time !== editing.time || (form.end_date || '') !== (calendarDate(editing.end_date) || ''))
  function writeFailed(error: unknown, action: 'update' | 'delete') {
    const status = error instanceof Error && 'status' in error ? Number(error.status) : 0
    if (status >= 400 && status < 500 && status !== 408) {
      setFormError(error instanceof Error ? error.message : '排期修改被拒绝')
      if (status === 409 || status === 404) load()
      return
    }
    setPendingCheck(action)
    setFormError((action === 'delete' ? '删除' : '保存') + '结果待核对，请先查回排期')
  }
  async function checkWrite() {
    if (!editing || !pendingCheck || saving || !form) return
    setSaving(true)
    try {
      const latest = (await fetchSchedule()).filter(item => item.id === editing.id)
      if (visit !== epoch.current) return
      if (!latest.length) {
        setFormError('当前账号下查不到该排期，请核对账号及日历。未再次提交')
      } else if (latest.length === 1 && JSON.stringify(latest[0]) === JSON.stringify(editing)) {
        setPendingCheck(undefined)
        setFormError('查回的排期仍与打开时一致，可核对后重新提交')
      } else {
        const saved = latest.length === 1 && scheduleForm(latest[0])
        const fields = Object.keys(EMPTY) as (keyof ScheduleInput)[]
        fields.push('accountId', 'campaignId', 'workId', 'ideaId', 'timeZone')
        const matches = pendingCheck === 'update' && saved && fields.every(key => (saved[key] ?? '') === (form[key] ?? ''))
        setFormError(matches ? '当前排期与本次提交一致，请关闭表单查看日历'
          : '排期记录已变化，请关闭后重新打开核对。未再次提交')
      }
      load()
    } catch {
      if (visit === epoch.current) setFormError('暂时无法确认排期是否已保存，请在连接恢复后再查')
    } finally { if (visit === epoch.current) setSaving(false) }
  }

  const save = async () => {
    if (visit !== epoch.current || !activeScope.current || saving || pendingCheck || !form || !form.title.trim() || !form.date) return
    setSaving(true)
    setFormError('')
    try {
      if (editing?.manuscriptId) {
        await request(`/api/schedule/manuscripts/${encodeURIComponent(editing.manuscriptId || '')}/status`, {
          method: 'PUT', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            status: form.status, date: form.date,
            variantId: editing.manuscriptPublicationVariantId ?? editing.manuscriptVariantId ?? '',
            revision: editing.manuscriptRevision,
            url: form.status === 'published' ? form.url?.trim() || '' : '',
          }),
        })
      } else if (editing) {
        await updateSchedule(editing.id, form, editing)
      } else await createSchedule(form)
      if (visit !== epoch.current) return
      window.dispatchEvent(new Event('manuscript-calendar-updated'))
      close()
      if (editing?.manuscriptId && form.status === 'published') {
        const day = new Date(form.date + 'T00:00:00')
        setCursor(day)
        setSelectedDay(form.date)
        if (filter === 'event') setFilter('all')
        if (accountFilter && accountFilter !== editing.accountId) setAccountFilter('')
        setDayView(form.date)
      } else if (changedDate || !editing) {
        setCursor(new Date(form.date + 'T00:00:00'))
        setSelectedDay(form.date)
        if (changedDate) setDayView(form.date)
      }
      load()
    } catch (error) {
      if (visit !== epoch.current) return
      if (editing && !editing.manuscriptId) writeFailed(error, 'update')
      else setFormError(error instanceof Error ? error.message : '保存排期失败')
    } finally { if (visit === epoch.current) setSaving(false) }
  }
  const remove = async () => {
    if (visit !== epoch.current || !activeScope.current || !editing || saving || pendingCheck || editing.manuscriptId) return
    if (!window.confirm(`确定删除「${editing.title}」的排期吗？`)) return
    setSaving(true)
    setFormError('')
    try { await deleteSchedule(editing.id, editing); if (visit === epoch.current) { close(); load() } }
    catch (error) { if (visit === epoch.current) writeFailed(error, 'delete') }
    finally { if (visit === epoch.current) setSaving(false) }
  }

  const monthLabel = `${cursor.getFullYear()} 年 ${cursor.getMonth() + 1} 月`
  const shift = (n: number) => {
    const day = new Date(selectedDay + 'T00:00:00')
    if (week) day.setDate(day.getDate() + n * 7)
    else {
      const last = new Date(day.getFullYear(), day.getMonth() + n + 1, 0)
      day.setDate(Math.min(day.getDate(), last.getDate()))
      day.setMonth(day.getMonth() + n)
    }
    selectDate(ymd(day))
  }
  const todayStr = ymd(today)
  const isManualReceipt = editing?.source === 'manual-receipt' || editing?.note.startsWith('【人工确认已发布，未自动验证平台状态】\n')
  const manualDraft = editing?.manualDraft
  const accountLocked = isManualReceipt || Boolean(manualDraft) || Boolean(editing?.accountId)
  const staleBinding = !!editing?.accountId && (!account || account.accountId !== editing.accountId ||
    (editing.bindingGeneration !== undefined || manualDraft || isManualReceipt) &&
    (editing.bindingGeneration ?? 0) !== account.bindingGeneration)
  const isEvent = form?.kind === 'event'
  const studioEntry = editing?.manuscriptId ? editing : undefined
  const changedReceipt = !!studioEntry && !!form && (form.status !== (studioEntry.status === 'published' ? 'published' : 'draft') ||
    (form.status === 'published' && (form.date !== studioEntry.date || (form.url || '').trim() !== (studioEntry.url || ''))))
  const link = form?.url?.trim() || ''
  const host = workHost(link)
  const studioStatus = studioEntry?.status === 'published' ? 'published' : 'draft'
  function chooseVersion(id: string) {
    if (!studioEntry || (changedReceipt && !window.confirm('切换稿件会放弃当前未保存的发布记录，继续？'))) return
    const next = manuscriptVersion(studioEntry, id)
    if (!next) return
    setEditing(next)
    setForm(scheduleForm(next))
    setFormError('')
  }
  const suggestions = ctx?.suggestions || []
  const creativeOn = (date: string) => filter === 'event' ? [] : [...creativeItems, ...feedbackItems.filter(row => row.accountId === account?.accountId)].filter(item =>
    scopeMatches(item.accountId, accountFilter) && ymd(new Date(item.dueAt)) === date)
  const renderCreative = (item: CreativeEntry | FeedbackEntry) => 'publicationId' in item ?
    <a key={item.scheduleId} className="cal-event" href={'#/improvements/publication/' + item.publicationId}
      style={{ ['--ev' as string]: STATUS_META.published.color }}
      title={item.title + ' · 发表后 ' + item.windowLabel + ' · ' + item.status}
      onClick={event => event.stopPropagation()}>
      <span className="cal-event-title">{item.windowLabel} · {item.title}</span><span className="cal-src">{item.status}</span>
    </a> : <button key={item.scheduleId} type="button" className="cal-event"
      style={{ ['--ev' as string]: STATUS_META.scheduled.color }}
      onClick={(event) => {
        event.stopPropagation()
        setDayView(null)
        setInspect(item.scheduleId)
        changePane('planner')
      }}>
      <span className="cal-event-title">{item.title}</span><span className="cal-src">已审作品排期</span>
    </button>

  const downloadWeeklyHandoff = async () => {
    const monday = new Date(displayedDay + 'T00:00:00')
    monday.setDate(monday.getDate() - (monday.getDay() + 6) % 7)
    const sunday = new Date(monday)
    sunday.setDate(sunday.getDate() + 6)
    const since = ymd(monday)
    const until = ymd(sunday)
    setHandoffError('')
    setDownloadingHandoff(true)
    try {
      const { markdown } = await fetchScheduleHandoff(since, until, accountFilter)
      if (visit !== epoch.current) return
      const url = URL.createObjectURL(new Blob([markdown], { type: 'text/markdown;charset=utf-8' }))
      const link = document.createElement('a')
      link.href = url
      const accountSuffix = accountFilter ? `-${encodeURIComponent(accountFilter)}` : ''
      link.download = `内容日历交接清单-${since}-${until}${accountSuffix}.md`
      link.click()
      window.setTimeout(() => URL.revokeObjectURL(url), 1000)
    } catch (error) {
      if (visit === epoch.current) setHandoffError(error instanceof Error ? error.message : '无法下载交接清单，请重试')
    } finally {
      if (visit === epoch.current) setDownloadingHandoff(false)
    }
  }

  const weekDays = week ? cells.map((date) => {
    const day = ymd(date)
    const rows = byDate[day]
    return { day, entries: [...(rows?.events || []), ...(rows?.content || [])], creative: creativeOn(day) }
  }) : []
  const slot = (item: ScheduleItem) => item.kind === 'event' || !/^([01]\d|2[0-3]):/.test(item.time) ? -1 : Number(item.time.slice(0, 2))
  const hours = new Set([-1, ...Array.from({ length: allHours ? 24 : 13 }, (_, i) => i + (allHours ? 0 : 8))])
  for (const day of weekDays) {
    day.entries.forEach(item => hours.add(slot(item)))
    day.creative.forEach(item => hours.add(new Date(item.dueAt).getHours()))
  }
  const displayedDay = cells.some(date => ymd(date) === selectedDay && (week || date.getMonth() === cursor.getMonth()))
    ? selectedDay : ymd(cursor)
  const timetable = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const grid = timetable.current
    const selected = grid?.querySelector<HTMLButtonElement>('.cal-week-day[aria-pressed=true]')
    if (!grid || !selected || grid.clientWidth >= grid.scrollWidth) return
    const center = selected.getBoundingClientRect().left - grid.getBoundingClientRect().left + selected.offsetWidth / 2
    grid.scrollLeft += center - (grid.clientWidth + 58) / 2
  }, [displayedDay, week, pane, showPlanner])
  const agenda = byDate[displayedDay]
  const agendaCreative = creativeOn(displayedDay)
  const agendaEntries = [...(agenda?.events || []), ...(agenda?.content || [])]
    .sort((a, b) => (a.time || '').localeCompare(b.time || ''))
  const filtering = !!accountFilter || filter !== 'all'
  const dismiss = () => {
    if (saving || (changedReceipt && !window.confirm('放弃当前未保存的发布记录？'))) return
    if (form) close()
    else setDayView(null)
  }
  return (
    <div ref={calendarHome} className="page-scroll calendar-page" data-filters={filtersOpen} data-view={showPlanner?'planner':pane}>
      <header className="cal-head">
        <h1 className="page-title" aria-label="内容日历">
          <span className="cal-name"><IconCalendar size={21} /> 内容日历</span>
          <button className="sm-btn cal-toggle" aria-expanded={filtersOpen} onClick={() => setFiltersOpen(!filtersOpen)}>
            {filtersOpen ? '收起筛选' : filtering ? '已筛选' : '查找与筛选'}
          </button>
        </h1>
        <nav aria-label="日历视图" className="cal-views">
          <button className="sm-btn" aria-pressed={!showPlanner&&pane==='dates'&&!week}
            onClick={()=>{setWeek(false);changePane('dates')}}>月视图</button>
          <button className="sm-btn" aria-pressed={!showPlanner&&pane==='dates'&&week}
            onClick={()=>{if(!week)setCursor(new Date(displayedDay+'T00:00:00'));setWeek(true);changePane('dates')}}>周视图</button>
          <button className="sm-btn" aria-pressed={showPlanner}
            onClick={()=>{setInspect('');changePane('planner')}}>已审作品排期</button>
          <button className="sm-btn" aria-pressed={!showPlanner&&pane==='feedback'}
            onClick={()=>changePane('feedback')}>发表后观察</button>
        </nav>
        {pane==='dates'&&!showPlanner&&<div className="sm-actions">
          <button className="sm-btn sm-btn--primary" disabled={!scheduleLoaded || !!loadError} onClick={() => openNew(displayedDay)}>新增排期</button>
        </div>}
      </header>
      {loadError && <div className="notice-error" role="alert">
        {loadError} <button className="sm-btn" onClick={load}>重试读取</button>
      </div>}

      {!loadError && contextError && <div className="notice-error" role="alert">
        {contextError} <button className="sm-btn" onClick={load}>重试读取</button>
      </div>}

      <div className="cal-workspace" hidden={pane!=='dates'||showPlanner}>
        <aside className="cal-sidebar">
          <label className="field-label cal-jump">前往日期
            <input className="field sm-field" id="calendar-jump-date" type="date" value={displayedDay}
              onChange={(event) => { if (calendarDate(event.target.value)) selectDate(event.target.value) }} />
          </label>
          <div className="cal-accounts">
            <label className="field-label">查看范围
              <select className="field sm-field" aria-label="按经营账号筛选日历" value={accountFilter} onChange={(event) => {
                setCtx(null)
                setAccountFilter(event.target.value)
                setDayView(null)
              }}>
                <option value="">{account ? '本账号与公共日程' : '公共日程'}</option>
                {account && <option value={account.accountId}>仅 {account.displayName}</option>}
                {account && <option value={SHARED}>仅公共日程</option>}
              </select>
            </label>

          </div>
          {!loadError && showSuggest && suggestions.length > 0 && (
            <div className="cal-suggest">
              <div className="cal-suggest-head">
                <span>日历建议（近 {ctx?.window_days ?? 14} 天）</span>
                <button className="icon-btn" aria-label="收起日历建议" onClick={() => setShowSuggest(false)}>×</button>
              </div>
              <ul>{suggestions.map((s, i) => <li key={i}>{s}</li>)}</ul>
            </div>
          )}


          <section className="cal-manuscript-search" aria-label="跨日期查找稿件"
            onBlur={(event) => {
              if (!event.currentTarget.contains(event.relatedTarget)) setManuscriptQuery('')
            }}
            onKeyDown={(event) => {
              if (event.key === 'Escape' && manuscriptTerm) {
                event.stopPropagation()
                setManuscriptQuery('')
                event.currentTarget.querySelector('input')?.focus()
              }
            }}>
            <label className="field-label">查找日程与稿件
              <input className="field sm-field" type="search" value={manuscriptQuery}
                placeholder="搜索标题或平台"
                onChange={event => setManuscriptQuery(event.target.value)} />
            </label>
            {manuscriptTerm && <div className="cal-manuscript-results">
              {!manuscriptResults.length && <p role="status">当前范围内没有匹配结果</p>}
              {manuscriptResults.map(row => <button key={row.id + '/' + (row.manuscriptVariantId || '')}
                className="cal-event" type="button" onMouseDown={event => event.preventDefault()} onClick={(event) => {
                  event.currentTarget.closest('section')?.querySelector('input')?.focus()
                  setManuscriptQuery('')
                  openEdit(row)
                }}>
                <span className="cal-event-title">{row.title}</span>
                <span className="cal-src">{[planPlatform(row.platform), row.date, entryStatus(row)].filter(Boolean).join(' · ')}</span>
              </button>)}
            </div>}
            {manuscriptTarget && scheduleLoaded && !openedManuscript &&
          <p role="status">当前账号看不到指定稿件，请
            <a href={'#/manuscripts/' + manuscriptTarget.manuscriptId + '/' + manuscriptTarget.variantId}>在工作室选择所属账号</a>，再打开原日历链接。</p>}
          </section>
          <button className="sm-btn sm-btn--ghost" onClick={downloadWeeklyHandoff} disabled={!scheduleLoaded || downloadingHandoff}>
            {downloadingHandoff ? '正在生成交接清单…' : week || displayedDay !== todayStr ? '下载所选周交接清单' : '下载本周交接清单'}
          </button>
          {handoffError && <div className="notice-error" role="alert">{handoffError}</div>}

        </aside>

        <section className="cal-board" aria-label={week ? '周视图' : '月视图'}>
          <div className="cal-nav">
            <h2 className="sm-section-title" aria-live="polite">{week ? ymd(cells[0]) + ' 至 ' + ymd(cells[6]) : monthLabel}</h2>
            <span className="cal-count">{agendaEntries.length + agendaCreative.length > 0
              ? displayedDay.slice(5) + ' · ' + (agendaEntries.length + agendaCreative.length) + ' 项安排'
              : displayedDay.slice(5) + ' · 暂无安排'}</span>
            <button className="sm-btn sm-btn--ghost" aria-label={week ? '上一周' : '上个月'} onClick={() => shift(-1)}>
              <span style={{ transform: 'rotate(180deg)', display: 'inline-flex' }}><IconChevron size={14} /></span>
            </button>
            <button className="sm-btn" onClick={() => { setCursor(today); setSelectedDay(todayStr) }}>今天</button>
            <button className="sm-btn sm-btn--ghost" aria-label={week ? '下一周' : '下个月'} onClick={() => shift(1)}><IconChevron size={14} /></button>
          </div>
          <div className="cal-legend" data-week={week}>
            <span className="cal-legend-item">
              <span className="cal-legend-swatch" style={{ ['--sw' as string]: REVIEW_COLORS.pending }} />待审核
            </span>
            <span className="cal-legend-item">
              <span className="cal-legend-swatch" style={{ ['--sw' as string]: REVIEW_COLORS.approved }} />审核已通过
            </span>
            {Object.entries(STATUS_META).map(([k, m]) => (
              <span key={k} className="cal-legend-item">
                <span className="cal-legend-swatch" style={{ ['--sw' as string]: m.color }} />{m.label}
              </span>
            ))}
            <span className="cal-legend-item">
              <span className="cal-legend-swatch sq" style={{ ['--sw' as string]: EVENT_COLOR }} />平台活动
            </span>
            <span className="cal-legend-filter">
              {week && <button className="chip" aria-pressed={allHours} onClick={() => setAllHours(!allHours)}>
                {allHours ? '常用时段' : '完整 24 小时'}
              </button>}
              {(['all', 'content', 'event'] as Filter[]).map(f => (
                <button key={f} aria-pressed={filter === f} className={`chip ${filter === f ? 'active' : ''}`} onClick={() => setFilter(f)}>
                  {f === 'all' ? '全部' : f === 'content' ? '内容' : '活动'}
                </button>
              ))}
            </span>
          </div>

          {week ? <div className="cal-week" ref={timetable} tabIndex={0} aria-label="每周时间表">
            <div className="cal-week-grid">
              <div className="cal-hour" />
              {weekDays.map(({ day, entries, creative }, index) =>
                <button key={day} className="cal-week-day" aria-current={day === todayStr ? 'date' : undefined}
                  aria-pressed={day === displayedDay}
                  onClick={() => { selectDate(day); if (entries.length + creative.length) setDayView(day); else openNew(day) }}>
                  周{WEEKDAYS[index]} · {day.slice(5)}
                </button>)}
              {[...hours].sort((a, b) => a - b).map(hour => <Fragment key={hour}>
                <div className="cal-hour">{hour === -1 ? '全天' : String(hour).padStart(2, '0') + ':00'}</div>
                {weekDays.map(({ day, entries, creative }) => <div className="cal-slot" key={day} {...dropProps(day, hour)}>
                  <button type="button" className="cal-slot-add" aria-label={day + ' ' + (hour < 0 ? '全天' : hour + ' 点') + '新增排期'}
                    onClick={() => openNew(day, hour)}>＋</button>
                  {entries.filter(item => slot(item) === hour).map(renderChip)}
                  {creative.filter(item => new Date(item.dueAt).getHours() === hour).map(renderCreative)}
                </div>)}
              </Fragment>)}
            </div>
          </div> : <>
            <div className="cal-grid-head">
              {WEEKDAYS.map(w => <div key={w} className="cal-wd">周{w}</div>)}
            </div>
            <div className="cal-grid">
              {cells.map((d, i) => {
                const ds = ymd(d)
                const inMonth = d.getMonth() === cursor.getMonth()
                const bucket = byDate[ds] || { events: [], content: [] }
                const dayItems = [...bucket.events, ...bucket.content]  // 活动在前
                const creative = creativeOn(ds)
                const shown = dayItems.slice(0, MAX_VISIBLE)
                const shownCreative = creative.slice(0, MAX_VISIBLE - shown.length)
                const count = dayItems.length + creative.length
                const hidden = count - shown.length - shownCreative.length
                const openDay = () => {
                  selectDate(ds)
                  if (count) setDayView(ds)
                  else openNew(ds)
                }
                return (
                  <div key={i} {...dropProps(ds)} className={`cal-cell ${inMonth ? '' : 'dim'} ${ds === todayStr ? 'today' : ''}`} data-selected={ds === displayedDay}
                    onClick={openDay}>
                    <button className="cal-daynum cal-select-day" type="button" aria-label={`${ds}，${count} 项`}
                      aria-pressed={ds === displayedDay} aria-current={ds === todayStr ? 'date' : undefined}
                      onClick={(event) => {
                        event.stopPropagation()
                        selectDate(ds)
                      }}>{d.getDate()}</button>
                    <button className="cal-daynum cal-open-day" type="button" aria-label={`${ds}，${count} 项`}
                      onClick={(event) => { event.stopPropagation(); openDay() }}>{d.getDate()}</button>
                    <div className="cal-events">
                      <span className="cal-month-dots" aria-hidden="true">
                        {shown.map(item => <i key={item.id} style={{ ['--ev' as string]: kindOf(item) === 'event' ? EVENT_COLOR : calendarColor(item) }} />)}
                        {shownCreative.map(item => <i key={item.scheduleId} style={{ ['--ev' as string]: STATUS_META.scheduled.color }} />)}
                      </span>
                      {shown.map(renderChip)}
                      {shownCreative.map(renderCreative)}
                      {hidden > 0 && (
                        <button type="button" className="cal-more" aria-label={`查看 ${ds} 全部 ${count} 项`}
                          onClick={(e) => { e.stopPropagation(); selectDate(ds); setDayView(ds) }}>
                          …<span className="cal-more-label"> 另有 {hidden} 项</span>
                        </button>
                      )}
                    </div>
                  </div>
                )
              })}
            </div>

            <section className="cal-agenda" aria-label="当日议程" aria-live="polite">
              <div className="sm-actions">
                <h2 className="sm-section-title">{displayedDay.slice(5).replace('-', ' 月 ')} 日</h2>
                <span>{agendaEntries.length + agendaCreative.length} 项</span>
                <button className="sm-btn sm-btn--ghost" onClick={() => setDayView(displayedDay)}>查看当天</button>
              </div>
              <div className="cal-dayview-list">
                {agendaEntries.map(renderChip)}
                {agendaCreative.map(renderCreative)}
              </div>
              {!agendaEntries.length && !agendaCreative.length && <p>{filtering?'当前筛选下没有安排':'这一天还没有安排'}
                {filtering&&<button className="sm-btn sm-btn--ghost" onClick={()=>{setFilter('all');setAccountFilter('')}}>清除日历筛选</button>}
                <button className="sm-btn sm-btn--ghost" disabled={!scheduleLoaded||!!loadError} onClick={()=>openNew(displayedDay)}>安排当天内容</button></p>}
            </section>
          </>}
          <p className="cal-help">可拖动手动排期，确认保存后改期。稿件的发布记录请打开对应版本填写。</p>
        </section>
      </div>

      <section hidden={pane!=='feedback'||showPlanner} className="cal-followup">
        {!account?<p>请先<a href="#/accounts">选择经营账号</a>，查看作品发表后的观察窗口。</p>:
          accountFilter===SHARED||filter==='event'?<p>当前只显示公共日历或平台活动。
            <button className="sm-btn" onClick={()=>{setAccountFilter('');setFilter('all')}}>显示本号观察窗口</button></p>:
            <CalendarFeedback key={account.accountId+':'+account.bindingGeneration} account={account} onItems={setFeedbackItems}/>}
      </section>
      <section className="cal-planner" hidden={!showPlanner}>
        <CreativeCalendar key={visit} inspect={inspect} onItems={setCreativeItems} target={target} onTargetHandled={onTargetHandled}/>
      </section>

      {dialogOpen && <dialog ref={editor} className="calendar-editor" aria-modal="true"
        aria-labelledby={studioEntry ? 'calendar-manuscript-title calendar-entry-title' : form ? 'calendar-item-title' : 'calendar-day-title'}
        onCancel={(event) => { event.preventDefault(); dismiss() }}
        onClick={(event) => { if (event.target === event.currentTarget) dismiss() }}>
        {dayView && (() => {
          const b = byDate[dayView] || { events: [], content: [] }
          const list = [...b.events, ...b.content]
          const creative = creativeOn(dayView)
          return (
            <div className="cal-dialog-body">
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 }}>
                <h3 id="calendar-day-title" style={{ margin: 0 }}>{dayView}（{list.length + creative.length} 项）</h3>
                <button className="icon-btn" aria-label="关闭当天日历" autoFocus onClick={() => setDayView(null)}>×</button>
              </div>
              <div className="cal-dayview-list">
                {list.map(renderChip)}
                {creative.map(renderCreative)}
              </div>
              <div style={{ display: 'flex', justifyContent: 'flex-end', marginTop: 16 }}>
                <button className="btn btn-sm btn-primary" onClick={() => openNew(dayView)}>+ 新增</button>
              </div>
            </div>
          )
        })()}

        {form && studioEntry && <>
          <div className="cal-dialog-body">
            <h2 id="calendar-manuscript-title" className="sm-section-title">登记发布状态</h2>
            <section className="cal-review-item">
              <h3 id="calendar-entry-title">{studioEntry.title}</h3>
              <p>{[studioEntry.accountId ? ownerLabel(studioEntry.accountId) : studioEntry.platform, !studioEntry.accountId && '公共工作区', studioEntry.manuscriptRevision && '版本 ' + studioEntry.manuscriptRevision].filter(Boolean).join(' · ')}</p>
              <div className="sm-actions">
                <span>{reviewLabel(studioEntry)}{studioEntry.status === 'scheduled' && ' · 原排期 ' + studioEntry.date}</span>
                <a href={`#/manuscripts/${studioEntry.manuscriptId}${studioEntry.manuscriptVariantId
                  ? '/' + studioEntry.manuscriptVariantId : ''}`} onClick={(event) => {
                  if (saving || (changedReceipt && !window.confirm('打开稿件会放弃当前未保存的发布记录，继续？'))) event.preventDefault()
                }}>打开稿件</a>
              </div>
            </section>
            {(studioEntry.manuscriptVersions?.length ?? 0) > 1 && <label className="field-label">
              平台稿件
              <select className="field sm-field" value={studioEntry.manuscriptVariantId} disabled={saving}
                onChange={event => chooseVersion(event.target.value)}>
                {studioEntry.manuscriptVersions?.map((option, index) => <option key={option.id} value={option.id}>
                  {option.platform} · {option.title} · 第 {index + 1} 稿
                  {' · ' + ownerLabel(option.accountId)}
                </option>)}
              </select>
            </label>}
            {studioEntry.sourceBlock && <p>{studioEntry.sourceBlock}</p>}
            <label className="field-label" htmlFor="calendar-manuscript-status">发布状态</label>
            <select id="calendar-manuscript-status" className="sm-field" aria-label="状态" value={form.status}
              autoFocus={studioEntry.manuscriptStatusEditable}
              disabled={!studioEntry.manuscriptStatusEditable || saving}
              onChange={event => setForm({
                ...form, status: event.target.value,
                date: event.target.value === 'published' && studioStatus === 'draft' ? todayStr : studioEntry.date,
              })}>
              <option value="draft">未发布</option><option value="published">已发</option>
            </select>
            {form.status === 'published' && <>
              <label className="field-label" htmlFor="calendar-publication-date">实际发布日期</label>
              <input id="calendar-publication-date" className="sm-field" type="date" value={form.date}
                disabled={!studioEntry.manuscriptStatusEditable || saving}
                onChange={event => setForm({ ...form, date: event.target.value })} />
              {studioEntry.manuscriptPublicationVariantId && <>
                <label className="field-label" htmlFor="calendar-work-link">已发布作品链接（选填）</label>
                <textarea id="calendar-work-link" inputMode="url" autoCapitalize="off" spellCheck={false}
                  className="sm-field" rows={2} placeholder="https://" value={form.url || ''}
                  aria-describedby="calendar-work-host" aria-invalid={!!link && !host}
                  disabled={!studioEntry.manuscriptStatusEditable || saving}
                  onChange={event => setForm({ ...form, url: event.target.value })} />
                <p className="cal-help" id="calendar-work-host">{!link ? '填写作品的 HTTPS 链接'
                  : host ? '请核对' + studioEntry.platform + '作品域名 · ' + host : '请填写完整的 HTTPS 作品链接'}</p>
              </>}
            </>}
            <p className="cal-help">{studioEntry.manuscriptStatusEditable
              ? form.status === 'draft' && studioStatus === 'published'
                ? '撤销只移除本地登记，平台作品保持不变。'
                : '仅按人工确认登记，不会向平台发稿或核验上线状态。'
              : '当前记录只读，请打开稿件核对。'}</p>
            {studioStatus==='published'&&!changedReceipt&&studioEntry.manuscriptStatusEditable&&(
              account&&account.bindingGeneration!=null&&
              studioEntry.accountId===account.accountId&&studioEntry.manuscriptPublicationVariantId
                ? <ManuscriptFeedback key={studioEntry.manuscriptPublicationVariantId+':'+studioEntry.manuscriptRevision+':'+account.bindingGeneration}
                  account={account.accountId} generation={account.bindingGeneration}
                  variant={studioEntry.manuscriptPublicationVariantId} revision={studioEntry.manuscriptRevision??undefined}/>
                : <p>请先在<a href="#/accounts">账号中心</a>选择原创作账号，并核对已审核的平台版本。</p>)}
            {formError && <p className="notice-error" role="alert">{formError}</p>}
          </div>
          <footer className="sm-action-bar">
            <button className="sm-btn sm-btn--ghost" type="button" disabled={saving} onClick={close}>{studioEntry.manuscriptStatusEditable ? '取消' : '关闭'}</button>
            {studioEntry.manuscriptStatusEditable && (form.status === 'published' || studioStatus === 'published') &&
              <button className="sm-btn sm-btn--primary" type="button" onClick={save}
                disabled={saving || !form.date || !changedReceipt || (form.status === 'published' && !!link && !host)}>
                {saving ? '保存中…' : form.status === 'published' ? '保存发布记录' : '撤销发布记录'}
              </button>}
          </footer>
        </>}
        {form && !studioEntry && <>
          {staleBinding && <p className="notice-error" role="alert">原账号绑定已变化。保留本条记录，请核对后另建排期。</p>}
          <fieldset disabled={saving || !!pendingCheck || staleBinding} className="cal-dialog-body">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 4 }}>
              <h3 className="sm-section-title" id="calendar-item-title">{editing ? '编辑' : '新增'}{isEvent ? '平台活动' : '排期'}</h3>
              <button className="icon-btn" aria-label="关闭排期" disabled={saving} onClick={close}>×</button>
            </div>
            {editing?.ideaId && <button className="sm-btn" type="button" onClick={() => openSavedIdea(editing.ideaId!)}>
              回到来源选题</button>}
            {editing?.timeZone && <p>已存排期 · {scheduleStamp(editing)}</p>}
            {editing?.timeZone && <ZoneChoice value={form.timeZone || editing.timeZone}
              disabled={saving || !!moveRestriction(editing)} change={timeZone => setForm({ ...form, timeZone })}/>}
            {editing && moveRestriction(editing) && <p className="cal-help">{moveRestriction(editing)}</p>}
            {editing && changedDate && <p className="cal-move" role="status">
              {editing.date} {editing.time} → {form.date} {form.time} · 保存后调整日历
            </p>}
            {editing?.manuscriptReviewPassed !== undefined && <p>{reviewLabel(editing)}</p>}
            <label className="field-label">类型</label>
            <div style={{ display: 'flex', gap: 7 }}>
              <button aria-pressed={!isEvent} className={`chip ${!isEvent ? 'active' : ''}`}
                onClick={() => setForm({ ...form, kind: 'content' })}>内容 / 发布</button>
              <button aria-pressed={isEvent} className={`chip ${isEvent ? 'active' : ''}`} disabled={!!manualDraft || !!editing?.timeZone}
                onClick={() => setForm({ ...form, kind: 'event', status: 'idea' })}>平台活动</button>
            </div>
            {editing && (editing.ideaId || (editing.source === 'manual-draft' && editing.accountId
              && ['draft', 'scheduled'].includes(editing.status))) &&
              <ScheduleIdeaSource key={editing.id} item={editing} onAttached={(saved) => {
                // Only adopt the links changed by this action. Another editor may have changed other fields.
                setEditing(current => current?.id === saved.id ? {
                  ...current, ideaId: saved.ideaId, campaignId: saved.campaignId, workId: saved.workId,
                } : current)
                setForm(current => current?.id === saved.id ? {
                  ...current, ideaId: saved.ideaId, campaignId: saved.campaignId, workId: saved.workId,
                } : current)
                load()
              }} />}
            <PlanningLinkFields value={form} account={account} readOnly={!!form.ideaId} accountReadOnly={accountLocked}
              onChange={patch => setForm({ ...form, ...patch, ...('accountId' in patch ? {
                bindingGeneration: patch.accountId ? account?.bindingGeneration : undefined,
                platform: patch.accountId && account ? planPlatform(account.platform) : form.platform,
              } : {}) })} />
            <label className="field-label" htmlFor="calendar-title">标题 *</label>
            <input className="field sm-field" id="calendar-title" value={form.title} autoFocus placeholder={isEvent ? '活动/节点名称' : '要发什么内容'}
              onChange={e => setForm({ ...form, title: e.target.value })} />
            <div style={{ display: 'flex', gap: 10 }}>
              <div style={{ flex: 1 }}>
                <label className="field-label" htmlFor="calendar-date">{isEvent ? '开始日期 *' : '日期 *'}</label>
                <input className="field sm-field" id="calendar-date" type="date" value={form.date}
                  disabled={!!editing && !!moveRestriction(editing)}
                  onChange={(e) => {
                    const date = e.target.value
                    setForm(editing && isEvent && form.end_date && date && form.date
                      ? moveSchedule({ ...form, id: editing.id }, date) : { ...form, date })
                  }} />
              </div>
              {isEvent ? (
                <div style={{ flex: 1 }}>
                  <label className="field-label" htmlFor="calendar-end">结束日期</label>
                  <input className="field sm-field" id="calendar-end" type="date" disabled={!!editing && !!moveRestriction(editing)} value={form.end_date || ''}
                    onChange={e => setForm({ ...form, end_date: e.target.value })} />
                </div>
              ) : (
                <div style={{ width: 120 }}>
                  <label className="field-label" htmlFor="calendar-time">时间</label>
                  <input className="field sm-field" id="calendar-time" type="time" disabled={!!editing && !!moveRestriction(editing)} value={form.time}
                    onChange={e => setForm({ ...form, time: e.target.value })} />
                </div>
              )}
            </div>
            {isEvent ? (
              <>
                <label className="field-label">活动类型</label>
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 7 }}>
                  {EVENT_TYPES.map(t => (
                    <button key={t} aria-pressed={form.event_type === t} className={`chip ${form.event_type === t ? 'active' : ''}`}
                      onClick={() => setForm({ ...form, event_type: form.event_type === t ? '' : t })}>{t}</button>
                  ))}
                </div>
                <label className="field-label">关联平台（可选）</label>
                <div className="cal-platforms">
                  {(form.accountId && account ? [form.platform || planPlatform(account.platform)] : PLATFORMS).map(p => (
                    <button key={p} aria-pressed={form.platform === p || !!form.accountId} className={`chip ${form.platform === p || form.accountId ? 'active' : ''}`} disabled={!!form.accountId || !!manualDraft}
                      onClick={() => setForm({ ...form, platform: form.platform === p ? '' : p })}>{p}</button>
                  ))}
                </div>
              </>
            ) : (
              <>
                <label className="field-label">平台</label>
                <div className="cal-platforms">
                  {(form.accountId && account ? [form.platform || planPlatform(account.platform)] : PLATFORMS).map(p => (
                    <button key={p} disabled={!!form.accountId} aria-pressed={form.platform === p || !!form.accountId} className={`chip ${form.platform === p || form.accountId ? 'active' : ''}`}
                      onClick={() => setForm({ ...form, platform: form.platform === p ? '' : p })}>{p}</button>
                  ))}
                </div>
                <label className="field-label">状态</label>
                <div style={{ display: 'flex', gap: 7 }}>
                  {Object.entries(STATUS_META).map(([k, m]) => (
                    <button key={k} aria-pressed={form.status === k} className={`chip ${form.status === k ? 'active' : ''}`}
                      disabled={!!editing?.sourceBlock && (k === 'scheduled' || (k === 'published' && !editing.manuscriptId))}
                      onClick={() => setForm({ ...form, status: k })}>{m.label}</button>
                  ))}
                </div>
              </>
            )}
            {!isEvent && form.status === 'published' && !editing?.operation_id &&
              <p className="cal-help">此处仅登记发布情况，平台公开状态需另行核实。</p>}
            {!isEvent && form.status === 'scheduled' && <p className="cal-help">此处只安排日程，到时请手动发布。</p>}
            {!isEvent && form.status === 'published' && !isManualReceipt && !editing?.operation_id && <label className="field-label">
              已发布作品链接（选填）
              <input className="field sm-field" type="url" placeholder="https://" value={form.url || ''}
                onChange={event => setForm({ ...form, url: event.target.value })} />
            </label>}
            {typeof form.url === 'string' && /^https:\/\//i.test(form.url) &&
              <a href={form.url} target="_blank" rel="noopener noreferrer">打开原作品链接</a>}
            <label className="field-label" htmlFor="calendar-note">备注</label>
            <textarea className="field sm-field" id="calendar-note" style={{ minHeight: 60 }} value={form.note}
              onChange={e => setForm({ ...form, note: e.target.value })} />
            {editing?.sourceBlock && <p role="alert">{editing.sourceBlock}</p>}
          </fieldset>
          <footer className="sm-action-bar">
            {formError && <p className="notice-error" role="alert" style={{ width: '100%', overflowWrap: 'anywhere' }}>{formError}</p>}
            {pendingCheck ? <>
              <button className="sm-btn sm-btn--ghost" disabled={saving} onClick={() => { close(); load() }}>关闭</button>
              <button className="sm-btn sm-btn--primary" disabled={saving} onClick={checkWrite}>{saving ? '查回中…' : '查回排期'}</button>
            </> : <>
              {editing
                ? <button className="btn btn-sm btn-danger" onClick={remove} disabled={saving || staleBinding}><IconTrash size={13} /> 删除</button>
                : <span />}
              <div className="calendar-editor-buttons">
                {editing && !staleBinding && manualDraft && editing.manualDraftKey && ['draft', 'scheduled'].includes(editing.status) &&
                  <button type="button" className="sm-btn" disabled={saving} onClick={() => {
                    if (JSON.stringify(form) === JSON.stringify(scheduleForm(editing))
                      || window.confirm('打开已保存的人工草稿？当前未保存的排期修改会丢失。')) onResumeDraft(editing)
                  }}>{editing.sourceBlock ? '查看历史稿件' : '打开人工草稿'}</button>}
                <button className="sm-btn sm-btn--ghost" disabled={saving} onClick={close}>取消</button>
                <button className="sm-btn sm-btn--primary" onClick={save} disabled={saving || staleBinding || !form.title.trim() || !form.date ||
                  (!!editing?.sourceBlock && (form.status === 'scheduled' || (form.status === 'published' && !editing.manuscriptId)))}>
                  {saving ? '保存中…' : '保存'}
                </button>
              </div>
            </>}
          </footer>
        </>}
      </dialog>}
    </div>
  )
}
