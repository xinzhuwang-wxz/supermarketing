import { useState } from 'react'
import type { CalendarTarget } from '../lib/calendarNavigation'
import { type OperationHistory, type Scheduled, modes, states, pendingCount, needsCheck } from './channelHistory'

function time(value: string) {
  return new Date(value).toLocaleString('zh-CN', { dateStyle: 'short', timeStyle: 'short' })
}

function scheduleState(item: Scheduled) {
  if (item.mode === 'simulation' && item.state === 'published') return '离线模拟 · 演练完成'
  if (!item.mode && item.state === 'published') return '记录为发表 · 来源待核对'
  const state = item.state==='unknown'?'结果待确认，已暂停新提交'
    : item.state==='record_pending'?'本地记录待补，已暂停新提交'
      : item.state==='draft'?'已存草稿，未公开':states[item.state] ?? '待核查'
  return (item.mode==='authentication'?'平台提交':item.mode ? modes[item.mode] : '来源待核对') + ' · ' + state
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
    <summary>发布记录（{records.length}）</summary>
    {records.some(needsCheck) && <p className="channel-warning">先确认上次提交结果，请勿重复提交</p>}
    <ol>
      {records.slice(0, limit).map(item => <li key={item.operationId}>
        <div>
          <strong>{item.title || ('state' in item ? '日历排期' : '发布中心提交')}</strong>
          <div className={needsCheck(item) ? 'channel-warning' : undefined}>
            {'state' in item ? scheduleState(item) : item.historyEvidence ? '本次提交 · ' + item.result : item.result}
          </div>
          {'historyEvidence' in item && item.historyEvidence && <>
            <div>上次核实 · {item.historyEvidence.observation}</div>
            <div className="channel-brief">{item.historyEvidence.source==='原作品读回'?'平台作品记录':item.historyEvidence.source} · {item.historyEvidence.observedAt
              ? time(item.historyEvidence.observedAt) : '核实时间未记录'}</div>
            <div>{item.historyEvidence.hasWorkId ? '有作品号' : '无作品号'} · {item.historyEvidence.access}</div>
            <div>{item.historyEvidence.next}</div>
          </>}
          <div className="channel-brief">
            {'state' in item ? '原排期 ' + time(item.dueAt) + ' 至 ' + time(item.expiresAt)
              : '发布中心 · ' + time(item.at)}
            {item.bindingGeneration !== binding.bindingGeneration && ' · 重新绑定前的记录'}
            {'draftNumber' in item && item.draftNumber && ' · 草稿 ' + item.draftNumber}
          </div>
          <details><summary>发布编号</summary><code>{item.operationId}</code></details>
        </div>
        {'state' in item ? <button type="button" data-channel-jump={item.operationId} className="sm-btn" onClick={() => onCalendar({
          accountId: binding.accountId, scheduleId: item.scheduleId, operationId: item.operationId,
        })}>查看原排期</button> : <a className="sm-btn" href={'#/publish/receipt/' + platform + '/' + item.operationId + '?from=publish-' + mode}
          data-channel-jump={item.operationId}>查看提交结果</a>}
      </li>)}
    </ol>
    {limit < records.length && <button type="button" className="sm-btn" onClick={() => setLimit(limit + 10)}>查看更多发布记录</button>}
    {publicationCount > 30 && <a className="sm-btn sm-btn--ghost" data-channel-jump="tasks" href="#/tasks">到任务收件箱核对全部 {publicationCount} 条发布记录</a>}
  </details>
}
