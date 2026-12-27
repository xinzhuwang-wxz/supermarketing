import { useRef, useState, type FormEvent } from 'react'
import { fetchOutputs, request, type OutputNode } from '../lib/api'
import { displayName } from '../lib/skillDisplayNames'

type FileRef = { path: string; revision: string }
type Decision = { commandId: string; editor: string; action: 'adopt' | 'return'; note: string; at: string }
type Card = {
  commandId: string
  title: string
  goal: string
  todo: string
  editor: string
  recipient: string
  skill: string
  files: FileRef[]
  blocked?: boolean
  decisions: Decision[]
}
function list(nodes: OutputNode[]): FileRef[] {
  return nodes.flatMap(node => node.type === 'dir' ? list(node.children ?? [])
    : node.deleteRevision ? [{ path: node.path, revision: node.deleteRevision }] : [])
}
function revealIssue(element: HTMLParagraphElement | null) {
  if (!element?.getClientRects().length) return
  element.focus({ preventScroll: true })
  element.scrollIntoView({ block: 'center', inline: 'nearest' })
}

function field(form: FormData, name: string) {
  return String(form.get(name) ?? '').trim()
}

export default function SkillRecords({ scope, skill, disabled }: { scope: string; skill: string; disabled: boolean }) {
  const base = '/api/media-tasks/production/records'
  const prefix = window.location.pathname.replace(/\/index\.html$/, '').replace(/\/$/, '')
  const url = base + '?scope=' + encodeURIComponent(scope)
  const [cards, setCards] = useState<Card[]>()
  const [files, setFiles] = useState<FileRef[]>([])
  const [chosen, setChosen] = useState<FileRef[]>([])
  const [busy, setBusy] = useState(false)
  const [error, warn] = useState('')
  const [notice, say] = useState('')
  const [query, filter] = useState('')
  const [current, select] = useState('')
  const dirty = useRef(false)
  function switchCard(id: string) {
    if (dirty.current && !window.confirm('切换记录会清除尚未提交的填写内容，继续吗？')) return
    dirty.current = false
    warn('')
    say('')
    select(id)
  }
  const pending = useRef<{ signature: string; id: string } | undefined>(undefined)
  const card = cards?.find(item => item.commandId === current)
  const locked = busy || disabled
  async function load() {
    setCards(await request<Card[]>(url))
  }
  async function work(task: () => Promise<void>) {
    if (locked) return
    setBusy(true)
    warn('')
    say('')
    try { await task() }
    catch (cause) { warn(cause instanceof Error ? cause.message : '无法确认操作，请重读记录') }
    finally { setBusy(false) }
  }
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const values = new FormData(form)
    const editor = field(values, 'editor')
    const payload = card ? {
      cardId: card.commandId, base: card.decisions.length + 1, editor,
      action: field(values, 'action'), note: field(values, 'note'),
    } : {
      skill, title: field(values, 'title'), goal: field(values, 'goal'), todo: field(values, 'todo'),
      editor, recipient: field(values, 'recipient'), files: chosen,
    }
    void work(async () => {
      const signature = JSON.stringify(payload)
      if (pending.current?.signature !== signature) pending.current = { signature, id: crypto.randomUUID() }
      const result = await request<{ cardId: string }>(url, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...payload, commandId: pending.current.id }),
      })
      await load()
      pending.current = undefined
      dirty.current = false
      form.reset()
      if (!card) setChosen([])
      select(result.cardId)
      say(card ? '已登记本版决定，原交接与待办保留。' : '已交接。接手人可在本账号的交接记录中查收。')
    })
  }
  return <details className="panel skill-records" onToggle={(event) => {
    if (event.currentTarget.open && !cards && scope !== 'local') void work(load)
  }}>
    <summary className="panel-title">本号记录卡与编辑交接</summary>
    {scope === 'local' ? <p>请先选择经营账号，再为该账号保存交接记录。</p> : <>
      <p className="skill-task-note">同一账号的编辑可以查收。接手人采用本版后，发布前仍需审稿。</p>
      {error && pending.current && <small>先重读记录卡核实结果，相同内容重试会查回原操作。</small>}
      <div className="sm-actions">
        <button type="button" className="sm-btn" disabled={locked} onClick={() => void work(load)}>重读记录卡</button>
        {card && <button type="button" className="sm-btn" disabled={locked} onClick={() => switchCard('')}>新建交接</button>}
      </div>
      {cards && cards.length > 0 && <label className="field-label">交接记录
        <select className="sm-field" disabled={locked} value={current} onChange={event => switchCard(event.target.value)}>
          <option value="">新建交接</option>
          {cards.map((item, index) => <option key={item.commandId} value={item.commandId}>
            {item.title} · {item.recipient} · 第 {cards.length - index} 份
          </option>)}
        </select>
      </label>}
      {busy && <p role="status">正在核对账号和原件版本…</p>}
      {error && <p role="alert" ref={revealIssue} tabIndex={-1}>{error}</p>}
      {notice && <p role="status">{notice}</p>}
      {card && <div className="skill-record">
        <strong>{card.title}</strong>
        <p>{displayName(card.skill)} · {card.editor} 交给 {card.recipient}</p>
        <p>目标 · {card.goal}</p>
        <p>待办 · {card.todo}</p>
        <details><summary>操作记录</summary>
          <p>交接编号 {card.commandId}</p>
          {card.files.map(file => <p key={file.path}>{file.path} · {file.revision}</p>)}
          {card.decisions.map(row => <p key={row.commandId}>{row.editor} · {row.commandId}</p>)}
        </details>
        {card.blocked && <p role="alert">原件或读取范围已变化，已暂停采用。请另建记录卡。</p>}
        {card.files.map((file, i) => <div key={file.path}>
          <a href={prefix + base + '/' + card.commandId + '/' + i + '?scope=' + encodeURIComponent(scope)}
            download>{file.path}</a>
        </div>)}
        {card.decisions.map(row => <div key={row.commandId}>
          <strong>{row.action === 'adopt' ? '采用' : '退回补证'} · {row.editor}</strong>
          <p>{row.note}</p><small>{new Date(row.at).toLocaleString('zh-CN')}</small>
        </div>)}
      </div>}
      {!card?.blocked && <form key={current} onSubmit={submit} onChange={() => { dirty.current = true }}>
        <fieldset disabled={locked}>
          {card ? <>
            <label>接手编辑<input className="sm-field" required name="editor" maxLength={80} /></label>
            <label>交接决定<select className="sm-field" name="action" required defaultValue="">
              <option disabled value="">请选择</option><option value="return">退回补证</option><option value="adopt">采用本版</option>
            </select></label>
            <label>改稿与待办<textarea className="sm-field" required name="note" rows={3} maxLength={3000} /></label>
          </> : <>
            <label>记录卡主题<input className="sm-field" name="title" required maxLength={160} /></label>
            <label>目标与适用范围<textarea placeholder="为谁制作、用在哪里、哪些内容不能外发" className="sm-field" name="goal" required maxLength={2000} /></label>
            <label>选定版本与待办<textarea placeholder="请接手人继续核对哪些内容？" className="sm-field" name="todo" required maxLength={3000} /></label>
            <label>交出编辑<input className="sm-field" name="editor" required maxLength={80} /></label>
            <label>接手编辑<input className="sm-field" name="recipient" required maxLength={80} /></label>
            <button className="sm-btn" type="button" onClick={() => void work(async () => {
              const next = list(await fetchOutputs(true))
              setFiles(next)
              if (!next.length) say('内容库没有可引用的原件。')
            })}>核对内容库文件</button>
            {!!files.length && <>
              <input className="sm-field" type="search" placeholder="按目录或文件名筛选" value={query}
                aria-label="筛选交接原件" onChange={event => filter(event.target.value)} />
              <div className="skill-record-files">
                {files.filter(file => file.path.includes(query)).map(file => <label key={file.path}>
                  <input type="checkbox" checked={chosen.some(x => x.path === file.path)}
                    onChange={event => setChosen(event.target.checked ? [...chosen, file] : chosen.filter(x => x.path !== file.path))} />
                  {file.path}
                </label>)}
              </div>
            </>}
            <small>已选 {chosen.length} / 32 件</small>
            {chosen.map(file => <button type="button" className="sm-btn" key={file.path}
              onClick={() => setChosen(chosen.filter(x => x.path !== file.path))}>移除 · {file.path}</button>)}
          </>}
          <button type="submit" className="sm-btn sm-btn--primary" disabled={!card && (!chosen.length || chosen.length > 32)}>
            {card ? '登记本版决定' : '固定原件并交接'}
          </button>
        </fieldset>
      </form>}
    </>}
  </details>
}
