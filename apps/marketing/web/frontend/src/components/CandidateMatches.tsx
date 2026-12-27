import { useCallback, useEffect, useRef, useState } from 'react'
import type { CampaignReturn } from './campaignReturn'
import type { PlanningAccount } from './planningAccount'
import WorkAllocation from './WorkAllocation'
import { request } from '../lib/api'
import { recheckAssets, type CaptureTrace } from './MatrixOperations'
import { discoveryFilter } from './discovery'
import { orderAccounts } from './signalView'
import { accountChoices } from './accountChoices'
import './MatrixOperations.css'

const names: Record<string,string> = { eligible: '可选', missing_material: '缺材料', hard_excluded: '硬约束排除',
  unsuitable: '不适合', deferred_budget: '预算延期', not_evaluated: '未深评', out_of_scope: '本次范围外' }
type Account = { bindingGeneration?: number; accountId: string; displayName: string; platform: string }
type Asset = { id: string; name: string; sku: string; variant: string; version: number; revoked: number }
type Decision = {
  account: string
  name: string
  package_version: number
  recalled: boolean
  evaluated: boolean
  privateEvidence?: boolean
  effective: string
  status: string
  reason: string
  sources: string[]
  evidence: string[]
  counterexamples: string[]
  cold_start: boolean
  asset_refs?: {
    id: string
    version: number
    whole: boolean
    fragments: number[]
  }[]
  revision: number
  history: {
    revision: number
    disposition: string
    reason: string
  }[]
}
type Run = {
  id: string
  opportunity: string
  strategy: string
  inputs: {
    brief_version?: number
    decisionRevision?: number
    signal_revision: number
    effective_budget_cents: number
    topic: string
    sku: string
    audience: string
    k: number
    budget_cents: number
    expand: string[]
    campaign: string
    signal: string
    restrictedMaterials?: boolean
    assets: {
      id: string
      version: number
      fact_version: number
      allowed: boolean
    }[]
  }
  decisions: Decision[]
}

export default function CandidateMatches({ opportunity, targetWork, targetRun, navigation, owner }: {
  navigation: CampaignReturn
  owner?: PlanningAccount
  opportunity: string
  targetWork?: string
  targetRun?: string
}) {
  const base = '/api/marketing-signals/opportunities/' + opportunity + '/matches'
  type Tab = 'conditions' | 'candidates' | 'assignment'
  const target = JSON.stringify([targetWork, targetRun])
  const [viewChoice, chooseTab] = useState<{ target:string; tab:Tab }>()
  const tab = viewChoice?.target === target ? viewChoice.tab : targetWork ? 'assignment' : 'candidates'
  const setTab = (next:Tab) => chooseTab({ target,tab:next })
  const [active, setActive] = useState<string | null>(null)
  const [ready, setReady] = useState(false)
  const key = JSON.stringify([owner?.accountId, owner?.bindingGeneration, opportunity, target])
  const [basis, setBasis] = useState(false)
  const [evidence, setEvidence] = useState(false)
  const initial = useRef(true)
  const restored = useRef(false)
  const row = useRef<HTMLButtonElement>(null)
  const [expanded, setExpanded] = useState('')
  const form = useRef<HTMLFormElement>(null)
  const epoch = useRef(0)
  const [preset, setPreset] = useState<{ inputs: Run['inputs']; account: string; assets: string[]; key: number }>()
  const [accounts,setAccounts] = useState<Account[]>([])
  const [assets,setAssets] = useState<Asset[]>([])
  const [runs,setRuns] = useState<Run[]>([])
  const [chosen,setChosen] = useState('')
  const [search,setSearch] = useState('')
  const [notice,setNotice] = useState('')
  const [busy,setBusy] = useState(false)
  const [error, setError] = useState('')
  const run = runs.find(r => r.id === chosen) ?? runs[0]
  const matchesQuery = discoveryFilter(search)
  const matches = orderAccounts(run?.decisions.filter(d => matchesQuery(d.name, names[d.effective], d.reason, d.account)) ?? [], active)
  const reload = useCallback(async () => {
    const generation = ++epoch.current
    const [a,b,c] = await Promise.all([request<{ accounts: Account[]; active: string | null }>('/api/operating-accounts'),
      request<{ assets: Asset[] }>('/api/sku-library'), request<Run[]>(base)])
    if (generation !== epoch.current) return
    const current = a.accounts.find(item => item.accountId === a.active)
    if ((a.active ?? undefined) !== owner?.accountId || current?.bindingGeneration !== owner?.bindingGeneration) {
      navigation.candidates.delete(key)
      throw new Error('账号或绑定已变化，请重新打开信号。')
    }
    const saved = navigation.candidates.get(key)
    if (saved && initial.current) {
      const original = c.find(item => item.id === saved.run)
      if (original && (!saved.expanded || original.decisions.some(item => item.account === saved.expanded))) {
        setChosen(saved.run)
        setSearch(saved.search)
        setExpanded(saved.expanded)
        setBasis(saved.basis)
        setEvidence(saved.evidence)
        restored.current = true
      } else navigation.candidates.delete(key)
    }
    initial.current = false
    setReady(true); setActive(a.active); setAccounts(a.accounts); setAssets(b.assets); setRuns(c)
    return { assets: b.assets, runs: c, generation }
  }, [base, key, navigation, owner?.accountId, owner?.bindingGeneration])
  useEffect(() => {
    if (!ready || !run) return
    navigation.candidates.set(key, { run: run.id, expanded, search, basis, evidence })
    if (restored.current && row.current) {
      restored.current = false
      row.current.focus({ preventScroll: true })
      row.current.scrollIntoView({ block: 'nearest' })
    }
  }, [ready, run, navigation, key, expanded, search, basis, evidence])
  useEffect(() => {
    const invalidate = () => { epoch.current++ }
    void execute(reload)
    return invalidate
  }, [reload])
  function prepare(runId: string, account: string, work: string | null) {
    return execute(async () => {
      const [latest, traces] = await Promise.all([
        reload(), work ? request<CaptureTrace[]>('/api/capture/works/' + work + '/capture') : [],
      ])
      if (!latest || latest.generation !== epoch.current) return
      const inputs = latest.runs.find(item => item.id === runId)?.inputs
      if (!inputs) throw new Error('未找到原匹配记录，请刷新后重试')
      const available = new Set(latest.assets.filter(a => !a.revoked).map(a => a.id))
      const original = inputs.assets.map(a => a.id)
      const assets = recheckAssets(original, traces.filter(t => t.shot.campaignId === inputs.campaign), available)
      setTab('conditions')
      setPreset({ inputs, account, assets, key: epoch.current })
      const name = accounts.find(a => a.accountId === account)?.displayName ?? account
      setNotice('仅复评 ' + name + '，请核对素材和预算后运行匹配' +
        (inputs.restrictedMaterials || original.some(id => !available.has(id)) ? '。已移除当前不可用的原素材' : ''))
    }).finally(() => window.requestAnimationFrame(() => form.current?.querySelector('input')?.focus()))
  }
  async function execute(fn: () => Promise<unknown>) {
    setBusy(true); setNotice(''); setError('')
    try { await fn() } catch (err) { setError(err instanceof Error ? err.message : String(err)) }
    finally { setBusy(false) }
  }
  async function save(path: string, body: object) {
    const r = await request<Run>(path, { method: 'POST', headers: { 'Content-Type':'application/json' }, body: JSON.stringify(body) })
    await reload(); setChosen(r.id); setSearch('')
  }
  const view = run ? tab : 'conditions'
  const options = accountChoices(accounts).map(({ account:a, label }) => <option key={a.accountId} value={a.accountId}>{label}{a.accountId === active ? ' · 当前账号' : ''}</option>)
  const controls = <div className="signal-tools">
    <div className="discovery-segments" role="group" aria-label="匹配与分配">
      <button aria-pressed={view==='conditions'} disabled={busy} onClick={() => setTab('conditions')}>匹配条件</button>
      <button aria-pressed={view==='candidates'} disabled={!run || busy} onClick={() => setTab('candidates')}>查看候选账号</button>
      <button aria-pressed={view==='assignment'} disabled={!run || busy} onClick={() => setTab('assignment')}>分配逐号工作</button>
    </div>
    {runs.length > 0 && <label>查看匹配版本<select value={run.id} disabled={busy} onChange={(e) => {
      setChosen(e.target.value); setExpanded(''); setSearch(''); setBasis(false); setEvidence(false)
    }}>
      {runs.map((r,i) => <option key={r.id} value={r.id}>v{runs.length-i} · {r.inputs.topic || r.inputs.sku || '按信号匹配'}</option>)}
    </select></label>}
  </div>
  return <section className="candidate-matches" aria-label="候选匹配与逐号分配">
    {ready && controls}
    {!ready && !error && <p role="status">正在读取候选账号…</p>}
    {error && <p role="alert">{error} <button className="sm-btn" disabled={busy} onClick={() => void execute(reload)}>刷新匹配记录</button></p>}
    {notice && <p role="status">{notice}</p>}
    {ready && <form ref={form} hidden={view !== 'conditions'} key={preset?.key} onSubmit={(e) => {
      e.preventDefault(); const f = new FormData(e.currentTarget)
      void execute(async () => {
        await save(base, { topic: f.get('topic'), audience:f.get('audience'), sku:f.get('sku'), assets:f.getAll('asset'),
          focus:f.getAll('focus'), expand:f.getAll('expand'), k:Number(f.get('k')), budget_cents:Number(f.get('budget')) })
        setTab('candidates'); setNotice('候选判断已保存')
      })
    }}><fieldset className="signal-fields" disabled={busy}><legend>候选召回条件</legend>
        <details className="signal-wide"><summary>素材与主题规则</summary>
          <p>在账号包图文规则中填写「必需素材：镜头名称」，在反例中填写「禁区：禁止主题」，多项用分号分隔。</p>
        </details>
        <label>匹配主题 <input name="topic" defaultValue={preset?.inputs.topic} /></label><label>目标 SKU <input name="sku" defaultValue={preset?.inputs.sku} /></label>
        <label>受众线索 <input name="audience" defaultValue={preset?.inputs.audience} /></label><label>深评名额 <input required name="k" type="number" min="0" max="1000" defaultValue={preset?.inputs.k ?? 12} /></label>
        <label>可用预算（分） <input required name="budget" type="number" min="0" defaultValue={preset?.inputs.budget_cents ?? 0} /></label>
        <label>可取用原件 <select name="asset" multiple defaultValue={preset?.assets}>{assets.map(a => <option key={a.id} value={a.id} disabled={!!a.revoked}>
          {a.name} · {a.sku} · v{a.version} · {a.id.slice(0,8)}{a.revoked ? ' 已撤权' : ''}</option>)}</select></label>
        <label>仅复评所选账号 <select name="focus" multiple defaultValue={preset ? [preset.account] : []} required={!!preset}>{options}</select></label>
        <label>人工扩大候选 <select name="expand" multiple defaultValue={preset?.inputs.expand?.filter(id => id === preset.account)}>{options}</select></label>
        {preset && <button type="button" className="btn btn-sm" onClick={() => {setPreset(undefined);setNotice('')}}>清空复评条件</button>}
        <button className="sm-btn sm-btn--primary">运行候选匹配</button>
      </fieldset></form>}
    {run && <>
      <details className="signal-history" open={basis}>
        <summary onClick={(e) => { e.preventDefault(); setBasis(!basis) }}
        >信号 v{run.inputs.signal_revision} · 有效预算 {run.inputs.effective_budget_cents} 分 · 查看匹配依据</summary>
        <p>匹配 {run.id} · {run.strategy}</p>
        <p>依据简报 v{run.inputs.brief_version ?? 1} · 机会决定 {run.inputs.decisionRevision || '初始'} · 信号 v{run.inputs.signal_revision}</p>
        <p>素材版本 {run.inputs.assets.map(a => a.id.slice(0,8)+' v'+a.version+'（事实 v'+a.fact_version+'，'+(a.allowed?'可制作':'不可制作')+'）').join('、') || '无'}</p>
      </details>
      {run.inputs.restrictedMaterials && <p>部分素材受限，仅显示当前账号可查看的版本。</p>}
      <div hidden={view!=='assignment'}>
        <WorkAllocation key={JSON.stringify([run.id,target])} opportunity={opportunity} run={run.id} accounts={run.decisions}
          active={active} visible={view==='assignment'} targetWork={targetWork} targetRun={targetRun} prepare={prepare} matching={busy}
          signal={run.inputs.signal} campaign={run.inputs.campaign} />
      </div>
      <div hidden={view!=='candidates'}>
        {run.decisions.every(d => d.effective !== 'eligible') && <p>当前无可选账号，逐号原因见下方。</p>}
        <label>查找候选账号 <input className="sm-field" type="search" value={search}
          placeholder="账号、状态或原因" onChange={e=>setSearch(e.target.value)}/></label>
        <p>{matches.length} / {run.decisions.length} 个账号 · 本轮可选 {run.decisions.filter(d=>d.effective==='eligible').length}
          {' '}· 缺材料 {run.decisions.filter(d=>d.effective==='missing_material').length}
          {' '}· 硬约束排除 {run.decisions.filter(d=>d.effective==='hard_excluded').length}</p>
        {!matches.length && <p>没有匹配的账号 <button className="sm-btn" onClick={() => setSearch('')}>清除筛选</button></p>}
        {orderAccounts(run.decisions, active).map(d => <section key={d.account} data-candidate={d.account} hidden={!matches.includes(d)}>
          <button ref={expanded === d.account ? row : null} className="signal-row" aria-expanded={expanded === d.account}
            onClick={() => { setExpanded(expanded === d.account ? '' : d.account); setEvidence(false) }}>
            <span>{d.name}{active === d.account && ' · 当前账号'}</span>
            <small>{names[d.effective]} · 包 v{d.package_version}</small>
          </button>
          <div hidden={expanded !== d.account}>
            {d.revision>0 && <p>原判断 · {names[d.status]} → 当前 · {names[d.effective]}</p>}
            <p>{d.cold_start ? '冷启动 · ' : ''}{d.recalled?'已召回':'未召回'} · {d.evaluated?'已深评':'未深评'} · {d.reason}</p>
            <details open={expanded === d.account && evidence}>
              <summary onClick={(e) => { e.preventDefault(); setEvidence(!evidence) }}>查看账号依据</summary>
              {d.asset_refs && <p>本号可用素材 {d.asset_refs.map(a => a.id.slice(0,8)+' v'+a.version+(a.whole?' 整件':' 限片段 '+a.fragments.join(','))).join('、') || '无'}</p>}
              <p>召回来源 {d.sources.join('、') || '无'} · {d.privateEvidence ? '切换至本号查看匹配证据和反例' :
                <>证据 {d.evidence.join('；') || '无匹配'} · 反例 {d.counterexamples.join('、') || '无命中'}</>}</p>
            </details>
            {d.status !== 'out_of_scope' && <button type="button" className="btn btn-sm" disabled={busy}
              onClick={() => void prepare(run.id, d.account, null)}>带入本号复评条件</button>}
            {!['hard_excluded','out_of_scope'].includes(d.status) && <form onSubmit={(e) => { e.preventDefault(); const f = new FormData(e.currentTarget)
              void execute(async () => { await save(base+'/'+run.id+'/'+d.account+'/correct', {
                expected:d.revision, disposition:f.get('disposition'), reason:f.get('reason') }); setNotice('该账号的纠正已保存') })
            }}><fieldset className="signal-fields" disabled={busy}><label>纠正判断 <select name="disposition" defaultValue={d.effective}>
                {['eligible','missing_material','unsuitable','deferred_budget'].filter(s => s !== 'eligible' ||
            (d.evaluated && d.status !== 'missing_material' && run.inputs.effective_budget_cents > 0)).map(s => <option key={s} value={s}>{names[s]}</option>)}</select></label>
              <label>纠正理由 <input name="reason" required /></label><button className="btn btn-sm">保存账号纠正</button></fieldset></form>}
            {d.history.map(h => <p key={h.revision}>纠正 v{h.revision} · {names[h.disposition]} · {h.reason}</p>)}
          </div>
        </section>)}
      </div>
    </>}
  </section>
}
