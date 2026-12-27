import SettingsSelect from './SettingsSelect'
import { useState } from 'react'
import {
  changeSpan, delta, dimensions, issues, reviewTrace, sampleComparisons,
  type Experiment, type Grade, type SampleText, type Totals,
} from '../lib/improvementLab'

const number = (n:number|null) => n == null ? '缺失' : String(Number(n.toFixed(2)))
type Measure = [keyof Totals,string,('rate'|'lower')?]
const measures: Measure[] = [
  ['firstPassRate','一稿通过率','rate'], ['adoptionRate','采纳率','rate'],
  ['minutesPerAdoption','返工 / 件（分钟）','lower'], ['costPerAdoption','费用 / 件（分）','lower'],
  ['meanBlindScore','盲评均分'], ['value','读者价值'], ['diversity','多样性'],
  ['narrative','叙事'], ['audience','受众契合'], ['unknownCosts','费用缺失','lower'],
  ['factErrors','事实错误','lower'], ['rightsErrors','权利错误','lower'],
]

function Comparison({base,candidate}: {base:Totals; candidate:Totals}) {
  const [all,setAll] = useState(false)
  return <div>
    <table aria-label="基线与候选指标">
      <thead><tr><th scope="col">指标</th><th scope="col">基线</th><th scope="col">候选</th><th scope="col">变化</th></tr></thead>
      <tbody>
        {measures.slice(0,all ? measures.length : 5).map(([key,label,kind]) => {
          const format = (value:number|null) => kind === 'rate' && value != null ? number(value*100) + '%' : number(value)
          const diff = delta(base[key],candidate[key],kind === 'lower',kind === 'rate')
          return <tr key={key}>
            <th scope="row">{label}</th><td>{format(base[key])}</td><td>{format(candidate[key])}</td>
            <td data-trend={diff.trend}>{diff.text}</td>
          </tr>
        })}
      </tbody>
    </table>
    <div className="il-row il-between">
      <span>采纳 / 提交　基线 {base.adopted}/{base.submitted} · 候选 {candidate.adopted}/{candidate.submitted}</span>
      <button className="sm-btn sm-btn--ghost" type="button" aria-expanded={all} onClick={() => setAll(!all)}>
        {all ? '收起详细指标' : '查看质量与错误明细'}
      </button>
    </div>
  </div>
}

function GradeDetails({grade}: {grade:Grade}) {
  return <>
    <p>{grade.firstPass ? '一稿通过' : grade.adopted ? '返工后采纳' : '未采纳'} · 返工 {grade.minutes} 分钟 · {grade.costFen === null ? '费用未知' : grade.costFen + ' 分'}</p>
    <p>{Object.entries(dimensions).map(([key,label]) => label + ' ' + grade[key as keyof typeof dimensions]).join(' · ')}</p>
    {grade.issues.length > 0 && <p className="il-risk">问题　{grade.issues.map(key => issues[key]).join('、')}</p>}
  </>
}

function Highlight({text,other}: {text:string;other:string}) {
  if (text === other) return text
  const [before,changed,after] = changeSpan(text,other)
  return <>{before}<mark>{changed || <span aria-label="此处无文字">∅</span>}</mark>{after}</>
}

export function DraftText({text,other}: {text:SampleText;other?:SampleText}) {
  return <div className="il-text">
    <strong>{other ? <Highlight text={text.title} other={other.title}/> : text.title}</strong>
    {'\n\n'}{other ? <Highlight text={text.body} other={other.body}/> : text.body}
  </div>
}

function Samples({row,cohort}: {row:Experiment;cohort:string}) {
  const [filter,setFilter] = useState('all')
  const [highlight,setHighlight] = useState(true)
  const [id,setId] = useState(() => {
    const trace = reviewTrace(row.scope,window.history.state)
    return trace?.experiment === row.id ? trace.pair : ''
  })
  const items = sampleComparisons(row).filter(s => (!cohort || s.cohort === cohort) &&
    (filter === 'all' || (filter === 'issue' ? s.issue : s.disputed)))
  const current = items.find(s => s.id === id) ?? items[0]
  const position = items.indexOf(current)
  function remember() {
    const {accountId,bindingGeneration,flowId,version} = row.scope
    const smReview = {accountId,bindingGeneration,flowId,version,experiment:row.id,pair:current.id}
    window.history.replaceState({...window.history.state,smReview},'')
  }
  return <section className="il-stack il-line">
    <div className="il-row il-between">
      <h3>样本对照</h3>
      <select className="sm-field il-compact" aria-label="筛选样本" value={filter} onChange={e => setFilter(e.target.value)}>
        <option value="all">全部配对</option><option value="disputed">两轮有分歧</option><option value="issue">有问题、未采纳或缺数</option>
      </select>
    </div>
    {!current ? <p>此范围暂无匹配样本。</p> : <>
      <div className="il-picker">
        <select className="sm-field" aria-label="对照样本" value={current.id} onChange={e => setId(e.target.value)}>
          {items.map(s => <option key={s.id} value={s.id}>
            {s.cohort} · {s.unit?.event || s.base.text.title} · 第 {s.repeat} 轮{ s.disputed ? ' · 有分歧' : '' }
          </option>)}
        </select>
        <button type="button" className="sm-btn" disabled={!position} onClick={() => setId(items[position-1].id)}>上一对</button>
        <button type="button" className="sm-btn" disabled={position === items.length-1} onClick={() => setId(items[position+1].id)}>下一对</button>
      </div>
      <div className="il-row il-between">
        <span aria-live="polite">{position+1} / {items.length} · 盲评第 {current.index} 对</span>
        {current.unit?.runId && <a onClick={remember} href={'#/flows/'+row.scope.flowId+'/'+current.unit.runId}>查看原运行</a>}
        <label className="il-check"><input type="checkbox" checked={highlight} onChange={e => setHighlight(e.target.checked)}/>标出差异范围</label>
      </div>
      <details><summary>原始材料</summary><p className="il-material">{current.material}</p></details>
      <div className="il-sides">
        {(['base','candidate'] as const).map(key => {
          const {text,grade,side} = current[key]
          return <section className="il-stack" key={key}>
            <h3>{key === 'base' ? '基线' : '候选'} · {side === 'left' ? '甲稿' : '乙稿'}</h3>
            <DraftText text={text} other={highlight ? current[key === 'base' ? 'candidate' : 'base'].text : undefined}/>
            {grade ? <GradeDetails grade={grade}/> : <p>缺少评分</p>}
          </section>
        })}
      </div>
    </>}
  </section>
}

export default function Results({row}: {row:Experiment}) {
  const [cohort,setCohort] = useState('')
  if (!row.metrics?.baseline || !row.review || row.state === 'blind') return null
  const {baseline,candidate,spentFen,units,disagreements} = row.metrics
  const missing = baseline.total.unknownCosts + candidate.total.unknownCosts
  const cap = row.standard.settings.budgetFen
  return <>
    <dl className="il-stats">
      <div><dt>独立留出</dt><dd>{units} 件</dd></div>
      <div><dt>两轮分歧</dt><dd>{disagreements.length} 项</dd></div>
      <div><dt>已知费用 / 预算（分）</dt><dd data-trend={spentFen > cap ? 'regressed' : undefined}>{spentFen} / {cap}</dd></div>
    </dl>
    {missing > 0 && <p className="il-risk">{missing} 份评分缺少费用，已知费用不含缺失项。</p>}
    <div className="il-row il-between">
      <h3>效果对照</h3>
      <SettingsSelect label="对照分组" className="il-compact" value={cohort} onChange={setCohort}
        options={[{value:'',label:'全部分组'},...Object.keys(baseline.byCohort).map(value=>({value,label:value}))]}/>
    </div>
    {cohort&&<p>仅筛选「{cohort}」的对照与样本，上方总体预算和独立留出数保持不变。</p>}
    <Comparison base={cohort ? baseline.byCohort[cohort] : baseline.total}
      candidate={cohort ? candidate.byCohort[cohort] : candidate.total}/>
    <Samples row={row} cohort={cohort}/>
    <details><summary>评审依据与两轮分歧 · {row.review.reviewer}</summary>
      <p>{row.review.evidence}</p>
      {row.metrics.pairedScoreRange && <p>全部样本中候选相对基线的逐件分差为 {row.metrics.pairedScoreRange.map(number).join(' 至 ')} 分。</p>}
      {disagreements.map(d => <p key={d.arm + d.unit}>{d.arm === 'candidate' ? '候选' : '基线'} · {row.units?.find(u => u.inputDigest === d.unit)?.event || '未关联事件'} · {d.records.map(r =>
        '第 ' + r.repeat + ' 轮 ' + number(r.score) + ' 分 ' + (r.firstPass ? '一稿通过' : r.adopted ? '返工后采纳' : '未采纳')).join(' / ')}</p>)}
    </details>
  </>
}
