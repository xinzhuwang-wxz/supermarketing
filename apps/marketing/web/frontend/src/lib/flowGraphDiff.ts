import type { Block, Graph, Snapshot } from './skillsFlow'

export type NodeDelta = {
  node: Block; type: 'added'|'removed'|'changed'|'downstream'|'layout'
  reasons: string[]; fields: string[]; upstream?: string
}
export const changeLabels:Record<NodeDelta['type'],string>={
  added:'新增',removed:'移除',changed:'已改动',downstream:'受影响',layout:'仅显示变化',
}

export type GraphDelta = {
  rows: NodeDelta[]; affected: string[]; settings: string[]; semantic: boolean
  positionsOnly: boolean
}

function stable(value: unknown): string {
  return JSON.stringify(value, (_, item) => item && typeof item==='object' && !Array.isArray(item)
    ? Object.fromEntries(Object.keys(item).sort().map(key=>[key,item[key]])) : item)
}

// Object key order may change on a server round trip. Compare the complete draft,
// including layout, node and connection order, and all editable fields.
export function sameDraftGraph(left: Graph, right: Graph) {
  return left === right || stable(left) === stable(right)
}

// Incoming order matters: the runtime merges outputs in edge order. Link IDs and coordinates do not.
function inbound(graph:Graph,id:string) {
  return graph.edges.filter(edge=>edge.target===id).map(edge=>[edge.source,edge.port||''])
}
function fieldsChanged(a:Block,b:Block){
  const keys = new Set([...Object.keys(a.config??{}),...Object.keys(b.config??{})])
  return [...keys].filter(k=>stable(a.config?.[k])!==stable(b.config?.[k]))
}

export function graphChanges(from:Graph, to:Graph, before?:Snapshot, after?:Snapshot): GraphDelta {
  const old = new Map(from.nodes.map(n=>[n.id,n]))
  const current = new Map(to.nodes.map(n=>[n.id,n]))
  const changes = new Map<string,NodeDelta>()
  const affected = new Set<string>()
  const settings:string[]=[]
  const sameOrder = stable(from.nodes.filter(n=>current.has(n.id)).map(n=>n.id))===
    stable(to.nodes.filter(n=>old.has(n.id)).map(n=>n.id))
  const datasets = stable([...(from.datasets||[])].sort())!==stable([...(to.datasets||[])].sort())||
    !!(before&&after&&'datasets' in before&&'datasets' in after&&stable(before.datasets)!==stable(after.datasets))
  if(datasets)settings.push('共享数据范围')
  if(!sameOrder)settings.push('同层执行顺序')
  if((from.maxSteps??256)!==(to.maxSteps??256))settings.push('步数上限')
  if((from.timeoutSeconds??60)!==(to.timeoutSeconds??60))settings.push('超时时间')
  for(const node of from.nodes)if(!current.has(node.id)){
    changes.set(node.id,{node,type:'removed',reasons:['已移除'],fields:[]})
  }
  for(const node of to.nodes){
    const id=node.id, prior=old.get(id)
    if(!prior){
      changes.set(id,{node,type:'added',reasons:['新增步骤'],fields:[]})
      affected.add(id)
      continue
    }
    const fields=fieldsChanged(prior,node)
    const reasons:string[]=[]
    if(prior.kind!==node.kind)reasons.push('节点能力')
    if(stable(prior.mapping||{})!==stable(node.mapping||{}))reasons.push('字段映射')
    if(stable(inbound(from,id))!==stable(inbound(to,id)))reasons.push('上游连线、出口或合并顺序')
    if(datasets)reasons.push('共享数据范围')
    if(!sameOrder)reasons.push('执行顺序需核对')
    const p=before?.nodes?.[id],q=after?.nodes?.[id]
    if(p&&q){
      if('declaration' in p&&'declaration' in q&&p.declaration!==q.declaration)reasons.push('能力声明')
      if(p.version!==q.version)reasons.push('插件 v'+p.version+' → v'+q.version)
      if(p.subflow?.digest!==q.subflow?.digest)reasons.push('子流程快照')
      if(stable(p.frozen)!==stable(q.frozen))reasons.push('固定技能或配置')
      if(!fields.length&&stable(p.config)!==stable(q.config))reasons.push('生效参数')
      if(stable([p.effect,p.permissions,p.cost])!==stable([q.effect,q.permissions,q.cost]))reasons.push('权限或费用')
    }
    if(fields.length||reasons.length){
      changes.set(id,{node,type:'changed',reasons,fields})
      affected.add(id)
    }else if(stable(prior.position)!==stable(node.position)||prior.label!==node.label){
      changes.set(id,{node,type:'layout',reasons:[prior.label!==node.label?'显示名称':'节点位置'],fields})
    }
  }
  // The set doubles as the traversal queue. A loop's return edge must not revisit a node.
  for(const id of affected){
    for(const edge of to.edges){
      const node=current.get(edge.target)
      if(edge.source!==id||!node||affected.has(node.id))continue
      affected.add(node.id)
      changes.set(node.id,{node,type:'downstream',reasons:['依赖 '+id],fields:[],upstream:id})
    }
  }
  const rows=[...changes.values()]
  const semantic=!!settings.length||rows.some(row=>row.type!=='layout')
  // Only take the coordinates-only command when no other edit would be lost.
  const withoutPositions=(graph:Graph)=>({...graph,nodes:graph.nodes.map(n=>({...n,position:null}))})
  const positionsOnly=!semantic&&!!rows.length&&rows.every(row=>!!row.node.position)&&stable(withoutPositions(from))===stable(withoutPositions(to))
  return {rows,affected:[...affected],settings,semantic,positionsOnly}
}

export function positionPatch(from:Graph,to:Graph) {
  const old=new Map(from.nodes.map(n=>[n.id,n]))
  return Object.fromEntries(to.nodes.filter(n=>n.position&&old.get(n.id)?.kind===n.kind&&
    stable(old.get(n.id)?.position)!==stable(n.position)).map(n=>[n.id,n.position]))
}

export type LayoutBackup = {id:string;kind:string;from?:Block['position'];to:Block['position']}[]

/** Save only the nodes the operator moved. A later recovery cannot restore stale rules. */
export function layoutBackup(graph:Graph,positions:Record<string,Block['position']>):LayoutBackup {
  return graph.nodes.filter(n=>Object.hasOwn(positions,n.id)).map(n=>({id:n.id,kind:n.kind,from:n.position,to:positions[n.id]}))
}

export function recoverLayout(graph:Graph,backup:LayoutBackup|undefined){
  const positions=new Map<string,Block['position']>()
  let conflicts=0
  for(const move of Array.isArray(backup)?backup:[]){
    const node=graph.nodes.find(n=>n.id===move?.id)
    if(!node||node.kind!==move.kind||![move.to?.x,move.to?.y].every(n=>Number.isFinite(n)&&Math.abs(n)<=1e7)){
      conflicts++
      continue
    }
    if(stable(node.position)===stable(move.to))continue
    if(stable(node.position)!==stable(move.from)){conflicts++;continue}
    positions.set(node.id,{x:move.to.x,y:move.to.y})
  }
  return {
    graph:{...graph,nodes:graph.nodes.map(node=>positions.has(node.id)?{...node,position:positions.get(node.id)!}:node)},
    changed:positions.size,conflicts,
  }
}
