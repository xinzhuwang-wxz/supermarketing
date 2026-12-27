import { useState } from 'react'
import { paragraphs, type Placements } from '../lib/articleLayout'
import type { Draft, Manuscript } from '../lib/manuscripts'

function passages(text: string) {
  return [...new Set(text.match(/“[^”\n]+”|「[^」\n]+」|\d+(?:[:：.\-/]\d+)*(?:年|月|日|点|分|人|组|元|%|％)?/gu))]
}

export default function ManuscriptProof({ source, draft, layout, id }: {
  source: Manuscript
  draft: Draft
  layout: Placements
  id?: string
}) {
  const [reference, setReference] = useState('')
  const [open, setOpen] = useState(false)
  const versions = source.variants.filter(item => item.id !== id && !item.requestOnly &&
    !item.generationUnavailable && item.accountId === draft.accountId)
  const peer = versions.find(item => item.id === reference)
  const lines = paragraphs(draft.body)
  const original = open ? paragraphs((peer || source).body) : []
  const fields = [draft.title,draft.summary,...lines]
  const numbers = new Map<string,string[]>()
  for (const row of original) {
    for (const term of passages(row.replace(/[“”「」]/g,''))) {
      const matches = numbers.get(term) ?? []
      matches.push(row)
      numbers.set(term,matches)
    }
  }
  return <details className="ms-fold ms-proof" onToggle={e=>setOpen(e.currentTarget.open)}>
    <summary>逐段核对<small>{lines.length} 段</small></summary>
    {open && <>
      <label>对照材料<select className="sm-field" value={peer?.id || ''} onChange={e=>setReference(e.target.value)}>
        <option value="">原稿 · {source.title}</option>
        {versions.map(row=><option key={row.id} value={row.id}>{row.title} · v{row.revision}</option>)}
      </select></label>
      <small>每项数字或引语最多列出前四处原文。请对照上下文确认单位、条件和人物。</small>
      <details><summary>展开对照全文</summary><p>{(peer || source).body}</p></details>
      {['标题','摘要',...lines.map((_,i)=>'第 '+(i+1)+' 段')].map((label,i)=>{
        const text = fields[i]
        if (!text) return null
        const images = i>=2 ? Object.keys(layout).filter(p=>layout[p]===i-1) : []
        const terms = passages(text.replace(/https?:\/\/\S+/g,''))
        const matches = terms.map((term)=>{
          const literal=term.replace(/^[“「]|[”」]$/g,'')
          return /^\d/.test(term) ? numbers.get(term) ?? [] : original.filter(row=>row.includes(literal))
        })
        return <details key={label}>
          <summary>{label} · {text.slice(0,32)}{text.length>32?'…':''}
            {images.length>0 && ' · 配图 '+images.length}
            {matches.some(rows=>!rows.length) && <strong> · 待查证</strong>}</summary>
          <p>{text}</p>
          {images.map((path, index)=><small key={path}>配图 {index + 1} · {draft.captions?.[path] || '未填图注'}</small>)}
          {terms.map((term,index)=><div key={term}>
            <b>{term}</b>{!matches[index].length && ' · 对照材料未找到原文'}
            {matches[index].slice(0,4).map((row,j)=><blockquote key={j}>{row}</blockquote>)}
          </div>)}
        </details>
      })}
    </>}
  </details>
}
