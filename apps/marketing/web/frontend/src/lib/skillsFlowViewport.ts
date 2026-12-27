import type { Graph } from './skillsFlow'

type View = {x:number; y:number; zoom:number}
type Size = {width:number; height:number}
const card = {width:216,height:92}
const gutter = 16
const toolbar = 72
const controls = 106

function keep(position:number,size:number,available:number,start:number,end:number,origin:number) {
  // A deliberately enlarged node may exceed the viewport. Keep its center reachable.
  if (size > available-start-end) return (available+start-end-size)/2-position
  return Math.min(available-end-size-position,Math.max(start-position,origin))
}

/** Tab, tap and movement reveal the node without zooming in or out. */
export function revealNode(graph:Graph,size:Size,current:View,id:string) {
  const index=graph.nodes.findIndex(node=>node.id===id)
  if(index<0) return current
  const point=graph.nodes[index].position ?? {x:index*272,y:0}
  const zoom=current.zoom
  return {
    x:keep(point.x*zoom,card.width*zoom,size.width,gutter,gutter,current.x),
    y:keep(point.y*zoom,card.height*zoom,size.height,toolbar,controls,current.y),
    zoom,
  }
}

function bounds(points:{x:number;y:number}[]) {
  const xs=points.map(p=>p.x), ys=points.map(p=>p.y)
  const left=Math.min(...xs),top=Math.min(...ys)
  return {left,top,width:Math.max(...xs)-left+card.width,height:Math.max(...ys)-top+card.height}
}

/** Fit the graph if readable, otherwise start with the entry and its first neighbour.
 * Leave the saved graph coordinates untouched. Only explicit overview goes below tap size.
 */
export function frameGraph(graph:Graph,size:Size,selected:string|undefined,overview=false):View {
  const points=graph.nodes.map((node,i)=>node.position ?? {x:i*272,y:0})
  if(!points.length) return {x:0,y:0,zoom:1}
  const width=size.width-2*gutter
  const height=size.height-toolbar-controls
  const centerY=toolbar+height/2
  const fit=(b:ReturnType<typeof bounds>)=>Math.min(1,width/b.width,height/b.height)
  const whole=bounds(points)
  const root=graph.nodes.find(n=>n.kind==='trigger') || graph.nodes[0]
  const start=graph.nodes.indexOf(root)
  const first=graph.edges.find(e=>e.source===root.id)?.target
  const next=graph.nodes.findIndex(n=>n.id===first)
  const pair=bounds([points[start],points[next] ?? points[start+1] ?? points[start]])
  const readable = Math.min(.84,fit(pair))
  // Widely separated user-placed nodes must not force a tiny overview.
  const minimum = readable >= .52 ? readable : .94
  const zoom=Math.max(overview ? .08 : minimum,fit(whole))
  const view={
    x:size.width/2-(whole.left+whole.width/2)*zoom,
    y:centerY-(whole.top+whole.height/2)*zoom,
    zoom,
  }
  if (overview) return view
  if ((!selected || selected===root.id || selected===first) && fit(whole)<minimum && readable>=.52) {
    view.x=keep(pair.left*zoom,pair.width*zoom,size.width,gutter,gutter,view.x)
    view.y=keep(pair.top*zoom,pair.height*zoom,size.height,toolbar,controls,view.y)
  }
  return revealNode(graph,size,view,selected || root.id)
}

export function locateNode(graph:Graph,size:Size,current:View,id:string,preserveZoom=false) {
  const index = graph.nodes.findIndex(n => n.id === id)
  if (index < 0 || size.width <= 0 || size.height <= 0) return current
  const point = graph.nodes[index].position ?? {x:index*272,y:0}
  const fit = Math.min((size.width-48)/card.width,(size.height-toolbar-controls)/card.height)
  const zoom = preserveZoom ? current.zoom : Math.max(.08,Math.min(Math.max(.94,current.zoom),fit))
  return {
    x:size.width/2 - (point.x + card.width/2)*zoom,
    y:(size.height+toolbar-controls)/2 - (point.y + card.height/2)*zoom,
    zoom,
  }
}

/** Native select key behavior differs across platforms. Leave the system popup shortcuts alone. */
export function locatorKey(nodes:Graph['nodes'],selected:string,key:string) {
  if (!nodes.length) return
  const index = nodes.findIndex(n=>n.id===selected)
  switch(key) {
    case 'ArrowRight':
    case 'ArrowDown': return nodes[Math.min(index+1,nodes.length-1)].id
    case 'ArrowLeft':
    case 'ArrowUp': return nodes[index<0 ? nodes.length-1 : Math.max(0,index-1)].id
    case 'Home': return nodes[0].id
    case 'End': return nodes[nodes.length-1].id
  }
}

export type InspectorJump = {id:string; focus:'picker'|'settings'|'issue'|'library'}

/** Cycling native options must not move focus. Only explicit navigation enters the inspector. */
export function focusInspector(inspector:HTMLElement, focus:InspectorJump['focus']) {
  inspector.querySelector('.sf-inspector-body')?.scrollTo(0,0)
  if (focus === 'picker') return
  const selector = focus === 'library' ? 'input[type=search]' :
    focus === 'issue' ? '[data-sf-repair]' : '[data-sf-heading]'
  const control = inspector.querySelector<HTMLElement>(selector)
    ?? inspector.querySelector<HTMLElement>('[data-sf-issue]') ?? inspector
  const section = control.closest('details')
  if (section) section.open = true
  inspector.scrollIntoView({block:'start',inline:'nearest'})
  control.focus({preventScroll:true})
  control.scrollIntoView({block:'nearest',inline:'nearest'})
}
