import { scalarText } from '../lib/inputText'
import { useEffect, useState } from 'react'
import { request } from '../lib/api'
import type { Fields } from '../lib/skillsFlow'

type Counts = {
  period:string
  unit:string
  denominator:number
  points:{ label:string; value:number }[]
}
type Props = { story:Fields; update:(next:Fields)=>void }

function Choices({ text,prior,apply }:{ text:string; prior?:Fields; apply:(chart:Counts)=>void }) {
  const [rows,setRows] = useState<Counts[]>()
  const [error,setError] = useState('')
  const [index,select] = useState<number>()
  const [attempt,retry] = useState(0)
  const [hidden,hide] = useState<string[]>()
  useEffect(() => {
    if (!text) return
    const controller = new AbortController()
    const timer = setTimeout(() => {
      request<{ series:Counts[] }>('/api/skills-flow/editorial/charts',{
        method:'POST',headers:{ 'Content-Type':'application/json' },body:JSON.stringify({ text }),signal:controller.signal,
      }).then((result) => {
        if (!controller.signal.aborted) setRows(result.series)
      }).catch((e) => {if (!controller.signal.aborted) setError(e.message)})
    },250)
    return () => {clearTimeout(timer);controller.abort()}
  },[text,attempt])

  if (!text) return <p>先在事件来源中填入原文摘录</p>
  if (error) return <div className="sf-row"><p role="alert">{error}</p>
    <button type="button" className="btn btn-sm" onClick={()=>{setError('');retry(attempt+1)}}>重试</button></div>
  if (!rows) return <p role="status">正在读取摘录…</p>
  const saved:Fields[] = Array.isArray(prior?.points) ? prior.points : []
  const match = rows.findIndex(item=>item.period === prior?.period && item.unit === prior.unit &&
    item.denominator === prior.denominator && saved.length > 0 && saved.every(p=>
    item.points.some(v=>v.label === p?.label && v.value === p?.value)))
  const current = index ?? Math.max(0,match)
  const row = rows[current]
  if (!row) return <p>这段摘录里没找到可比较的数字。可识别“2026年样本100人，甲组20人、乙组80人”这样的原句</p>
  const excluded = hidden ?? (match < 0 ? [] :
    row.points.filter(p=>!saved.some(v=>v.label===p.label)).map(p=>p.label))
  const points = row.points.filter(p=>!excluded.includes(p.label))
  const title = (item:Counts)=>item.period+' · 共 '+item.denominator+item.unit
  return <>
    {prior && match < 0 && <p role="alert">原来的图表与当前摘录不符，请重新选择</p>}
    {rows.length > 1 ? <label>选一组数据<select value={current} onChange={(e)=>{select(Number(e.target.value));hide([])}}>
      {rows.map((item,i)=><option key={i} value={i}>{title(item)} · {item.points[0].label}</option>)}
    </select></label> : <h4>{title(row)}</h4>}
    <table aria-label="分项对比预览" style={{ width:'100%',tableLayout:'fixed',fontVariantNumeric:'tabular-nums' }}>
      <tbody>{row.points.map(({ label,value })=>{
        const checked = !excluded.includes(label)
        return <tr key={label}>
          <th scope="row" style={{ fontWeight:400,textAlign:'left',paddingBlock:4 }}>
            <label className="sf-check"><input type="checkbox" checked={checked}
              onChange={()=>hide(checked ? [...excluded,label] : excluded.filter(v=>v!==label))}/>{label}</label>
          </th>
          <td aria-hidden="true" style={{ width:'38%' }}>
            {checked && <div style={{ height:12,background:'var(--border)' }}>
              <div style={{ height:'100%',width:(value/row.denominator*100)+'%',background:'var(--accent-end)' }}/>
            </div>}
          </td>
          <td style={{ textAlign:'right' }}>{value}{row.unit}</td>
        </tr>
      })}</tbody>
    </table>
    {points.length<row.points.length && <p role="status">已选 {points.length} 项，比例仍按原总数 {row.denominator}{row.unit} 计算。</p>}
    {points.length > 12 && <p role="alert">请保留最多 12 项</p>}
    <button type="button" className="btn btn-sm btn-primary" disabled={!points.length || points.length>12}
      onClick={()=>apply({ ...row,points })}>使用这张图</button>
  </>
}

export function EditorialChart({ story,update }:Props) {
  const sources:Fields[] = Array.isArray(story.sources) ? story.sources : []
  const chart = story.chart as Fields | undefined
  const [source,select] = useState<number>()
  if (source === undefined) return <div className="sf-row">
    <button type="button" className="btn btn-sm" onClick={()=>select(
      typeof chart?.source === 'number' && sources[chart.source] ? chart.source : Math.max(0,sources.findIndex(s=>s.text)),
    )}>{chart ? '编辑图表' : '添加图表'}</button>
    {chart && <>
      <small>{scalarText(chart.period)} · {Array.isArray(chart.points) ? chart.points.length : 0} 项
        · 共 {scalarText(chart.denominator)}{scalarText(chart.unit)}</small>
      <button type="button" className="btn btn-sm btn-ghost" onClick={()=>{
        const next={ ...story }
        delete next.chart
        update(next)
      }}>移除图表</button>
    </>}
  </div>
  const selected = sources[source] ? source : 0
  const text = scalarText(sources[selected]?.text).trim()
  return <section className="sf-fields" aria-label="添加对比图">
    <div className="sf-row">
      <h4 className="sf-spacer">从原文制图</h4>
      <button type="button" className="btn btn-sm btn-ghost" onClick={()=>select(undefined)}>取消</button>
    </div>
    {sources.length > 1 && <label>图表来源<select value={selected} onChange={e=>select(Number(e.target.value))}>
      {sources.map((s,i)=><option key={i} value={i}>{i+1} · {scalarText(s.title) || scalarText(s.author) || '来源'}</option>)}
    </select></label>}
    <Choices key={selected+'-'+text} text={text} prior={selected === chart?.source ? chart : undefined} apply={(row)=>{
      update({ ...story,chart:{ ...row,source:selected,after:chart?.after ?? 1 } })
      select(undefined)
    }}/>
  </section>
}
