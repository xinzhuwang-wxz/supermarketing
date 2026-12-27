export type Fields = Record<string, unknown>
export type Point = { x: number; y: number }
export type Block = {
  id: string
  kind: string
  label?: string
  position: Point
  config: Fields
  mapping?: Record<string, string>
}
export type Link = { id: string; source: string; target: string; port?: string }
export type Graph = { nodes: Block[]; edges: Link[]; datasets?: string[]; maxSteps?: number; timeoutSeconds?: number }
type Effect = { kind: string; version: number; permissions: string[]; effect: 'read' | 'write'; cost: number | null }
type Ports = { label: string; inputs: string[]; outputs: string[] }
export type Skill = Omit<Effect,'kind'|'version'> & Ports & {
  id: string; version: string | number; available: boolean; reason?: string; description?: string
}
export type Plugin = Effect & Ports & { defaults: Fields; skills?: Skill[] }
export type Plugins = Record<string, Plugin>
export type Pin = Effect & { config: Fields; frozen: Fields; subflow?: Snapshot }
export type Snapshot = { graph: Graph; nodes?: Record<string, Pin>; version: number; digest: string }
export type Flow = { grantId?: string; id: string; name: string; revision: number; draft: Graph; versions: Snapshot[]; activeVersion: number }
export type Step = {
  nodeId: string; flowId: string; version: number; message?: string; path: string; actionId: string; attempt: number; status: string; inputs: Fields
  reusedActionId?: string; port?: string; startedAt?: number; endedAt?: number; effect?:string; cost?:number | null
  output?: Fields; error?: string; waitId?: string
}
export type Run = {
  accountId:string
  skippedPaths?:string[]
  rehearsal?:{runId:string;nodeId:string}
  id: string; flowId: string; version: number; requestId: string; source: string; trial: boolean
  status: string; waitId: string; error: string; inputs: Fields; output: Fields; snapshot: Snapshot
  steps: Step[]; createdAt: number; elapsed: number
}
export type Dataset = { id: string; name: string; flowId: string; status: string; digest: string }
export type Catalog = { accountId: string; plugins: Plugin[]; flows: Flow[]; runs: Run[]; datasets: Dataset[] }
export type Issue = { nodeId: string; message: string }
export type Reply = { grantId?: string; flow?: Flow; run?: Run; dataset?: Dataset; issues?: Issue[] }
export type Submit = (action: string, params: Fields) => Promise<void>
export const ports: Record<string, string> = { true: '满足', false: '否则', body: '循环体', exit: '退出' }
export const outlets = (kind: string) => kind === 'condition' ? ['true', 'false'] : kind === 'loop' ? ['body', 'exit'] : ['']
export const labels: Record<string, string> = {
  'rsi.propose':'提交改进候选', 'editorial.prepare':'准备采编材料', 'editorial.read':'读取采编资料',
  'editorial.collect':'采集材料', 'editorial.pitch':'选题', 'editorial.write':'写稿', 'editorial.review':'独审',
  'editorial.deliver':'送审', checked:'核对时间', stories:'事件', done:'完成', confirmed:'已确认', subject:'主体',
  primarySkill:'主技能编号（可选，其他账号技能作参考）', instruction:'本次整稿要求（可选）',
  'asset.production':'读取制作素材', 'asset.derive':'保存派生图', skillId:'技能', assetId:'素材编号',
  enhancedAssetId:'增强图编号', assetDigest:'原件摘要', assetVersion:'素材版本', parentAssetId:'来源素材编号',
  memeAssetId:'配文图编号', top:'顶部配文', bottom:'底部配文', sensitiveContent:'含敏感内容',
  cta:'行动提示', targetLength:'目标字数', evidence:'证据记录', profileId:'采编插件',
  issues:'检查结果', scope:'检查范围', needsReview:'发现待核实项', caption:'配文', truncated:'已裁剪',
  socialCount:'摘录社媒字数', originalCount:'原文社媒字数', interrupted:'已中断',
  completed: '已完成', waiting: '待人工确认', running: '执行中', failed: '失败', cancelled: '已取消', skipped: '跳过',
  ui: '人工', agent: '智能体', schedule: '定时', title: '标题', body: '正文', platform: '平台', message: '确认说明',
  field: '判断字段', equals: '等于', untilField: '为真时退出的字段', limit: '最多循环次数', version: '版本',
  column: '栏目', method: '采编方法', snapshot: '授权归档摘要', preferenceRevision: '偏好版本', model: '模型编号',
  mode: '选题方向', feed: '订阅地址', url: '原文链接', author: '作者', published: '发布时间（含时区）', role: '来源性质',
  locator: '证据位置', text: '原文摘录', sources: '信息源', preview: '预期结果', manuscriptId: '原稿编号',
  variantId: '平台稿编号', characterCount: '正文字数', 'dataset.read': '读取共享数据', 'manuscript.create': '创建待审稿',
}
export const caption = (key: string) => Object.hasOwn(labels,key) ? labels[key] : key
export function skillOf(node: Block, plugins: Plugins) {
  return node.kind === 'skill' ? plugins.skill?.skills?.find(s => s.id === node.config?.skillId) : undefined
}

/** Only offer direct inputs. Upstream mappings and custom field names stay with the graph. */
export function localSkillFields(graph: Graph, plugins: Plugins) {
  const fields = new Set<string>()
  for (const node of graph.nodes) {
    for (const field of skillOf(node, plugins)?.inputs ?? []) {
      const mapped = node.mapping?.[field]
      if (!mapped || mapped === 'input.' + field) fields.add(field)
    }
  }
  return [...fields]
}
export function declaration(node: Block, plugins: Plugins) {
  const skill = skillOf(node,plugins)
  const plugin = plugins[node.kind]
  return skill ? {...plugin,...skill,version:plugin.version} : plugin
}
export function skillIssue(node: Block, plugins: Plugins) {
  if (node.kind !== 'skill') return ''
  const skill = skillOf(node,plugins)
  if (!node.config?.skillId) return '请选择要执行的技能'
  if (!skill) return '技能未安装，请恢复原技能或更换选择'
  return skill.available ? '' : skill.reason || '技能尚未完成配置'
}
const stepNames:Record<string,string>={
  'editorial.collect':'收集原文','editorial.pitch':'去重选题','editorial.write':'查证写稿',
  'editorial.review':'独审返修','editorial.deliver':'送入稿库待审','manuscript.draft':'保存待审稿',
  human:'人工确认',trigger:'开始',loop:'循环执行',merge:'合并分支',
}
export function operationName(kind:string,fallback:string) {
  return Object.hasOwn(stepNames,kind)?stepNames[kind]:fallback
}
export function titleOf(node:Block,plugins:Plugins) {
  const plugin=declaration(node,plugins)
  return node.label || (plugin ? operationName(node.kind,plugin.label) : '未安装的节点')
}

// Display order is local to this graph. Connections and commands always use the original node ID.
export function stepNumber(graph:Graph,id:string) {
  const index=graph.nodes.findIndex(n=>n.id===id)
  return index<0?'未找到的步骤':'步骤 '+(index+1)
}

export function connectionFeedback(graph:Graph,source:string,target:string,port='') {
  const issue=connectionIssue(graph,source,target,port)
  if(!issue)return ''
  const row=graph.edges.find(e=>e.source===source && (e.port||'')===port)
  if(row && issue.includes('已连接'))return stepNumber(graph,source)+' → '+stepNumber(graph,target)+' 已连接。'
  if(row && issue.includes('出口已连到'))return ports[port]+'出口已连到'+stepNumber(graph,row.target)+'，请先断开或改选出口。'
  return issue
}
export const emptyGraph = (): Graph => ({ nodes: [], edges: [] })

export function append(graph: Graph, plugin: Plugin, source?: Block, config: Fields = {}): Graph {
  let index = graph.nodes.length + 1
  while (graph.nodes.some(n => n.id === 'n' + index)) index++
  const anchor = source || graph.nodes.at(-1)
  const position = { x: anchor ? (anchor.position?.x ?? 0) + 272 : 0, y: anchor?.position?.y ?? 0 }
  while (graph.nodes.some(n => Math.abs((n.position?.x ?? 0)-position.x)<220 && Math.abs((n.position?.y ?? 0)-position.y)<112))
    position.y += 144
  const node = { id: 'n' + index, kind: plugin.kind, position, config: { ...plugin.defaults, ...config } }
  const next = { ...graph, nodes: [...graph.nodes, node] }
  if (!source || plugin.kind === 'trigger') return next
  const port = outlets(source.kind).find(p => !p || !graph.edges.some(e => e.source === source.id && e.port === p))
  return port === undefined ? next : connect(next, source.id, node.id, port)
}

export function connectionIssue(graph:Graph, source:string, target:string, port='') {
  const from = graph.nodes.find(n => n.id === source)
  const to = graph.nodes.find(n => n.id === target)
  if (!from || !to) return '请选择现有的起点和目标节点。'
  if (source === target) return '起点与目标必须是两个不同的节点。'
  if (to.kind === 'trigger') return '开始节点只能作为起点。'
  if (!outlets(from.kind).includes(port)) return '请为起点选择有效出口。'
  const matching = graph.edges.filter(e => e.source === source && (e.port || '') === port)
  if (matching.some(e => e.target === target)) return source+' → '+target+' 已连接。'
  if (port && matching.length) return ports[port]+'出口已连到 '+matching[0].target+'，请先断开或改选出口。'
  if (graph.edges.length >= 512) return '连线已达 512 条，请先断开不需要的连接。'
  return ''
}

/** Only connected upstream nodes can repair a missing input without creating a new isolated branch. */
export function repairSources(graph: Graph, target: string) {
  const start = graph.nodes.find(n => n.kind === 'trigger')
  if (!start || start.id === target) return []
  const reachable = new Set([start.id])
  for (const id of reachable) {
    for (const edge of graph.edges) if (edge.source === id) reachable.add(edge.target)
  }
  if (reachable.has(target)) return []
  return graph.nodes.filter(n => reachable.has(n.id)).flatMap(n =>
    outlets(n.kind).filter(port => !connectionIssue(graph,n.id,target,port)).map(port => ({node:n,port})))
}

export function connect(graph: Graph, source: string, target: string, port = ''): Graph {
  if (connectionIssue(graph,source,target,port)) return graph
  const edge = { id: crypto.randomUUID(), source, target, port }
  return { ...graph, edges: [...graph.edges, edge] }
}

export function upstream(graph: Graph, id: string) {
  const seen = new Set([id])
  for (const target of seen) {
    for (const edge of graph.edges) if (edge.target === target) seen.add(edge.source)
  }
  return graph.nodes.filter(n => n.id !== id && seen.has(n.id))
}

export const editorial = ['trigger','editorial.collect','editorial.pitch','editorial.write','editorial.review','human','editorial.deliver']
export const basic = ['trigger','copy.text','human','manuscript.draft']
export function template(plugins: Plugins, name: string) {
  const kinds = name === '文案送审' ? basic : editorial
  const flow = kinds.reduce((graph, kind) => append(graph, plugins[kind], graph.nodes.at(-1),
    kind === 'editorial.collect' ? { method: name === '长稿采编' ? 'article' : 'brief', column: name } : {}
  ), emptyGraph())
  // Only newly inserted templates have prescribed positions. Reopening user coordinates is lossless.
  const columns = kinds === editorial ? 3 : 2
  return {...flow,nodes:flow.nodes.map((node,i) => ({
    ...node,position:{ x:(i % columns)*260, y:Math.floor(i/columns)*156 },
  }))}
}

export type History = { past: Graph[]; graph: Graph; future: Graph[] }
export function edit(state: History, next: Graph | 'undo' | 'redo'): History {
  const { past, graph, future } = state
  if (next === 'undo') return past.length ? { past: past.slice(0,-1), graph: past.at(-1)!, future: [graph,...future] } : state
  if (next === 'redo') return future.length ? { past: [...past,graph], graph: future[0], future: future.slice(1) } : state
  return next === graph ? state : { past: [...past.slice(-79),graph], graph: next, future: [] }
}
export function impact(graph: Graph, plugins: Plugins, pins?: Snapshot['nodes']): Effect[] {
  return graph.nodes.flatMap(node => {
    const pin = pins?.[node.id]
    const effect = pin ?? declaration(node,plugins)
    if (!effect) return []
    return pin?.subflow ? [effect,...impact(pin.subflow.graph,plugins,pin.subflow.nodes)] : [effect]
  })
}

export function writeLabels(effects: ReturnType<typeof impact>, plugins: Plugins) {
  return [...new Set(effects.filter(effect => effect.effect === 'write').map(effect => {
    if (effect.kind !== 'skill') return operationName(effect.kind,plugins[effect.kind]?.label || '未安装的步骤')
    if ('label' in effect && typeof effect.label === 'string') return effect.label
    const frozen = (effect as Pin).frozen
    const match = plugins.skill?.skills?.find(skill =>
      skill.id === frozen?.skillId && skill.version === frozen?.version)
    return match?.label || (typeof frozen?.skillId === 'string' && frozen.skillId || '本机技能')
  }))]
}

export function flowTarget(hash:string) {
  const [,,wanted,wantedRun] = hash.split('/')
  return {wanted,wantedRun}
}
