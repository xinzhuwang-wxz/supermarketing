import { useFlowDraft } from '../lib/useFlowDraft'
import { scalarText } from '../lib/inputText'
import { sameDraftGraph,changeLabels,graphChanges,positionPatch,layoutBackup,recoverLayout } from '../lib/flowGraphDiff'
import FlowGraphChanges from './FlowGraphChanges'
import { GettingStarted, NodeIcon } from './SkillsFlowElements'
import { IconCheck, IconEdit, IconPlus, IconRefresh, IconLayers } from './icons'
import { focusInspector, locatorKey, type InspectorJump } from '../lib/skillsFlowViewport'
import { inputIssue } from '../lib/skillsFlowInputs'
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { stepNumber, caption, append, edit, emptyGraph, flowTarget, localSkillFields, skillIssue, template, titleOf,
  type Catalog, type Fields, type Flow, type Graph, type History, type Issue, type Reply } from '../lib/skillsFlow'
import { FlowDraftScope } from '../lib/skillsFlowDraftScope'
import { drafts, readWorkspace, removeDraft, workspaceKey, type WorkspaceCopy, type DraftOwner } from '../lib/skillsFlowDrafts'
import { useFlowService } from '../lib/skillsFlowClient'
import { FlowSchedule } from './FlowSchedule'
import SkillsFlowProfile from './SkillsFlowProfile'
import SkillsFlowCanvas, { NodePreview } from './SkillsFlowCanvas'
import SkillsFlowFeeds from './SkillsFlowFeeds'
import SkillsFlowDesk, { DeskCheck } from './SkillsFlowDesk'
import { useEditorialDesk } from '../lib/useEditorialDesk'
import { Inspector, NodeLibrary } from './SkillsFlowInspector'
import SkillsFlowHandoff from './SkillsFlowHandoff'
import SkillsFlowRuns from './SkillsFlowRuns'
import { Impact, InputFields } from './SkillsFlowData'
import { Sharing, Versions } from './SkillsFlowManage'

const modes = ['画布','运行','记录','接手已有稿件','栏目','公开来源','调度','版本与委托','数据共享'] as const
type Mode = typeof modes[number]
const reset = (graph = emptyGraph()):History => ({ past:[],graph,future:[] })
const leave = '当前流程有未提交的改动，离开后可在本标签页找回。继续吗？'
const receipts:Record<string,string> = {
  layout:'布局已保存，当前启用版本与委托不变', save:'草稿已保存', activate:'已启用新版本', rollback:'草稿及启用版本已回退', copy:'已打开副本',
  dataset:'数据集已建立。勾选后即可在画布引用。', revoke:'已撤权，请移除失效引用。', deleteDataset:'数据集已删除。',
  delegate:'已授权 Agent 运行本版。', withdraw:'已撤销委托。',
}

export default function SkillsFlowWorkspace({ label,initial,owner,platform }: {
  label:string
  platform?:string
  initial:Catalog
  owner:DraftOwner
}) {
  const bookmark='sm:flow-location:'+JSON.stringify([location.pathname,owner.accountId,owner.generation])
  const [start] = useState(() => {
    const { wanted,wantedRun } = flowTarget(window.location.hash)
    const last=[...drafts(owner,'workspace'),...drafts(owner,'article')]
      .filter(d=>!d.key.flowId || initial.flows.some(f=>f.id===d.key.flowId))
      .sort((a,b)=>b.updated-a.updated)[0]
    let recent:{
      flowId?:string
      runId?:string
      mode?:Mode
    }={}
    try {
      const value=JSON.parse(localStorage.getItem(bookmark)||'null')
      if(value && initial.flows.some(f=>f.id===value.flowId) && modes.includes(value.mode)) recent=value
    } catch { /* A saved flow is still accessible through the picker. */ }
    const target = wanted ?? last?.key.flowId ?? recent.flowId ?? initial.flows[0]?.id
    const flow = initial.flows.find(f=>f.id===target)
    const saved = readWorkspace(workspaceKey(owner,flow?.id,flow?.revision))
    const editRun=last?.key.kind==='article' && last.key.flowId===flow?.id ? last.key.runId : ''
    const remembered=!wanted && recent.flowId===target && !saved ? recent.mode : undefined
    const found=initial.runs.find(r=>r.flowId===target && r.id===recent.runId)
    const runId=wantedRun || editRun || saved?.runId || (remembered && found?.id) || ''
    const records=!!(wantedRun || editRun)
    const collect=flow?.draft.nodes.find(n=>n.kind==='editorial.collect')
    const resumable=remembered==='栏目' ? collect?.config?.method==='article' : remembered!=='公开来源' || !!collect
    return { flow,saved,runId,records,remembered:resumable ? remembered : undefined,missing:!!wanted && !flow }
  })
  const [flow,setFlow] = useState(start.flow)
  const [name,setName] = useState(start.saved?.name ?? start.flow?.name ?? '')
  const [state,setState] = useState(() => reset(start.saved?.graph || start.flow?.draft))
  const [trace,setTrace] = useState('')
  const [runId,setRunId] = useState(start.runId)
  const [mode,setMode] = useState<Mode>(start.records ? '记录' : start.saved?.mode ?? start.remembered ?? '画布')
  const [panel,setPanel] = useState('节点库')
  const [selection,setSelection] = useState('')
  const [issues,setIssues] = useState<Issue[]>([])
  const [inputs,setInputs] = useState<Fields>(start.saved?.inputs || {})
  const [notice,setNotice] = useState(start.missing ? '当前账号下找不到该流程。' : start.saved ? '已找回本标签页的画布和运行输入，尚未提交。' : '')
  const [removed,changed]=useState(0)
  const [formal,setFormal] = useState(false)
  const top = useRef<HTMLElement>(null)
  const side = useRef<HTMLElement>(null)
  const [jump,requestJump] = useState<InspectorJump>()
  const [feedback,announce] = useState('')
  const [collapsed,collapse] = useState(false)
  const [showMap,toggleMap] = useState(true)
  const { graph,past,future } = state
  const dirty = name !== (flow?.name || '') || !sameDraftGraph(graph, flow?.draft || emptyGraph())
  const { catalog,refresh,submit,sending,cancelling,error,setError,pending,recover } = useFlowService(initial,reply)
  const plugins = useMemo(() => Object.fromEntries(catalog.plugins.map(p => [p.kind,p])),[catalog.plugins])
  const busy = !!sending || !!pending
  const duplicateNames = useMemo(() => {
    const names = new Set<string>()
    const duplicates = new Set<string>()
    for (const item of catalog.flows) {
      if (names.has(item.name)) duplicates.add(item.name)
      names.add(item.name)
    }
    return duplicates
  },[catalog.flows])
  // Existing nodes and version snapshots keep their original platform, including omitted defaults.
  const creationPlugins = useMemo(() => {
    const node = plugins['manuscript.draft']
    if (!platform || !node) return plugins
    return { ...plugins, 'manuscript.draft': { ...node, defaults: { ...node.defaults, platform } } }
  }, [plugins, platform])
  const runs = catalog.runs.filter(r => r.flowId === flow?.id)
  const live = sending && runs.find(r => r.requestId === sending.requestId)
  const run = live || (runId ? runs.find(r => r.id === runId) : runs[0])
  useEffect(()=>{
    if (!flow) return
    try {
      localStorage.setItem(bookmark,JSON.stringify({ flowId:flow.id,mode,runId:run?.id }))
    } catch { /* Navigation is optional. Never persist run inputs here. */ }
  },[bookmark,flow,mode,run?.id])
  const active = flow?.versions.find(v => v.version === flow.activeVersion)
  const editing = mode === '画布'
  const delta = useMemo(()=>active&&graphChanges(active.graph,graph),[active,graph])
  const sameGraph = !!delta&&!delta.semantic
  const layout = useMemo(()=>{
    if(!flow||name!==flow.name||!dirty||!graphChanges(flow.draft,graph).positionsOnly)return
    const positions=positionPatch(flow.draft,graph)
    return Object.keys(positions).length?positions:undefined
  },[dirty,flow,name,graph])
  const marks=useMemo(()=>delta&&Object.fromEntries(delta.rows.map(row=>
    [row.node.id,row.type==='layout'&&row.reasons[0]==='节点位置'?'仅布局':changeLabels[row.type]])),[delta])
  const draftLink = layout ? '布局未保存' : dirty ? '未保存改动' : flow && !sameGraph ? '待启用草稿' : ''
  const selected = graph.nodes.find(n => n.id === selection)
  const latest = catalog.flows.find(f => f.id === flow?.id)
  const stale = !!latest && latest.revision !== flow?.revision
  const params = flow ? { flowId:flow.id,revision:flow.revision } : {}
  const inspected = formal && active ? active.graph : graph
  const textInputs=['title','body'].filter(field=>inspected.nodes.some(n=>
    n.kind==='copy.text' && !n.config?.[field] && (!n.mapping?.[field] || n.mapping[field]==='input.'+field)))
  const collectors=graph.nodes.filter(n=>n.kind==='editorial.collect')
  const longForm=inspected.nodes.some(n=>n.kind==='editorial.collect' && n.config?.method==='article')
  const deskOwner={ ...owner,flowId:flow?.id || '' }
  const desk=useEditorialDesk(deskOwner,longForm && (mode==='栏目' || mode==='运行'))
  const dailyHot = longForm && inspected.nodes.some(n=>n.kind==='editorial.collect' && n.config.method==='article' &&
    (!n.config.mode || n.config.mode==='full'))
  const dailyScope = dailyHot && active && !!desk.data?.columns?.enabled.length &&
    desk.data.flowRevision===flow?.revision && Object.values(active.nodes || {}).some(n=>
      n.kind==='editorial.collect' && n.config.method==='article' && n.config.mode==='full' &&
      n.frozen.generationProfile && n.frozen.snapshot===desk.data?.snapshot)
    ? { ...desk.data.owner,flowRevision:desk.data.flowRevision,grantRevision:desk.data.grantRevision,
        snapshot:desk.data.snapshot,version:active.version,subscriptions:desk.data.subscriptions || []} : undefined
  const unavailable = inspected.nodes.find(n => skillIssue(n,plugins))
  const config = {plugins,graph,catalog,generation:owner.generation,flowId:flow?.id,selected,change,select,busy,announce,
    issue:issues.find(i => i.nodeId === selected?.id)?.message }
  const localKey=useMemo(()=>workspaceKey(owner,flow?.id,flow?.revision),[owner,flow?.id,flow?.revision])
  const previous=useMemo(()=>drafts(owner,'workspace').find(d=>d.key.flowId===flow?.id && d.key.revision !== flow?.revision && d.updated!==removed),
    [owner,flow,removed])
  const recovery=useMemo(()=>recoverLayout(graph,previous?.data.layout),[graph,previous])
  const copy=useMemo<WorkspaceCopy|undefined>(()=> {
    if (!dirty && !Object.keys(inputs).length) return
    return { name,graph,inputs,layout:flow&&layout?layoutBackup(flow.draft,layout):undefined,
      mode:mode==='运行'||mode==='记录' ? mode : '画布',runId }
  },[name,graph,inputs,dirty,mode,runId,flow,layout])
  const memoryOnly=useFlowDraft(localKey,copy)

  useEffect(() => {
    if (!dirty && !pending && !memoryOnly) return
    function guard(event:Event) {
      if (event.type === 'beforeunload') { event.preventDefault(); (event as BeforeUnloadEvent).returnValue = true }
      else if (!window.confirm(pending ? '有结果待核对，确定离开？' : leave)) event.preventDefault()
    }
    window.addEventListener('beforeunload',guard)
    window.addEventListener('sm:before-page-change',guard)
    return () => {
      window.removeEventListener('beforeunload',guard)
      window.removeEventListener('sm:before-page-change',guard)
    }
  },[dirty,pending,memoryOnly])

  // The mobile pages share a single scroll container. A long record must not
  // reopen the canvas halfway down the inspector.
  useLayoutEffect(() => {
    if (mode !== '画布') requestJump(undefined)
    top.current?.closest('.sf')?.scrollTo(0,0)
  },[mode,flow?.id,runId])
  useLayoutEffect(() => {
    if (side.current && jump) focusInspector(side.current,jump.focus)
  },[jump])

  function select(id:string,focus = false) {
    if (id) collapse(false)
    setSelection(id)
    setPanel(id ? '节点设置' : '节点库')
    announce('')
    if (focus) requestJump({ id,focus:id ? 'settings' : 'library' })
    else side.current?.querySelector('.sf-inspector-body')?.scrollTo(0,0)
  }
  function locate(id:string, focus:'picker'|'issue') {
    select(id)
    collapse(false)
    if (focus === 'issue') toggleMap(true)
    requestJump({ id,focus:id ? focus : focus === 'issue' ? 'library' : 'picker' })
  }
  function library() {
    collapse(false)
    setPanel('节点库')
    announce('')
    requestJump({ id:selection,focus:'library' })
  }
  function load(next?:Flow) {
    requestJump(undefined)
    collapse(false)
    toggleMap(true)
    const saved=readWorkspace(workspaceKey(owner,next?.id,next?.revision))
    setFlow(next)
    setName(saved?.name ?? next?.name ?? '')
    setState(reset(saved?.graph || next?.draft))
    setTrace('')
    setIssues([])
    setRunId(saved?.runId || '')
    setMode(saved?.mode || '画布')
    select('')
    setInputs(saved?.inputs || {})
    setNotice(saved ? '已找回本标签页暂存，尚未提交。' : '')
    setFormal(false)
    setError('')
  }
  function switchTo(next?:Flow) {
    if (!dirty || window.confirm('当前修改尚未提交。切换后仍可在本标签页找回，继续吗？')) load(next)
  }
  function open(id:string,nodeId='') {
    setTrace(nodeId)
    setMode('记录')
    setRunId(id)
  }
  function reply(action:string,data:Reply) {
    if (data.flow) {
      if (action==='save' || action==='activate' || action==='layout') {
        removeDraft(localKey)
        setFormal(false)
      }
      if (action === 'copy' || action === 'rollback') load(data.flow)
      else {
        setFlow(data.flow)
        setName(data.flow.name)
        setState(current => ({ ...current,graph:data.flow!.draft }))
      }
    }
    if (data.run) {
      const result=data.run
      for (const step of result.steps) {
        if (step.status!=='superseded') continue
        for (const d of drafts(owner,'article')) {
          if (d.key.flowId===result.flowId && d.key.runId===result.id && d.key.waitId===step.waitId) removeDraft(d.key)
        }
      }
      open(result.id)
    }
    if (data.issues) {
      setIssues(data.issues)
      const first = data.issues[0]
      if (first) {setMode('画布');locate(first.nodeId,'issue')}
    }
    setNotice(action === 'validate' && !data.issues?.length ? '校验通过' : receipts[action] || '')
  }
  function change(next:Graph | 'undo' | 'redo') {
    if (busy) return
    setState(current => edit(current,next))
    announce('')
    setNotice('')
    setError('')
    setIssues([])
  }
  function repair(next:Fields) {
    if (busy || (Object.keys(inputs).length && !window.confirm('用这篇的材料和稿件替换运行页当前输入？不会提交请求。'))) return
    setInputs(next)
    setFormal(false)
    setMode('运行')
    setNotice('已带回退稿和原始材料。修改后先试跑，正式运行会重新送审。')
  }
  function launch() {
    if (!flow) return
    if (formal && !window.confirm((!sameGraph?'已保存的草稿尚未启用，本次不会使用这些修改。':'')+'在「'+label+'」正式运行「'+flow.name+'」v'+flow.activeVersion+'？将执行上方列出的写入。')) return
    setNotice('')
    void submit(formal ? 'run' : 'trial',{ ...params,inputs })
  }
  const sections = modes.filter(tab =>
    (tab !== '栏目' || longForm || mode === tab) && (tab !== '公开来源' || collectors.length || mode === tab))
  function navigate(tab:Mode) {
    if(tab!==mode)setNotice('')
    setMode(tab)
    if (tab === '记录') {
      setTrace('')
      // A linked or selected run stays selected when returning from another section.
      if (mode === '记录') setRunId('')
      void refresh()
    }
  }
  function activate() {
    if (!flow) return
    const prompt = sameGraph && active
      ? '执行逻辑与 v'+active.version+' 相同，保存布局无需重新启用。仍要重新固定当前技能、配置和子流程，创建并启用 v'+(flow.versions.length+1)+' 吗？'
      : '启用「'+name+'」的新版本？'+(delta?'变更影响 '+delta.affected.length+' 个步骤。':'')
    const inFlight=runs.filter(r=>!r.trial&&['waiting','running'].includes(r.status)).length
    if (window.confirm(prompt+(inFlight?'已有 '+inFlight+' 个进行中的任务仍按原版本执行。':'')+'原有 Agent 委托将失效，不会自动开始运行。')) void submit('activate',params)
  }
  const issueBar = issues.length > 0 && <div role="alert" className="sf-row">
    {issues.map((issue,i) => <button key={i} className="btn btn-sm btn-danger" onClick={() => {setMode('画布');locate(issue.nodeId,'issue')}}>
      {issue.nodeId && stepNumber(graph,issue.nodeId)} {issue.message}{issue.nodeId && ' · 定位'}</button>)}
  </div>
  return <div className="sf-shell" onKeyDown={(e) => {
    if (mode !== '画布' || !(e.metaKey || e.ctrlKey) || e.key.toLowerCase() !== 'z' ||
      (e.target as HTMLElement).closest('input,textarea,select')) return
    e.preventDefault()
    change(e.shiftKey ? 'redo' : 'undo')
  }}>
    <header ref={top} className={'sf-head'+(editing ? ' sf-edit-head' : ' sf-work-head')}>
      <div className="sf-row sf-breadcrumb">
        <span className="sf-breadcrumb-label"><IconLayers size={16}/>工作流</span>
        <select className="sf-flow-switch" aria-label="打开工作流" value={flow?.id || ''} title={flow?.name || '新建流程'}
          disabled={busy} onChange={e => switchTo(catalog.flows.find(f => f.id === e.target.value))}>
          <option value="">新建流程</option>
          {catalog.flows.map((f,i) => <option key={f.id} value={f.id}>
            {f.name}{duplicateNames.has(f.name) ? ' · 第 '+(i+1)+' 项' : ''}</option>)}
        </select>
        {editing && <button className="btn btn-sm btn-ghost" disabled={busy} onClick={() => switchTo()}><IconPlus size={15}/>新建</button>}
        <span className="sf-spacer"/>
        <span className="sf-owner">{label}</span>
        <select className="sf-section-switch" aria-label="工作流操作" value={mode} onChange={e => navigate(e.target.value as Mode)}>
          <optgroup label="工作流">{sections.slice(0,3).map(tab => <option key={tab}>{tab}</option>)}</optgroup>
          <optgroup label="配置与管理">{sections.slice(3).map(tab => <option key={tab}>{tab}</option>)}</optgroup>
        </select>
        <button className="btn btn-sm btn-ghost sf-refresh" aria-label="刷新状态" title="刷新状态" onClick={() => void refresh()}><IconRefresh size={15}/></button>
      </div>
      {editing && <div className="sf-titlebar">
        <div className="sf-row sf-heading">
          <label className="sf-name"><input aria-label="流程名称" placeholder="输入流程名称" maxLength={120} value={name} disabled={busy}
            onChange={(e) => {setName(e.target.value);setNotice('')}} /><IconEdit size={15}/></label>
          <span className="sf-status" data-state={dirty ? 'waiting' : active ? 'completed' : 'draft'}>
            {layout?'布局未保存':dirty ? '未保存' : flow ? '已保存' : '草稿'}{active ? ' · v'+active.version+' 已启用' : ' · 未启用'}
          </span>
        </div>
        <div className="sf-actions">
          <button className="btn btn-sm btn-ghost" disabled={busy} onClick={() => void submit('validate',{ graph,flowId:flow?.id })}><IconCheck size={15}/>校验</button>
          <button className={'btn btn-sm'+(dirty || !flow?' btn-primary':'')} disabled={busy || !name.trim() || !dirty || stale}
            onClick={() => void (layout?submit('layout',{ ...params,positions:layout }):submit('save',{ ...params,name,graph }))}>
            {layout?'保存布局':'保存草稿'}</button>
          <button className={'sm-btn btn btn-sm'+(!dirty && flow?' btn-primary':'')} disabled={busy}
            onClick={() => {navigate('运行');setFormal(false)}}>试运行</button>
          <button className="btn btn-sm"
            disabled={busy || !flow || dirty || stale || graph.nodes.some(n => !!skillIssue(n,plugins))}
            title={sameGraph ? '重新固定当前配置并创建新版本，原有 Agent 委托将失效' : undefined}
            onClick={activate}>{sameGraph ? '新建版本' : active ? '启用新版' : '启用'}</button>
        </div>
      </div>}
      <nav className="sf-row sf-navigation" aria-label="工作流操作">
        {sections.map(tab => <button className="sf-tab" key={tab} aria-pressed={mode === tab} onClick={() => navigate(tab)}>
          {tab}{tab === '记录' && !!runs.length && <span className="sf-count">{runs.length}</span>}
        </button>)}
      </nav>
      {!editing && draftLink && <div className="sf-draft-link">
        <span>{draftLink}{active && ' · 当前启用 v'+active.version}</span>
        <button className="sm-btn sm-btn--ghost" onClick={() => navigate('画布')}>回画布查看</button>
      </div>}
      {stale && <div className="sf-row" role="alert">流程已在别处更新。请核对后重新载入。
        <button className="btn btn-sm" disabled={busy} onClick={() => switchTo(latest)}>载入最新版</button>
      </div>}
      {memoryOnly && <p role="status">含敏感内容或浏览器存储不可用。暂存只在此标签页内存中，刷新后会丢失。</p>}
      {previous && <details className="sf-older-draft">
        <summary>本标签页还有早前版本的修改 · 对照暂存</summary>
        <p>服务器修订 {flow?.revision} · {flow?.name} · {flow?.draft.nodes.length} 个节点</p>
        <p>暂存基于修订 {previous.key.revision} · {previous.data.name} · {previous.data.graph.nodes.length} 个节点</p>
        {flow&&<FlowGraphChanges graph={previous.data.graph} delta={graphChanges(flow.draft,previous.data.graph)}
          label="早前暂存与当前草稿" plugins={plugins}/>}
        {recovery.conflicts>0&&<p>{recovery.conflicts} 个节点在新版已移动、移除或更换能力，保留新版位置。</p>}
        {recovery.changed>0&&<button type="button" className="sm-btn" disabled={busy||stale||dirty} onClick={()=>{
          change(recovery.graph);setMode('画布');setFormal(false)
          setNotice('已找回未冲突的位置，保留当前节点配置。核对后可保存布局。')
        }}>仅找回 {recovery.changed} 个节点位置</button>}
        <p>运行输入 · {Object.keys(previous.data.inputs).map(caption).join('、') || '无'}</p>
        <button type="button" className="btn btn-sm" disabled={busy} onClick={()=>{
          if (readWorkspace(workspaceKey(owner))) {setError('请先处理未命名的新流程暂存。');return}
          if (!window.confirm('以早前暂存创建未提交的独立草稿？当前服务器版本将保留。')) return
          load()
          setName(previous.data.name.slice(0,115)+' 副本')
          setState(reset(previous.data.graph))
          setInputs(previous.data.inputs)
          setNotice('早前暂存已在新草稿中打开，请检查后另存。')
        }}>作为新草稿打开</button>
        <button type="button" className="btn btn-sm btn-ghost" disabled={busy} onClick={()=>{
          if(window.confirm('仅移除此条暂存？')) {removeDraft(previous.key);changed(previous.updated)}
        }}>移除此条暂存</button>
      </details>}
      {error && <p role="alert">{error}</p>}
      {pending && <button className="btn btn-sm" disabled={!!sending} onClick={recover}>查看本次操作结果</button>}
      {issueBar}
      <div role="status">{sending ? '正在处理，请稍候…' : !error && notice}</div>
    </header>
    {mode === '画布' && <div className={'sf-grid sf-editor'+(collapsed ? ' sf-collapsed' : '')+(!showMap ? ' sf-map-hidden' : '')}>
      <div className="sf-mobile-tools">
        <button className="btn btn-sm btn-ghost" onClick={() => {
          collapse(false)
          toggleMap(!showMap)
        }}>{showMap ? '收起画布' : '展开画布'}</button>
        <button className="btn btn-sm" onClick={library}><IconPlus size={15}/>添加节点</button>
      </div>
      <SkillsFlowCanvas key={flow?.id} marks={marks} viewKey={JSON.stringify([owner.accountId,owner.generation,flow?.id||''])} graph={graph} plugins={plugins} issues={issues} selection={selection} change={busy ? undefined : change} select={select}
        jump={jump} report={(message) => {setError(message);setNotice('')}}>
        {(!!graph.nodes.length || !!future.length) && <div className="sf-tools sf-row">
          <button className="btn btn-sm" title="撤销上一步" disabled={!past.length || busy} onClick={() => change('undo')}>撤销</button>
          <button className="btn btn-sm" title="重做上一步" disabled={!future.length || busy} onClick={() => change('redo')}>重做</button>
          {!!graph.nodes.length && <select aria-label="定位节点" value={selected?.id ?? ''}
            onKeyDown={(event) => {
              if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey || event.nativeEvent.isComposing) return
              const id = locatorKey(graph.nodes,event.currentTarget.value,event.key)
              if (!id) return
              event.preventDefault()
              event.stopPropagation()
              locate(id,'picker')
            }}
            onChange={e => locate(e.currentTarget.value,'picker')}>
            <option value="">定位节点 · {graph.nodes.length}</option>
            {graph.nodes.map(n => <option value={n.id} key={n.id}>{stepNumber(graph,n.id)} · {titleOf(n,plugins)}</option>)}
          </select>}
          {!!graph.nodes.length && <button type="button" className="btn btn-sm" aria-label="进入节点设置"
            disabled={!selected} onClick={() => selected && select(selected.id,true)}>设置</button>}
        </div>}
        {collapsed && <button className="btn sf-reopen" onClick={() => collapse(false)}>展开属性栏</button>}
        {!graph.nodes.length && <GettingStarted account={owner.accountId} plugins={plugins} busy={busy} start={(kind) => {
          const next = kind ? template(creationPlugins,kind) : append(graph,plugins.trigger)
          change(next)
          if (!name && kind) setName(kind)
          select(next.nodes[kind ? 1 : 0].id)
          announce(kind ? '已载入'+kind+'模板，共 '+next.nodes.length+' 个节点。' : '已添加开始节点。')
        }}/>}
      </SkillsFlowCanvas>
      <aside className="sf-side sf-inspector sm-inspector" ref={side} tabIndex={-1} aria-label="画布设置">
        <div className="sf-inspector-head sm-inspector-head">
          <NodeIcon kind={selected?.kind || 'subflow'}/>
          <div className="sf-spacer">
            <h3 data-sf-heading tabIndex={-1} aria-label={selected ? stepNumber(graph,selected.id)+' '+titleOf(selected,plugins) : '流程设置'}>
              {selected ? titleOf(selected,plugins) : '流程设置'}
            </h3>
            <span className="sf-node-id">{selected ? stepNumber(graph,selected.id)+' / '+graph.nodes.length :
              graph.nodes.length+' 个节点 · '+graph.edges.length+' 条连线'}</span>
          </div>
          <button className="btn btn-sm btn-ghost sf-collapse" onClick={() => collapse(true)}>收起</button>
        </div>
        <div className="sf-row sf-segment">{['节点库','节点设置','执行预算'].map(item =>
          <button key={item} className="sf-tab" aria-pressed={panel === item} onClick={() => {
            announce('')
            setPanel(item)
            side.current?.querySelector('.sf-inspector-body')?.scrollTo(0,0)
          }}>{item}</button>)}</div>
        <div className="sf-inspector-body sm-inspector-body">
          <div role="status" className="sf-editor-feedback">{feedback}</div>
          {active&&delta&&<FlowGraphChanges graph={graph} delta={delta} plugins={plugins} label={'对比启用版 v'+active.version}
            locate={(id)=>{toggleMap(true);locate(id,'picker')}}/>}
          {panel === '节点设置' && selected && <NodePreview key={`preview-${selected.id}`}
            block={selected} plugins={plugins} mark={marks?.[selected.id]} />}
          {graph.nodes.length>0 && panel!=='执行预算' && <details className="sf-guide">
            <summary>如何移动和连接节点</summary>
            <p>拖动卡片自由布置。从右侧圆点拖到下一步左侧圆点即可连线。</p>
            <p>也可在「节点设置」展开「节点连线」选目标或断开，用方向按钮微调位置。改动后记得保存。</p>
          </details>}
          {panel === '节点库' && <NodeLibrary {...config} plugins={creationPlugins} />}
          {panel === '节点设置' && (selected ? <Inspector {...config} key={selected.id} selected={selected} /> : <p>请从画布或「定位节点」选择一个节点。</p>)}
          {panel === '执行预算' && <>
            <label>最多执行步数<input type="number" min={1} max={1024} value={graph.maxSteps ?? 256} onChange={e => change({ ...graph,maxSteps:Number(e.target.value) })}/></label>
            <label>超时秒数<input type="number" min={1} max={1800} value={graph.timeoutSeconds ?? 60} onChange={e => change({ ...graph,timeoutSeconds:Number(e.target.value) })}/></label>
            <Impact graph={graph} plugins={plugins} />
          </>}
        </div>
        {selected && <div className="sf-inspector-foot sm-action-bar">
          {runs.some(item => item.snapshot.graph.nodes.some(n => n.id === selected.id && n.kind === selected.kind)) &&
            <button className="btn btn-ghost" onClick={() => {
              const recent=runs.find(item => item.snapshot.graph.nodes.some(n => n.id === selected.id && n.kind === selected.kind))
              if (recent) open(recent.id,selected.id)
            }}>最近执行详情</button>}
          {panel !== '节点库' && <button className="btn" onClick={library}><IconPlus size={15}/>添加下一步</button>}
        </div>}
      </aside>
    </div>}
    {mode === '接手已有稿件' && <SkillsFlowHandoff owner={owner} />}
    {mode === '公开来源' && <SkillsFlowFeeds key={JSON.stringify([flow?.id,flow?.revision])} owner={owner} flowId={flow?.id || ''} revision={flow?.revision || 0}
      nodes={collectors} inputs={inputs} busy={busy || stale}
      configure={(id,feed)=>{
        change({ ...graph,nodes:graph.nodes.map(n=>n.id===id ? { ...n,config:{ ...n.config,feed } } : n) })
        setNotice('已更新采集节点草稿，请保存并启用新版本。')
      }}
      bringStories={(data,count)=>{
        setInputs(data)
        setFormal(false)
        setMode('运行')
        setNotice('已带回 '+count+' 条候选。原文不足的线索请另补来源，试跑不联网。')
      }}/>}
    {mode === '栏目' && <SkillsFlowDesk configure={()=>{
      const node=collectors.find(n=>n.config.method==='article')
      navigate('画布')
      if(node)select(node.id,true)
    }} key={flow?.id} state={desk} location={deskOwner}
    prepare={()=>{setFormal(false);setMode('运行')}}
    follow={(topic)=>{
      const rows=Array.isArray(inputs.stories)?inputs.stories:[]
      setInputs({ ...inputs,stories:[...rows,{ topic:topic.title,follow:topic.id,sources:[{}] }] })
      setFormal(false)
      setMode('运行')
      setNotice('已添加后续选题。补充新材料后，点“追后续”查看变化。')
    }}/>}
    {mode === '运行' && <div className="sf-columns sf-prepare">
      <section className="sf-side">
        <h3>本次运行输入</h3>
        {!inspected.nodes.some(n => n.kind === 'editorial.collect') &&
          <p>{textInputs.length ? '填写本次文案。固定在节点里的内容会直接沿用。' : '本轮沿用节点设置。如需补充输入，可展开下方选项。'}</p>}
        {longForm && desk.data && <DeskCheck key={flow?.id} location={deskOwner} inputs={inputs} issue={inputIssue(inputs)}/>}
        <InputFields key={JSON.stringify(localKey)} dailyHotKey={dailyHot ? JSON.stringify(localKey) : undefined} dailyScope={dailyScope} topics={desk.data?.topics} data={inputs} setData={setInputs} editorial={inspected.nodes.some(n => n.kind === 'editorial.collect')}
          skillFields={[...new Set([...textInputs,...localSkillFields(inspected, plugins)])]}/>
      </section>
      <section className="sf-side">
        <div className="sf-row sf-segment">
          <button className="sf-tab" aria-pressed={!formal} onClick={() => setFormal(false)}>试运行草稿</button>
          <button className="sf-tab" aria-pressed={formal} disabled={!active} onClick={() => setFormal(true)}>正式运行{active && ' v'+active.version}</button>
        </div>
        <h3>{formal ? '运行前确认' : '预览影响'}</h3>
        <div className="sf-context"><span>{label}</span><span>{formal ? 'v'+active?.version : '草稿'} · {inspected.nodes.length} 个节点</span></div>
        <p>{formal ? '按启用版本执行。请核对账号和以下影响。' : '只模拟外部动作，不写入稿库。试跑后在「记录」查看结果和每一步。'}</p>
        {inspected.nodes.filter(n => n.kind === 'editorial.collect' && n.config?.method && owner.accountId).map(n =>
          <SkillsFlowProfile key={JSON.stringify([owner.accountId, n.id, n.config.profileId || n.config.method, formal, active?.version])}
            accountId={owner.accountId} method={scalarText(n.config.profileId) || scalarText(n.config.method)} formal={formal}
            frozen={active?.nodes?.[n.id]?.frozen.generationProfile} />)}
        <Impact graph={inspected} plugins={plugins} snapshot={formal ? active : undefined} />
        {active&&delta&&<FlowGraphChanges graph={graph} delta={delta} plugins={plugins}
          label={formal?'本次不采用的草稿差异':'对比启用版 v'+active.version}/>}
        {(!flow || dirty) && <p>{layout?'请先保存布局。':'请先保存草稿。'}</p>}
        {!active && <p>启用后可正式运行。</p>}
        {unavailable && <p role="alert">{stepNumber(inspected,unavailable.id)} · {skillIssue(unavailable,plugins)}</p>}
        {(!flow || dirty) && <button className="sm-btn" onClick={()=>navigate('画布')}>回画布保存</button>}
        <button className="btn btn-sm btn-primary" disabled={busy || !flow || dirty || stale || !!unavailable || !!inputIssue(inputs)} onClick={launch}>{formal ? '开始正式运行' : '开始试运行'}</button>
        {live && <button className="btn btn-sm" onClick={() => open(live.id)}>查看进度</button>}
      </section>
    </div>}
    {mode === '记录' && (flow && run ? <FlowDraftScope.Provider value={owner}><SkillsFlowRuns draftPending={dirty || stale} key={run.id} trace={trace} flow={latest||flow} {...{ run,runs,plugins,open,busy,cancelling,submit,repair }} /></FlowDraftScope.Provider> :
      <div className="sf-empty">
        <h3>{runId ? '当前流程中找不到该运行' : '还没有运行记录'}</h3>
        <p>{runId?'请核对当前账号与流程，或重新读取记录。':'保存草稿后即可试运行，在这里查看结果和每一步。'}</p>
        {runId?<button className="sm-btn" onClick={()=>navigate('记录')}>重新读取记录</button>:
          <button className="sm-btn" onClick={()=>navigate(flow&&!dirty?'运行':'画布')}>{flow&&!dirty?'准备试运行':'回到画布'}</button>}
      </div>)}
    {mode === '版本与委托' && (flow ? <Versions flow={latest || flow} plugins={plugins} submit={submit} busy={busy || stale} dirty={dirty}
      owner={owner} runs={runs} open={open} inspect={() => navigate('画布')}
      stage={(snapshot)=>{
        change(snapshot.graph)
        setMode('画布');select('');setFormal(false)
        setNotice('已载入 v'+snapshot.version+' 作为未提交草稿。原启用版与在途任务不变，可撤销。')
      }}/> :
      <p className="sf-empty">请先保存流程。</p>)}
    {mode === '调度' && (flow && active && !stale ?
      <FlowSchedule accountId={catalog.accountId} workflowId={flow.id} version={active.version}
        onOpenRun={(id) => {open(id); void refresh()}} /> : <div className="sf-empty">
        <h3>先启用一个版本</h3>
        <p>调度只使用启用版。保存草稿、试运行并确认无误后，在画布启用。</p>
        <button className="sm-btn" onClick={()=>navigate('画布')}>回到画布</button>
      </div>)}
    {mode === '数据共享' && <Sharing key={catalog.datasets.length} {...{ catalog,flow,graph,change,submit,busy }}/>}
  </div>
}
