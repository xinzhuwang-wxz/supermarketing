import EditorialRound from './EditorialRound'
import { scalarText } from '../lib/inputText'
import { graphChanges } from '../lib/flowGraphDiff'
import FlowGraphChanges from './FlowGraphChanges'
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { stepNumber,caption, ports, titleOf,
  type Fields, type Flow, type Plugins, type Run, type Snapshot, type Step, type Submit } from '../lib/skillsFlow'
import { request } from '../lib/api'
import { classification, methodFor, methodTitle, objectTypes, previousTrial, sameMethodScope,
  stepLabels, traceAddress, type MethodTrace } from '../lib/improvementLabRuns'
import RequirementsCheck from './RequirementsCheck'
import type { GenerationResult } from '../lib/generationContract'
import SkillsFlowCanvas from './SkillsFlowCanvas'
import SkillsFlowReturns from './SkillsFlowReturns'
import SkillsFlowEditor from './SkillsFlowEditor'
import { Impact, RunResult, Values } from './SkillsFlowData'

function TrialPictures({ run,runs }:{ run:Run;runs:Run[] }){
  const source=runs.find(item=>item.id===run.rehearsal?.runId)
  const steps=run.steps.filter((step)=>{
    const pin=run.snapshot.nodes?.[step.nodeId]
    return step.status==='completed'&&step.flowId===run.flowId&&pin?.kind==='skill'&&
      ['meme-generator','image-enhance'].includes(String(pin.config.skillId))&&typeof step.output?.previewDigest==='string'
  })
  if(!steps.length)return null
  return <div className="sf-item">
    {steps.map((step)=>{
      const before=source?.steps.find(old=>old.path===step.path&&old.status==='completed'&&old.output?.previewDigest)
      const picture=(trial:Run,item:Step,title:string)=>{
        const url='/api/skills-flow/trial-image?'+new URLSearchParams({
          accountId:trial.accountId,runId:trial.id,actionId:item.actionId,
        })
        return <figure className="sf-result-image" key={item.actionId}>
          <a href={url} target="_blank" rel="noreferrer">
            <img loading="lazy" src={url} alt={title+' · 如无法显示，请核对原图和授权'}/>
          </a>
          <figcaption>{title} · {stepNumber(trial.snapshot.graph,item.nodeId)} · 原图 v{String(item.inputs.assetVersion)}</figcaption>
        </figure>
      }
      return <div className="sf-result-gallery" key={step.actionId}>
        {source&&before&&picture(source,before,'原版试运行')}
        {picture(run,step,'本轮试运行')}
      </div>
    })}
  </div>
}

function MethodRecord({ run,snapshot }: { run:Run; snapshot:Snapshot }) {
  const method = methodFor(run,snapshot)
  const [trace,setTrace] = useState<MethodTrace | null>()
  const address = method.kind === 'unknown' ? '' : traceAddress(method.scope)
  useEffect(() => {
    if (!address) return
    const controller = new AbortController()
    const { signal } = controller
    request<MethodTrace>(address,{ signal }).then((result) => {
      if (!signal.aborted) setTrace(result)
    }).catch(() => { if (!signal.aborted) setTrace(null) })
    return () => controller.abort()
  },[address])
  if (method.kind === 'unknown') return <p>缺少可核对的方法记录。</p>
  const { scope } = method
  const child = snapshot !== run.snapshot
  const policy = method.kind === 'trial' ? method.policy : undefined
  const object = policy?.objectVersion
  const history = trace && sameMethodScope(scope,trace) ? trace.timeline : undefined
  const restored = !child && !policy && history ? previousTrial(history,run.createdAt) : undefined
  const linked = policy ? history?.find(e => e.id === policy.id && e.digest === policy.digest) : restored
  const change = restored?.action === 'pause' ? '暂停后' : restored ? '回退后' : ''
  return <div>
    <div className="sf-row">
      <h4>{child ? '子流程 v' + scope.version : '本次方法'} · {change}{methodTitle(method)}</h4>
      {linked && <a href={'#/improvements/' + scope.flowId + '/' + scope.version + '/' + linked.id}>
        {restored ? '查看此前试验' : '查看关联试验'}
      </a>}
    </div>
    {policy && <p>{object ? (objectTypes[object.type] ?? '试用方法') : '未记录方法版本'} · {classification(policy.classification)}
      {policy.key === 'editorial' && object?.steps.map(key => ' · ' + stepLabels[key]).join('')}
    </p>}
    {trace !== undefined && (!history || (policy && !linked)) && <p>未能核对本次试验记录，请检查原账号与绑定。</p>}
  </div>
}

function OutputMethod({ run,snapshot }:{ run:Run; snapshot:Snapshot }) {
  const method=methodFor(run,snapshot)
  const trial=method.kind==='trial'?method.policy:undefined
  return <details style={{ overflowWrap:'anywhere' }}>
    <summary>{snapshot===run.snapshot?'成稿方法':'子流程方法'} · {methodTitle(method)}</summary>
    <p>流程 v{snapshot.version} · {new Date(run.createdAt*1000).toLocaleString('zh-CN')}</p>
    <details><summary>方法与操作标识</summary>
      <p>原运行 {run.id}</p>
      {trial&&<>
        <p>策略编号 {trial.id} · {trial.key}</p>
        <p>策略摘要 {trial.digest}</p>
        {trial.objectVersion&&<p>方法版本 v{trial.objectVersion.revision} · {trial.objectVersion.digest}</p>}
      </>}
      <p>版本标识 {snapshot.digest}</p></details>
  </details>
}

function hasEditorialStep(snapshot:Snapshot) {
  return Object.values(snapshot.nodes ?? {}).some(pin => pin.kind === 'copy.text' || pin.kind === 'editorial.write')
}

function runChoice(run:Run) {
  const time = new Date(run.createdAt*1000).toLocaleString('zh-CN',{
    month:'numeric', day:'numeric', hour:'2-digit', minute:'2-digit', second:'2-digit', hour12:false,
  })
  const method = methodFor(run)
  const label = run.trial ? '试运行' : 'v'+run.version
  const applied = method.kind === 'trial' ? stepLabels[method.policy.key] : methodTitle(method)
  return [time,label,run.accountId && !run.trial && hasEditorialStep(run.snapshot) ? applied : caption(run.source),
    caption(run.status)].join(' · ')
}

function methodSnapshots(run:Run) {
  if (run.trial || !run.accountId) return []
  const included = new Map<string,Snapshot>()
  function collect(snapshot:Snapshot) {
    if (included.has(snapshot.digest)) return
    const pins = Object.values(snapshot.nodes ?? {})
    if (hasEditorialStep(snapshot)) included.set(snapshot.digest,snapshot)
    for (const pin of pins) if (pin.subflow) collect(pin.subflow)
  }
  collect(run.snapshot)
  return [...included.values()]
}

function ReviewMaterial({ data, completed=false }: { data:Fields; completed?:boolean }) {
  const packet = data.editorial as Fields | undefined
  const rows:Fields[] = Array.isArray(packet?.approved) ? packet.approved : []
  if (!rows.length) return <Values data={data}/>
  return <>
    {rows.map((row,i) => {
      const draft = row?.draft as Fields | undefined
      const story = row?.story as Fields | undefined
      const sources:Fields[] = Array.isArray(story?.sources) ? story.sources : []
      return <article key={i} className="sf-story">
        <h4>{scalarText(draft?.title) || '第 '+(i+1)+' 篇'}</h4>
        {Array.isArray(draft?.paragraphs) && draft.paragraphs.map((p,j) => <p key={j}>{scalarText(p)}</p>)}
        {row?.generationReport ? <RequirementsCheck {...(row as GenerationResult)}/> : null}
        <details><summary>核对来源 · {sources.length}</summary>
          {sources.map((source,j) => <Values key={j} data={source}/>)}
        </details>
      </article>
    })}
    {!completed && <details><summary>查看全部输入</summary><Values data={data}/></details>}
  </>
}

function stepView(run:Run, step:Step) {
  let snapshot = run.snapshot
  for (const segment of step.path.split('/').slice(0,-1)) {
    const child: Snapshot | undefined = snapshot.nodes?.[segment]?.subflow
    if (child) snapshot = child
  }
  return snapshot
}
function Evidence({ label,children }:{ label:string;children:ReactNode }){
  const [shown,setShown]=useState(false)
  return <details onToggle={(e)=>{if(e.target===e.currentTarget)setShown(e.currentTarget.open)}}>
    <summary>{label}</summary>{shown&&children}
  </details>
}

function StepDetails({ run,step,plugins }: { run:Run; step:Step; plugins:Plugins }) {
  const graph = stepView(run,step)
  const node = graph.graph.nodes.find(n => n.id === step.nodeId)
  const pin = graph.nodes?.[step.nodeId]
  return <details className="sf-step" open={step.status === 'failed' || step.status === 'waiting'}>
    <summary><span className="sf-step-name">{node ? stepNumber(graph.graph,node.id)+' · '+titleOf(node,plugins) : '历史步骤'}</span>
      <span className="sf-status" data-state={step.status}>{step.status==='superseded' ? '已由新版替代' : caption(step.status)}</span>
    </summary>
    <div className="sf-detail">
      {step.reusedActionId && <p>已复用原试运行结果</p>}
      <p>第 {step.attempt} 次{step.port && ' · '+ports[step.port]}</p>
      <p>{step.effect === 'write' ? (run.trial ? '预览写入' : '写入') : '读取'}
        {step.startedAt && step.endedAt ? ' · '+Math.max(0,step.endedAt-step.startedAt).toFixed(2)+' 秒' : ''}
        {step.cost === null ? ' · 待核对模型账单' : typeof step.cost === 'number' && ' · ¥'+step.cost.toFixed(2)}
      </p>
      {step.error && <p role="alert">{step.error}</p>}
      <details><summary>动作追踪</summary>
        <p>动作编号 {step.actionId} · 路径 {step.path}</p>
        {step.reusedActionId && <p>复用步骤 {step.reusedActionId}</p>}
        <p>流程 {step.flowId} · {step.version ? 'v'+step.version : '试运行'}</p>
      </details>
      <Evidence label="输入"><Values data={step.inputs}/></Evidence>
      {step.output && Object.keys(step.output).length > 0 && <Evidence label="输出"><Values data={step.output}/></Evidence>}
      {pin && <Evidence label={'本次使用的配置'}>
        <Values data={pin.config} /><Values data={pin.frozen} />
      </Evidence>}
    </div>
  </details>
}

// The same editor stays mounted while its column reflows. Anchor the paragraph
// at the reading edge instead of copying a pixel offset between different widths.
function readingAnchor(panel:HTMLElement) {
  if (panel.scrollTop < 1) return
  const { top,bottom } = panel.getBoundingClientRect()
  const fields = panel.querySelectorAll<HTMLElement>('h3, h4, p, figure, textarea, input, summary, blockquote')
  for (const field of fields) {
    const rect = field.getBoundingClientRect()
    if (rect.bottom > top && rect.top < bottom && rect.height > 0) {
      const offset = rect.top-top
      return { field, offset, height:rect.height }
    }
  }
}

export default function SkillsFlowRuns({ draftPending,trace,flow,runs,run,plugins,submit,open,busy,cancelling,repair }: {
  draftPending:boolean
  trace:string
  flow:Flow
  runs:Run[]
  run:Run
  plugins:Plugins
  submit:Submit
  open:(id:string)=>void
  busy:boolean
  cancelling:boolean
  repair:(data:Fields)=>void
}) {
  const [selected,select] = useState(trace)
  const [view,setView]=useState<'result'|'nodes'|'trace'>(trace?'nodes':'result')
  const [failuresOnly,setFailuresOnly]=useState(false)
  const [fullMap,setFullMap]=useState(false)
  const [stepLimit,setStepLimit]=useState(24)
  const pages=useRef({ result:0,nodes:0,trace:0 })
  const inspector=useRef<HTMLElement>(null)
  const completed=run.steps.filter(s=>s.status==='completed').length
  const unsettled=run.steps.filter(s=>s.cost===null).length
  const attention=run.steps.filter(s=>['waiting','failed','interrupted'].includes(s.status))
  function show(next:typeof view){
    if(panel.current)pages.current[view]=panel.current.scrollTop
    setView(next)
    requestAnimationFrame(()=>panel.current?.scrollTo({ top:pages.current[next] }))
  }
  function inspect(id:string){
    select(id);setFailuresOnly(false);setStepLimit(24)
    if(!id)return
    pages.current.nodes=0
    show('nodes')
    requestAnimationFrame(()=>{
      panel.current?.scrollTo(0,0)
      if(inspector.current&&(inspector.current.closest('.sf')?.clientWidth??Infinity)<=768){
        setFullMap(false)
        inspector.current.scrollIntoView({ block:'start' })
      }
    })
  }
  const enabled=flow.versions.find(v=>v.version===flow.activeVersion)
  const delta=useMemo(()=>enabled&&enabled.digest!==run.snapshot.digest
    ?graphChanges(run.snapshot.graph,enabled.graph,run.snapshot,enabled):undefined,[run.snapshot,enabled])
  const [expanded,expand] = useState(false)
  const panel = useRef<HTMLDivElement>(null)
  const anchor = useRef<ReturnType<typeof readingAnchor>>(undefined)
  useLayoutEffect(() => {
    const prior = anchor.current
    anchor.current = undefined
    if (!panel.current || !prior?.field.isConnected) return
    const rect = prior.field.getBoundingClientRect()
    const offset = prior.offset < 0 ? prior.offset * rect.height / prior.height : prior.offset
    panel.current.scrollTop += rect.top - panel.current.getBoundingClientRect().top - offset
  },[expanded])
  const methods = methodSnapshots(run)
  const output = run.output.editorial as Fields | undefined
  const articles = run.status === 'completed' && !run.trial && hasEditorialStep(run.snapshot) &&
    Array.isArray(output?.approved) && output.approved.every(row => Array.isArray(row?.draft?.paragraphs))
    ? output.approved.length : 0
  const waiting = run.steps.find(s => s.waitId && s.waitId === run.waitId)
  const steps=(failuresOnly?attention:run.steps).filter(s => !selected || s.flowId === run.flowId && s.nodeId === selected)
  const skipped=run.skippedPaths?.filter(path=>!selected || path===selected)
  const canRehearse=selected && steps.length>0 && !failuresOnly && run.trial && ['waiting','failed','completed'].includes(run.status)
    && flow.draft.nodes.some(node=>node.id===selected)
  const params = { runId:run.id }
  const packet = waiting?.inputs?.editorial as Fields | undefined
  const preflight = (packet?.config as Fields|undefined)?.preflight ?? []
  const noDraft = packet?.stage==='review' && Array.isArray(packet.approved) && !packet.approved.length &&
    (!Array.isArray(packet.reuse) || !packet.reuse.length)
  const editorial = waiting && ['ui','schedule'].includes(run.source) && !run.trial && packet?.stage==='review'
    && (packet.config as Fields)?.method==='article' && Array.isArray(packet.approved)
    && (packet.approved.length>0 || (Array.isArray(packet.needsRevision) && packet.needsRevision.length>0))
    && run.snapshot.graph.edges.some(e=>e.source===waiting.nodeId && run.snapshot.nodes?.[e.target]?.kind==='editorial.deliver')
  const review = run.status === 'waiting' && !!waiting
  return <div className="sf-grid sf-record" data-review={review} data-expanded={review && expanded}>
    <div className="sf-run-map" data-visible={fullMap}>
      <SkillsFlowCanvas graph={run.snapshot.graph} plugins={plugins} selection={selected} select={inspect} run={run}/>
    </div>
    <aside className="sf-side" ref={inspector} aria-label="运行检查器">
      <div className="sf-run-heading">
        <div className="sf-row">
          <h3>{run.trial ? '试运行 · 草稿' : '正式运行 · v'+run.version}</h3>
          <span className="sf-status" data-state={run.status}>{caption(run.status)}</span>
          <button className="sm-btn sm-btn--ghost sf-run-map-toggle" type="button" aria-expanded={fullMap}
            onClick={()=>{
              setFullMap(v=>!v)
              if(!fullMap)requestAnimationFrame(()=>inspector.current?.previousElementSibling?.scrollIntoView({ block:'start' }))
            }}>{fullMap?'收起运行图':'查看运行图'}</button>
          {review && <button className="sm-btn sf-focus-toggle" type="button"
            onMouseDown={(event) => {
              const active = document.activeElement
              if (active instanceof HTMLElement && panel.current?.contains(active) && active.matches('input, textarea'))
                event.preventDefault()
            }}
            onClick={() => {
              if (panel.current) anchor.current = readingAnchor(panel.current)
              expand(value => !value)
            }}>{expanded ? '返回画布' : '专注审稿'}</button>}
        </div>
        <label>运行记录<select value={run.id} onChange={e => open(e.target.value)}>
          {runs.map(item => <option key={item.id} value={item.id}>{runChoice(item)}</option>)}
        </select></label>
        <div className="sf-run-summary">
          <span>已完成 {completed} 步</span><span>{run.elapsed.toFixed(1)} 秒</span>
          {!!unsettled&&<span>待核账 {unsettled} 步</span>}
          {!!attention.length&&<button type="button" onClick={()=>{select('');setFailuresOnly(true);pages.current.nodes=0;show('nodes')}}>待核对 {attention.length} 步</button>}
        </div>
        <nav className="sf-row sf-segment sf-record-switch" aria-label="运行详情">
          <button type="button" className="sf-tab" aria-pressed={view==='result'} onClick={()=>show('result')}>{review?'等待确认':'结果'}</button>
          <button type="button" className="sf-tab" aria-pressed={view==='nodes'} onClick={()=>show('nodes')}>逐步记录 · {run.steps.length}</button>
          <button type="button" className="sf-tab" title="方法、输入、费用与追踪" aria-pressed={view==='trace'} onClick={()=>show('trace')}>{methods.length?'方法与试验':'费用与追踪'}</button>
        </nav>
      </div>
      <div className="sf-run-content" ref={panel}>
        <div className="sf-record-pane" hidden={view!=='result'}>
          {run.trial && <p className="sf-trial-note">试跑只预览结果，不会入库或发布。</p>}
          {run.rehearsal && <div className="sf-impact">
            <p>指定重跑 {stepNumber(run.snapshot.graph,run.rehearsal.nodeId)} · 复用 {run.steps.filter(step=>step.reusedActionId).length} 步</p>
            <button className="btn btn-sm" onClick={()=>open(run.rehearsal!.runId)}>查看原试运行</button>
          </div>}
          {run.version && run.version !== flow.activeVersion ? <p>本次按原版本继续。当前启用 v{flow.activeVersion}。</p> : null}
          {delta&&enabled&&<FlowGraphChanges graph={enabled.graph} plugins={plugins} delta={delta}
            label={'本轮与启用版 v'+enabled.version}/>}
          {run.status==='running'&&<p role="status">执行中 · 可按节点查看最新进展</p>}
          {run.status==='failed'&&<button className="sm-btn" type="button" onClick={()=>{select('');setFailuresOnly(true);pages.current.nodes=0;show('nodes')}}>定位失败步骤</button>}
          {run.error && <p role="alert">{run.error}</p>}
          {Array.isArray(preflight) && preflight.length>0 &&
          <div className="sf-impact"><p>{scalarText(packet?.zeroReason) || '交稿要求待补。'}</p>
            <a href="#/profile?package=delivery">补齐本账号的交稿要求</a></div>}
          {run.trial&&<TrialPictures key={run.id} run={run} runs={runs}/>}
          <EditorialRound run={run}/>
          <SkillsFlowReturns run={run} repair={repair} busy={busy}/>
          {editorial && waiting && <SkillsFlowEditor key={waiting.waitId} {...{ run,waiting,busy,submit }}/>}
          {waiting && !editorial && !noDraft && <div className="sf-audit"><h3>{waiting.message || '请核对本次输入'}</h3>
            <ReviewMaterial data={waiting.inputs} />
          </div>}
          <div className="sf-row sf-run-actions">
            {run.status === 'waiting' && !editorial && <button className="btn btn-sm btn-primary" disabled={busy}
              onClick={() => {if (window.confirm('已核对本次输入，继续'+(run.trial ? '试运行' : '正式运行 v'+run.version)+'？')) void submit('confirm',{ ...params,waitId:run.waitId })}}>{noDraft?'结束本轮，保留记录':'确认并继续'}</button>}
            {run.status === 'failed' && <button className="btn btn-sm" disabled={busy} onClick={() => void submit('retry',params)}>重试原任务</button>}
            {run.status === 'running' && <button className="btn btn-sm" disabled={busy} onClick={() => void submit('resume',params)}>接续中断任务</button>}
            {['running','waiting','failed'].includes(run.status) && <button className="btn btn-sm btn-danger" disabled={cancelling}
              onClick={() => {if (window.confirm('取消本次任务？已完成的写入会保留。')) void submit('cancel',params)}}>取消运行</button>}
          </div>
          {run.status==='completed'&&Object.keys(run.output).length>0&&methods.map(snapshot=>
            <OutputMethod key={snapshot.digest} run={run} snapshot={snapshot}/>)}
          {articles > 0 && <div className="sf-result-copy"><Evidence label={'查看本轮正文 · '+articles+' 篇'}>
            <p>这是本次运行保留的版本。后续手改请到稿件工作室查看。</p>
            <ReviewMaterial data={run.output} completed />
          </Evidence></div>}
          {Object.keys(run.output).length > 0 && <details open={run.status === 'completed' && !articles && !output}>
            <summary>{output?'查看采编结果与来源覆盖':'运行结果'}</summary>
            <RunResult data={run.output} />
          </details>}
        </div>
        {view==='trace'&&<div className="sf-record-pane">
          {methods.length>0 && <section className="sf-impact sf-run-methods" aria-label="运行方法">
            {methods.map(snapshot => <MethodRecord key={snapshot.digest} run={run} snapshot={snapshot}/>)}
            <p>方法在启动时固定。回退只影响新任务，续跑沿用原记录。</p>
          </section>}
          <h3>原始输入、费用与追踪</h3>
          <p>启动时间 {new Date(run.createdAt*1000).toLocaleString('zh-CN')}</p>
          <Impact plugins={plugins} graph={run.snapshot.graph} snapshot={run.snapshot} />
          <details><summary>查看操作编号和版本标识</summary>
            <p>{caption(run.source)} · 已完成 {run.steps.filter(s => s.status === 'completed').length} 步 · {run.elapsed.toFixed(1)} 秒</p>
            <p>运行编号 {run.id}</p><p>请求编号 {run.requestId}</p><p>版本标识 {run.snapshot.digest}</p>
          </details>
          <Evidence label="原始输入"><Values data={run.inputs} /></Evidence>
        </div>}
        {view==='nodes'&&<div className="sf-record-pane">
          <div className="sf-row"><h3>逐步记录 · {steps.length}</h3>
            <label className="sf-check"><input type="checkbox" checked={failuresOnly} onChange={e=>setFailuresOnly(e.target.checked)}/>仅待核对</label>
            {selected && <button className="btn btn-sm" onClick={() => {select('');setFailuresOnly(false)}}>查看全部节点</button>}
          </div>
          <label>按节点查看<select className="sm-field" value={selected} onChange={e => inspect(e.target.value)}>
            <option value="">全部节点</option>
            {run.snapshot.graph.nodes.map(n =>
              <option key={n.id} value={n.id}>{stepNumber(run.snapshot.graph,n.id)} · {titleOf(n,plugins)}</option>)}
          </select></label>
          {!failuresOnly && !!skipped?.length && <p>分支未命中，已跳过 · {skipped.map(id=>stepNumber(run.snapshot.graph,id)).join('、')}</p>}
          {canRehearse && <div className="sf-impact">
            <p>沿用本轮输入和已保存的草稿。复用未受影响的本机计算，重新核对人工确认和写入预览。</p>
            {draftPending && <p>请先核对并保存草稿。</p>}
            <button type="button" className="btn btn-sm" disabled={busy || draftPending}
              onClick={()=>void submit('trial',{ flowId:flow.id,revision:flow.revision,fromRunId:run.id,fromNodeId:selected })}>
              从{stepNumber(run.snapshot.graph,selected)}重新试运行
            </button>
          </div>}
          {!steps.length && (failuresOnly || !skipped?.length) && <p>{failuresOnly?'没有需要核对的步骤。':'尚未执行。'}</p>}
          {steps.length>stepLimit&&<button className="sm-btn" type="button" onClick={()=>setStepLimit(n=>n+24)}>查看较早记录 · 还有 {steps.length-stepLimit} 步</button>}
          <div className="sf-steps">{steps.slice(-stepLimit).map(step => <StepDetails key={step.path+'-'+step.attempt} run={run} step={step} plugins={plugins} />)}</div>
        </div>}
      </div>
    </aside>
  </div>
}
