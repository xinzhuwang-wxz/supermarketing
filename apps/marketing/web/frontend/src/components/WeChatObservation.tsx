import { type Readback, states, observations, time, reason } from './wechatReadback'

function pages(values?: number[]) {
  if (!Array.isArray(values) || !values.length || !values.every(n => Number.isSafeInteger(n) && n > 0)) return ''
  return '第 ' + values.join('、') + ' 页'
}

export default function WeChatObservation({ result }: { result: Readback }) {
  const prior = result.lastConfirmed
  const drafts = pages(result.draftPages)
  const publications = pages(result.publicationPages)
  const priorStatus = prior && typeof prior.status === 'string' && Object.hasOwn(states, prior.status) && states[prior.status]
  return <>
    <p>{reason(result.reason) || observations[result.status][1]}</p>
    <dl>
      {time(result.originalAt) && <div><dt>原存稿</dt><dd>{time(result.originalAt)}</dd></div>}
      {time(result.observedAt) && <div><dt>核实时点</dt><dd>{time(result.observedAt)}</dd></div>}
      {time(result.publishedAt) && <div><dt>平台发表记录创建时间</dt><dd>{time(result.publishedAt)}</dd></div>}
      {time(result.sentAt) && <div><dt>发送时间</dt><dd>{time(result.sentAt)}</dd></div>}
      {typeof result.titleMatched === 'boolean' && <div><dt>标题比对</dt><dd>{result.titleMatched ? '与原稿一致，正文和图片尚未比对' : '与原稿不同，请核对版本'}</dd></div>}
      {typeof result.workId === 'string' && /^[1-9]\d{0,30}_1$/.test(result.workId) &&
        <div><dt>作品编号</dt><dd>{result.workId}</dd></div>}
      {typeof result.deleted === 'boolean' && <div><dt>删除标记</dt><dd>{result.deleted ? '已标记删除' : '未标记删除'}</dd></div>}
      <div><dt>公开访问</dt><dd>未核实</dd></div>
      {drafts && <div><dt>草稿箱</dt><dd>{drafts}</dd></div>}
      {publications && <div><dt>发表记录</dt><dd>{publications}</dd></div>}
      {prior && priorStatus && time(prior.observedAt) && prior.observedAt !== result.observedAt &&
        <div><dt>上次确认</dt><dd>{priorStatus} · {time(prior.observedAt)}</dd></div>}
    </dl>
  </>
}
