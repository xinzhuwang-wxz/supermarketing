import { graphChanges } from '../lib/flowGraphDiff'
import FlowGraphChanges from './FlowGraphChanges'
import { inputIssue } from '../lib/skillsFlowInputs'
import { useState } from 'react'
import { stepNumber,skillOf, titleOf, type Catalog,
  type Fields, type Flow, type Graph, type Plugins, type Snapshot, type Submit } from '../lib/skillsFlow'
import { Impact, InputFields, Values } from './SkillsFlowData'
import { FlowVersionAdvisory, type VersionContext } from './FlowVersionAdvisory'

export function Sharing({ catalog,flow,graph,change,submit,busy }: {
  catalog:Catalog
  flow?:Flow
  graph:Graph
  change:(graph:Graph)=>void
  submit:Submit
  busy:boolean
}) {
  const [name,setName] = useState('')
  const [data,setData] = useState<Fields>({})
  const selected = graph.datasets ?? []
  const missing = selected.filter(id => !catalog.datasets.some(d => d.id === id))
  return <div className="sf-columns">
    <section className="sf-side">
      <h3>本流程可读取的数据集</h3>
      <p>历史、偏好与运行输入默认独立。勾选后在画布添加「已授权数据集」，选定数据并保存草稿。</p>
      {!catalog.datasets.length && <p>当前账号还没有可用数据集。</p>}
      {catalog.datasets.map((d,i) => <div className="sf-item" key={d.id}>
        <label className="sf-check"><input type="checkbox" checked={selected.includes(d.id)}
          onChange={e => change({ ...graph,datasets:e.target.checked ? [...selected,d.id] : selected.filter(id => id !== d.id) })} />
        {i+1}. {d.name}</label>
        <p>来自 {catalog.flows.find(f => f.id === d.flowId)?.name || '原流程（当前不可用）'}</p>
        {d.flowId === flow?.id && <div className="sf-row">
          {['revoke','deleteDataset'].map((action) => {
            const label = action === 'revoke' ? '撤权' : '永久删除'
            return <button className="btn btn-sm btn-danger" key={action} disabled={busy} onClick={() => {
              if (window.confirm('确认'+label+'「'+d.name+'」？引用它的流程将无法继续读取。')) void submit(action,{ flowId:d.flowId,datasetId:d.id })
            }}>{label}</button>
          })}
        </div>}
      </div>)}
      {missing.map((id,i) => <button key={id} className="btn btn-sm"
        onClick={() => change({ ...graph,datasets:selected.filter(v => v !== id) })}>
        移除失效引用 {i+1}</button>)}
    </section>
    <section className="sf-side">
      <h3>共享固定数据</h3>
      {flow ? <>
        <p>同一账号的其他流程可选择读取。只填写可复用的公开资料，请勿输入凭据。</p>
        <label>数据集名称<input value={name} onChange={e => setName(e.target.value)} /></label>
        <InputFields skillFields={['title','body']} data={data} setData={setData}/>
        <button className="btn btn-primary btn-sm" disabled={busy || !name.trim() || !Object.keys(data).length || !!inputIssue(data)} onClick={() => {
          if (window.confirm('允许同一账号的其他流程引用这些数据？')) void submit('dataset',{ name,data,flowId:flow.id })
        }}>建立共享数据集</button>
      </> : <p>请先保存工作流。</p>}
    </section>
  </div>
}

export function Versions({ flow,plugins,submit,busy,dirty,stage,...context }: VersionContext & {
  flow:Flow
  plugins:Plugins
  submit:Submit
  busy:boolean
  dirty:boolean
  stage:(snapshot:Snapshot)=>void
}) {
  const params = { flowId:flow.id,revision:flow.revision }
  const active = flow.versions.find(v => v.version === flow.activeVersion)
  return <div className="sf-columns">
    <section className="sf-side">
      <h3>流程管理</h3>
      <p>{flow.name} · {active?'当前启用 v'+active.version:'未启用'}</p>
      <p>复制草稿后，请重新核对账号、数据集和子流程。副本不继承历史和启用状态。</p>
      <button className="btn btn-sm" disabled={dirty || busy} onClick={() => void submit('copy',params)}>复制流程</button>
      {dirty && <p>有未保存的编辑，请先保存。</p>}
      {active && <>
        <FlowVersionAdvisory {...context} active={active} flowId={flow.id}/>
        <h3>智能体委托 · v{active.version}</h3>
        <Impact graph={active.graph} plugins={plugins} snapshot={active} />
        {flow.grantId ? <>
          <details><summary>已授权运行 · 查看委托编号</summary>
            <input aria-label="当前委托编号" readOnly onFocus={e => e.target.select()} value={flow.grantId} />
          </details>
          <button className="btn btn-sm btn-danger" disabled={busy} onClick={() => void submit('withdraw',params)}>撤销委托</button>
        </> : <button className="btn btn-sm" disabled={busy || dirty} onClick={() => {
          if (window.confirm('允许 Agent 在当前账号运行「'+flow.name+'」v'+active.version+'，执行上述操作？')) void submit('delegate',params)
        }}>授权 Agent 运行本版</button>}
      </>}
    </section>
    <section className="sf-side">
      <h3>版本历史 · {flow.versions.length}</h3>
      {!active && <p>启用后会固定当前配置、插件和子流程版本。</p>}
      {flow.versions.slice().reverse().map(v => <details key={v.version} open={active === v}>
        <summary>v{v.version} · {v.graph.nodes.length} 个节点 {active === v && '· 正在使用'}</summary>
        {active&&active!==v&&<FlowGraphChanges graph={v.graph} plugins={plugins}
          label={'从 v'+active.version+' 改用 v'+v.version} delta={graphChanges(active.graph,v.graph,active,v)} />}
        <FlowGraphChanges graph={v.graph} plugins={plugins} label={'用 v'+v.version+' 替换已保存草稿'} delta={graphChanges(flow.draft,v.graph)}/>
        <button type="button" className="sm-btn" disabled={dirty||busy} onClick={()=>stage(v)}>载入画布对照 v{v.version}</button>
        <p>只载入本页，不会保存、启用或启动任务。</p>
        <details><summary>版本标识</summary><p>{v.digest}</p><p>流程编号 {flow.id}</p></details>
        <Impact graph={v.graph} snapshot={v} plugins={plugins} />
        {v.graph.nodes.map((node) => {
          const pin = v.nodes?.[node.id]
          return <details key={node.id}><summary>{stepNumber(v.graph,node.id)} · {titleOf(node,plugins)}</summary>
            {pin && pin.version !== plugins[node.kind]?.version && <p role="alert">请恢复「{titleOf(node,plugins)}」 v{pin.version} 后再运行本版。</p>}
            {pin?.kind === 'skill' && pin.frozen.version !== skillOf(node,plugins)?.version &&
              <p role="alert">请恢复本机技能 {String(pin.frozen.skillId)} v{String(pin.frozen.version)}。</p>}
            {pin?.subflow && <p>子流程版本 v{pin.subflow.version}</p>}
            <Values data={pin?.config ?? node.config ?? {}} />
            {pin && <Values data={pin.frozen} />}
          </details>
        })}
        {active !== v && <button className="btn btn-sm" disabled={dirty || busy} onClick={() => {
          if (window.confirm('将草稿和启用版本一并回退到 v'+v.version+'？已保存草稿将被替换，原委托失效，已有运行按原版本继续。'))
            void submit('rollback',{ ...params,version:v.version })
        }}>回退到 v{v.version}</button>}
      </details>)}
    </section>
  </div>
}
