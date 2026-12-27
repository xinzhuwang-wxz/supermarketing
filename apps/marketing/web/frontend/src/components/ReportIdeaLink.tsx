import { useEffect, useState } from 'react'
import { createIdea, attachIdeaFeedback, fetchIdeas, type Idea } from '../lib/api'

export default function ReportIdeaLink({ generation, account, reportId, publicationId }: {
  generation: number
  account: string
  reportId: string
  publicationId: string
}) {
  const [title, setTitle] = useState('')
  const [open, setOpen] = useState(false)
  const [ideas, setIdeas] = useState<Idea[] | null>(null)
  const [choice, setChoice] = useState('')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  useEffect(() => {
    if (!open) return
    let active = true
    fetchIdeas().then((rows) => {
      if (active) setIdeas(rows)
    }).catch(() => {
      if (active) setMessage('暂时无法读取选题。可收起后重新打开。')
    })
    return () => { active = false }
  }, [open])

  const options = ideas?.filter(idea => idea.accountId === account && (!idea.feedbackSource || (
    idea.feedbackSource.reportId === reportId && idea.feedbackSource.publicationId === publicationId)))
  async function attach(create=false) {
    if (!(create ? title.trim() : choice) || busy) return
    setBusy(true)
    setMessage('')
    try {
      let id=choice
      if (create) {
        const idea=await createIdea({ accountId:account,bindingGeneration:generation,title:title.trim(),source:'作品复盘' })
        setTitle('')
        id=idea.id
        setChoice(id)
        setIdeas(rows=>[idea,...(rows||[]).filter(row=>row.id!==id)])
      }
      const saved = await attachIdeaFeedback(id, reportId, publicationId)
      setIdeas(rows => rows?.map(idea => idea.id === saved.id ? saved : idea) ?? [saved])
      setMessage('已固定选题的报告来源。')
    } catch (error) {
      setMessage((error instanceof Error ? error.message : '未确认是否已关联。')+' 如已创建，请选择原选题重试保存来源。')
    } finally {
      setBusy(false)
    }
  }
  return <details onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>关联后续选题</summary>
    {options && <>
      <label>下一轮选题标题<input className="sm-field" value={title} maxLength={150} disabled={busy}
        onChange={event=>setTitle(event.target.value)}/></label>
      <button type="button" className="sm-btn" disabled={!title.trim()||busy} onClick={()=>void attach(true)}>新建并关联本版报告</button>
      <label>本号后续选题 <select className="sm-field" value={choice} disabled={busy} onChange={event => setChoice(event.target.value)}>
        <option value="">{options.length ? '选择已有选题' : '暂无可关联选题'}</option>
        {options.map((idea,index) => <option key={idea.id} value={idea.id}>{idea.title}
          {options.some(i=>i!==idea&&i.title===idea.title)&&' · 第 '+(index+1)+' 条'}</option>)}
      </select></label>
      <button type="button" className="sm-btn" disabled={!choice || busy} onClick={() => void attach()}>保存报告来源</button>
    </>}
    {message && <p role="status">{message}</p>}
  </details>
}
