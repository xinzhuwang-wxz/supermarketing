import { useEffect, useRef, useState } from 'react'
import { PLATFORMS } from '../lib/publicationPlatforms'
import { ApiError, notifyAccountDirectoryChange, onAccountBindingChange, onAccountSelectionChange, request } from '../lib/api'
import { accountLabel as displayAccount, accountPrefix } from './workspaceNavigation'
import { PlatformMark } from './AccountDirectory'
import { IconChevron, IconRefresh } from './icons'
import { pendingCommandKey, readPendingCommand, storePendingCommand } from '../lib/pendingCommand'
import PackageTrial from './PackageTrial'
import AccountProduct from './AccountProduct'
import ProductReferences from './ProductReferences'
import { productLabel, readRef, type Product, type Overview } from '../lib/accountOverview'
import NodeContext from './NodeContext'
import PackageRequirements from './PackageRequirements'
import { describeRequirements, requirementIssue, type Requirement, type Readiness } from '../lib/generationContract'
import PackageStyleReferences, { StylePreview } from './PackageStyleReferences'
import type { StyleReference } from './PackageStyleReferences'

const labels = {
  goal: '账号运营目标',
  brand: '品牌', group: '分组', positioning: '内容定位', homepage: '账号主页',
  product: '关联商品', productUse: '商品适用范围', visual: '视觉规则', voice: '声音规则',
  deliveryMode: '交付方式', deliveryScope: '适用内容与审核条件', handoff: '异常转人工条件',
  feedbackMode: '反馈采集方式', reconcile: '对账节奏与预算', reminder: '提醒条件',
  audience: '受众', rules: '图文规则', examples: '正例', counterexamples: '反例',
  skills: '技能', preferences: '偏好', delivery: '交付政策', limit: '交付上限', measurement: '度量窗口',
}
type Fields = Record<keyof typeof labels, string>
type Account = {
  overview?: Overview
  accountId: string
  displayName: string
  platform: string
  bindingGeneration: number
}
type Version = {
  accountId?: string
  version: number
  parent: number
  author: string
  fields: Fields
  styleReferences?: StyleReference[]
  requirements?: Requirement[]
  readiness?: Readiness
}
type Package = {
  products?: Product[]
  accountId: string
  active: number
  revision: number
  goalEditable?: boolean
  versions: Version[]
  facts: { id: string; text: string }[]
}
type Batch = {
  batch: string
  field: keyof Fields
  value: string
  items: {
    account: string
    revision: number
    parent: number
    initial_parent: number
    initial_revision: number
    state: string
    version: number | null
  }[]
}
const base = '/api/operating-accounts'
const keys = Object.keys(labels) as (keyof Fields)[]
const sections = [
  { name: '受众与创作', fields: ['goal', 'audience', 'rules', 'preferences'] },
  { name: '案例与技能', fields: ['examples', 'counterexamples', 'visual', 'voice', 'skills'] },
  { name: '交付与度量', fields: ['deliveryMode', 'delivery', 'deliveryScope', 'limit', 'handoff', 'feedbackMode', 'measurement', 'reconcile', 'reminder'] },
  { name: '品牌与商品', fields: ['brand', 'group', 'positioning', 'homepage', 'product', 'productUse'] },
] as const
const modes = { deliveryMode: ['人工交接', '平台草稿', '授权发表'], feedbackMode: ['人工导入', '主动读取', '事件接收', '事件接收与主动对账'] }
const views = [...sections.map(section => section.name), '风格参考', '交稿要求', '版本对比', '共享与批量', '节点上下文']
const styleTab = views.indexOf('风格参考')
const batchTab = views.indexOf('共享与批量')
const contextTab = views.indexOf('节点上下文')
const compareTab = views.indexOf('版本对比')
const rulesTab = views.indexOf('交稿要求')
type PackageDraft = { version: number; fields: Fields; references: StyleReference[]; requirements: Requirement[] }
const maxBatchTargets = 1000
const prompts: Fields = {
  brand:'所属品牌', group:'例如，新客教育组', positioning:'一句话介绍长期主题与内容方向',
  homepage:'平台账号主页地址', product:'', productUse:'适合哪些栏目、内容类型与销售场景？',
  visual:'构图、配色、字重与镜头要求', voice:'语速、语气、音色与停顿',
  deliveryMode:'', deliveryScope:'内容类型、复核人员、允许的交付时段', handoff:'例如，身份变化或超出费用时转人工',
  feedbackMode:'', reconcile:'例如，发布后每天核对一次，单周预算 10 元', reminder:'例如，48 小时未收到平台结果时提醒运营',
  goal:'例如，每月用四篇入门教程解答读者的高频问题',
  audience:'希望触达哪些人？他们已了解什么，还缺少什么？',
  rules:'正文结构、配图方式和平台格式',
  preferences:'用词、语气与叙述节奏',
  examples:'值得复用的选题、结构或表达',
  counterexamples:'应避免的内容或表达，每条一行',
  skills:'每行填写一个技能标识',
  delivery:'交付方式、交付对象与复核流程',
  limit:'交付频率、数量或费用上限',
  measurement:'记录复盘指标和观察周期',
}
const errorText = (e: unknown) => e instanceof Error ? e.message : '操作失败'

export default function AccountPackages({ onState, deliveryRequested = false }: { deliveryRequested?: boolean; onState: (state: 'busy' | 'dirty' | 'clear') => void }) {
  const [accounts, setAccounts] = useState<Account[]>([])
  const [tab, setTab] = useState(deliveryRequested ? rulesTab : 0)
  const [loading, setLoading] = useState(true)
  const [failed, setFailed] = useState(false)
  const [reload, setReload] = useState(0)
  const [otherDrafts, setOtherDrafts] = useState<string[]>([])
  const drafts = useRef(new Map<string, PackageDraft>())
  const [accountSearch, setAccountSearch] = useState('')
  const [chooserSearch,setChooserSearch] = useState('')
  const [jump,setJump] = useState('')
  const [active, setActive] = useState<string|null>(null)
  const [chooser, setChooser] = useState(false)
  const [historyOpen, setHistoryOpen] = useState(false)
  const [opened, setOpened] = useState<number[]>([])
  const [pack, setPack] = useState<Package | null>(null)
  const [version, setVersion] = useState(0)
  const [fields, setFields] = useState<Fields | null>(null)
  const [references, setReferences] = useState<StyleReference[]>([])
  const [requirements, setRequirements] = useState<Requirement[]>([])
  const [targets, setTargets] = useState<string[]>([])
  const [fact, setFact] = useState('')
  const [batchField, setBatchField] = useState<keyof Fields>('delivery')
  const [batchValue, setBatchValue] = useState('')
  const [batches, setBatches] = useState<Batch[]>([])
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState('')
  const pending = useRef(new Map<string, string>())
  const sequence = useRef(0)
  const scope = useRef(0)
  const workspace = useRef<HTMLElement>(null)

  useEffect(() => {
    const host = workspace.current
    const page = host?.closest<HTMLElement>('.profile-page')
    if (!host || !page) return
    const viewport = window.visualViewport
    let frame = 0
    function reveal() {
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(() => {
        if (!host || !page) return
        const field = document.activeElement
        const bounds = page.getBoundingClientRect()
        const top = Math.max(bounds.top, viewport?.offsetTop ?? 0) + 12
        const bottom = Math.min(bounds.bottom, viewport ? viewport.offsetTop + viewport.height : window.innerHeight)
        page.style.setProperty('--pack-keyboard', Math.max(0, bounds.bottom - bottom) + 'px')
        if (!(field instanceof HTMLElement) || !host.contains(field) || !field.matches('input, select, textarea')) return
        const bar = host.querySelector<HTMLElement>('.pack-editor > .sm-action-bar')
        const limit = bar && getComputedStyle(bar).position === 'sticky'
          ? Math.min(bottom, bar.getBoundingClientRect().top) : bottom
        const rect = field.getBoundingClientRect()
        if (rect.bottom > limit - 12 || rect.top < top) {
          page.scrollTop += rect.top - top - Math.max(0, (limit - top - rect.height) / 2)
        }
      })
    }
    host.addEventListener('focusin', reveal)
    viewport?.addEventListener('resize', reveal)
    return () => {
      cancelAnimationFrame(frame)
      host.removeEventListener('focusin', reveal)
      viewport?.removeEventListener('resize', reveal)
      page.style.removeProperty('--pack-keyboard')
    }
  }, [])

  function show(data: Package, target: number) {
    const selected = data.versions.find(v => v.version === target)
    if (!selected) throw Error('找不到所选版本，请刷新后核对')
    setPack(data); setVersion(target); setFields({ ...selected.fields })
    setReferences(selected.styleReferences ?? [])
    setRequirements(selected.requirements ?? [])
  }
  async function load(id: string, preferred?: number, mounted = () => true) {
    const seq = ++sequence.current
    const [data, plans] = await Promise.all([
      request<Package>(base + '/' + id + '/package'),
      request<Batch[]>(base + '/' + id + '/package/batches'),
    ])
    if (mounted() && seq === sequence.current) {
      if (id !== data.accountId || data.versions.some(v => v.accountId && v.accountId !== id)) {
        throw Error('账号包与所选账号不一致，请重新读取')
      }
      const draft = drafts.current.get(id)
      if (preferred === undefined && draft && data.versions.some(item => item.version === draft.version)) {
        show(data, draft.version)
        setFields(draft.fields)
        setReferences(draft.references)
        setRequirements(draft.requirements)
        setStatus('已恢复本页未保存的修改，请核对所选版本和生效版')
      } else show(data, preferred ?? data.active)
      const live = data.versions.find(item => item.version === data.active)
      if (live) {
        const { positioning, brand, group, deliveryMode } = live.fields
        const overview = { version: live.version, positioning, brand, group, deliveryMode }
        setAccounts(list => list.map(item => item.accountId === id ? { ...item, overview } : item))
      }
      setBatches(plans)
    }
  }
  useEffect(() => {
    let current = true
    let turn = 0
    function refresh() {
      const refreshId = ++turn
      const seq = ++sequence.current
      scope.current++
      setStatus('')
      setBusy(false)
      setChooser(false)
      setHistoryOpen(false)
      setOpened([])
      setAccountSearch('')
      setChooserSearch('')
      setJump('')
      setBatchField('delivery')
      setRequirements([]); setReferences([])
      setTab(deliveryRequested ? rulesTab : 0)
      setLoading(true)
      setAccounts([])
      setFailed(false)
      setPack(null); setFields(null); setBatches([]); setTargets([]); setFact(''); setBatchValue('')
      request<{ accounts: Account[]; active: string | null }>(base + '?overview=true').then((data) => {
        if (!current || seq !== sequence.current) return
        setOtherDrafts([...drafts.current.keys()])
        setAccounts(data.accounts)
        setActive(data.active)
        if (data.active && !data.accounts.some(account => account.accountId === data.active)) {
          throw Error('已选账号不在账号目录中，请重新核对')
        }
        if (data.active) return load(data.active, undefined, () => current)
      }).catch((e) => {
        if (current && refreshId === turn) { setStatus(errorText(e)); setFailed(true) }
      }).finally(() => { if (current && refreshId === turn) setLoading(false) })
    }
    refresh()
    const stopSelection = onAccountSelectionChange(refresh)
    const stopBinding = onAccountBindingChange(refresh)
    const owner = scope
    const requests = sequence
    return () => { current = false; owner.current++; requests.current++; stopSelection(); stopBinding() }
  }, [reload, deliveryRequested])
  async function run(fn: () => Promise<void>) {
    if (busy) return
    const owner = scope.current
    setBusy(true); setStatus(''); setFailed(false)
    try { await fn() } catch (e) {
      if (owner === scope.current) { setStatus(errorText(e)); setFailed(true) }
    } finally { if (owner === scope.current) setBusy(false) }
  }
  async function select(id: string) {
    if (sideDraft && !window.confirm('切换账号会清除未提交的共享和批量信息，继续吗？')) return
    const owner = scope.current
    const latest = await request<{ accounts:Account[]; active:string|null }>(base)
    if (owner !== scope.current) return
    const before = accountsById.get(id)
    const target = latest.accounts.find(a=>a.accountId === id)
    if (!before || !target || latest.active !== active ||
        target.platform !== before.platform || target.bindingGeneration !== before.bindingGeneration ||
        target.displayName !== before.displayName) throw Error('账号目录已更新，请刷新账号包后重新选择')
    await request(base + '/' + id + '/select', { method:'POST' })
  }
  async function write(action: string, data: Record<string, unknown> & { targets?: string[] }, message: string) {
    if (!pack) return
    const started = sequence.current
    const payload = { action, ...data, ...(Array.isArray(data.targets) ? { targets: [...data.targets].sort((a,
      b) => a < b ? -1 : a > b ? 1 : 0) } : {}) }
    const signature = await pendingCommandKey('sm_pending_account_package', [pack.accountId, payload])
    if (started !== sequence.current) return
    const key = readPendingCommand(signature) ?? pending.current.get(signature) ?? crypto.randomUUID()
    pending.current.set(signature, key)
    storePendingCommand(signature, key)
    const forget = () => {
      if (pending.current.get(signature) === key) pending.current.delete(signature)
      if (readPendingCommand(signature) === key) storePendingCommand(signature, null)
    }
    let result: { version?: number }
    try {
      result = await request(base + '/' + pack.accountId + '/package', {
        method:'POST', headers:{ 'Content-Type':'application/json' }, body:JSON.stringify({ ...payload,commandId:key }),
      })
    } catch (error) {
      if (error instanceof ApiError && error.status < 500) forget()
      throw error
    }
    if (action === 'activate') notifyAccountDirectoryChange(key)
    if (started !== sequence.current) {
      forget()
      return
    }
    await load(pack.accountId, result.version ?? (action === 'activate' ? version : undefined))
    if (started + 1 !== sequence.current) { forget(); return }
    if (action === 'candidate') {
      drafts.current.delete(pack.accountId)
      setTab(compareTab)
    }
    if (action === 'share') setFact('')
    if (action === 'freeze') setBatchValue('')
    forget()
    setStatus(message)
  }
  const selectedVersion = pack?.versions.find(v => v.version === version)
  const activeVersion = pack?.versions.find(v => v.version === pack.active)
  const activeProduct = activeVersion?.fields.product ? readRef(activeVersion.fields.product) : undefined
  const styleSelection = JSON.stringify([...references].sort((a,b)=>a.step.localeCompare(b.step)))
  const styleChanged = styleSelection !== JSON.stringify(activeVersion?.styleReferences ?? [])
  const unsavedStyles = styleSelection !== JSON.stringify(selectedVersion?.styleReferences ?? [])
  const rulesChanged = JSON.stringify(requirements) !== JSON.stringify(selectedVersion?.requirements ?? [])
  const invalidRule = requirements.findIndex(rule => requirementIssue(rule))
  const edited = !!fields && !!selectedVersion && (unsavedStyles || rulesChanged || keys.some(k => (fields[k] ?? '') !== (selectedVersion.fields[k] ?? '')))
  const sideDraft = !!(fact || batchValue || targets.length)
  useEffect(() => {
    if (!pack || !fields) return
    if (edited) drafts.current.set(pack.accountId, { version, fields, references, requirements })
    else drafts.current.delete(pack.accountId)
  }, [pack, version, fields, references, requirements, edited])
  useEffect(() => {
    onState(busy ? 'busy' : drafts.current.size || sideDraft ? 'dirty' : 'clear')
    if (!drafts.current.size && !sideDraft && !busy) return
    const leave = (event: Event) => {
      if (!event.defaultPrevented && (busy || !window.confirm('当前页有未保存的账号包修改。切号时会按账号暂存版本草稿，离开页面会丢失草稿。继续吗？'))) event.preventDefault()
    }
    const unload = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = true }
    window.addEventListener('sm:before-page-change', leave)
    window.addEventListener('beforeunload', unload)
    return () => {
      window.removeEventListener('sm:before-page-change', leave)
      window.removeEventListener('beforeunload', unload)
    }
  }, [edited, sideDraft, busy, pack, onState])
  const accountsById = new Map(accounts.map(account => [account.accountId, account]))
  const current = pack && accountsById.get(pack.accountId)
  const identity = (a:Account) => JSON.stringify([a.platform,a.displayName])
  const counts = new Map<string,number>()
  for (const account of accounts) counts.set(identity(account), (counts.get(identity(account)) ?? 0) + 1)
  const search = accountSearch.trim().toLowerCase()
  const platformName = (platform: string) => PLATFORMS.find(item => item.key === platform)?.label || platform
  const activeRules = describeRequirements(activeVersion?.requirements ?? [], platformName)
  const selectedRules = describeRequirements(requirements, platformName)
  function findAccounts(query:string) {
    const terms=query.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean)
    return accounts.filter(account=>terms.every(term=>
      [account.displayName, account.platform, platformName(account.platform), account.overview?.positioning || "",
        account.accountId].some(value => value.toLocaleLowerCase().includes(term))))
  }
  const choices = findAccounts(chooserSearch)
  const matchingAccounts = findAccounts(search)
  const matchingIds = new Set(matchingAccounts.map(account => account.accountId))
  const selectedTargets = new Set(targets)
  const unselectedMatches = matchingAccounts.filter(account => !selectedTargets.has(account.accountId))
  const exceedsBatchLimit = targets.length + unselectedMatches.length > maxBatchTargets
  const visibleTargets = accounts.filter(account => selectedTargets.has(account.accountId) || matchingIds.has(account.accountId))
  const accountLabel = (id: string) => {
    const a = accountsById.get(id)
    if (!a) return '原账号暂不可用，请刷新后核对'
    const summary = (item: Account) => item.overview?.positioning ||
      [item.overview?.brand, item.overview?.group].filter(Boolean).join(' · ')
    const hint = summary(a)
    const duplicate = (counts.get(identity(a)) ?? 0) > 1
    const unique = hint && !accounts.some(b => b.accountId !== id && identity(a) === identity(b) && summary(b) === hint)
    return displayAccount(a.displayName, platformName(a.platform), duplicate ? unique ? hint : accountPrefix(accounts, id) : '')
  }
  function changeTab(next: number) {
    setTab(next)
    if (next === styleTab || next === contextTab) setOpened(old=>old.includes(next) ? old : [...old,next])
  }
  const destinations = [
    ...sections.flatMap((group,index)=>group.fields.map(field=>({ index,field,name:labels[field] }))),
    ...views.map((name,index)=>({ index,name,field:'' })),
  ]
  const matches=jump.trim()?destinations.filter(entry=>entry.name.includes(jump.trim())):[]
  function locate(entry:typeof destinations[number]) {
    setJump('')
    changeTab(entry.index)
    requestAnimationFrame(()=>{
      const host=workspace.current
      const control=entry.field&&host?.querySelector<HTMLElement>('.pack-category [aria-label="'+entry.name+'"]')
      const target=control||host?.querySelector<HTMLElement>('.pack-editor')
      target?.focus({ preventScroll:true })
      target?.scrollIntoView({ block:'nearest' })
    })
  }
  function reviewVersion(number: number) {
    if (!pack || (edited && number !== version && !window.confirm('放弃未保存的修改并切换版本吗？'))) return
    if (number !== version) show(pack, number)
    setHistoryOpen(false)
    setStatus('')
    setTab(compareTab)
  }
  return <section ref={workspace} className="package-workspace" aria-label="逐号账号包">
    <header className="profile-head">
      <div>
        <h1 className="page-title">逐号账号包</h1>
        <p className="page-subtitle">按经营账号维护目标与规则。保存候选后需单独启用，已有任务沿用原版本。</p>
      </div>
      <button className="sm-btn" disabled={loading || busy} onClick={() => {
        if (sideDraft && !window.confirm('刷新会清除未提交的共享和批量信息，继续吗？')) return
        setReload(value => value + 1)
      }}><IconRefresh size={15}/>刷新账号包</button>
    </header>
    {status && <p className={failed ? 'notice-error' : 'pack-status'} role={failed ? 'alert' : 'status'}>{status}</p>}
    {loading ? <p className="loading" role="status">正在读取账号与版本…</p> :
      accounts.length === 0 ? !failed && <div className="pack-empty">
        <h2 className="sm-section-title">先添加经营账号</h2>
        <p>每个账号可独立设置受众、图文规则和交付方式。</p>
        <a href="#/accounts" className="sm-btn sm-btn--primary">管理经营账号</a>
      </div> :
        <fieldset disabled={busy} className="pack-form">
          <div className="pack-header">
            <div className="pack-owner">
              {current && <PlatformMark platform={current.platform}/>}
              <div><h2 className="sm-section-title">{current ? accountLabel(current.accountId) : '选择经营账号'}</h2>
                {pack && <p>生效 v{pack.active} · {pack.versions.length} 个版本
                  {version !== pack.active && ' · 正在查看 v' + version}
                  {edited && ' · 本号有未保存的修改'}</p>}
              </div>
            </div>
            <div className="sm-actions">
              {current && <button type="button" className="sm-btn" aria-expanded={chooser}
                onClick={()=>{setChooser(!chooser);setHistoryOpen(false)}}>切换账号</button>}
              {pack && <button type="button" className="sm-btn" aria-expanded={historyOpen}
                onClick={()=>{setHistoryOpen(!historyOpen);setChooser(false)}}>历史版本<IconChevron size={14}/></button>}
            </div>
          </div>
          {(chooser || !pack) && <section className="pack-panel" aria-label="账号包归属">
            <label>搜索账号包<input type="search" autoFocus value={chooserSearch} placeholder="账号名称、定位或平台"
              onKeyDown={(e)=>{
                if(e.nativeEvent.isComposing)return
                if(e.key==='Escape'&&!chooserSearch&&pack)setChooser(false)
                if(e.key==='Enter'&&choices.length===1&&chooserSearch.trim()) {
                  e.preventDefault()
                  if (choices[0].accountId===current?.accountId) setChooser(false)
                  else void run(()=>select(choices[0].accountId))
                }
              }}
              onChange={event=>setChooserSearch(event.target.value)}/></label>
            <p>选中后整个工作区将切到该账号。各账号的未保存版本仅在本页分别暂存。</p>
            {!choices.length && <p role="status">没有匹配的账号，当前选择保持不变</p>}
            <div className="pack-options">{choices.map(a=><button key={a.accountId} type="button"
              aria-pressed={a.accountId === current?.accountId} onClick={()=>{
                if (a.accountId===current?.accountId) setChooser(false)
                else void run(()=>select(a.accountId))
              }}>
              <PlatformMark platform={a.platform}/><span>{accountLabel(a.accountId)}</span>
              {a.accountId === current?.accountId ? <small>当前账号</small> : otherDrafts.includes(a.accountId) && <small>未保存</small>}
            </button>)}</div>
          </section>}
          {pack && fields && activeVersion && selectedVersion && <>
            {historyOpen && <section className="pack-panel" aria-label="历史版本">
              <p>选择一个版本与生效版比较。查看和编辑不会自动启用。</p>
              <div className="pack-options">{pack.versions.map(v=>
                <button type="button" key={v.version} aria-pressed={v.version === version} onClick={()=>reviewVersion(v.version)}>
                  <span><strong>v{v.version} · {v.version === pack.active ? '生效中' : '未生效'}</strong>
                    <small>{v.author} · {v.version > 0 ? '来自 v'+v.parent : '初版'} · 交稿要求 {v.requirements?.length ?? 0} 项</small>
                  </span>
                  <small>{v.version === version ? '当前所选' : '查看对比'}</small><IconChevron size={15}/>
                </button>)}</div>
            </section>}
            <div className="pack-context">
              <label className="pack-jump"><input type="search" aria-label="查找账号包字段" placeholder="查找字段或分区" value={jump}
                onChange={e=>setJump(e.target.value)} onKeyDown={(e)=>{
                  if(e.key==='Enter'&&!e.nativeEvent.isComposing&&matches.length===1){e.preventDefault();locate(matches[0])}
                }}/></label>
              <details><summary>版本信息</summary>
                <p>当前编辑 v{version} · {version === pack.active ? '生效版' : '未生效'} · {selectedVersion.version > 0 ? '前版 v'+selectedVersion.parent : '初版'} · 目录修订 {pack.revision} · {selectedVersion.author}</p>
              </details>
              {jump.trim()&&<div className="pack-jump-results">
                {!matches.length&&<p role="status">没有匹配的字段或分区</p>}
                {matches.map(entry=><button type="button" key={entry.index+':'+entry.field} className="sm-btn sm-btn--ghost" onClick={()=>locate(entry)}>
                  {entry.name}{entry.field&&' · '+views[entry.index]}
                </button>)}
              </div>}
            </div>
            {!activeVersion.readiness?.ready && <div className="pack-context pack-missing">
              <details>
                <summary>生效版 v{pack.active} 仍需补齐交稿要求 · {activeVersion.readiness?.issues.length || 0} 项</summary>
                {(activeVersion.readiness?.issues || []).map(issue => <p key={issue}>{issue}</p>)}
                <p>在所选版本上补齐要求，保存候选并对比后启用。既有任务仍沿用原版本。</p>
              </details>
              <button type="button" className="sm-btn sm-btn--ghost" onClick={() => setTab(rulesTab)}>查看交稿要求</button>
            </div>}
            <div className="pack-layout">
              <nav className="pack-nav" aria-label="账号包内容">
                {views.map((name, index) => <button key={name} type="button" aria-pressed={index === tab}
                  onClick={() => changeTab(index)}>{name}
                  {((index===styleTab&&unsavedStyles)||(index===rulesTab&&rulesChanged)||
                    (index<sections.length&&sections[index].fields.some(k=>(fields[k]??'')!==(selectedVersion.fields[k]??''))))&&<span className="pack-dirty" aria-label="未保存"/>}
                </button>)}
              </nav>
              <select className="pack-mobile-nav" aria-label="账号包内容" value={tab} onChange={event => changeTab(Number(event.target.value))}>
                {views.map((name, index) => <option key={name} value={index}>{name}</option>)}
              </select>
              <section className="pack-editor" tabIndex={-1}>
                {sections.map((group, index) => tab === index && <div className="pack-category" key={group.name}>
                  <h2 className="sm-section-title">{group.name}</h2>
                  {index === 0 && <p>运营目标仅用于本号长期规划。每轮活动的目标在选题库单独设定。</p>}
                  {index === 1 && <p>用真实素材说明本号偏好。
                    <button type="button" className="sm-btn" onClick={()=>changeTab(styleTab)}>标注素材正反例</button>
                  </p>}
                  {index === 2 && <p>交付与反馈分别设置。保存偏好不会绑定身份、授予权限或启动任务。操作时仍需核对当前授权与审批。</p>}
                  {index === 3 && <p>品牌、分组和内容定位会显示在工作区账号目录。账号主页只用于识别。</p>}
                  {group.fields.map(k => k === 'product'
                    ? <AccountProduct account={pack.accountId} key={pack.accountId + ':' + version} products={pack.products ?? []}
                      value={fields.product ?? ''} onChange={value => setFields({ ...fields, product: value })}/>
                    : k === 'deliveryMode' || k === 'feedbackMode'
                      ? <div key={k}><h3>{k === 'deliveryMode' ? '交付策略' : '反馈策略'}</h3>
                        <label>{labels[k]}<select className="sm-field" aria-label={labels[k]} value={fields[k] ?? ''}
                          onChange={e => setFields({ ...fields, [k]:e.target.value })}>
                          <option value="">未设置偏好</option>
                          {modes[k].map(item => <option key={item}>{item}</option>)}
                        </select></label>
                      </div>
                      : <label key={k} className={k==='brand'||k==='group'?'pack-short':undefined}>{labels[k]}
                        {k === 'goal' && <small>{fields.goal?.trim() ? ' · 选填' : ' · 未填写'}</small>}
                        {k === 'skills' && <small className="pack-skill-help">每行填一个已安装的技能名，也可用逗号分隔。请使用技能标识，避免填入描述或文件路径。</small>}
                        {k === 'brand' || k === 'group' || k === 'positioning' || k === 'homepage'
                          ? <input className="sm-field" aria-label={labels[k]} value={fields[k] ?? ''} maxLength={k === 'homepage' ? 4000 : 120}
                            placeholder={prompts[k]} onChange={e => setFields({ ...fields,[k]:e.target.value })}/>
                          : <textarea aria-label={labels[k]} rows={k==='goal' ? 2 : 3} value={fields[k] ?? ''} maxLength={4000}
                            disabled={k==='goal' && !pack.goalEditable}
                            placeholder={k==='goal' && !pack.goalEditable ? '本版本暂不支持编辑账号目标' : prompts[k]}
                            onChange={e => setFields({ ...fields,[k]:e.target.value })}/>}
                      </label>)}
                </div>)}
                <div hidden={tab !== styleTab}>
                  {opened.includes(styleTab) && <PackageStyleReferences key={pack.accountId + ':' + version} account={pack.accountId}
                    references={references} onChange={setReferences}/>}
                </div>
                {tab === rulesTab && <PackageRequirements key={pack.accountId + ':' + version} account={pack.accountId}
                  platform={accountsById.get(pack.accountId)?.platform || ''} rules={requirements} skills={fields.skills}
                  onChange={(rules, skills) => {
                    setRequirements(rules)
                    if (skills !== undefined) setFields({ ...fields, skills })
                  }} />}
                {tab === compareTab && <div className="pack-compare">
                  <h2 className="sm-section-title">比较所选版本与生效版</h2>
                  <p>{accountLabel(pack.accountId)} · 生效 v{pack.active} → {edited ? '本页草稿' : '所选 v'+version}</p>
                  {!edited && version === pack.active && <p>正在查看生效版。可从「历史版本」选择其他候选，或编辑内容后保存新版本。</p>}
                  {version !== pack.active && !edited && <p>启用后，本号后续任务将使用 v{version}。其他账号与已固定版本的任务保持原设置。</p>}
                  {edited && <p>对比包含未保存的修改。</p>}
                  {!edited && version === pack.active && activeProduct?.productId && activeProduct.catalogVersion &&
                  <ProductReferences account={pack.accountId} product={activeProduct.productId} revision={String(pack.revision)}/>}
                  {!edited && version > 0 && <PackageTrial key={pack.accountId + ':' + version} account={pack.accountId} version={version} />}
                  {styleChanged && <>
                    <h3>风格参考与正反例</h3>
                    <div className="pack-diff">
                      {[activeVersion?.styleReferences ?? [],references].map((items,index)=><div key={index}>
                        <small>{index===0 ? '生效 v'+pack.active : edited ? '当前编辑' : '所选 v'+version}</small>
                        {items.length===0 ? <p>无参考</p> : items.map((item,i)=>
                          <StylePreview key={JSON.stringify([item,i])} account={pack.accountId} reference={item}/>)}
                      </div>)}
                    </div>
                  </>}
                  <h3>交稿要求</h3>
                  {!edited && (selectedVersion.readiness?.ready ? <p>所选版本已满足启用条件</p> : <>
                    <p>启用前请补齐以下内容，再保存新候选。</p>
                    <button type="button" className="sm-btn" onClick={() => setTab(rulesTab)}>补齐所选版要求</button>
                    {(selectedVersion.readiness?.issues ?? ['尚未获得启用校验结果，请刷新账号包']).map(issue => <p key={issue}>{issue}</p>)}
                  </>)}
                  {activeRules === selectedRules
                    ? <div className="pack-same"><small>{version === pack.active ? '当前生效要求' : '与生效版一致'} · {requirements.length} 项</small><p>{activeRules}</p></div>
                    : <div className="pack-diff">
                      <p><small>生效 v{pack.active}</small>{activeRules}</p>
                      <p><small>{rulesChanged ? '当前编辑' : '所选 v' + version}</small>{selectedRules}</p>
                    </div>}
                  {keys.every(k => (fields[k] ?? '') === (activeVersion.fields[k] ?? '')) ? version !== pack.active && <p>文字字段一致</p> :
                    keys.filter(k => (fields[k] ?? '') !== (activeVersion.fields[k] ?? '')).map(k =>
                      <div key={k}>
                        <h3>{labels[k]}</h3>
                        <div className="pack-diff">
                          <p><small>生效 v{pack.active}</small>{k === 'product' ? productLabel(activeVersion.fields[k]) : activeVersion.fields[k] || '空'}</p>
                          <p><small>{edited ? '当前编辑' : '所选 v' + version}</small>{k === 'product' ? productLabel(fields[k]) : fields[k] || '空'}</p>
                        </div>
                      </div>)}
                </div>}
                {invalidRule >= 0 && tab !== rulesTab && <p role="alert">第 {invalidRule + 1} 条交稿要求需核对
                  <button type="button" className="sm-btn sm-btn--ghost" onClick={() => setTab(rulesTab)}>查看要求</button>
                </p>}
                {tab <= compareTab && (tab !== compareTab || edited || version !== pack.active) && <div className="sm-action-bar">
                  {edited && <button className="sm-btn sm-btn--ghost" onClick={() => {
                    if (window.confirm('放弃修改并还原到所选版本吗？')) show(pack, version)
                  }}>还原本版</button>}
                  {tab !== compareTab && <button className="sm-btn" onClick={() => setTab(compareTab)}>对比版本</button>}
                  {tab === compareTab && version !== pack.active && !edited &&
                  <button className="sm-btn sm-btn--primary" disabled={!selectedVersion.readiness?.ready} onClick={() => run(() => write('activate',{ version,revision:pack.revision,parent:version },'生效版本已更新'))}>
                    {version < pack.active ? '回退到所选版本' : '启用所选版本'}
                  </button>}
                  {(edited || tab !== compareTab) &&
                  <button className="sm-btn sm-btn--primary" disabled={!edited || invalidRule >= 0}
                    onClick={() => run(() => write('candidate',{ fields,styleReferences:references,revision:pack.revision,parent:version,
                      ...(rulesChanged ? { requirements } : {}) },'候选版本已保存'))}>
                    保存候选
                  </button>}
                </div>}
                <div className="pack-batch" hidden={tab !== batchTab}>
                  <h3>共享品牌事实</h3>
                  <p>只共享下方填写的事实。本号始终可以读取，其他账号需在目标中明确勾选。</p>
                  {pack.facts.map(f => <p key={f.id}>{f.text}</p>)}
                  <label>品牌事实 <input maxLength={4000} value={fact} onChange={e => setFact(e.target.value)}/></label>
                  <fieldset><legend>共享及批量操作目标（已选 {targets.length}）</legend>
                    <input type="search" aria-label="搜索共享及批量账号" value={accountSearch} placeholder="名称、定位或平台"
                      onChange={event=>setAccountSearch(event.target.value)}/>
                    {search && <button type="button" className="sm-btn"
                      disabled={!unselectedMatches.length || exceedsBatchLimit}
                      onClick={() => setTargets([...targets, ...unselectedMatches.map(account => account.accountId)])}>
                      选中匹配的 {unselectedMatches.length} 个账号
                    </button>}
                    {targets.length > 0 && <button type="button" className="sm-btn" onClick={() => setTargets([])}>清空目标</button>}
                    {search && exceedsBatchLimit && <p role="status">单批最多 {maxBatchTargets} 个账号，请缩小搜索范围。</p>}
                    {visibleTargets.map(a => <label key={a.accountId}><input type="checkbox" checked={selectedTargets.has(a.accountId)} disabled={!selectedTargets.has(a.accountId) && targets.length >= maxBatchTargets}
                      onChange={e => setTargets(list => e.target.checked ? [...list,a.accountId] : list.filter(id => id!==a.accountId))}/>
                    {accountLabel(a.accountId)}</label>)}
                  </fieldset>
                  <button className="sm-btn" disabled={!fact.trim()} onClick={() => run(() => write('share',{ targets,value:fact },'共享事实已保存'))}>保存并授权读取</button>
                  <h3>批量编辑</h3>
                  <p>选中两个及以上账号后，先锁定所选账号及版本，再分别生成候选。每个候选需在对应账号对比并启用。</p>
                  <label>修改字段 <select value={batchField} onChange={e => setBatchField(e.target.value as keyof Fields)}>{keys.filter(k=>k !== 'product' && !(k in modes) && (k !== 'goal' || pack.goalEditable)).map(k => <option key={k} value={k}>{labels[k]}</option>)}</select></label>{' '}
                  <label>批量新值 <input value={batchValue} maxLength={4000} onChange={e => setBatchValue(e.target.value)}/></label>{' '}
                  <button className="sm-btn" disabled={targets.length<2}
                    onClick={() => run(() => write('freeze',{ targets,field:batchField,value:batchValue },'已锁定各账号的当前版本'))}>
                    锁定账号与版本</button>
                  {batches.map(b => <div key={b.batch}>
                    <p>{labels[b.field]} → {b.value}</p>
                    {b.items.map(i => <p key={i.account}>{accountLabel(i.account)} · 最初 v{i.initial_parent} · 本次基于 v{i.parent} ·
                      {i.state==='saved' ? '已保存候选 v'+i.version : i.state==='conflict' ? '版本冲突' : '待执行'}{' '}
                      {i.state==='conflict' && <button className="sm-btn" disabled={!accountsById.has(i.account)}
                        onClick={() => run(() => write('rebase',{ batch:b.batch,target:i.account },'已更新冲突账号的版本'))}>
                        按最新版本重新锁定</button>}
                    </p>)}
                    <button className="sm-btn" disabled={!b.items.some(i => i.state==='pending')} onClick={() => run(() => write('apply',{ batch:b.batch },'已逐号处理批次'))}>执行待处理项</button>
                  </div>)}
                </div>
                <div hidden={tab !== contextTab}>{opened.includes(contextTab) && <NodeContext key={pack.accountId}
                  account={pack.accountId} />}</div>
              </section>
            </div>
          </>}
        </fieldset>}
  </section>
}
