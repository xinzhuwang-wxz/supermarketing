import { scalarText } from '../lib/inputText'
import { channels } from '../lib/manuscripts'
import { IconPlus, IconSearch } from './icons'
import { NodeIcon } from './SkillsFlowElements'
import { flowProfiles, useEditorialDirectory } from '../lib/editorialProfile'
import SkillsFlowProfile from './SkillsFlowProfile'
import EditorialAccess from './EditorialAccess'
import { useRef, useState } from 'react'
import { operationName,stepNumber,append, caption, connect, connectionFeedback,
  declaration, outlets, ports, repairSources, skillIssue, skillOf, titleOf, upstream,
  type Block, type Catalog, type Fields, type Graph, type Plugins } from '../lib/skillsFlow'

const hints: Record<string,string> = {
  skill:'仅执行下方列出的本机确定性处理。请核对权限和输入字段。',
  trigger:'从这里接收本次运行输入。每个流程只放一个开始节点。',
  condition:'比较输入字段，分别连接满足和否则两条路径。',
  loop:'分别连接循环体和出口。循环体末端要连回这里。',
  merge:'把并行分支连到这里，等待所有到达的分支汇合。',
  human:'暂停运行，等待人员核对本次输入后继续。',
  dataset:'先在「数据共享」中勾选数据集，再从下方引用。',
  subflow:'选用其他已启用的流程。启用本流程时会固定调用的版本。',
  'copy.text':'留空的字段从上游读取。可直接填写标题和正文。',
  'manuscript.draft':'写入平台待审稿，后续由人审阅。',
  'editorial.collect':'在「运行」中填写原文，或在「公开来源」启用一个订阅并填入此节点。',
}
const choices: Record<string,Record<string,string>> = {
  platform:Object.fromEntries(Object.entries(channels).map(([key, channel]) => [key, key === 'wechat-oa' ? '微信公众号' : channel.label])),
  method:{brief:'基础简报 · 原文核对',article:'长稿采编 · 插件与模型'},
  mode:{full:'综合',observe:'仅查新',follow:'跟进'},
}
type Props = {
  graph: Graph; plugins: Plugins; catalog: Catalog; generation:number|null; flowId?: string; selected?: Block
  change: (next:Graph) => void; select: (id:string,focus?:boolean) => void
  busy:boolean; announce:(message:string)=>void; issue?:string
}
const sections:Record<string,string[]> = {
  '常用节点':['trigger','skill','copy.text','manuscript.draft','human'],
  '栏目采编':['editorial.collect','editorial.pitch','editorial.write','editorial.review','editorial.deliver'],
  '流程控制':['condition','merge','loop','subflow','dataset'],
}
export function NodeLibrary({ graph,plugins,selected,change,select,busy,announce }: Props) {
  const [query,search] = useState('')
  const [attach,setAttach] = useState(true)
  const term = query.toLowerCase().trim()
  const items = Object.values(plugins).filter(p => (p.label+operationName(p.kind,p.label)+p.kind).toLowerCase().includes(term)
    || p.skills?.some(s => (s.label+s.id).toLowerCase().includes(term)))
  const full = graph.nodes.length >= 128
  const skillCount = plugins.skill?.skills?.filter(s => s.available).length ?? 0
  const matches=term?plugins.skill?.skills?.filter(s=>(s.label+' '+s.id).toLowerCase().includes(term)):[]
  function add(kind:string,skillId?:string){
    const next=append(graph,plugins[kind],attach?selected:undefined,skillId?{ skillId }:{})
    const added=next.nodes.at(-1)!
    change(next);select(added.id,true)
    const edge=next.edges.find(e=>e.target===added.id)
    announce('已添加 '+titleOf(added,plugins)+'。'+(edge?'已连接 '+stepNumber(next,edge.source)+' → '+stepNumber(next,edge.target)+'。':
      kind==='trigger'?'请继续添加下一步。':attach&&selected?'上游没有可用出口，请核对连线。':'请选择上游节点。'))
    search('')
  }
  const groups = { ...sections,'更多能力':items.map(p => p.kind).filter(k => !Object.values(sections).flat().includes(k)) }
  return <>
    <label className="sf-search"><IconSearch size={16}/><input type="search" aria-label="搜索节点" placeholder="搜索节点或技能" value={query} onChange={e => search(e.target.value)} /></label>
    {selected && <label className="sf-check"><input type="checkbox" checked={attach} onChange={e => setAttach(e.target.checked)} />
      接到 {stepNumber(graph,selected.id)} {titleOf(selected,plugins)} 后</label>}
    {full && <p role="alert">最多可添加 128 个节点，请移除多余节点或拆分子流程。</p>}
    {busy && <p role="status">正在核对请求，完成后可编辑节点。</p>}
    {!items.length && <p>没有匹配的节点，请换个关键词。</p>}
    {!!matches?.length&&<div className="sf-list">
      <h4>匹配的技能 · {matches.length}</h4>
      {matches.map(skill=><button type="button" key={skill.id} className="sf-option" disabled={busy||full||!skill.available}
        onClick={()=>add('skill',skill.id)}>
        <NodeIcon kind="skill"/><span>{skill.label}{!skill.available&&<small>{skill.reason||'暂不可用'}</small>}</span>
        <small>{skill.effect==='write'?'保存结果':'仅读取'}</small><IconPlus size={15}/>
      </button>)}
    </div>}
    {Object.entries(groups).map(([title,kinds]) => {
      const choices = kinds.map(k => plugins[k]).filter(p => items.includes(p))
      return choices.length > 0 && <div className="sf-list" key={title}>
        <h4>{title}</h4>
        {choices.map(plugin => <button key={plugin.kind} className="sf-option"
          title={hints[plugin.kind] || plugin.label} aria-label={operationName(plugin.kind,plugin.label)}
          disabled={busy || full || (plugin.kind === 'skill' ? !skillCount : plugin.kind === 'trigger' && graph.nodes.some(n => n.kind === 'trigger'))}
          onClick={()=>add(plugin.kind)}>
          <NodeIcon kind={plugin.kind}/>
          <span>{operationName(plugin.kind,plugin.label)}
            {plugin.kind === 'skill' && !skillCount && <small>请先在技能中心检查配置</small>}
          </span>
          <small>{plugin.kind === 'skill' ? skillCount+' 项' : plugin.kind==='manuscript.draft' ? '稿库' : ''}</small>
          <IconPlus size={15}/>
        </button>)}
      </div>
    })}
  </>
}

export function Scalar({ name,value,update }: { name:string; value:unknown; update:(value:unknown)=>void }) {
  if (typeof value === 'boolean') return <select aria-label={name} value={scalarText(value)} onChange={e => update(e.target.value === 'true')}>
    <option value="true">是</option><option value="false">否</option></select>
  if (typeof value === 'number') return <input aria-label={name} type="number" value={value} onChange={e => update(Number(e.target.value))} />
  return <textarea aria-label={name} rows={['正文','原文摘录'].includes(name) ? 5 : 2}
    value={scalarText(value)} onChange={e => update(e.target.value)} />
}

export function KindPicker({ value,update }: { value:unknown; update:(value:unknown)=>void }) {
  return <select aria-label="值类型" value={typeof value} onChange={e => update(e.target.value === 'boolean' ? true : e.target.value === 'number' ? 0 : '')}>
    <option value="string">文字</option><option value="boolean">是或否</option><option value="number">数字</option>
  </select>
}

function ProfilePicker({ account, adapter, selected, choose,changeMethod }: {
  changeMethod:(id:string)=>void
  account: string
  adapter: string
  selected: string
  choose: (id: string) => void
}) {
  const { directory, error, refresh } = useEditorialDirectory(account)
  if (error) return <p role="alert">{error} <button type="button" className="btn btn-sm" onClick={refresh}>重新载入插件</button></p>
  if (!directory) return <p>正在读取采编插件…</p>
  const profiles = flowProfiles(directory, adapter)
  const current = profiles.find(p => p.id === selected)
  return <>
    <label>采编方法<select value={adapter} onChange={e=>changeMethod(e.target.value)}>
      {Object.entries(choices.method).filter(([id])=>id===adapter || flowProfiles(directory,id).some(p=>!p.unavailable))
        .map(([id,text])=><option key={id} value={id}>{text}</option>)}
    </select></label>
    <label>采编插件<select style={{ minWidth: 0, maxWidth: '100%' }} value={selected} onChange={e => choose(e.target.value)}>
      {!current && <option disabled value={selected}>未安装或不适用</option>}
      {profiles.map(p => <option key={p.id} value={p.id} disabled={p.unavailable}>{p.name}{p.unavailable?' · 不可用':''}</option>)}
    </select></label>
    {current?.unavailable || !current ? <p role="alert">此账号无法使用当前采编方式。请核对平台或选择已安装的采编方式。</p> :
      <SkillsFlowProfile key={selected} accountId={account} method={selected} />}
  </>
}

function Config({selected:node,catalog,generation,flowId,graph,plugins,patch}: Props & {selected:Block; patch:(v:Partial<Block>)=>void}) {
  const plugin = declaration(node,plugins)
  const skill = skillOf(node,plugins)
  const issue = skillIssue(node,plugins)
  const config = { ...plugin?.defaults,...node.config }
  const child = catalog.flows.find(f => f.id === config.flowId)
  function update(key:string,value:unknown) {
    const next:Fields = { ...config,[key]:value }
    if (key === 'flowId') next.version = 0
    if (key === 'method' || (key === 'profileId' && value === config.method)) delete next.profileId
    if (key === 'method' || key === 'profileId') Object.assign(next,{model:'',snapshot:'',preferenceRevision:0})
    patch({ config:next })
  }
  return <>
    {hints[node.kind] && <p>{hints[node.kind]}</p>}
    {config.method === 'article' && (!catalog.accountId ? <a href="#/accounts">选择经营账号后设置长稿授权</a> : flowId ? <EditorialAccess key={JSON.stringify([catalog.accountId,flowId,node.id,config.method,config.profileId])} accountId={catalog.accountId} bindingGeneration={generation} flowId={flowId} config={config} update={next => patch({config:next})} /> :
      <p>先保存草稿，再为该流程授权所选采编插件和选定模型。授权后保存并校验。</p>)}
    {!plugin && <p role="alert">此节点不可用，请恢复原能力或替换后校验。</p>}
    {Object.entries(config).map(([key,value]) => {
      if (node.kind === 'editorial.collect' && key === 'profileId') return null
      if (node.kind === 'editorial.collect' && ['snapshot','preferenceRevision','model'].includes(key))
        return config.method === 'article' && value ? key!=='preferenceRevision'?
          <details key={key}><summary>{caption(key)}</summary><p>{scalarText(value)}</p></details>:
          <p key={key}>{caption(key)} · {scalarText(value)}</p> : null
      const label = caption(key)
      if (key==='feed') return <details key={key}>
        <summary>{value?'已指定订阅':'仅使用输入材料'} · 订阅设置</summary>
        <p>在「公开来源」选择订阅，可直接填入这个节点。</p>
        <Scalar name="订阅编号（可选）" value={value} update={v=>update(key,v)}/>
      </details>
      if(key==='primarySkill') return <details key={key}>
        <summary>主技能 · {value?'已指定':'沿用账号设置'}</summary>
        <p>其他账号技能作为参考。</p>
        <Scalar name={label} value={value} update={v=>update(key,v)}/>
      </details>
      const set = (v:unknown) => update(key,v)
      if (node.kind === 'skill' && key === 'skillId') return <div className="sf-field" key={key}>
        <label>选择技能<select value={scalarText(value)} onChange={(e) => {
          const id = e.target.value
          if (Object.keys(node.mapping || {}).length && !window.confirm('更换技能会清空当前节点的字段映射，继续？')) return
          patch({ config:{ ...config,skillId:id },mapping:{} })
        }}>
          <option value="">请选择已安装的技能</option>
          {value && !skill ? <option value={scalarText(value)} disabled>原技能已缺失</option> : null}
          {plugin?.skills?.map(item => <option key={item.id} value={item.id} disabled={!item.available}>
            {item.label}{item.available ? '' : ' · '+(item.reason || '待配置')}
          </option>)}
        </select></label>
        {issue && <p role="alert">{issue}</p>}
        {skill?.description && <p>{skill.description}</p>}
      </div>
      if (key === 'flowId') return <label key={key}>子流程<select value={scalarText(value)} onChange={e => set(e.target.value)}>
        <option value="">请选择</option>
        {catalog.flows.filter(f => f.id !== flowId && f.activeVersion).map(f => <option value={f.id} key={f.id}>{f.name}</option>)}
      </select></label>
      if (node.kind === 'subflow' && key === 'version') return <label key={key}>版本<select value={Number(value)} onChange={e => set(Number(e.target.value))}>
        <option value={0}>启用时固定当前版本</option>
        {child?.versions.map(v => <option key={v.version} value={v.version}>v{v.version}</option>)}</select></label>
      if (key === 'datasetId') return <label key={key}>已授权数据集<select value={scalarText(value)} onChange={e => set(e.target.value)}>
        <option value="">请选择</option>
        {catalog.datasets.filter(d => graph.datasets?.includes(d.id)).map((d,i) => <option value={d.id}
          key={d.id}>{i+1}. {d.name}</option>)}
      </select></label>
      if (node.kind === 'editorial.collect' && key === 'method') return <div className="sf-field" key={key}>
        {catalog.accountId ? <ProfilePicker key={JSON.stringify([catalog.accountId, value])} account={catalog.accountId}
          adapter={scalarText(value)} selected={scalarText(config.profileId) || scalarText(value)}
          changeMethod={set} choose={id => update('profileId', id)} /> : <p>选择经营账号后可核对采编方式。</p>}
      </div>
      if (choices[key]) return <label key={key}>{label}<select value={scalarText(value)} onChange={e => set(e.target.value)}>
        {Object.entries(choices[key]).map(([v,text]) => <option key={v} value={v}>{text}</option>)}</select></label>
      return <div key={key} className="sf-field">
        <div className="sf-row">{label}{key === 'equals' && <KindPicker value={value} update={set} />}</div>
        <Scalar name={label} value={value} update={set} />
      </div>
    })}
    {plugin && <details open={!!skill}><summary>输入输出与权限</summary>
      <p>输入 {plugin.inputs.map(caption).join('、') || '上游数据'} · 输出 {plugin.outputs.map(caption).join('、') || '节点结果'}</p>
      <p>{plugin.effect === 'write' ? '写入' : '读取'} · {plugin.permissions.map(caption).join('、') || '无需额外权限'} · {node.kind.startsWith('editorial.') ? '模型费用按所选路由核对' : '每次 ¥'+plugin.cost}</p>
      <p>失败后暂停，请到「记录」查看原因。</p>
    </details>}
  </>
}

function FieldChoice({ label,value,options,update }:{
  label:string
  value:string
  options:string[]
  update:(key:string)=>void
}) {
  const [custom,change]=useState(false)
  return <>
    <label>{label}<select value={custom?'__manual':value} onChange={(e)=>{
      const manual=e.target.value==='__manual'
      change(manual)
      update(manual?'':e.target.value)
    }}>
      <option value="">请选择</option>
      {options.map(key=><option key={key} value={key}>{caption(key)}</option>)}
      <option value="__manual">自定义字段…</option>
    </select></label>
    {custom && <label>自定义{label}<input value={value} onChange={e=>update(e.target.value)}/></label>}
  </>
}

function Mapping({ selected:node,graph,plugins,patch }: Props & { selected:Block; patch:(v:Partial<Block>)=>void }) {
  const [field,setField] = useState('')
  const [from,setFrom] = useState('input')
  const [output,setOutput] = useState('')
  const sources = upstream(graph,node.id)
  const mapping = node.mapping ?? {}
  const source = sources.find(n => n.id === from)
  const inputs=declaration(node,plugins)?.inputs||[]
  const suggested=[...new Set([...inputs,'title','body','characterCount','sources','stories'])]
  const outputs=source?declaration(source,plugins)?.outputs:undefined
  function describe(path:string){
    const [id,key]=path.split('.')
    const prior=sources.find(n=>n.id===id)
    const label=id==='input'?'本次输入':prior?titleOf(prior,plugins)+' '+stepNumber(graph,prior.id):id
    return label+' · '+caption(key)
  }
  return <details>
    <summary>数据映射 · {Object.keys(mapping).length}</summary>
    <p>默认合并上游数据，同名字段以后到的值为准。手动映射可覆盖同名值。</p>
    {Object.entries(mapping).map(([key,value]) => <div key={key} className="sf-row">{describe(value)} → {caption(key)}
      <button className="btn btn-sm" onClick={() => { const next = { ...mapping }; delete next[key]; patch({ mapping:next }) }}>移除映射</button>
    </div>)}
    <label>取值来源<select value={from} onChange={(e) => {setFrom(e.target.value);setOutput('')}}>
      <option value="input">本次运行输入</option>
      {sources.map(n =>
        <option key={n.id} value={n.id}>{stepNumber(graph,n.id)} · {titleOf(n,plugins)}</option>)}
    </select></label>
    <FieldChoice key={from} label="来源字段" options={outputs?.length?outputs:suggested} value={output} update={setOutput}/>
    <FieldChoice label="写入字段" options={inputs.length?inputs:suggested} value={field} update={setField}/>
    <button className="btn btn-sm" disabled={!field.trim() || !output.trim() || (from !== 'input' && !source)}
      onClick={() => {patch({ mapping:{ ...mapping,[field.trim()]:from+'.'+output.trim() } });setField('');setOutput('')}}>
      {Object.hasOwn(mapping,field.trim()) ? '替换映射' : '添加映射'}</button>
  </details>
}

export function Inspector(props: Props & { selected:Block }) {
  const { graph,plugins,selected:node,change,select,busy,issue,announce } = props
  const [target,setTarget] = useState('')
  const choices = outlets(node.kind)
  const freePorts = choices.filter(p => p && !graph.edges.some(e => e.source === node.id && e.port === p))
  const [port,setPort] = useState(freePorts[0] || choices[0])
  const [from,setFrom] = useState('')
  const [lineMessage,report] = useState('')
  const [moveError,movementError] = useState('')
  const connections = useRef<HTMLDetailsElement>(null)
  const upstreamOptions = repairSources(graph,node.id)
  const selectedSource = upstreamOptions.find(o => o.node.id+':'+o.port === from)
  const position = node.position ?? { x:graph.nodes.indexOf(node)*272,y:0 }
  const issueHere = issue && !upstreamOptions.length
  const reason = target ? connectionFeedback(graph,node.id,target,port) : ''
  const links = graph.edges.filter(e => e.source === node.id || e.target === node.id)
  const canLink = graph.nodes.some(n => n !== node && n.kind !== 'trigger')
  function patch(v:Partial<Block>) {
    change({ ...graph,nodes:graph.nodes.map(n => n.id === node.id ? { ...n,...v } : n) })
  }
  function link(source:string,end:string,outlet:string) {
    const problem = connectionFeedback(graph,source,end,outlet)
    if (problem) {report(problem);return}
    change(connect(graph,source,end,outlet))
    const message = '已连接 '+stepNumber(graph,source)+' → '+stepNumber(graph,end)+'。'
    setTarget('')
    setFrom('')
    if (source === node.id) {
      const remaining = freePorts.find(p => p !== outlet)
      if (remaining) setPort(remaining)
      report(message)
      connections.current?.querySelector('select')?.focus({ preventScroll:true })
    } else {
      select(node.id,true)
      announce(message+'请重新校验。')
    }
  }
  return <>
    {busy && <p role="status">正在核对请求，完成后可编辑节点。</p>}
    {issueHere && <p tabIndex={-1} data-sf-issue className="sf-node-problem">{stepNumber(graph,node.id)} · {issue}</p>}
    {!!upstreamOptions.length && <div className="sf-repair">
      <p className="sf-node-problem" id="sf-repair-reason">{stepNumber(graph,node.id)} · {issue || '尚未连到开始节点。'}</p>
      <label>连接上游
        <select data-sf-repair aria-describedby="sf-repair-reason" disabled={busy} value={selectedSource ? from : ''}
          onChange={e => setFrom(e.target.value)}>
          <option value="">选择上游节点和出口</option>
          {upstreamOptions.map(({ node:n,port:p }) =>
            <option key={n.id+':'+p} value={n.id+':'+p}>{stepNumber(graph,n.id)} · {titleOf(n,plugins)} {ports[p]}</option>)}
        </select>
      </label>
      <button className="btn btn-sm" disabled={busy || !selectedSource}
        onClick={() => selectedSource && link(selectedSource.node.id,node.id,selectedSource.port)}>补上连线</button>
    </div>}
    <label>节点名称<input value={node.label ?? ''} placeholder={titleOf(node,plugins)}
      onChange={e => patch({ label:e.target.value })} /></label>
    <Config {...props} patch={patch} />
    <details open={!!issue||!!freePorts.length||!links.length} ref={connections}>
      <summary>节点连线</summary>
      {links.map(e => <div className="sf-row" key={e.id}>
        <button type="button" className="sm-btn sm-btn--ghost sf-link-focus"
          onClick={()=>select(e.source===node.id?e.target:e.source,true)}>
          {stepNumber(graph,e.source)} {ports[e.port || '']} → {stepNumber(graph,e.target)}
        </button>
        <button className="btn btn-sm" disabled={busy} onClick={() => {
          change({ ...graph,edges:graph.edges.filter(v => v !== e) })
          report('已断开 '+stepNumber(graph,e.source)+' → '+stepNumber(graph,e.target)+'。可撤销或重新连接。')
          if (e.source === node.id) {setTarget(e.target);setPort(e.port || '')}
          connections.current?.querySelector('summary')?.focus()
        }}>断开</button>
      </div>)}
      {!!freePorts.length && <p id="sf-outlets">待连接出口 · {freePorts.map(p => ports[p]).join('、')}</p>}
      {choices.length > 1 && <label>分支出口<select data-sf-repair={issueHere && freePorts.length ? true : undefined}
        aria-describedby={freePorts.length ? 'sf-outlets' : undefined} value={port} onChange={(e) => {setPort(e.target.value);report('')}}>
        {choices.map(p => <option key={p} value={p}>{ports[p]}</option>)}</select></label>}
      <label>连接到<select disabled={busy || !canLink} value={target} onChange={(e) => {setTarget(e.target.value);report('')}}>
        <option value="">选择目标节点</option>
        {graph.nodes.filter(n => n !== node && n.kind !== 'trigger').map(n =>
          <option key={n.id} value={n.id}>{stepNumber(graph,n.id)} · {titleOf(n,plugins)}</option>)}
      </select></label>
      {!canLink && <p>还没有可连接的目标。请从节点库添加下一步。</p>}
      {!!reason && <p role="alert">{reason}</p>}
      <button className="btn btn-sm" disabled={busy || !target || !!reason} onClick={() => link(node.id,target,port)}>添加连线</button>
      <p role="status">{lineMessage}</p>
    </details>
    <Mapping {...props} patch={patch} />
    <div className="sf-row sf-move">移动
      {(['左','上','下','右'] as const).map((dir,i) => <button className="btn btn-sm" key={dir} aria-label={'向'+dir+'移动'} disabled={busy}
        onClick={() => {
          const next = { x:position.x+[-32,0,0,32][i],y:position.y+[0,-32,32,0][i] }
          if (Math.abs(next.x)>1e7 || Math.abs(next.y)>1e7) {movementError('已到画布边界，请换个方向移动。');return}
          movementError('')
          patch({ position:next })
        }}>{dir}</button>)}
    </div>
    {moveError && <p role="alert">{moveError}</p>}
    <p className="sf-position" aria-live="polite">位置 · X {Math.round(position.x)} · Y {Math.round(position.y)}</p>
    <button className="btn btn-sm btn-danger" disabled={busy} onClick={() => {
      change({ ...graph,nodes:graph.nodes.filter(n => n !== node),edges:graph.edges.filter(e => e.source !== node.id &&
        e.target !== node.id) })
      select('',true)
      announce('已删除 '+titleOf(node,plugins)+' 及其连线。可用撤销恢复。')
    }}>删除节点及连线</button>
  </>
}
