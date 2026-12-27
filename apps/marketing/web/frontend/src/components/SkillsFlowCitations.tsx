import { scalarText } from '../lib/inputText'
import type { Fields } from '../lib/skillsFlow'

import { citations } from '../lib/skillsFlowCitations'

export function CitationPicker({ draft,paragraphs,sources,update,disabled }:{
  draft:Fields
  paragraphs:string[]
  sources:Fields[]
  update:(next:Fields)=>void
  disabled?:boolean
}) {
  const { titleRefs,refs }=citations(draft,paragraphs)
  const selections=[titleRefs,...refs]
  const incomplete=selections.filter(links=>!links.some(i=>i<sources.length)).length
  return <details className="sf-citations" open={incomplete>0}>
    <summary>采用的来源 · {incomplete ? incomplete+' 处待确认' : '标题和各段均已选择'}</summary>
    <p>只勾选实际支持这段话的材料。改动后请重新确认，稿末只列采用过的原链。</p>
    {selections.map((selected,i)=><details key={i} open={!selected.length}>
      <summary>{i===0?'标题':'第 '+i+' 段 · '+paragraphs[i-1].slice(0,22)} · {selected.length?'来源 '+selected.map(n=>n+1).join('、'):'待选'}</summary>
      {sources.map((source,j)=><label className="sf-check" key={j}>
        <input type="checkbox" checked={selected.includes(j)} disabled={disabled} onChange={(event)=>{
          const next=event.target.checked ? [...selected,j].sort((a,b)=>a-b) : selected.filter(k=>k!==j)
          update({ ...draft,titleRefs:i===0?next:titleRefs,refs:refs.map((value,index)=>index===i-1?next:value) })
        }}/>
        <span>{j+1}. {scalarText(source.title) || scalarText(source.author) || scalarText(source.url) || '待补材料'}
          <small>{scalarText(source.text).slice(0,140)}</small></span>
      </label>)}
    </details>)}
  </details>
}
