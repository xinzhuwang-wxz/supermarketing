import { useState } from 'react'
import { IconBookmark, IconChevron, IconChat } from './icons'
import { canDiscussTask, discussTask } from '../lib/chatObject'
import { taskKey, taskTitle, type Task } from '../lib/operationsInbox'
import type { Feed, Follow } from '../lib/attention'
import type { WatchControl } from './useAttentionFeed'
import TaskTrace from './TaskTrace'

const schedule: Record<Follow['cadence'], string> = {
  immediate:'有变化时提醒', daily:'每日摘要', weekly:'每周摘要',
}
function time(value:number) {
  return new Date(value*1000).toLocaleString('zh-CN',{ month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit' })
}

export function AttentionControls({ data,task,control }: { data:Feed;task:Task;control:WatchControl }) {
  const options = task.branches || []
  const [id,choose] = useState('task:' + taskKey(task))
  const active = data.follows.find(f => f.id === id)
  const [copied,copy] = useState('')
  const { pending,watch } = control
  const url = new URL(window.location.href)
  url.hash = '/tasks/detail?' + new URLSearchParams({ item:taskKey(task), account:data.accountId,
    generation: String(data.bindingGeneration ?? '') })
  const copyLink = async () => {
    try {
      await navigator.clipboard.writeText(url.toString())
      copy('任务链接已复制')
    } catch { copy(url.toString()) }
  }
  return <div className="oi-context-actions">
    <div className="sm-actions">
      {canDiscussTask(task) && <button type="button" className="sm-btn" data-resume="discuss" onClick={()=>discussTask(data,task)}>
        <IconChat size={16}/>与 Agent 讨论
      </button>}
      {options.length > 0 && <button type="button" className="sm-btn" aria-pressed={!!active} disabled={pending}
        onClick={()=>void watch(id, active ? 'remove' : 'follow')}>
        <IconBookmark size={16}/>{active ? '取消关注' : '关注' + (options.find(row=>row.id===id)?.kind || '任务')}
      </button>}
      <TaskTrace accountId={data.accountId} bindingGeneration={data.bindingGeneration}
        accountName={data.selected?.displayName} task={task}/>
      <button type="button" className="sm-btn sm-btn--ghost" onClick={()=>void copyLink()}>复制链接</button>
    </div>
    {options.length > 1 && <details className="oi-follow-options">
      <summary><IconChevron size={15}/>关注范围和提醒</summary>
      <label>选择范围<select className="sm-field" value={id} onChange={event=>choose(event.target.value)}>
        {options.map(option=><option key={option.id} value={option.id}>
          {option.kind} · {option.id === 'task:' + taskKey(task) ? taskTitle(task) : option.name}
          {data.follows.some(row=>row.id===option.id) ? ' · 已关注' : ''}
        </option>)}
      </select></label>
      {active ? <Reminder follow={active} control={control}/> : <button type="button" className="sm-btn"
        disabled={pending} onClick={()=>void watch(id,'follow')}>关注所选范围</button>}
    </details>}
    {active && options.length === 1 && <Reminder follow={active} control={control}/>}
    {copied && (copied.startsWith('http') ? <input readOnly className="sm-field" aria-label="任务链接" value={copied}
      onFocus={e=>e.target.select()}/> : <span role="status">{copied}</span>)}
    <Feedback control={control}/>
  </div>
}

function Feedback({ control }: { control:WatchControl }) {
  return control.issue ? <p role="alert">{control.issue}</p> : control.notice ? <p role="status">{control.notice}</p> : null
}

function Reminder({ follow,control }: { follow:Follow;control:WatchControl }) {
  const { watch,pending } = control
  const id = follow.id
  return <div className="oi-reminder">
    {follow.total > 0 && <>
      <label>站内提醒<select className="sm-field" value={follow.cadence} disabled={pending}
        onChange={e=>void watch(id,'cadence',{ cadence:e.target.value as Follow['cadence'] })}>
        {Object.entries(schedule).map(([value,label])=><option key={value} value={value}>{label}</option>)}
      </select></label>
      {follow.mutedUntil ? <div className="sm-actions">
        <span>暂缓至 {time(follow.mutedUntil)}</span>
        <button className="sm-btn" type="button" disabled={pending} onClick={()=>void watch(id,'resume')}>恢复提醒</button>
      </div> : <label>暂缓提醒<select className="sm-field" value="" disabled={pending}
        onChange={(e)=>{if (e.target.value) void watch(id,'snooze',{ seconds:Number(e.target.value) })}}>
        <option value="">选择时长</option>
        <option value="3600">1 小时</option>
        <option value="86400">1 天</option>
        <option value="604800">7 天</option>
      </select></label>}
      {follow.changed && <button type="button" disabled={pending} className="sm-btn" onClick={()=>void watch(id,'read')}>
        {follow.changedCount>1?'将这组 '+follow.changedCount+' 条变化标为已读':'标为已读'}</button>}
    </>}
    <button type="button" className="sm-btn sm-btn--ghost" disabled={pending}
      onClick={()=>void watch(id,'remove')}>取消关注</button>
  </div>
}

export function AttentionList({ data,control,select }: { data:Feed;control:WatchControl;select:(key:string)=>void }) {
  return <section aria-label="我的关注" className="oi-follow-list">
    <header className="oi-line"><h3 className="sm-section-title">我的关注 · {data.follows.length}</h3>
      {!!data.branch && <button type="button" className="sm-btn sm-btn--ghost" onClick={()=>select('')}>显示全部关注</button>}
    </header>
    <Feedback control={control}/>
    {!data.follows.length && <p>打开一项任务，点「关注任务」。也可以在详情里关注它所属的活动、工作或账号。</p>}
    {data.follows.map(follow=><div className="oi-follow" key={follow.id} data-active={data.branch===follow.id}>
      <button type="button" aria-pressed={data.branch===follow.id} disabled={!follow.total} onClick={()=>select(data.branch===follow.id?'':follow.id)}>
        <strong>{follow.name}</strong>
        <span>{follow.kind} · {follow.pending} 项待处理 · {follow.total} 条记录
          {follow.alert ? ' · '+follow.dueCount+' 条新提醒' : follow.mutedUntil ? ' · 已暂缓' : follow.changed && follow.nextDigestAt ?
            ' · ' + time(follow.nextDigestAt) + ' 汇总' : ' · ' + schedule[follow.cadence]}</span>
      </button>
      <details><summary aria-label={'管理关注 · '+follow.name}><IconChevron size={16}/>设置</summary>
        <Reminder follow={follow} control={control}/>
      </details>
    </div>)}
    {!!data.follows.length && <p className="oi-sub">暂缓仅改变站内提醒，任务继续执行。待处理事项仍可在原队列查看。</p>}
  </section>
}
