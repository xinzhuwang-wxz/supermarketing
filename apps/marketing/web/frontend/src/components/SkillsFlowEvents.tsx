import { localMoment } from '../lib/localMoment'
import { scalarText } from '../lib/inputText'
import { citations } from '../lib/skillsFlowCitations'
import { useEffect, useRef, useState } from 'react'
import { Artwork, SummaryFields, Suggestions } from './SkillsFlowArtwork'
import { CitationPicker } from './SkillsFlowCitations'
import { EditorialChart } from './EditorialChart'
import type { Fields } from '../lib/skillsFlow'
import { parseInputs } from '../lib/skillsFlowInputs'

const roles = ['官方','当事人','报道','实测','用户','采访','作者']
const sourceFields = { title:'标题',url:'原文链接',author:'作者',published:'发布时间（含时区）',role:'来源性质',locator:'证据位置',text:'原文摘录' }
const extra = { checked:'核对时间',updated_label:'原网页时间说明',sourceKey:'来源编号（调度时填写）',origin:'首发链接',visibility:'可读范围' }
const eventFields = { topic:'事件标题',subject:'主体',action:'发生了什么',object:'涉及对象',occurred:'发生日期',region:'地区',edition:'版本或出处',genre:'领域' }
const placeholders:Record<string,string> = { url:'https://',published:'可填日期或带时区的时间',checked:'2026-12-18T08:00:00+08:00',locator:'例如 公告第 1 段',occurred:'年-月-日' }
type Props = { data:Fields; setData:(value:Fields)=>void }

function FormFields({ data,setData,labels }:Props & { labels:Record<string,string> }) {
  return <div className="sf-event-fields">{Object.entries(labels).map(([key,label]) => {
    function update(value:string) {
      const next = { ...data }
      if (value) next[key] = value
      else delete next[key]
      setData(next)
    }
    const value = scalarText(data[key])
    const long = ['text','locator','topic','url','updated_label'].includes(key)
    return <label key={key} className={long ? 'sf-full' : ''}>{label}
      {key === 'role' ? <select value={value} onChange={e => update(e.target.value)}>
        <option value="">请选择</option>{roles.map(r => <option key={r}>{r}</option>)}</select> :
        key === 'text' ? <textarea rows={5} value={value} onChange={e => update(e.target.value)} /> :
          <input value={value} onChange={e => update(e.target.value)} placeholder={placeholders[key]} />}
    </label>
  })}</div>
}

function Sources({ data,setData,nested=false }:Props & { nested?:boolean }) {
  const sources:Fields[] = Array.isArray(data.sources) ? data.sources : []
  function change(rows:Fields[],removed?:number,edited?:number) {
    const next = { ...data }
    const chart = data.chart as Fields | undefined
    if (nested && removed !== undefined && typeof chart?.source === 'number') {
      if (chart.source === removed) delete next.chart
      else if (chart.source > removed) next.chart = { ...chart,source:chart.source-1 }
    }
    if (nested && data.manualDraft && (removed!==undefined || edited!==undefined)) {
      const draft=data.manualDraft as Fields
      const refs=citations(draft,Array.isArray(draft.paragraphs)?draft.paragraphs:[])
      const remap=(indices:number[])=>indices.filter(i=>i!==removed && i!==edited)
        .map(i=>removed!==undefined && i>removed ? i-1:i)
      next.manualDraft={ ...draft,titleRefs:remap(refs.titleRefs),refs:refs.refs.map(remap) }
    }
    if (rows.length || nested) next.sources = rows
    else delete next.sources
    setData(next)
  }
  return <>
    {sources.map((source,i) => {
      const update = (row:Fields) => change(sources.map((s,j) => i === j ? row : s),undefined,i)
      return <details key={i} open className="sf-source">
        <summary>来源 {i+1} · {scalarText(source.title) || scalarText(source.author) || '待填写'}</summary>
        {source.feedProof ? <>
          <p>已存档订阅 · {scalarText(source.visibility)} · {scalarText(source.author)}</p>
          <p>{scalarText(source.published).includes('T') ? localMoment(scalarText(source.published)) :
            scalarText(source.published) || '发布时间未核对'} · {scalarText(source.url)}</p>
          <p>{scalarText(source.text)}</p>
          <small>原始摘录保持不变。请为此事件另加来源补证。</small>
        </> : <>
          <FormFields data={source} setData={update} labels={sourceFields}/>
          <details><summary>未注明发布日期、来源编号与可读范围</summary>
            <p>官方页面未注明发布时间时，填写核对时间和网页上的时间说明。</p>
            <FormFields data={source} setData={update} labels={extra}/>
          </details>
        </>}
        <button className="btn btn-sm btn-ghost" onClick={() => change(sources.filter((_,j) => j !== i),i)}>移除来源</button>
      </details>
    })}
    <button className="btn btn-sm" onClick={() => change([...sources,{}])}>{nested ? '为此事件添加来源' : '添加信息源'}</button>
  </>
}

function Revision({ draft,update,sources }:{ draft:Fields;sources:Fields[];update:(draft?:Fields)=>void }) {
  const paragraphs=Array.isArray(draft.paragraphs) ? draft.paragraphs.map(value=>scalarText(value)) : []
  return <div className="sf-fields">
    <h4>修订稿</h4>
    <label>修订标题<input value={scalarText(draft.title)} onChange={e=>update({ ...draft,title:e.target.value,titleRefs:[] })}/></label>
    {paragraphs.map((p,i)=><label key={i}>第 {i+1} 段
      <textarea rows={4} value={p}
        onChange={e=>update({ ...draft,paragraphs:paragraphs.map((v,k)=>k===i?e.target.value:v),refs:citations(draft,
          paragraphs).refs.map((r,k)=>k===i?[]:r) })}/>
    </label>)}
    <CitationPicker draft={draft} paragraphs={paragraphs} sources={sources} update={update}/>
    <Suggestions draft={draft}/>
    <SummaryFields draft={draft} update={update}/>
    <p>重新核对来源及图位。公开原链会随新稿排在文末。</p>
    <button type="button" className="btn btn-sm" onClick={()=>update()}>仅保留材料，重新写稿</button>
  </div>
}

export function Events({ data,setData,topics=[] }:Props & { topics?:{ id:string;title:string }[] }) {
  const stories:Fields[] = Array.isArray(data.stories) ? data.stories : []
  function change(rows:Fields[]) {
    const next = { ...data }
    if (rows.length) next.stories = rows
    else delete next.stories
    setData(next)
  }
  return <>
    {stories.map((story,i) => {
      const update = (row:Fields) => change(stories.map((s,j) => i === j ? row : s))
      return <details key={i} className="sf-event" open>
        <summary>事件 {i+1} · {scalarText(story.topic) || '新事件'} · {Array.isArray(story.sources) ? story.sources.length : 0} 条来源</summary>
        {story.manualDraft && typeof story.manualDraft==='object' ? <Revision draft={story.manualDraft as Fields} sources={Array.isArray(story.sources)?story.sources:[]}
          update={(draft)=>{
            const next={ ...story }
            if (draft) next.manualDraft=draft
            else delete next.manualDraft
            update(next)
          }}/> : null}
        <FormFields data={story} setData={update} labels={eventFields}/>
        {topics.length>0 || story.follow ? <>
          <label>追后续<select value={typeof story.follow==='string' ? story.follow : ''} onChange={(e)=>{
            const next={ ...story }
            if(e.target.value) next.follow=e.target.value
            else {delete next.follow;delete next.changed_conclusion}
            update(next)
          }}>
            <option value="">独立新选题</option>
            {topics.map(t=><option key={t.id} value={t.id}>{t.title}</option>)}
          </select></label>
          {typeof story.follow==='string' && story.follow && <label>这次有何变化
            <textarea rows={2} value={scalarText(story.changed_conclusion)}
              onChange={e=>update({ ...story,changed_conclusion:e.target.value })}/>
          </label>}
        </> : null}
        <Sources data={story} setData={update} nested/>
        <EditorialChart story={story} update={update}/>
        <Artwork story={story} update={update}/>
        <button className="btn btn-sm btn-ghost" onClick={() => {
          if (window.confirm('移除此事件及其全部来源？')) change(stories.filter((_,j) => j !== i))
        }}>移除事件</button>
      </details>
    })}
    <button className="btn btn-sm" onClick={() => change([...stories,{ sources:[{}] }])}>添加事件</button>
    <Sources data={data} setData={setData}/>
  </>
}

export function JsonInput({ data,setData,field='',onClose }:Props & { field?:string;onClose:()=>void }) {
  const box = useRef<HTMLDialogElement>(null)
  const [text,setText] = useState(() => field ? JSON.stringify(data[field],null,2) : '')
  useEffect(() => {box.current?.showModal()},[])
  const parsed = text.trim() ? parseInputs(text,field) : {}
  const stories:Fields[] = Array.isArray(parsed.data?.stories) ? parsed.data.stories : []
  return <dialog ref={box} className="sf-json" onCancel={onClose} aria-label="导入 JSON">
    <h3>{field ? '编辑 '+field : '导入 JSON'}</h3>
    <p>粘贴完整输入对象，或直接粘贴事件数组。导入事件时会保留来源和其他字段。</p>
    <textarea autoFocus aria-label="JSON 数据" rows={8} value={text} onChange={e => setText(e.target.value)} placeholder='[{"topic":"事件标题","sources":[{"url":"https://…"}]}]'/>
    {parsed.error && <p role="alert">{parsed.error}</p>}
    {parsed.data && <div className="sf-impact" role="status">
      <h3>预览 · 已通过格式校验</h3>
      {stories.map((s,i) => <p key={i}>事件 {i+1} · {scalarText(s.topic) || scalarText(s.subject) || '未命名'} · {(s.sources as Fields[]).length} 条来源</p>)}
      {Object.entries(parsed.data).filter(([k]) => k !== 'stories').map(([k,v]) =>
        <p key={k}>{k} · {v && typeof v === 'object' ? Object.keys(v).length+' 项' : scalarText(v).slice(0,80)}</p>)}
      {Object.keys(parsed.data).some(k => Object.hasOwn(data,k)) && <p>应用后会替换以上同名字段，其余输入保留。</p>}
    </div>}
    <div className="sf-row"><button className="btn btn-primary" disabled={!parsed.data} onClick={() => {
      if (parsed.data) {setData({ ...data,...parsed.data });onClose()}
    }}>应用数据</button><button className="btn" onClick={onClose}>取消</button></div>
  </dialog>
}
