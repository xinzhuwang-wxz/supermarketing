import { useEffect, useRef, useState } from 'react'
import { request, sendSignal } from '../lib/api'
import { readWindow, type Feed } from '../lib/attention'
import { explicitTask, discussionTarget, openDiscussion } from '../lib/chatObject'
import { blankInbox, domains, priority, states, taskKey, type Task } from '../lib/operationsInbox'
import { chatScope } from '../lib/store'
import { IdeaDialog } from './IdeaDraft'
import type { Directory } from './workspaceNavigation'

function reason(task: Task, deferred: boolean) {
  if (task.status === 'unknown') return '优先查回结果，避免重复提交'
  if (task.status === 'failed') return '先核实失败原因'
  if (task.status !== 'waiting') return states[task.status]
  if (task.context?.优先处理) return '优先 · ' + task.context.优先处理
  if (task.context?.截止) return '有截止时间 · ' + task.context.截止
  if (task.result.includes('冲突')) return '优先解决冲突'
  return deferred ? '建议稍后 · 先处理待核实、失败或有时限的工作' : task.result
}

async function directory(scope: string, signal: AbortSignal) {
  const data = await request<Directory>('/api/operating-accounts?limit=0', { signal })
  const accountId = data.active || ''
  const selected = data.current
  if ((accountId && selected?.accountId !== accountId) || scope !== chatScope(accountId, selected?.bindingGeneration)) {
    throw Error('账号或授权已变化，请回到原账号。')
  }
  return { accountId, bindingGeneration: selected?.bindingGeneration ?? null, selected: undefined,
    name: selected?.displayName || '本地工作区', duplicate: selected?.duplicate }
}

type Owner = Awaited<ReturnType<typeof directory>>
type Props = { scope: string; question: string; close: () => void; send: () => void }

export default function WorkRoute({ scope, question, close, send }: Props) {
  const [owner, setOwner] = useState<Owner>()
  const [feed, setFeed] = useState<Feed>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [search, setSearch] = useState('')
  const [adding, setAdding] = useState(false)
  const [saved, setSaved] = useState<{ id: string; duplicate: boolean }>()
  const pending = useRef<AbortController | null>(null)
  const [answer, setAnswer] = useState('')
  const target = explicitTask(question, owner?.accountId ?? '')
  const pinned = target.ids.length > 0
  const matches = (item: Task) => !pinned || (target.ids.every(id =>
    [item.id, item.reference, item.operationId, item.requestId].includes(id)) &&
    (!target.revision || target.revision === item.revision))
  useEffect(() => {
    const initial = new AbortController()
    directory(scope, initial.signal).then((value) => {
      if (!initial.signal.aborted) setOwner(value)
    }).catch((e) => { if (!initial.signal.aborted) setError(e instanceof Error ? e.message : '无法核对当前账号，请重新打开') })
    return () => { initial.abort(); pending.current?.abort() }
  }, [scope])

  async function load(cursor = '', task?: Task) {
    if (!owner || busy) return
    setError('')
    const controller = new AbortController()
    pending.current = controller
    setBusy(true)
    try {
      const next = await readWindow(owner, controller.signal, { ...blankInbox, cursor,
        query: task ? '' : target.ids[0] ?? search, selected: task ? taskKey(task) : '' })
      if (controller.signal.aborted) return
      if (!task) { setFeed(next); return }
      const fresh = next.items.find(row => taskKey(row) === taskKey(task))
      if (!fresh?.discussable || !matches(fresh) || fresh.changeId !== task.changeId || fresh.revision !== task.revision) {
        throw Error('任务已变化，请重新核对版本与目标。')
      }
      const object = discussionTarget(owner, fresh)
      if (object) {
        close()
        openDiscussion(object, undefined, answer.trim() ? question + '\n补充：' + answer.trim() : question)
      }
    } catch (cause) {
      setFeed(undefined)
      setError(cause instanceof Error ? cause.message : '暂时无法读取，请重试')
    } finally { setBusy(false) }
  }

  async function record(form: FormData) {
    if (!owner || busy) return
    const controller = new AbortController()
    pending.current = controller
    setBusy(true)
    setError('')
    try {
      await readWindow(owner, controller.signal)
      if (controller.signal.aborted) return
      const key = form.get('key')
      const observed = form.get('observed')
      if (typeof key !== 'string' || typeof observed !== 'string') throw Error('请核对来源编号与观察时间。')
      setSaved(await sendSignal<{ id: string; duplicate: boolean }>('/ingest', {
        accountId: owner.accountId, bindingGeneration: owner.bindingGeneration,
        source: form.get('source'), sourceDescription: form.get('description'),
        key: key.trim(), revision: Number(form.get('revision')),
        observed: new Date(observed).toISOString(),
        evidence: question, purpose: 'research', gap: form.has('urgent') ? '紧急核查' : '',
      }))
    } catch (cause) { setError(cause instanceof Error ? cause.message : '暂时无法读取，请重试') }
    finally { setBusy(false) }
  }

  const visible = feed?.items.filter(item => item.discussable && matches(item)) ?? []
  const first = visible[0]
  return <IdeaDialog title="这条要求对应哪项工作？" busy={busy} close={close}>
    <blockquote className="wr-route-question" style={{ whiteSpace:'pre-wrap',overflowWrap:'anywhere' }}>{question}</blockquote>
    {!owner && !error && <p role="status">正在核对账号…</p>}
    {owner && <>
      <p>{owner.duplicate && <strong>存在同名账号，请核对编号。<br /></strong>}
        {owner.name}{owner.duplicate && ' · '+owner.accountId.slice(0,8)}
      </p>
      {!feed && <><p>如需换号，请先关闭并切换工作区。原问题保存在当前账号。</p>
        <footer>
          {!pinned && !error && <button className="sm-btn" disabled={busy} onClick={send}>仅在当前对话发送</button>}
          <button className="sm-btn sm-btn--primary" disabled={busy} onClick={() => load()}>确认账号，查看工作</button>
        </footer></>}
      {feed && !adding && <>
        {!pinned && <form onSubmit={(e) => { e.preventDefault(); void load() }}>
          <label className="field-label">查找原任务
            <input className="sm-field field" value={search} maxLength={256} placeholder="任务名称或编号"
              onChange={e => setSearch(e.target.value)} />
          </label>
          <footer>
            <button type="button" className="sm-btn" disabled={busy} onClick={() => setAdding(true)}>登记新机会</button>
            <button className="sm-btn" disabled={busy}>查找</button>
          </footer>
        </form>}
        <p>选中任务后可核对问题，再决定是否发送。</p>
        {!!feed.unavailable.length && <p role="alert">部分来源暂时无法核实，请稍后再查。</p>}
        {!visible.length && <p>{pinned ? '没有匹配此编号与版本的授权任务，请核对原目标。' : '本页没有可讨论的工作。'}</p>}
        {!!visible.length && <label className="field-label">补充原问题（选填）
          <input className="field sm-field" value={answer} onChange={e => setAnswer(e.target.value)} maxLength={1000}/>
        </label>}
        {visible.map(task => <section key={taskKey(task)}>
          <p><strong>{domains[task.kind]} · {task.title} {task.revision && ' · v' + task.revision}</strong>
            <br />{reason(task, priority(first) <= 2 && priority(task) > 2)}</p>
          <details><summary>任务编号</summary><code>{task.id}</code></details>
          <button className="sm-btn" disabled={busy} onClick={() => load('', task)}>接回原讨论</button>
        </section>)}
        <footer>
          {feed.previous && <button className="sm-btn" disabled={busy} onClick={() => load(feed.previous)}>上一页</button>}
          {feed.next && <button className="sm-btn" disabled={busy} onClick={() => load(feed.next)}>下一页</button>}
        </footer>
      </>}
      {adding && !saved && <form onSubmit={(e) => { e.preventDefault(); void record(new FormData(e.currentTarget)) }}>
        <p>将上方原文作为研究信号，活动归属待确认。同一来源和版本可直接查回。</p>
        <fieldset disabled={busy}>
          <label className="field-label">来源<select className="sm-field field" name="source">
            <option value="import">访谈或导入</option><option value="reply">用户回复</option>
            <option value="trend">热点</option><option value="feedback">作品反馈</option>
          </select></label>
          <label className="field-label">来源说明<input className="sm-field field" name="description" required maxLength={1000}/></label>
          <label className="field-label">来源编号<input className="sm-field field" name="key" required pattern=".*\S.*" maxLength={400}/></label>
          <label className="field-label">来源版本<input className="sm-field field" type="number" name="revision" required min="1" defaultValue="1"/></label>
          <label className="field-label">观察时间<input className="sm-field field" type="datetime-local" name="observed" required/></label>
          <label><input type="checkbox" name="urgent"/> 紧急核查，优先于普通候选</label>
          <footer>
            <button type="button" className="sm-btn" onClick={() => setAdding(false)}>返回任务</button>
            <button className="sm-btn sm-btn--primary">确认登记信号</button>
          </footer>
        </fieldset>
      </form>}
      {saved && <p role="status">{saved.duplicate ? '已查回原信号' : '已登记，待确认活动归属'} ·
        <a href={'#/ideas/signal/' + saved.id} onClick={close}>查看信号</a></p>}
    </>}
    {busy && <p role="status">正在核对…</p>}
    {error && <p role="alert">{error}</p>}
  </IdeaDialog>
}
