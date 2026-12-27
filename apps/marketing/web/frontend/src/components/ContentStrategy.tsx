import { YuanInput } from './YuanInput'
import { formatFen, parseYuan, yuanText } from '../lib/money'
import { useEffect, useEffectEvent, useState } from 'react'
import { createIdea, request, sendSignal, type Idea } from '../lib/api'
import { accountCaption, type PlanningAccount } from './planningAccount'
import { localStamp } from './signalView'
import './ContentStrategy.css'

type Cost = { production: number; review: number; cents: number }
type Format = Cost & { name: string; materials: string }
type Plan = Cost & {
  package: number
  goal: string
  audience: string
  role: string
  success: string
  topics: string[]
  formats: Format[]
  notes?: string[]
  selected: number[]
  reason: string
}
type Result = { decisions?: { defer: boolean; reason: string }[]; totals: Cost; changes: string[]; issues: string[] }
type Version = Result & { plan: Plan; version: number; changed: string }
type History = {
  package: number
  defaults: { goal: string; audience: string; positioning: string; measurement: string }
  versions: Version[]
  links: { version: number; candidate: number; id: string; title: string; idea: string; brief_version: number }[]
}
type Props = {
  open: boolean
  account: PlanningAccount
  ideas: Idea[]
  refresh: () => Promise<void>
  schedule: (id: string) => void
  brief: (fields: Record<string, string>) => void
}

const format = (): Format => ({ name: '', production: 60, review: 15, cents: 0, materials: '' })
function initial(data: History): Plan {
  const { goal, audience, positioning, measurement } = data.defaults
  return {
    package: data.package, goal, audience, role: positioning, success: measurement,
    production: 300, review: 60, cents: 0, topics: [''], selected: [], reason: '',
    formats: [{ ...format(), name: '步骤图文' }, { ...format(), name: '短演示', production: 120 }],
  }
}
function candidates(plan: Plan) {
  return plan.topics.flatMap(topic => plan.formats.map(item => ({ topic, item })))
}
function summary(cost: Cost) {
  return '制作 ' + cost.production + ' 分钟 · 审稿 ' + cost.review + ' 分钟 · ' + formatFen(cost.cents)
}

function Costs({ value, change }: { value: Cost; change: (cost: Partial<Cost>) => void }) {
  const [input,setInput] = useState('')
  const edited = parseYuan(input,1e12)
  const amount = Object.is(edited ?? NaN,value.cents) ? input : yuanText(value.cents)
  return <div className="strategy-costs">
    {(['production', 'review', 'cents'] as const).map((key) => {
      const price = key === 'cents'
      return <label key={key}>{price ? '费用（元）' : key === 'production' ? '制作（分钟）' : '审稿（分钟）'}
        {price ? <YuanInput required maxFen={1e12} className="sm-field" value={amount}
          onChange={e => {
            setInput(e.target.value)
            change({ cents:parseYuan(e.target.value,1e12) ?? NaN })
          }}/> : <input type="number" required min={1} step={1} className="sm-field"
          value={Number.isNaN(value[key]) ? '' : value[key]}
          onChange={e => change({ [key]: e.target.valueAsNumber })} />}
      </label>
    })}
  </div>
}

function impact(history: History, link: History['links'][number], next: Plan) {
  const previous = history.versions.find(v => v.version === link.version)?.plan
  if (!previous) return '核对原版本'
  const original = candidates(previous)[link.candidate]
  const rows = candidates(next)
  const index = rows.findIndex(row => row.topic === original.topic && row.item.name === original.item.name)
  const changes: string[] = []
  if (previous.goal !== next.goal || previous.role !== next.role || previous.audience !== next.audience) changes.push('目标或受众')
  if (previous.success !== next.success) changes.push('衡量方式')
  if (previous.package !== next.package) changes.push('账号包')
  if (index < 0 || !next.selected.includes(index)) changes.push('本周不再采用')
  else {
    if (rows[index].item.materials !== original.item.materials) changes.push('素材要求')
    if (summary(rows[index].item) !== summary(original.item)) changes.push('制作安排与费用')
  }
  return changes.join('、') || '原交付条件未变'
}

function Editor({ plan, edit, preview, result, publish, history }: {
  plan: Plan
  edit: (plan: Plan) => void
  preview: () => void
  result?: Result
  publish: () => void
  history: History
}) {
  function patch(changes: Partial<Plan>) {
    edit({ ...plan, ...changes })
  }
  const rows = candidates(plan)
  const previous = history.versions[0]
  function update(index: number, fields: Partial<Format>) {
    patch({ formats: plan.formats.map((f, i) => i === index ? { ...f, ...fields } : f) })
  }
  function resize(topics: string[], formats: Format[], removed = -1) {
    // Keep checked intersections stable when removing a row or changing the grid width.
    const notes = Array<string>(topics.length * formats.length).fill('')
    const selected: number[] = []
    rows.forEach((row, index) => {
      const original = Math.floor(index / plan.formats.length)
      if (original === removed) return
      const i = removed >= 0 && original > removed ? original - 1 : original
      const j = formats.indexOf(row.item)
      if (j < 0) return
      const next = i * formats.length + j
      if (plan.selected.includes(index)) selected.push(next)
      notes[next] = plan.notes?.[index] || ''
    })
    patch({ topics, formats, selected, notes })
  }
  function decide(index: number, include: boolean, note = '') {
    patch({
      selected: include ? [...plan.selected, index].sort((a, b) => a - b) : plan.selected.filter(n => n !== index),
      notes: rows.map((_, n) => n === index ? note : plan.notes?.[n] || ''),
    })
  }
  return <form onSubmit={(e) => { e.preventDefault(); preview() }}>
    {history.versions.length > 0 && <details><summary>对照当前账号包 v{history.package}</summary>
      <p>{history.defaults.goal || '目标待定'} · {history.defaults.audience || '受众待定'}</p>
      <p>{history.defaults.positioning || '定位待定'} · {history.defaults.measurement || '观察窗口待定'}</p>
      <button type="button" className="sm-btn" onClick={() => patch({
        goal: history.defaults.goal || plan.goal, audience: history.defaults.audience || plan.audience,
        role: history.defaults.positioning || plan.role, success: history.defaults.measurement || plan.success,
      })}>带入账号包已有方向</button>
    </details>}
    <fieldset className="signal-fields">
      <legend>长期方向</legend>
      {([['goal', '经营目标'], ['audience', '目标受众'], ['role', '渠道角色'], ['success', '指标与观察窗口']] as const).map(([key, title]) =>
        <label key={key}>{title}<textarea required className="sm-field" maxLength={2000} rows={2}
          value={plan[key]} onChange={e => patch({ [key]: e.target.value })} /></label>)}
    </fieldset>
    <div className="signal-tools">
      <strong>每周上限</strong>
      <Costs value={plan} change={patch} />
    </div>
    <div className="signal-tools">
      <strong>内容主题</strong>
      <button className="sm-btn" type="button" disabled={plan.topics.length >= 12}
        onClick={() => resize([...plan.topics, ''], plan.formats)}>添加主题</button>
    </div>
    {plan.topics.map((topic, i) => <div className="strategy-topic" key={i}>
      <input className="sm-field" aria-label={'主题 ' + (i + 1)} required maxLength={100} placeholder="例如，第一次使用"
        value={topic} onChange={e => patch({ topics: plan.topics.map((t, n) => n === i ? e.target.value : t) })} />
      {plan.topics.length > 1 && <button className="sm-btn" type="button"
        onClick={() => resize(plan.topics.filter((_, n) => n !== i), plan.formats, i)}>移除主题</button>}
    </div>)}
    <div className="signal-tools"><strong>单篇制作条件</strong>
      <button className="sm-btn" type="button" disabled={plan.formats.length >= 6}
        onClick={() => resize(plan.topics, [...plan.formats, format()])}>添加格式</button>
    </div>
    {plan.formats.map((item, i) => <div className="strategy-format" key={i}>
      <input className="sm-field" aria-label={'内容格式 ' + (i + 1)} required maxLength={100} value={item.name}
        placeholder="内容格式" onChange={e => update(i, { name: e.target.value })} />
      <input className="sm-field" aria-label={'素材条件 ' + (i + 1)} required maxLength={1200}
        placeholder="素材、负责人和可用条件" value={item.materials} onChange={e => update(i, { materials: e.target.value })} />
      <Costs value={item} change={changes => update(i, changes)} />
      {plan.formats.length > 1 && <button className="sm-btn" type="button"
        onClick={() => resize(plan.topics, plan.formats.filter((_, n) => n !== i))}>移除格式</button>}
    </div>)}
    <h4>本周候选 · 已选 {plan.selected.length} / {rows.length}</h4>
    <small>按列表顺序试算已选项，优先保留能放进剩余时间和预算的候选。取消勾选即可延后。</small>
    {rows.map(({ topic, item }, i) => {
      const chosen = plan.selected.includes(i)
      const suggestion = result?.decisions?.[i]
      const label = topic + ' · ' + item.name
      return <div key={i}>
        <label className="strategy-option">
          <input type="checkbox" checked={chosen} onChange={e => decide(i, e.target.checked)} />
          <span>{topic || '待填主题'} · {item.name || '待填格式'}<small>{item.materials}</small></span>
          <small>{summary(item)}</small>
        </label>
        <div className="strategy-choice">
          <span>{chosen ? '采用' : '延后'}</span>
          <input className="sm-field" aria-label={label + '的取舍理由'} maxLength={500} value={plan.notes?.[i] || ''}
            placeholder={chosen ? '采用依据（可选）' : '延后原因或重评条件（可选）'}
            onChange={e => patch({ notes: rows.map((_, n) => n === i ? e.target.value : plan.notes?.[n] || '') })}/>
        </div>
        {suggestion && <div className="strategy-choice">
          {suggestion.defer && <button type="button" className="sm-btn" onClick={() => decide(i, false, suggestion.reason)}>
            确认延后</button>}
          <small>{suggestion.defer ? '建议延后 · ' : ''}{suggestion.reason}</small>
        </div>}
      </div>
    })}
    <label>采用、延后和调整的理由<textarea className="sm-field" required rows={2} maxLength={2000}
      value={plan.reason} onChange={e => patch({ reason: e.target.value })} /></label>
    <div className="signal-tools">
      <button className="sm-btn">试算本周组合</button>
      <small>按本组合估算，不预留资源或排期。</small>
    </div>
    {result && <div className="strategy-result" role="status">
      <strong>本周预计 · {summary(result.totals)}</strong>
      <p>每周上限 · {summary(plan)}</p>
      {previous && <p>对比 v{previous.version} · {summary(previous.totals)}<br/>变化项 · {result.changes.join('、') || '无'}</p>}
      {result.decisions?.map((decision, i) => decision.defer && <div key={i} className="strategy-choice">
        <span>建议延后「{rows[i].topic} · {rows[i].item.name}」 · {decision.reason}</span>
        <button type="button" className="sm-btn" onClick={() => decide(i, false, decision.reason)}>延后这项并重新选择</button>
      </div>)}
      {!!history.links.length && <details><summary>复核 {history.links.length} 份关联简报，原活动与排期保持不变</summary>
        {history.links.map(link => <p key={link.id}>
          <a href={'#/ideas/campaign/' + link.id}>{link.title}</a> · 策略 v{link.version} · 简报 v{link.brief_version}
          {' · ' + impact(history, link, plan)}</p>)}
      </details>}
      {result.issues.length ? <p role="alert">{result.issues.join('、')}</p>
        : <button type="button" className="sm-btn sm-btn--primary" onClick={publish}>启用策略 v{(previous?.version || 0) + 1}</button>}
    </div>}
  </form>
}

export default function ContentStrategy({ open, account, ideas, refresh, schedule, brief }: Props) {
  const requestPlan = useEffectEvent(() => { if (!draft && !busy) load() })
  useEffect(() => { if (open) requestPlan() }, [open])
  const [data, setData] = useState<History>()
  const [draft, setDraft] = useState<Plan>()
  const [result, setResult] = useState<Result>()
  const [index, setIndex] = useState(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [chosen, setChosen] = useState<Record<string, string>>({})
  const scope = { accountId: account.accountId, bindingGeneration: account.bindingGeneration ?? 0 }
  const current = data?.versions[index]

  function edit(next?: Plan) {
    setResult(undefined)
    setDraft(next)
    setError('')
  }
  async function run(operation: () => Promise<void>) {
    if (busy) return
    setBusy(true)
    setError('')
    try { await operation() }
    catch (e) { setError(e instanceof Error ? e.message : '读取失败，请查回当前版本') }
    finally { setBusy(false) }
  }
  function load() {
    void run(async () => {
      const response = await request<History>('/api/marketing-signals/strategy?accountId=' +
        encodeURIComponent(scope.accountId) + '&bindingGeneration=' + scope.bindingGeneration)
      setData(response)
      setIndex(0)
      edit(response.versions.length ? undefined : initial(response))
    })
  }
  function submit(save: boolean) {
    if (!draft || !data) return
    void run(async () => {
      const body = { ...scope, previous: data.versions[0]?.version || 0, plan: draft }
      if (save) {
        const entry = await sendSignal<Version>('/strategy', body)
        setData({ ...data, versions: [entry, ...data.versions] })
        setIndex(0)
        edit()
      } else setResult(await sendSignal<Result>('/strategy/preview', body))
    })
  }

  function read(version: Version, history: History) {
    const { plan, totals, changed } = version
    const stale = plan.package !== history.package
    const mine = ideas.filter(idea => idea.accountId === scope.accountId)
    return <>
      <div className="signal-tools">
        <select className="sm-field" aria-label="策略版本" value={index} onChange={e => setIndex(Number(e.target.value))}>
          {history.versions.map((v, i) => <option value={i} key={v.version}>v{v.version} · {i ? '历史' : '当前'} · {localStamp(v.changed)}</option>)}
        </select>
        <button className="sm-btn" onClick={() => edit({ ...plan, package: history.package, reason: '' })}>
          {index ? '以此版修订' : '调整策略'}</button>
      </div>
      <h4>{plan.goal}</h4>
      <p>{plan.audience} · {plan.role} · {plan.success}</p>
      <p>本周 {plan.selected.length} 篇 · {summary(totals)}<br/>每周上限 · {summary(plan)}</p>
      <p>{plan.reason}</p>
      <small>{localStamp(changed)} · 账号包 v{plan.package} · {version.changes.join('、') || '首次启用'}</small>
      {stale && <p role="alert">当前账号包已更新，请核对方向后修订策略。</p>}
      {candidates(plan).map(({ topic, item }, i) => {
        const source = '内容策略 · 第 ' + scope.bindingGeneration + ' 代 · v' + version.version + ' · 候选 ' + (i + 1)
        const title = topic + ' · ' + item.name
        const selected = plan.selected.includes(i)
        const link = history.links.find(l => l.candidate === i && l.version === version.version)
        const idea = link ? mine.find(it => it.id === link.idea) :
          source in chosen ? mine.find(it => it.id === chosen[source]) : mine.find(it => it.source === source)
        const deliverables = title + '。' + item.materials
        return <div className="strategy-row" key={i}>
          <div><strong>{title}</strong> · {selected ? '采用' : '延后'}
            <small>{item.materials} · {summary(item)}</small>
            <small>{plan.notes?.[i] || version.decisions?.[i]?.reason || '原组合依据 · ' + plan.reason}</small></div>
          {link && <a href={'#/ideas/campaign/' + link.id}>{link.title} · 简报 v{link.brief_version}</a>}
          {!index && selected && !link && !stale && <>
            <select className="sm-field" aria-label={title + '的选题'} value={idea?.id || ''}
              onChange={e => setChosen({ ...chosen, [source]: e.target.value })}>
              <option value="">新建同名选题</option>
              {mine.map(it => <option key={it.id} value={it.id}>{it.title}</option>)}
            </select>
            {idea ? <button className="sm-btn" onClick={() => brief({
              idea: idea.id, goal: plan.goal, audience: plan.audience, success: plan.success,
              deliverables, budget_cents: String(item.cents), strategyVersion: String(version.version),
              strategyCandidate: String(i), strategyIdeaRevision: String(idea.revision),
            })}>带入简报</button> : <button className="sm-btn" onClick={() => void run(async () => {
              const saved = await createIdea({ ...scope, title, source, note: [
                plan.goal, plan.audience, plan.role, deliverables, plan.success, summary(item),
              ].join('\n\n') })
              setChosen({ ...chosen, [source]: saved.id })
              await refresh()
            })}>保存为选题</button>}
          </>}
          {idea && <button className="sm-btn" onClick={() => schedule(idea.id)}>查看选题与排期</button>}
        </div>
      })}
    </>
  }

  return <div className="content-strategy">
    {open && <div className="signal-console">
      <small>{accountCaption(account)}{data && ' · 当前账号包 v' + data.package}</small>
      {busy && <p role="status">正在处理…</p>}
      {error && <p role="alert">{error} <button className="sm-btn" onClick={load}>放弃编辑并重读</button></p>}
      {data && <fieldset className="strategy-body" disabled={busy}>
        {draft ? <>
          {current && <button className="sm-btn" onClick={() => edit()}>取消调整</button>}
          <Editor plan={draft} edit={edit} preview={() => submit(false)} publish={() => submit(true)}
            result={result} history={data} />
        </> : current && read(current, data)}
      </fieldset>}
    </div>}
  </div>
}
