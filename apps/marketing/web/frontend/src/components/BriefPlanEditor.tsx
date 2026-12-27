import { formText } from '../lib/inputText';
import { useState, type FormEvent } from 'react';

export type BriefPayload = { brief: string; requirements: string; drafts: string };

const fields = [
  { name: 'topic', label: '主题', length: 200 },
  { name: 'title', label: '标题', length: 200 },
  { name: 'body', label: '正文', length: 4000 },
  { name: 'metric', label: '唯一指标', length: 200 },
  { name: 'dedupUnit', label: '去重单位', length: 30 },
] as const;

function evidenceSegments(text: string, quotes: string) {
  const spans = [...new Set(quotes.split('\n').map(value => value.trim()).filter(Boolean))].flatMap(quote => {
    const matches = [];
    for (let start = text.indexOf(quote); start !== -1; start = text.indexOf(quote, start + quote.length)) {
      matches.push({ start, quote });
    }
    if (!matches.length) throw new Error('请将事实原句逐字写入标题或正文后重试。');
    return matches;
  }).sort((a, b) => a.start - b.start);

  let cursor = 0;
  const result = [];
  for (const { start, quote } of spans) {
    if (start < cursor) throw new Error('事实原句有重叠，请合并后重试。');
    if (start > cursor) result.push({ kind: 'creative', text: text.slice(cursor, start) });
    result.push({ kind: 'fact', text: quote, source: 'brief', quote });
    cursor = start + quote.length;
  }
  if (cursor < text.length) result.push({ kind: 'creative', text: text.slice(cursor) });
  return result;
}

export default function BriefPlanEditor({ pending, inactive, submit, clear }: {
  pending: boolean;
  inactive: boolean;
  submit: (payload: () => BriefPayload) => void;
  clear: () => void;
}) {
  const [selected,setSelected]=useState('');
  const [weeks, setWeeks] = useState(1);
  const [frequency, setFrequency] = useState(1);
  const [factModes, setFactModes] = useState<Record<string, string>>({});
  // Retain previously opened fields in this form when the operator revises the counts.
  const [opened, setOpened] = useState({ weeks: 1, frequency: 1 });
  function resize(nextWeeks: number, nextFrequency: number) {
    setWeeks(nextWeeks);
    setFrequency(nextFrequency);
    if (Number.isInteger(nextWeeks) && Number.isInteger(nextFrequency) &&
        nextWeeks > 0 && nextWeeks <= 12 && nextFrequency > 0 && nextFrequency <= 10) {
      setOpened(previous => ({
        weeks: Math.max(previous.weeks, nextWeeks),
        frequency: Math.max(previous.frequency, nextFrequency),
      }));
    }
  }
  const slots = Array.from({ length: opened.weeks }, (_, week) =>
    Array.from({ length: opened.frequency }, (_, position) => ({
      id: `week-${week + 1}-post-${position + 1}`,
      label: `第 ${week + 1} 周第 ${position + 1} 条`,
      active: week < weeks && position < frequency,
    }))).flat();

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    const field = (name: string) => formText(values, name);
    submit(() => {
      const confirmed = [];
      const drafts: Record<string, unknown> = {};
      for (const { id } of slots.filter(slot => slot.active)) {
        const title = field(id + '-title');
        const body = field(id + '-body');
        const quotes = field(id + '-quotes');
        if (factModes[id] === 'quoted' && !quotes.trim()) throw new Error('请逐行填写事实原句。');
        confirmed.push({
          id, topic: field(id + '-topic'), metric: field(id + '-metric'),
          windowDays: Number(field(id + '-days')), dedupUnit: field(id + '-dedupUnit'),
        });
        drafts[id] = {
          title, body,
          segments: evidenceSegments(title + '\n' + body, factModes[id] === 'quoted' ? quotes : ''),
        };
      }
      return {
        brief: field('brief'),
        requirements: JSON.stringify({
          subject: field('subject'), weeks, postsPerWeek: frequency,
          budgetCny: Number(field('budget')), slots: confirmed,
        }),
        drafts: JSON.stringify(drafts),
      };
    });
  }

  const activeSlots=slots.filter(slot=>slot.active)
  const current=activeSlots.find(slot=>slot.id===selected)??activeSlots[0]
  const index=activeSlots.indexOf(current)
  return <form onSubmit={save} onChange={clear} className="plan-editor" onInvalidCapture={e=>{
    const input=e.target as HTMLInputElement
    const id=input.closest<HTMLElement>('[data-slot]')?.dataset.slot
    if(id&&id!==current?.id){
      e.preventDefault()
      const first=e.currentTarget.querySelector(':invalid:not(fieldset)')
      if(first===input){setSelected(id);requestAnimationFrame(()=>input.focus())}
    }
  }}>
    <fieldset disabled={pending || inactive} style={{ border: 0, margin: 0, padding: 0, minWidth: 0 }}>
      <label className="field-label">原需求原文<textarea className="field sm-field" name="brief" required rows={3} maxLength={30000} /></label>
      <label className="field-label">方案名称<input className="field sm-field" name="subject" required maxLength={200} /></label>
      <label className="field-label">周数<input className="field sm-field" type="number" required min={1} max={12} value={weeks || ''}
        onChange={event => resize(Number(event.target.value), frequency)} /></label>
      <label className="field-label">每周稿件数<input className="field sm-field" type="number" required min={1} max={10} value={frequency || ''}
        onChange={event => resize(weeks, Number(event.target.value))} /></label>
      <label className="field-label">预算（元）<input className="field sm-field" type="number" name="budget" required min={0} /></label>
      {activeSlots.length>1&&<nav className="plan-position" aria-label="方案篇目">
        <button type="button" className="sm-btn" disabled={index<=0} onClick={()=>setSelected(activeSlots[index-1].id)}>上一篇</button>
        <select className="sm-field" aria-label="当前稿件" value={current.id} onChange={e=>setSelected(e.target.value)}>
          {activeSlots.map((slot,i)=><option key={slot.id} value={slot.id}>{slot.label} · {i+1}/{activeSlots.length}</option>)}
        </select>
        <button type="button" className="sm-btn" disabled={index===activeSlots.length-1} onClick={()=>setSelected(activeSlots[index+1].id)}>下一篇</button>
      </nav>}
      {slots.map(({ id, label, active }) => <fieldset data-slot={id} key={id} disabled={!active} hidden={current?.id!==id}>
        <legend>{label}</legend>
        {fields.map(({ name, label: fieldLabel, length }) => <label className="field-label" key={name}>
          {fieldLabel}
          {name === 'body'
            ? <textarea className="field sm-field" name={id + '-' + name} required rows={3} maxLength={length} />
            : <input className="field sm-field" name={id + '-' + name} required maxLength={length} />}
        </label>)}
        <label className="field-label">观察天数<input className="field sm-field" type="number" name={id + '-days'} required min={1} /></label>
        <label className="field-label">事实来源<select className="field sm-field" required value={factModes[id] || ''} onChange={event => {
          const value = event.target.value;
          setFactModes(previous => ({ ...previous, [id]: value }));
        }}>
          <option value="">选择事实来源</option>
          <option value="question">这篇是提问或创意</option>
          <option value="quoted">引用原需求中的事实</option>
        </select></label>
        <div hidden={factModes[id] !== 'quoted'}>
          <label className="field-label">事实原句（每行一句）
            <textarea className="field sm-field" name={id + '-quotes'} required={factModes[id] === 'quoted'}
              disabled={factModes[id] !== 'quoted'} rows={2} maxLength={2000} />
          </label>
        </div>
      </fieldset>)}
      <button className="sm-btn sm-btn--primary">{pending ? '正在保存…' : '保存待审稿'}</button>
    </fieldset>
  </form>;
}
