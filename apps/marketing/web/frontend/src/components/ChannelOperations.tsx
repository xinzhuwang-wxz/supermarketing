import { useState } from 'react'
import type { CalendarTarget } from '../lib/calendarNavigation'
import { type OperationHistory, type Scheduled, modes, states, pendingCount, needsCheck } from './channelHistory'

function time(value: string) {
  return new Date(value).toLocaleString('zh-CN', { dateStyle: 'short', timeStyle: 'short' })
}

function scheduleState(item: Scheduled) {
  if (item.mode === 'simulation' && item.state === 'published') return '离线模拟 · 演练完成'
  if (!item.mode && item.state === 'published') return '记录为发表 · 来源待核对'
  return (item.mode ? modes[item.mode] : '来源待核对') + ' · ' + (states[item.state] ?? '待核查')
}

export default function ChannelOperations({ history, platform, binding, onCalendar, showRecords, mode, resume }: {
  history: OperationHistory
  mode: 'manual' | 'automated'
  showRecords: boolean
  resume?: string
  platform: string
  binding: { accountId: string; bindingGeneration: number }
  onCalendar: (target?: CalendarTarget) => void
}) {
  const { publications = [], originalOperations, publicationCount = 0 } = history
  const records = [...publications, ...originalOperations].sort((a, b) =>
    Number(needsCheck(b)) - Number(needsCheck(a)))
  const [limit, setLimit] = useState(() => Math.max(5, records.findIndex(item => item.operationId === resume) + 1))
  if (!records.length && publicationCount <= 30) return null
  return <details className="channel-originals" open={showRecords || pendingCount(history) > 0}>
    <summary>可核查原操作（{records.length}）</summary>
    {records.some(needsCheck) && <p className="channel-warning">沿原操作核对结果，请勿重复提交</p>}
    <ol>
      {records.slice(0, limit).map(item => <li key={item.operationId}>
        <div>
          <strong>{item.title || ('state' in item ? '日历排期' : '发布中心回执')}</strong>
          <div className={needsCheck(item) ? 'channel-warning' : undefined}>
            {'state' in item ? scheduleState(item) : item.historyEvidence ? '原请求 · ' + item.result : item.result}
          </div>
          {'historyEvidence' in item && item.historyEvidence && <>
            <div>历史观测 · {item.historyEvidence.observation}</div>
            <div className="channel-brief">{item.historyEvidence.source} · {item.historyEvidence.observedAt
              ? time(item.historyEvidence.observedAt) : '观测时间未记录'}</div>
            <div>{item.historyEvidence.hasWorkId ? '有作品号' : '无作品号'} · {item.historyEvidence.access}</div>
            <div>{item.historyEvidence.next}</div>
          </>}
          <div className="channel-brief">
            {'state' in item ? '原排期 ' + time(item.dueAt) + ' 至 ' + time(item.expiresAt)
              : '发布中心 · ' + time(item.at)}
            {' · 绑定代次 '}{item.bindingGeneration}
            {'draftNumber' in item && item.draftNumber && ' · 草稿 ' + item.draftNumber}
          </div>
          <details><summary>操作编号</summary><code>{item.operationId}</code></details>
        </div>
        {'state' in item ? <button type="button" data-channel-jump={item.operationId} className="sm-btn" onClick={() => onCalendar({
          accountId: binding.accountId, scheduleId: item.scheduleId, operationId: item.operationId,
        })}>查看原排期</button> : <a className="sm-btn" href={'#/publish/receipt/' + platform + '/' + item.operationId + '?from=publish-' + mode}
          data-channel-jump={item.operationId}>查看原回执</a>}
      </li>)}
    </ol>
    {limit < records.length && <button type="button" className="sm-btn" onClick={() => setLimit(limit + 10)}>查看更多原操作</button>}
    {publicationCount > 30 && <a className="sm-btn sm-btn--ghost" data-channel-jump="tasks" href="#/tasks">到任务收件箱核对全部 {publicationCount} 条发布记录</a>}
  </details>
}
