import { useRef, useState } from 'react'
import { createIdea, fetchIdeas, type Idea } from '../lib/api'
import type { ChatObject } from '../lib/chatObject'
import { IdeaDialog } from './IdeaDraft'
import { openSavedIdea } from './discovery'

export default function DiscussionIdea({ object, account, sessionId, turnId, question, reply }: {
  object: ChatObject; account: string; sessionId: string; turnId: string; question?: string; reply: string
}) {
  const [title, setTitle] = useState(() => question?.trim().split('\n')[0].slice(0, 120) || object.title)
  const [note, setNote] = useState(reply)
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [saved, setSaved] = useState<Idea>()
  const pending = useRef(false)
  const { ref } = object
  const matches = (idea: Idea) => idea.chatSource?.sessionId === sessionId && idea.chatSource.turnId === turnId &&
    (idea.accountId || '') === ref.accountId && idea.chatSource.objectRef.bindingGeneration === ref.bindingGeneration &&
    idea.chatSource.objectRef.kind===ref.kind && idea.chatSource.objectRef.id===ref.id &&
    idea.chatSource.objectRef.revision===ref.revision

  async function submit(confirm: boolean) {
    if (pending.current) return
    pending.current = true
    setBusy(true)
    setError('')
    try {
      if (!confirm) {
        const prior = (await fetchIdeas()).find(matches)
        if (prior) setSaved(prior)
        else setOpen(true)
        return
      }
      const row = await createIdea({
        title: title.trim(), note: note.trim(), source: 'Agent 讨论', status: 'pending',
        accountId: ref.accountId, bindingGeneration: ref.bindingGeneration ?? undefined,
        fromDiscussion: { sessionId, turnId, objectRef: ref, confirmed: true },
      })
      if (!row.id || !matches(row)) throw Error('选题回执与原讨论不一致，请核对选题库。')
      setSaved(row)
      setOpen(false)
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '无法核对选题，请重试。')
    } finally {
      pending.current = false
      setBusy(false)
    }
  }

  if (saved) return <div className="sm-actions">
    <span role="status">已关联选题「{saved.title}」</span>
    <button type="button" className="sm-btn" onClick={() => openSavedIdea(saved.id)}>打开选题</button>
  </div>
  return <>
    <button type="button" className="sm-btn sm-btn--ghost" aria-haspopup="dialog" disabled={busy} onClick={() => submit(false)}>
      {busy && !open ? '核对中…' : '从本条讨论建立选题'}
    </button>
    {!open && error && <p role="alert">{error}</p>}
    {open && <IdeaDialog title="确认选题与工作要求" close={() => setOpen(false)} busy={busy}>
      <form onSubmit={event => { event.preventDefault(); void submit(true) }}>
        <p>{account}{ref.bindingGeneration != null ? ' · 第 ' + ref.bindingGeneration + ' 代' : ' · 公共选题，所有账号可见'}</p>
        <p>来源「{object.title}」{ref.revision && ' · v' + ref.revision}</p>
        <fieldset disabled={busy}>
          <label className="field-label" htmlFor="idea-title">选题标题</label>
          <input required className="sm-field field" id="idea-title" value={title} onChange={event => setTitle(event.target.value)} />
          <label className="field-label" htmlFor="idea-note">工作要求</label>
          <textarea required className="sm-field field" id="idea-note" rows={7} value={note} onChange={event => setNote(event.target.value)} />
          <p>保存到选题库的「待做」，可从详情回到本条讨论。原任务和授权保持不变。</p>
          {error && <p role="alert">{error}</p>}
          <footer>
            <button className="sm-btn" type="button" onClick={() => setOpen(false)}>取消</button>
            <button className="sm-btn sm-btn--primary" disabled={!title.trim() || !note.trim()}>
              {busy ? '保存中…' : '确认保存选题'}
            </button>
          </footer>
        </fieldset>
      </form>
    </IdeaDialog>}
  </>
}
