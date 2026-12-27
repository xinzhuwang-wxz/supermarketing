import ChatLocation from './ChatLocation'
import { locationLabel, type ChatObject } from '../lib/chatObject'
import { domains, states } from '../lib/operationsInbox'

export default function ChatObjectCard({ object, account, busy, detach }: {
  object: ChatObject
  account: string
  busy: boolean
  detach: () => void
}) {
  const { ref, title, target, inbox } = object
  const version = ref.revision ? (/^\d+$/.test(ref.revision) ? 'v' : '') + ref.revision : ''
  const destination = target.startsWith('#/') && target.split('/').length > 2 ? target : inbox
  return <section className="chat-object" aria-label="关联任务">
    <div className="chat-object-main">
      <div className="chat-object-title">
        <span>{domains[ref.kind]} · {states[ref.status]}</span>
        <strong title={title}>{title} {version}</strong>
      </div>
      <div className="chat-object-links">
        {ref.kind === 'manuscript' && <ChatLocation target={async () => object} account={account} disabled={busy}
          selected={ref.location} />}
        {ref.kind === 'manuscript' && <a href={'#/manuscripts/' + ref.reference + '/' + ref.id +
        '?focus=collaboration&revision=' + ref.revision}>协作改稿</a>}
        {destination.startsWith('#/') && <a href={destination}>{ref.kind === 'manuscript' ? '返回原稿' : '返回原任务'}</a>}
        {inbox.startsWith('#/') && destination !== inbox && <a href={inbox}>任务详情</a>}
      </div>
    </div>
    {ref.location && <span className="chat-location-summary">
      {locationLabel(ref.location)} · {ref.location.startsWith('p:') ? '仅发送摘要和选段' : '仅发送摘要和媒体位置，原件留在本机'}
    </span>}
    <div className="chat-object-row">
      <span>{account}{ref.bindingGeneration != null && ' · 第 ' + ref.bindingGeneration + ' 代'}</span>
      <details>
        <summary>只读范围与编号</summary>
        <p>每轮只读任务摘要{ref.kind === 'manuscript' && (ref.location ? '和明确选择的内容' : '和正文前 220 字')}。</p>
        {ref.kind === 'manuscript' && <p>在回复下核对改稿与出处，开启单稿授权并确认后才写入。可随时撤销授权。</p>}
        {ref.accountId && <div>账号 {ref.accountId}</div>}
        <div>对象 {ref.id}</div>
        {ref.reference && <div>来源 {ref.reference}</div>}
        {ref.operationId && <div>操作 {ref.operationId}</div>}
        {ref.requestId && <div>请求 {ref.requestId}</div>}
      </details>
      <button className="sm-btn sm-btn--ghost" type="button" disabled={busy} onClick={detach}
        title="保留输入，在新对话中移除关联">移除关联</button>
    </div>
  </section>
}
