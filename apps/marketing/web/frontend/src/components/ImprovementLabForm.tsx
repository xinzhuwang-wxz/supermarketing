import { useState, type ReactNode } from 'react'
import type { Run } from '../lib/skillsFlow'
import { runLabel, when, type RecordInfo } from '../lib/improvementLab'

export function Form({ submit, children }: {
  submit: (data: FormData) => Promise<void>; children: ReactNode
}) {
  const [error,setError] = useState('')
  return <form className="il-stack" onInvalid={e => {
    const sample = (e.target as HTMLElement).closest<HTMLDetailsElement>('details.il-sample')
    if (sample) sample.open = true
  }} onSubmit={async event => {
    event.preventDefault()
    const form = event.currentTarget
    const data = new FormData(form,(event.nativeEvent as SubmitEvent).submitter)
    setError('')
    try {
      await submit(data)
      delete form.dataset.edited
    } catch (e) {
      requestAnimationFrame(() => form.querySelector('[role="alert"]')?.scrollIntoView({block:'center'}))
      setError(e instanceof Error ? e.message : '提交失败，请核对输入')
    }
  }}>
    {children}
    {error && <p role="alert">{error}</p>}
  </form>
}

export function RunSelect({runs,name,choose}: {runs:Run[]; name:string; choose?:(id:string)=>void}) {
  return <label>来源运行<select className="sm-field" name={name} required defaultValue="" onChange={event => choose?.(event.target.value)}>
    <option value="" disabled>选择本版已完成的正式运行</option>
    {runs.map(run => <option key={run.id} value={run.id}>
      {runLabel(run)}
    </option>)}
  </select></label>
}

const actions: Record<string,string> = {
  create:'建立记录',stop:'停止试用',freeze:'冻结试验',grade:'独立盲评',activate:'启用试用',pause:'暂停',rollback:'回退',
  propose:'提交提案',approve:'批准',reject:'拒绝',withdraw:'撤回',
}
export function History({row}: {row:RecordInfo}) {
  return <details>
    <summary>版本与操作记录</summary>
    <ol className="il-timeline">{row.events.map((e,i) => <li key={i}>
      <time dateTime={e.at}>{when(e.at)}</time><div><strong>{actions[e.action] ?? e.action}</strong> · {e.actor}
        {e.reason&&<p>{e.reason}</p>}</div>
    </li>)}</ol>
    <p>工作流 v{row.scope.version} · 第 {row.scope.bindingGeneration} 代绑定</p>
    <p>编号 {row.id} · 内容摘要 {row.digest}</p>
  </details>
}
