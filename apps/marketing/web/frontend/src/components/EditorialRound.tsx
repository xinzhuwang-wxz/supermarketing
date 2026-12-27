import { scalarText } from '../lib/inputText'
import type { Fields, Run } from '../lib/skillsFlow'

function records(value:unknown):Fields[] {
  return Array.isArray(value) ? value.filter((r):r is Fields => !!r && typeof r === 'object') : []
}

export default function EditorialRound({ run }:{ run:Run }) {
  const step = run.steps.findLast(s => s.flowId === run.flowId && s.status === 'completed' &&
    run.snapshot.nodes?.[s.nodeId]?.kind === 'editorial.deliver')
  const packet = step?.output?.editorial as Fields | undefined
  if (!packet || run.trial) return null
  const groups = records(packet.decisions).filter(row => Number(row.reports) > Number(row.origins))
  const gaps = records(packet.gaps)
  const receipts = records(packet.receipts)
  if (!groups.length && !gaps.length && !packet.zeroReason && !receipts.length) return null
  return <section className="sf-audit" aria-label="本轮查新">
    <h3>{receipts.length?'稿库回执 · '+receipts.length+' 篇':'本轮查新'}</h3>
    {!!receipts.length && <p>点击稿件核对入库版本、审核进度和发布状态。</p>}
    {receipts.length===0 && !!packet.zeroReason && <p>{scalarText(packet.zeroReason)}</p>}
    {receipts.length>0 && receipts.map((item,i) => {
      const id = scalarText(item.manuscriptId)
      const variant = scalarText(item.variantId)
      return <p key={i}>
        <a href={'#/manuscripts/'+encodeURIComponent(id)+'/'+encodeURIComponent(variant)}>
          {item.reused ? '复用' : '新增'}稿件 {i+1} · v{scalarText(item.revision)}
        </a>
      </p>
    })}
    {groups.map((row,i) => <p key={i}>{scalarText(row.topic) || scalarText(row.event)} ·
      同源合并 {scalarText(row.reports)} 条报道，共 {scalarText(row.origins)} 个原始来源</p>)}
    {gaps.map((gap,i) => {
      const citations = records(gap.citations)
      const targets = Array.isArray(gap.targets) ? gap.targets.filter(id => typeof id === 'string') : []
      return <article key={i} className="sf-story">
        <strong>{scalarText(gap.reason)} {scalarText(gap.status)}</strong>
        {!!gap.url && <p>{scalarText(gap.url)} · {scalarText(gap.checkedAt)}</p>}
        {records(gap.notices).map((note,j) => <p key={j}>{scalarText(note.excerpt)} · {scalarText(note.url)}</p>)}
        {targets.map((id,index) => <details key={id} open={targets.length===1}>
          <summary>受影响原稿 {index+1}</summary>
          {citations.filter(c => c.manuscriptId===id).map((c,j) =>
            <p key={j}>入库时{scalarText(c.field)} · 「{scalarText(c.quote)}」</p>)}
          <a href={'#/manuscripts/'+encodeURIComponent(id)}>核对当前稿与发布记录</a>
        </details>)}
        {!!gap.moreCitations && <p>这里只列前 20 处引用，请逐篇核对完整原稿。</p>}
      </article>
    })}
  </section>
}
