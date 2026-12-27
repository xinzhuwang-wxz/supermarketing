import { useEffect, useRef, useState } from 'react'
import { ApiError, onAccountBindingChange, onAccountSelectionChange, request } from '../lib/api'
import { pendingCommandKey, readPendingCommand, storePendingCommand } from '../lib/pendingCommand'
import { PLATFORMS } from '../lib/publicationPlatforms'
import { taskDestination } from '../lib/pageNavigation'
import type { Catalog } from '../lib/skillsFlow'
import { checkScope, eligibleRuns, type ReviewTrace, type Scope, type View } from '../lib/improvementLab'
import { clearReview, lastReview } from '../lib/improvementLabDraft'
import { Feedback, Permissions, Proposals } from './ImprovementLabControls'
import Trials, { ExperimentRecord } from './ImprovementLabTrials'
import { experimentTarget } from '../lib/navigation'
import { sameMethodScope, traceAddress, type ExperimentTrace, type RunScope } from '../lib/improvementLabRuns'
import SettingsSelect from './SettingsSelect'
import { IconRefresh } from './icons'
import { accountLabel } from './workspaceNavigation'
import FeedbackPanel from './FeedbackPanel'
import './ImprovementLab.css'

type Account = { accountId: string; displayName: string; platform: string; bindingGeneration: number }
type Workspace = { account: Account | null; catalog?: Catalog; warning?: string }
const compactTabs = ['试验','基线','权限','审批']
const tabs = ['试验与盲评','反馈与基线','授权与预算','系统与标准审批'] as const
type Tab = typeof tabs[number]
const receipts: Record<string,string> = {
  configure: '已保存本版授权和预算', feedback: '已登记运行反馈', revoke: '已撤销反馈',
  freeze: '已锁定条件，等待独立评审', grade: '已记录独立盲评', activate: '本版新任务已开始试用',
  pause: '已暂停试用', rollback: '已回退至原方法', propose: '已提交隔离提案',
  approve: '已记录批准，未执行上线', reject: '已拒绝提案', withdraw: '已撤回提案',
}
const endpoint = (accountId: string, flowId: string) => '/api/rsi?' + new URLSearchParams({ accountId, flowId })
let requestedTrial: { id:string; version:number; accountId:string; generation:number } | undefined
const discard = '还有未提交的内容，确定放弃并离开？'

async function loadWorkspace(signal: AbortSignal): Promise<Workspace> {
  const directory = await request<{ accounts:Account[]; active:string|null }>('/api/operating-accounts',{ signal })
  const account = directory.accounts.find(a => a.accountId === directory.active)
  if (!account) return { account: null }
  try {
    const catalog = await request<Catalog>('/api/skills-flow?accountId=' + encodeURIComponent(account.accountId),{ signal })
    if (catalog.accountId !== account.accountId) throw Error('当前经营账号已切换，请刷新')
    return { account, catalog }
  } catch (error) {
    if (error instanceof ApiError && error.status === 403)
      return { account, warning:error.message }
    throw error
  }
}

function LinkedExperiment({ account,catalog,target }: {
  account:Account
  catalog:Catalog
  target:NonNullable<ReturnType<typeof experimentTarget>>
}) {
  const [trace,setTrace] = useState<ExperimentTrace>()
  const [error,setError] = useState('')
  const { accountId,bindingGeneration } = account
  const { flowId,version,experimentId } = target
  const flow = catalog.flows.find(f => f.id === flowId)
  const flowDigest = flow?.versions.find(v => v.version === version)?.digest
  useEffect(() => {
    if (!flowDigest) return
    const controller = new AbortController()
    const { signal } = controller
    const scope:RunScope = { accountId,bindingGeneration,flowId,version,flowDigest }
    request<ExperimentTrace>(traceAddress(scope,experimentId),{ signal }).then((result) => {
      if (signal.aborted) return
      if (!sameMethodScope(scope,result) || !sameMethodScope(scope,result.experiment.scope) ||
        result.experiment.id !== experimentId) throw Error('账号或工作流版本已变化，请核对原运行。')
      setTrace(result)
    }).catch((e) => {
      if (!signal.aborted) setError(e instanceof ApiError && e.status === 404 ?
        '当前账号、绑定和工作流版本下没有这项试验。' : e.message)
    })
    return () => controller.abort()
  },[accountId,bindingGeneration,flowId,version,flowDigest,experimentId])
  return <section className="il-main il-stack">
    <div className="il-row il-between">
      <h2>{flow?.name ?? '关联试验'} · 第 {version} 版 · 只读</h2>
      <a href="#/improvements" onClick={(event)=>{
        if (!event.ctrlKey&&!event.metaKey&&!event.shiftKey&&!event.altKey) requestedTrial={ id:flowId,version,accountId,
          generation:bindingGeneration }
      }}>查看全部试验</a>
    </div>
    {!flowDigest || error ? <p role="alert">{error || '当前账号下没有对应的工作流和版本。'}　<a href="#/accounts">核对账号</a></p>
      : trace ? <ExperimentRecord source={trace} row={trace.experiment} allRuns={catalog.runs} timeline={trace.timeline}/>
        : <p role="status">正在核对原试验…</p>}
  </section>
}

export default function ImprovementLab() {
  const [workspace,setWorkspace] = useState<Workspace>()
  const [error,setError] = useState('')
  const [revision,setRevision] = useState(0)
  const resumeOnLoad = useRef(true)
  const [flowId,setFlowId] = useState('')
  const [version,setVersion] = useState(0)
  const [tab,setTab] = useState<Tab>(tabs[0])
  const [works,setWorks] = useState(true)
  const [busy,setBusy] = useState(false)
  const panel = useRef<HTMLDivElement>(null)
  const dirty = () => panel.current?.querySelector('form[data-edited]')
  const canSwitch = () => !busy && (!dirty() || window.confirm(discard))

  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    const reset = () => {
      controller.abort()
      setError('')
      setBusy(false)
      setWorkspace(undefined)
      resumeOnLoad.current = true
      setWorks(true)
      setFlowId('')
      setVersion(0)
      setRevision(r => r + 1)
    }
    const stopSelection = onAccountSelectionChange(reset)
    const stopBinding = onAccountBindingChange(reset)
    loadWorkspace(signal).then((data) => {
      if (signal.aborted) return
      const trace:ReviewTrace | undefined = window.history.state?.smReview
      const previous = data.account && (trace && trace.accountId === data.account.accountId &&
        trace.bindingGeneration === data.account.bindingGeneration ? trace : lastReview(data.account))
      if (resumeOnLoad.current && previous && previous.accountId === data.account?.accountId &&
        previous.bindingGeneration === data.account?.bindingGeneration &&
        data.catalog?.flows.some(f => f.id === previous.flowId && f.versions.some(v => v.version === previous.version))) {
        if(!taskDestination(window.location.hash)?.publication)setWorks(false)
        setFlowId(previous.flowId)
        setVersion(previous.version)
      }
      if (!taskDestination(window.location.hash)?.publication && !experimentTarget(window.location.hash) && requestedTrial) {
        const next=requestedTrial
        requestedTrial=undefined
        if (next.accountId===data.account?.accountId && next.generation===data.account.bindingGeneration &&
          data.catalog?.flows.some(f=>f.id===next.id && f.versions.some(v=>v.version===next.version))) {
          setFlowId(next.id);setVersion(next.version);setWorks(false);setTab(tabs[0])
        }
      }
      resumeOnLoad.current = false
      setWorkspace(data)
    }).catch((e) => { if (!signal.aborted) setError(e.message) })
    return () => { controller.abort(); stopBinding(); stopSelection() }
  },[revision])
  useEffect(() => {
    function guard(event:Event) {
      if (!busy && !dirty()) return
      if (event.type === 'beforeunload') {
        event.preventDefault()
        ;(event as BeforeUnloadEvent).returnValue = true
      } else if (busy || !window.confirm(discard)) event.preventDefault()
    }
    window.addEventListener('beforeunload',guard)
    window.addEventListener('sm:before-page-change',guard)
    return () => {
      window.removeEventListener('beforeunload',guard)
      window.removeEventListener('sm:before-page-change',guard)
    }
  },[busy])

  const account = workspace?.account
  const target = experimentTarget(window.location.hash)
  const flows = workspace?.catalog?.flows.filter(f => f.activeVersion) ?? []
  const flow = flows.find(f => f.id === flowId) ?? flows[0]
  const current = flow?.versions.some(v => v.version === version) ? version : flow?.activeVersion
  const scope = account && flow ? { bindingGeneration: account.bindingGeneration, accountId: account.accountId, flowId: flow.id,
    version: current } : null
  function select(next: Tab) {
    if ((next !== tab || works) && canSwitch()) {setWorks(false);setTab(next)}
  }
  return <section className="page-scroll il" aria-label="方法改进">
    <div className="il-body">
      <header className="il-row il-between">
        <div>
          <h1 className="page-title sm-mobile-title">方法改进</h1>
          {account && <a href="#/accounts" className="il-account" title="切换经营账号">
            {accountLabel(account.displayName, PLATFORMS.find(p => p.key === account.platform)?.label ?? account.platform)}
          </a>}
        </div>
        <button className="sm-btn il-refresh" aria-label="刷新记录" title="刷新记录" disabled={busy || (!workspace && !error)} onClick={() => {
          if (canSwitch()) { setError(''); setWorkspace(undefined); setRevision(r => r + 1) }
        }}><IconRefresh size={15}/><span>刷新记录</span></button>
      </header>
      {error && <p role="alert">{error}</p>}
      {!error && !workspace && <p role="status">正在读取经营账号和工作流…</p>}
      {workspace && !account && <section className="il-empty">
        <h2>先选择要改进的账号</h2>
        <p>试验、反馈和授权按经营账号及工作流版本单独保存。</p>
        <a className="sm-btn sm-btn--primary" href="#/accounts">选择经营账号</a>
      </section>}
      {account && <>
        {!target&&<nav className="il-tabs" aria-label="方法改进功能">
          <button className="il-tab" type="button" aria-label="作品复盘" aria-pressed={works} disabled={busy}
            onClick={()=>{if(!works&&canSwitch())setWorks(true)}}><span>作品复盘</span><span>复盘</span></button>
          {tabs.map((t,i)=><button key={t} className="il-tab" type="button" aria-label={t} title={t} aria-pressed={!works&&t===tab}
            disabled={busy} onClick={()=>select(t)}><span>{t}</span><span>{compactTabs[i]}</span></button>)}
        </nav>}
        {!target&&works?<FeedbackPanel account={account.accountId} bindingGeneration={account.bindingGeneration} direct
          openStudy={(id,v)=>{
            setFlowId(id);setVersion(v);setWorks(false);setTab(tabs[0]);setRevision(n=>n+1)
          }}/>
          :workspace?.warning ? <p role="alert">{workspace.warning}　<a href="#/accounts">核对账号与授权</a></p>
            : target && workspace?.catalog ? <LinkedExperiment key={target.experimentId} account={account} catalog={workspace.catalog}
              target={target}/>
              : scope && flow && workspace?.catalog ? <>
                <div className="il-scope">
                  <div><span>工作流</span><SettingsSelect label="工作流" disabled={busy} value={flow.id}
                    onChange={(value)=>{if(canSwitch()){setFlowId(value);setVersion(0)}}}
                    options={flows.map(f=>({ value:f.id,label:f.name }))}/></div>
                  <div><span>流程版本</span><SettingsSelect label="流程版本" disabled={busy} value={String(current)}
                    onChange={(value)=>{if(canSwitch())setVersion(Number(value))}}
                    options={flow.versions.map(v=>({ value:String(v.version),
                      label:'第 '+v.version+' 版'+(v.version===flow.activeVersion?' · 已启用':' · 历史只读') }))}/></div>
                </div>
                <div className="il-main" ref={panel} onInput={(event) => {
                  const form = (event.target as HTMLElement).closest('form')
                  if (form && !form.closest('.il-blind')) form.dataset.edited = 'true'
                }}>
                  <LabSession key={[account.accountId,flow.id,current,revision].join(':')} scope={scope}
                    history={flow.activeVersion !== current} tab={tab} select={select} busy={busy} setBusy={setBusy}
                    runs={eligibleRuns(scope,workspace.catalog.runs)} allRuns={workspace.catalog.runs} />
                </div>
              </> : <section className="il-empty">
                <h2>本账号暂无已启用的工作流</h2>
                <p>先启用包含整理文案或采编写稿节点的流程，再用同一版本的稿件对照。</p>
                <a className="sm-btn sm-btn--primary" href="#/flows">打开工作流</a>
              </section>}
      </>}
    </div>
  </section>
}

type SessionProps = {
  scope: Scope
  history: boolean
  tab: Tab
  select: (tab: Tab) => void
  busy: boolean
  setBusy: (busy: boolean) => void
  runs: Catalog['runs']
  allRuns: Catalog['runs']
}
function LabSession({ scope, history, tab, select, busy, setBusy, runs, allRuns }: SessionProps) {
  const [view,setView] = useState<View>()
  const [error,setError] = useState('')
  const [notice,setNotice] = useState('')
  const [lastTab,setLastTab] = useState(tab)
  const alive = useRef(false)
  const pending = useRef(new Map<string,string>())
  const message = useRef<HTMLParagraphElement>(null)
  const { accountId,flowId,version,bindingGeneration } = scope
  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    alive.current = true
    request<View>(endpoint(accountId,flowId) + '&version=' + version,{ signal }).then((result) => {
      if (!signal.aborted) setView(checkScope({ accountId,flowId,version,bindingGeneration },result))
    }).catch((e) => { if (!signal.aborted) setError(e.message) })
    return () => { alive.current = false; controller.abort() }
  },[version,accountId,flowId,bindingGeneration])

  useEffect(() => {
    for (const row of view?.experiments ?? []) {
      if (history || !row.canReview || row.state !== 'blind') clearReview(row)
    }
  },[view,history])

  async function save(action: string, data: Record<string,unknown>) {
    if (busy || history) throw Error('当前操作不可用')
    setBusy(true)
    setNotice('')
    const url = endpoint(accountId,flowId)
    const expectedRevision = action === 'freeze' || action === 'configure' ? view?.revision : undefined
    const command = { action, version, bindingGeneration, expectedRevision, ...data }
    let key = ''
    try {
      key = await pendingCommandKey('sm-rsi',[url,command])
      if (!alive.current) return
      const requestId = pending.current.get(key) || readPendingCommand(key) || crypto.randomUUID()
      pending.current.set(key,requestId)
      storePendingCommand(key,requestId)
      const result = await request<View>(url,{
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ...command,requestId }),
      })
      const next = checkScope(scope,result)
      if (action === 'grade') {
        const graded = next.experiments.find(row => row.id === data.id && row.digest === data.digest)
        if (graded && graded.state !== 'blind') clearReview(graded)
      }
      pending.current.delete(key)
      storePendingCommand(key,null)
      if (!alive.current) return
      setView(next)
      setLastTab(tab)
      setNotice(receipts[action])
      requestAnimationFrame(() => message.current?.scrollIntoView({ block:'nearest' }))
    } catch (e) {
      if (key && e instanceof ApiError && e.status < 500) {
        pending.current.delete(key)
        storePendingCommand(key,null)
        throw e
      }
      throw Error('提交结果待核对，请刷新记录或保持原输入重试以查回同一请求')
    } finally {
      if (alive.current) setBusy(false)
    }
  }
  if (error) return <p role="alert">{error}。请刷新记录。</p>
  if (!view) return <p role="status">正在读取本版试验和提案…</p>
  const props = { view, save, runs, history }
  return <div className="il-stack">
    {history && <p className="il-note">历史版本只读。新试验和授权请切回已启用版本。</p>}
    {view.active && <p className="il-note">本版新任务正在使用试验方法 · <a href={'#/flows/' + flowId}>查看运行中的任务</a></p>}
    <p role="status" ref={message}>{busy ? '正在提交…' : tab === lastTab ? notice : ''}</p>
    <fieldset disabled={busy} aria-busy={busy}>
      {tab === tabs[0] && <Trials {...props} allRuns={allRuns} authorize={() => select('授权与预算')}/>}
      {tab === tabs[1] && <Feedback {...props}/>}
      {tab === tabs[2] && <Permissions {...props}/>}
      {tab === tabs[3] && <Proposals {...props}/>}
    </fieldset>
  </div>
}
