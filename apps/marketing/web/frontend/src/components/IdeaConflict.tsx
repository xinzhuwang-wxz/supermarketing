import { useEffect, useRef, useState } from 'react'
import { request, type IdeaInput } from '../lib/api'
import { differences, resolveEdit, type Choices, type MergeField } from './ideaEdits'

type Directory = {
  campaigns: { id: string; title: string }[]
  works: { id: string; title: string; campaign: string; account: string | null }[]
}
const labels = { title: '标题', note: '备注 / 角度', source: '来源', status: '状态', links: '活动与作品' }
const statuses: Record<string, string> = { pending: '待做', doing: '进行中', done: '已完成' }

function describe(input: IdeaInput, field: MergeField, directory?: Directory) {
  if (field === 'status') return statuses[input.status || 'pending'] || input.status
  if (field !== 'links') return input[field] || '未填写'
  const campaign = directory?.campaigns.find(c => c.id === input.campaignId)
  const work = directory?.works.find(w => w.id === input.workId && w.campaign === input.campaignId &&
    (!w.account || w.account === input.accountId))
  return [
    input.campaignId ? campaign?.title || '待核对活动' : '未关联活动',
    input.workId ? work?.title || '待核对作品' : '未关联作品',
  ].join('\n')
}

export default function IdeaConflict({ initial, form, latest, apply }: {
  initial: IdeaInput
  form: IdeaInput
  latest: IdeaInput
  apply: (next: IdeaInput) => void
}) {
  const [choices, setChoices] = useState<Choices>({})
  const [directory, setDirectory] = useState<Directory>()
  const heading = useRef<HTMLHeadingElement>(null)
  const rows = differences(initial, form, latest).filter(row => row.changed)
  const links = rows.some(row => row.field === 'links')
  useEffect(() => {
    heading.current?.focus()
    if (!links) return
    const controller = new AbortController()
    request<Directory>('/api/marketing-signals', { signal: controller.signal })
      .then((result) => { if (!controller.signal.aborted) setDirectory(result) })
      .catch(() => { /* Keep the reference labels available without the directory. */ })
    return () => controller.abort()
  }, [links])
  const merged = resolveEdit(initial, form, latest, choices)
  const pending = rows.filter(row => !row.choice && !choices[row.field]).length
  return <section className="idea-conflict" aria-label="选题版本对照">
    <h4 ref={heading} tabIndex={-1}>核对第 {initial.revision} 版与第 {latest.revision} 版</h4>
    <p>单方修改已选中。双方修改同一项时，请选择要保留的内容。应用后仍可编辑。</p>
    {rows.map(({ field, choice, identical }) => {
      const selected = choices[field] ?? choice
      return <fieldset key={field}>
        <legend>{labels[field]} <span>{identical ? '双方一致' : !choice ? '双方都修改了' : choice === 'mine' ? '仅我修改' : '仅对方修改'}</span></legend>
        <div className="idea-base"><span>原版</span>{describe(initial, field, directory)}</div>
        <div className="idea-options">
          {(['mine', 'latest'] as const).map(side => <label key={side} data-selected={selected === side}>
            <span><input type="radio" name={'idea-' + field} value={side} checked={selected === side}
              onChange={() => setChoices({ ...choices, [field]: side })} />{side === 'mine' ? '我的修改' : '最新版本'}</span>
            {describe(side === 'mine' ? form : latest, field, directory)}
          </label>)}
        </div>
        {field === 'links' && <details><summary>核对关联编号</summary>
          <p>我的修改 · {form.campaignId || '无活动'} · {form.workId || '无作品'}</p>
          <p>最新版本 · {latest.campaignId || '无活动'} · {latest.workId || '无作品'}</p>
        </details>}
      </fieldset>
    })}
    {!rows.length && <p>可编辑的内容一致。请核对最新版本后继续。</p>}
    <footer>
      <span role="status">{pending ? '还有 ' + pending + ' 项待选择' : '尚未提交'}</span>
      <button className="sm-btn sm-btn--primary" type="button" disabled={!merged} onClick={() => merged && apply(merged)}>应用选择并继续编辑</button>
    </footer>
  </section>
}
