import { useEffect, useRef, useState } from 'react'
import { ApiError, createIdeaSchedule, fetchSchedule, type ScheduleItem, type Idea } from '../lib/api'
import { revisitDiscussion } from '../lib/chatObject'
import { domains } from '../lib/operationsInbox'
import { renderMarkdown } from '../lib/sanitize'
import { ideaSource, ideaNote } from './ideaPreview'
import { ZoneChoice } from './IdeaTimeZone'
import { dayInZone, scheduleStamp } from './zonedDeadline'
import { IdeaDialog } from './IdeaDraft'
import { accountCaption, type PlanningAccount } from './planningAccount'
import { IconCalendar, IconTrash } from './icons'

export default function IdeaDetails({ scheduleFirst, idea, account, busy, close, advance, next, remove, error }: {
  scheduleFirst?:boolean
  idea: Idea
  account?: PlanningAccount
  busy: boolean
  close: () => void
  advance: () => void
  next: string
  remove: () => void
  error?: string
}) {
  const [unavailable, setUnavailable] = useState(false)
  const source = idea.chatSource
  const [zone, setZone] = useState(() => Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC')
  const [date, setDate] = useState(() => dayInZone(zone))
  const [slots, setSlots] = useState<ScheduleItem[]>([])
  const [lookupFailed, setLookupFailed] = useState(false)
  useEffect(() => {
    let alive = true
    fetchSchedule().then((rows) => {
      if (alive) setSlots(rows.filter(row => row.ideaId === idea.id && (row.accountId || '') === (idea.accountId || '') &&
        (row.bindingGeneration || 0) === (idea.bindingGeneration || 0)))
    }).catch(() => { if (alive) setLookupFailed(true) })
    return () => { alive = false }
  }, [idea.id, idea.accountId, idea.bindingGeneration])
  const [time, setTime] = useState('')
  const [pending, setPending] = useState(false)
  const [saving, setSaving] = useState(false)
  const [result, setResult] = useState('')
  const [scheduleError, setScheduleError] = useState('')
  const day=useRef<HTMLInputElement>(null)
  useEffect(()=>{
    if(scheduleFirst){
      day.current?.focus({ preventScroll:true })
      day.current?.scrollIntoView({ block:'center' })
    }
  },[scheduleFirst])
  const active = useRef(true)
  useEffect(() => {
    active.current = true
    return () => { active.current = false }
  }, [])

  async function schedule() {
    if (!date || saving || busy || result) return
    setSaving(true)
    setScheduleError('')
    try {
      const row = await createIdeaSchedule(idea, date, time, () => active.current, zone)
      setPending(false)
      setDate(row.date)
      setTime(row.time)
      if (row.timeZone) setZone(row.timeZone)
      setSlots(previous => [row, ...previous.filter(slot => slot.id !== row.id)])
      setResult(row.date === date && row.time === time ? '已在日历中' : '原排期已调整，已显示当前时间')
    } catch (e) {
      setPending(!(e instanceof ApiError && e.status < 500 && e.status !== 408))
      setScheduleError(e instanceof Error ? e.message : '无法确认排期结果，请查回本次排期')
    } finally { setSaving(false) }
  }

  return <IdeaDialog title="选题详情" close={close} busy={busy || saving}>
    <div className="idea-detail">
      <h2>{idea.title}</h2>
      <p>{ideaSource(idea.source)} · v{idea.revision} · {idea.accountId ? accountCaption(account) : '公共选题'}</p>
      {idea.campaignId&&<p><a href={'#/ideas/campaign/'+idea.campaignId+(idea.workId?'/'+idea.workId:'')}>查看关联活动{idea.workId?'与作品':''}</a></p>}
      {idea.feedbackSource&&<p><a href={'#/improvements/publication/'+idea.feedbackSource.publicationId}>回到作品反馈</a></p>}
      <details><summary>查看来源记录</summary>
        <p>选题 · {idea.id}</p>
        {idea.source&&<p>原始来源 · {idea.source}</p>}
        {idea.campaignId&&<p>活动 · {idea.campaignId}</p>}
        {idea.workId&&<p>作品 · {idea.workId}</p>}
      </details>
      {source && <section aria-label="原讨论">
        <p>{domains[source.objectRef.kind]}
          {source.objectRef.revision && ' · v' + source.objectRef.revision}
        </p>
        <details><summary>查看讨论编号</summary><p>{source.objectRef.id} · {source.sessionId} · {source.turnId}</p></details>
        <button type="button" className="sm-btn" disabled={busy || saving}
          onClick={() => setUnavailable(!revisitDiscussion(source))}>回到本条讨论</button>
        {unavailable && <p role="status">当前账号与浏览器未找到这轮讨论。可按上方编号核对原会话，选题仍可继续使用。</p>}
      </section>}
      {idea.note && <div className="idea-note expanded" onClick={(event) => {
        const target = event.target
        const href = target instanceof Element ? target.closest('a')?.getAttribute('href') : ''
        if (!href || !/^#\/ideas\/signal\/[a-f0-9-]{36}$/.test(href) ||
          event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
        event.preventDefault()
        if (!busy && !saving) {
          close()
          window.location.hash = href
        }
      }} dangerouslySetInnerHTML={{ __html: renderMarkdown(ideaNote(idea), true) }} />}
      <form onSubmit={(event) => { event.preventDefault(); void schedule() }}>
        <div className="sm-actions idea-quick-date">
          <strong>安排到日历</strong>
          {['今天','明天','一周后'].map((name,i)=>{
            const key = dayInZone(zone, [0, 1, 7][i])
            return <button className="sm-btn sm-btn--ghost" key={name} type="button" disabled={busy||saving||pending}
              aria-pressed={date===key} onClick={()=>{if(date!==key){setDate(key);setResult('');setScheduleError('')}}}>{name}</button>
          })}
        </div>
        <div className="sm-actions">
          <label>排期日期<input ref={day} id="idea-day" className="sm-field" type="date" required value={date}
            disabled={busy || saving || pending} onChange={(e) => { setDate(e.target.value); setResult(''); setScheduleError('') }} /></label>
          <label>时间（选填）<input className="sm-field" type="time" value={time}
            disabled={busy || saving || pending} onChange={(e) => { setTime(e.target.value); setResult(''); setScheduleError('') }} /></label>
          <ZoneChoice value={zone} disabled={busy || saving || pending} change={(value) => {
            setZone(value)
            setResult('')
            setScheduleError('')
          }} />
          {!result && <button className={scheduleFirst ? 'sm-btn sm-btn--primary' : 'sm-btn'} disabled={busy || saving || !date}>
            <IconCalendar size={16} />{saving ? '核对中…' : pending ? '查回本次排期' : '加入日历'}
          </button>}
        </div>
        {time && <p>按 {zone} 的 {date} {time} 计入日历，仅记录计划。</p>}
        {lookupFailed && <p role="alert">已有排期读取失败，请先到日历核对。</p>}
        {slots.map(row => <p key={row.id}>
          <a href={'#/calendar/day/' + row.date}>{scheduleStamp(row)}</a>
        </p>)}
        {scheduleError && <p role="alert">{scheduleError}</p>}
        {(result || scheduleError) && <p role="status">{result} <a href={'#/calendar/day/' + date}>查看当日日历</a></p>}
      </form>
      {error && <p role="alert">{error}</p>}
    </div>
    <footer>
      <button className="sm-btn btn-danger" disabled={busy || saving} onClick={remove}><IconTrash size={16} />删除选题</button>
      <button className={scheduleFirst ? 'sm-btn' : 'sm-btn sm-btn--primary'}
        title="推进状态" disabled={busy || saving} onClick={advance}>移至{next}</button>
    </footer>
  </IdeaDialog>
}
