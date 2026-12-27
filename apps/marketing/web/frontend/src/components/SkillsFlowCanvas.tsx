import { scalarText } from '../lib/inputText'
import { NodeIcon } from './SkillsFlowElements'
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import {
  Background, Controls, Handle, MarkerType, MiniMap, Position, ReactFlow, useNodesState,
  type Node, type NodeProps, type ReactFlowInstance, type Viewport,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import './SkillsFlowViewport.css'
import { frameGraph, locateNode, revealNode } from '../lib/skillsFlowViewport'
import { caption, connect, connectionFeedback, outlets, ports, skillIssue, skillOf, titleOf,
  type Block, type Graph, type Issue, type Plugins, type Run } from '../lib/skillsFlow'

type Card = Node<{
  kind:string
  title:string
  detail:string
  status:string
  issue:boolean
  index:number
}>
function Tile({ data }: NodeProps<Card>) {
  const handles = outlets(data.kind)
  return <div className="sf-tile" data-state={data.issue ? 'failed' : data.status}>
    {data.kind !== 'trigger' && <Handle position={Position.Left} type="target" title="输入" />}
    <div className="sf-tile-header">
      <NodeIcon kind={data.kind}/>
      <div className="sf-tile-name" title={data.title}>{data.title}</div>
    </div>
    <div className="sf-tile-meta">
      <small>步骤 {data.index+1}</small>
      <small title={data.detail}>{data.issue ? '请检查' : data.status ? caption(data.status) : data.detail}</small>
    </div>
    {handles.map((port,i) => <Handle key={port} position={Position.Right} type="source" id={port || undefined}
      style={{ top: port ? (i ? '75%' : '25%') : '50%' }} title={ports[port] || '输出'}>
      {port && <span>{ports[port]}</span>}
    </Handle>)}
  </div>
}
const types = { step: Tile }
function preview(block: Block, plugins: Plugins) {
  const config = block.config ?? {}
  const plugin = plugins[block.kind]
  if (!plugin) return '请恢复或替换'
  if (block.kind === 'skill') {
    const skill = skillOf(block,plugins)
    return skillIssue(block,plugins) || skill?.description || '本机技能'
  }
  if (block.kind === 'condition') return caption(scalarText(config.field)) + ' = ' +
    (typeof config.equals==='boolean' ? config.equals?'是':'否' : scalarText(config.equals))
  if (block.kind === 'loop') return '上限 ' + scalarText(config.limit,'待核') + ' 次'
  const hints:Record<string,string>={
    trigger:'接收输入',merge:'等待汇合',subflow:'按选定版本',dataset:'读取共享资料','copy.text':'标题与正文',
    'manuscript.draft':'稿件工作室','editorial.review':'核对全文','editorial.pitch':'合并同源报道',
    'editorial.write':'生成初稿','editorial.deliver':'等待审核',
  }
  return scalarText(config.title) || scalarText(config.column) || scalarText(config.message) || hints[block.kind] ||
    (plugin.effect==='write'?'保存结果':'读取资料')

}

export function NodePreview({ block, plugins, mark }: {
  block: Block
  plugins: Plugins
  mark?: string
}) {
  return <details className="sf-node-preview">
    <summary>查看节点名称和摘要</summary>
    <p>{titleOf(block,plugins)}</p>
    <p>{mark || preview(block,plugins)}</p>
  </details>
}

type Props = {
  graph: Graph
  plugins: Plugins
  selection: string
  select: (id: string) => void
  marks?:Record<string,string>
  viewKey?:string
  jump?: { id:string }
  report?: (message:string)=>void
  issues?: Issue[]
  change?: (g: Graph) => void
  children?: ReactNode
  run?: Run
}

export default function SkillsFlowCanvas({ graph, plugins, selection, select, issues, change, children, run, jump, report, marks,
  viewKey }: Props) {
  const [nodes,setNodes,apply] = useNodesState<Card>([])
  const [view,setView] = useState<ReactFlowInstance<Card>>()
  useEffect(() => {
    setNodes(current => graph.nodes.map((block,index) => ({
      ...current.find(n => n.id === block.id), id: block.id, type: 'step', selected: selection === block.id,
      position: block.position ?? { x: index * 272, y: 0 }, ariaLabel: '步骤 '+(index+1)+' ' + titleOf(block,plugins),
      data: { kind: block.kind, title: titleOf(block,plugins), detail: marks?.[block.id] || preview(block,plugins),
        issue: !!issues?.some(i => i.nodeId === block.id), index,
        status: run?.steps.findLast(step => step.flowId === run.flowId && step.nodeId === block.id)?.status || (run?.skippedPaths?.includes(block.id) ? 'skipped' : '') },
    })))
  }, [graph, plugins, selection, issues, run, setNodes, marks])
  const focusId = selection || run?.steps.findLast(s => s.flowId === run.flowId && ['waiting','running','failed'].includes(s.status))?.nodeId
  const board=useRef<HTMLDivElement>(null)
  const handled = useRef<typeof jump>(undefined)
  const [size, setSize] = useState({ width:0,height:0 })
  const previousSize=useRef<typeof size | undefined>(undefined)
  const framing=useRef<'read'|'overview'|'manual'>('read')
  const storageKey=viewKey?'sm:flow-view:'+window.location.pathname+viewKey:''
  const layout=JSON.stringify(graph.nodes.map(n=>[n.id,n.position?.x,n.position?.y]))
  const lastLayout=useRef<string|undefined>(undefined)
  const restore=useRef(!!graph.nodes.length)
  const remember=useCallback((viewport:Viewport)=>{
    if(!storageKey || !size.width || !graph.nodes.length) return
    try{
      sessionStorage.setItem(storageKey,JSON.stringify({ ...viewport,...size,layout,mode:framing.current }))
    }catch{ /* Zoom is optional; graph edits use the workspace backup. */ }
  },[storageKey,size,layout,graph.nodes.length])
  const manual=()=>{framing.current='manual'}
  useLayoutEffect(()=>{
    const el = board.current
    if (!el) return
    const measure=()=>{
      const width=el.clientWidth,height=el.clientHeight
      // A collapsed mobile canvas retains its toolbar but has no visible graph.
      if (!width || height<=64) return
      setSize(old=>old.width===width && old.height===height ? old : { width,height })
    }
    const observer = new ResizeObserver(measure)
    observer.observe(el)
    measure()
    return ()=>observer.disconnect()
  },[])
  const located=useRef<string|undefined>(undefined)
  const point = graph.nodes.find(n => n.id === focusId)?.position
  const location = focusId ? [focusId,point?.x,point?.y].join(':') : undefined
  function frame(overview:boolean) {
    if(!view || !size.width || !graph.nodes.length) return
    framing.current=overview ? 'overview' : 'read'
    void view.setViewport(frameGraph(graph,size,focusId,overview))
  }
  useLayoutEffect(()=>{
    if(!graph.nodes.length) {
      previousSize.current=undefined
      framing.current='read'
      return
    }
    if(!view || !size.width || !board.current || board.current.clientHeight<=64) return
    const current=view.getViewport()
    const resized=previousSize.current!==size
    const mode=framing.current
    let target=current
    if(storageKey&&restore.current&&!previousSize.current&&!jump){
      try{
        const saved=JSON.parse(sessionStorage.getItem(storageKey)||'null')
        // A recovery notice can take up one extra row above the same canvas.
        if(saved&&saved.width===size.width&&
          (saved.height===size.height || (saved.mode==='manual' && Math.abs(saved.height-size.height)<=64))&&
          [saved.x,saved.y,saved.zoom].every(Number.isFinite)&&saved.zoom>=.08&&saved.zoom<=2&&
          saved.layout===layout){
          target={ x:saved.x,y:saved.y,zoom:saved.zoom }
          framing.current=saved.mode==='read'||saved.mode==='overview' ? saved.mode : 'manual'
        }
      }catch{ /* Reading a private tab may be unavailable. */ }
    }
    if(jump && jump !== handled.current && jump.id && jump.id === focusId) {
      target=locateNode(graph,size,current,jump.id,mode==='manual')
      if(mode==='overview') framing.current='read'
    } else if(target===current && resized && mode!=='manual') {
      target=frameGraph(graph,size,focusId,mode==='overview')
    } else if(target===current && focusId && (resized || location!==located.current)) {
      target=revealNode(graph,size,current,focusId)
    }
    if(target.x!==current.x || target.y!==current.y || target.zoom!==current.zoom) {
      void view.setViewport(target)
    }
    // A drag can change the layout without firing a viewport move event.
    if (lastLayout.current!==layout || resized) remember(target)
    lastLayout.current=layout
    restore.current=false
    previousSize.current=size
    handled.current=jump
    located.current=location
  },[focusId,graph,view,jump,location,size,storageKey,layout,remember])
  return <div className="sf-board" ref={board} onKeyDownCapture={(event)=>{
    if (event.key===' ' && event.target instanceof HTMLElement && event.target.matches('.react-flow__node'))
      event.preventDefault()
  }} onFocusCapture={(event)=>{
    const node=event.target.closest<HTMLElement>('.react-flow__node:focus-visible')
    if (!node || !view || !size.width || !node.dataset.id) return
    const current=view.getViewport()
    const target=revealNode(graph,size,current,node.dataset.id)
    if (target.x!==current.x || target.y!==current.y) void view.setViewport(target)
  }}>
    <ReactFlow<Card> nodeTypes={types} nodes={nodes} onInit={setView} minZoom={0.08} maxZoom={2}
      nodesDraggable={!!change} nodesConnectable={!!change} deleteKeyCode={null}
      edgesFocusable={false} autoPanOnNodeFocus={false}
      onMoveStart={(event)=>{if (event) manual()}}
      onMoveEnd={(_,viewport)=>remember(viewport)}
      onMove={(_,viewport)=>{
        const el=board.current
        if (!el) return
        el.toggleAttribute('data-compact',viewport.zoom<.84)
      }}
      onNodeClick={(_,node) => select(node.id)} onPaneClick={() => select('')}
      onNodesChange={(updates) => {
        apply(updates)
        const after = updates.applyTo(nodes)
        const selected = after.find(n => n.id !== selection && n.selected &&
          updates.getForNode(n.id).some(delta => delta.type === 'select' && delta.selected))
        if (selected) select(selected.id)
        if (!change || after.some(n => n.dragging)) return
        const moved = after.filter((n) => {
          const index = graph.nodes.findIndex(b => b.id === n.id)
          const old = graph.nodes[index]?.position ?? { x:index*272,y:0 }
          return index >= 0 && (old.x !== n.position.x || old.y !== n.position.y)
        })
        if (moved.length) change({ ...graph,nodes:graph.nodes.map((n) => {
          const match = moved.find(v => v.id === n.id)
          return match ? { ...n,position:match.position } : n
        }) })
      }}
      edges={graph.edges.map((e) => {
        const source = run?.steps.findLast(s => s.flowId === run.flowId && s.nodeId === e.source && s.status === 'completed' && (s.port || '') === (e.port || ''))
        const target = run?.steps.findLast(s => s.flowId === run.flowId && s.nodeId === e.target)
        const adjacent = selection && (e.source === selection || e.target === selection)
        const color = source && target ? 'var(--green)' : adjacent ? 'var(--accent-end)' : 'var(--text-tertiary)'
        const back = (graph.nodes.find(n=>n.id===e.source)?.position?.x ?? 0) >
          (graph.nodes.find(n=>n.id===e.target)?.position?.x ?? 0)
        return { ...e, selectable:false, interactionWidth:0, type:back ? 'smoothstep' : 'default', sourceHandle:e.port || null, label:ports[e.port || ''],
          markerEnd:{ type:MarkerType.ArrowClosed, color }, style:{ stroke:color,strokeWidth:adjacent ? 2.2 : 1.7 },
          animated:!!source && target?.status === 'running' }
      })}
      onConnect={(c) => {
        const error = connectionFeedback(graph,c.source,c.target,c.sourceHandle || '')
        if (error) report?.(error)
        else change?.(connect(graph,c.source,c.target,c.sourceHandle || ''))
      }}
      ariaLabelConfig={{
        'controls.ariaLabel':'画布操作', 'controls.zoomIn.ariaLabel':'放大', 'controls.zoomOut.ariaLabel':'缩小',
        'controls.fitView.ariaLabel':'显示全图', 'node.a11yDescription.default':'按回车选择节点，用方向键移动。也可在节点设置中操作。',
      }}>
      <Background color="var(--border-strong)" gap={22} />
      {!!nodes.length && <Controls showInteractive={false} showFitView={false} onZoomIn={manual} onZoomOut={manual} />}
      {nodes.length >= 5 && <MiniMap<Card> ariaLabel="流程概览" nodeColor={n => n.selected ? 'var(--accent-end)' : 'var(--text-secondary)'}
        style={{ width:150,height:80 }} bgColor="var(--surface)" maskColor="var(--accent-soft)" pannable zoomable
        onNodeClick={(_,node) => select(node.id)}/>}
    </ReactFlow>
    {!!nodes.length && <div className="sf-view-actions" role="group" aria-label="画布比例">
      <button type="button" className="btn btn-sm" onClick={()=>frame(false)}>适合阅读</button>
      <button type="button" className="btn btn-sm" onClick={()=>frame(true)}>查看全图</button>
    </div>}
    {children}
  </div>
}
