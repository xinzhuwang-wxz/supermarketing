import RunComposition from './RunComposition'
import './MethodCanvas.css'
import { useCallback, useEffect, useRef, useState } from 'react'
import { Background, Controls, ReactFlow, useNodesState, type Node } from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { onAccountBindingChange, onAccountSelectionChange, request } from '../lib/api'
import { accountChoices } from './accountChoices'

type Point = { x: number; y: number }
type Rule = {
  input: string
  output: string
  capability: string
  example: string
  brief: string
  budget: number
  size: number
  manualCriterion: string
  criteria: string[]
  edges: [string, string][]
}
type Catalog = {
  activeVersion: number
  versions: { version: number; definition: Rule }[]
  layoutRevision: number
  positions: Record<string, Point>
}
type Account = { accountId: string; displayName: string; platform: string }
type Asset = { id: string; name: string; use: string; sku: string; variant: string }
type Product = {
  compileId: string
  definitionVersion: number
  packageVersion: number
  outputName: string
  selectionManifest: { reason: string; assetId: string }
  expressionBrief: { audience: string; rules: string; direction: string }
  mediaRecipe: { width: number; height: number; pixelBudget: number }
  acceptancePlan: { criterion: string; passed: boolean | null; evidence: string }[]
}
const labels: Record<string, string> = { source: '选择授权素材', cover: '裁切首图', review: '核对交付要求' }
const criteria: Record<string, string> = {
  'production-rights': '制作使用权',
  'decodable-image': '图片可读取',
  'pixel-budget': '像素上限',
  'square-cover': '方形首图',
}
const fields = {
  input: '输入名称',
  output: '输出名称',
  capability: '制作方式',
  example: '选材案例',
  brief: '表达要求',
  manualCriterion: '人工审核项',
} as const
const hints: Record<string, string> = {
  example: '可选，说明选择这份素材的理由',
  brief: '可选，填写本次需要突出的画面内容和表达方式',
}
const base = '/api/operating-accounts'
const post = (data: unknown, method = 'POST') => ({
  method,
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(data),
})
const err = (error: unknown) => (error instanceof Error ? error.message : '操作失败')

function TrialCover({ url, alt, linked = false }: { url: string; alt: string; linked?: boolean }) {
  const [revision, setRevision] = useState(0)
  const [failed, setFailed] = useState('')
  useEffect(() => {
    const invalidate = (event: StorageEvent) => {
      if (event.key === 'sm_material_rights_change') setRevision(value => value + 1)
    }
    window.addEventListener('storage', invalidate)
    return () => window.removeEventListener('storage', invalidate)
  }, [])

  const src = revision ? url + '?rights=' + revision : url
  if (failed === src) return <p role="alert">首图预览不可用，请核对素材和风格参考授权后重新试做。</p>
  const image = (
    <img key={src} alt={alt} style={{ maxWidth: linked ? 180 : 120 }} src={src} onError={() => setFailed(src)} />
  )
  return linked ? (
    <a target="_blank" rel="noreferrer" href={src}>
      {image}
    </a>
  ) : (
    image
  )
}

function Editor({ skill, reset }: { skill: string; reset: () => void }) {
  const box=useRef<HTMLFieldSetElement>(null)
  const [selected,select]=useState('')
  const [accounts, setAccounts] = useState<Account[]>([])
  const [account, setAccount] = useState('')
  useEffect(()=>onAccountBindingChange((id)=>{if (!account || account===id) reset()}),[account,reset])
  const [assets, setAssets] = useState<Asset[]>([])
  const [asset, setAsset] = useState('')
  const [state, setState] = useState<Catalog | null>(null)
  const [rule, setRule] = useState<Rule | null>(null)
  const [version, setVersion] = useState(0)
  const [inputName, setInputName] = useState('')
  const [nodes, setNodes, onNodesChange] = useNodesState<Node>([])
  const [edgeFrom, setEdgeFrom] = useState('review')
  const [edgeTo, setEdgeTo] = useState('cover')
  const [baseline, setBaseline] = useState<Product | null>(null)
  const [product, setProduct] = useState<Product | null>(null)
  const [status, setStatus] = useState('')
  const [busy, setBusy] = useState(false)
  function focusStep(id:string){
    select(id)
    const group=box.current?.querySelector<HTMLElement>('[data-method-step="'+id+'"]')
    if(group){
      group.scrollIntoView({ block:'nearest' })
      group.querySelector<HTMLElement>('input,select')?.focus({ preventScroll:true })
    }
  }
  const [canvas, setCanvas] = useState<{ fitView: () => Promise<boolean> }>()
  useEffect(() => {
    const map = box.current?.querySelector('.method-map')
    if (!map || !canvas) return
    const fit = new ResizeObserver(() => { void canvas.fitView() })
    fit.observe(map)
    return () => fit.disconnect()
  }, [canvas])
  const candidate=state?.versions.find(item=>item.version===version)
  const changed=!!candidate&&JSON.stringify(candidate.definition)!==JSON.stringify(rule)
  const endpoint = base + '/' + account + '/methods/' + skill
  useEffect(() => {
    let alive = true
    request<{ accounts: Account[]; active: string | null }>(base)
      .then((choices) => {
        if (!alive) return
        setAccounts(choices.accounts)
        setAccount(choices.active || '')
      })
      .catch((e) => {
        if (alive) setStatus(err(e))
      })
    return () => { alive = false }
  }, [])
  useEffect(() => {
    let alive = true
    if (account)
      Promise.all([request<Catalog>(endpoint), request<{ assets: Asset[] }>('/api/sku-library')])
        .then(([data, library]) => {
          if (!alive) return
          setAssets(library.assets)
          const last = data.versions.at(-1)!
          setState(data)
          setVersion(last.version)
          setRule(last.definition)
          setInputName(last.definition.input)
          setNodes(
            Object.entries(data.positions).map(([id, position]) => ({
              id,
              position,
              deletable: false,
              data: { label: labels[id] },
            })),
          )
        })
        .catch((e) => {
          if (alive) setStatus(err(e))
        })
    return () => {
      alive = false
    }
  }, [account, endpoint, setNodes])

  async function run(action: () => Promise<void>) {
    setBusy(true)
    setStatus('')
    try {
      await action()
    } catch (e) {
      setStatus(err(e))
    } finally {
      setBusy(false)
    }
  }
  async function save() {
    if (!state || !rule) throw new Error('请选择账号')
    if (!Number.isInteger(rule.size) || rule.size < 32 || rule.size > 2048)
      throw new Error('首图边长请填写 32 到 2048 之间的整数，单位为像素。')
    if (!Number.isInteger(rule.budget) || rule.budget < 1 || rule.budget > 16777216)
      throw new Error('像素上限请填写 1 到 16777216 之间的整数。')
    const next = await request<{ version: number }>(endpoint + '/versions', post({ parent: version, definition: rule }))
    const data = await request<Catalog>(endpoint)
    const saved = data.versions.find(item => item.version === next.version)
    if (!saved) throw new Error('未查回刚保存的方法版本，请重新打开画布核对')
    setState(data)
    setRule(saved.definition)
    setVersion(next.version)
    return next.version
  }
  return (
    <fieldset className="method-editor" ref={box} disabled={busy}>
      {account && <RunComposition key={account} account={account} skill={skill}/>}
      <div className="method-fields">
        <label className="field-label">
          方法所属账号
          <select
            className="sm-field field"
            value={account}
            onChange={(e) => {
              const id = e.target.value
              void run(async () => {
                await request(id ? base + '/' + id + '/select' : base + '/clear-selection', { method: 'POST' })
              })
            }}
          >
            <option value="">选择经营账号</option>
            {accountChoices(accounts).map(({ account:a, label }) => (
              <option key={a.accountId} value={a.accountId}>
                {label}
              </option>
            ))}
          </select>
        </label>
        {state && rule && (
          <label className="field-label">
            方法版本
            <select
              className="sm-field field"
              value={version}
              onChange={(e) => {
                if(changed&&!window.confirm('切换版本会放弃未保存的方法定义，继续吗？'))return
                const next = state.versions.find(v => v.version === Number(e.target.value))!
                setVersion(next.version)
                setRule(next.definition)
                setInputName(next.definition.input)
                setProduct(null)
              }}
            >
              {state.versions.map(v => (
                <option key={v.version} value={v.version}>
                  {v.version === state.activeVersion ? '有效' : '候选'} v{v.version}
                </option>
              ))}
            </select>
          </label>
        )}
      </div>
      {state && rule && <>
        <div className="method-map" aria-label="制作步骤画布">
          <ReactFlow
            nodes={nodes}
            onInit={api=>setCanvas(api)}
            onNodeClick={(_,node)=>focusStep(node.id)}
            edges={rule.edges.map(([source, target]) => ({ id: source + '-' + target, source, target }))}
            onNodesChange={onNodesChange}
            onConnect={(link) => {
              if (link.source && link.target && !rule.edges.some(([a, b]) => a === link.source && b === link.target))
                setRule({ ...rule, edges: [...rule.edges, [link.source, link.target]] })
            }}
            onEdgesDelete={deleted =>
              setRule({
                ...rule,
                edges: rule.edges.filter(([a, b]) => !deleted.some(e => e.source === a && e.target === b)),
              })
            }
            fitView
            minZoom={0.2}
          >
            <Background />
            <Controls />
          </ReactFlow>
        </div>
        <div className="sm-actions method-tools">
          {Object.entries(labels).map(([id,name])=><button key={id} className="sm-btn sm-btn--ghost" type="button"
            aria-pressed={id===selected} onClick={()=>focusStep(id)}>{name}</button>)}
        </div>
        <details className="method-links">
          <summary>调整制作顺序</summary>
          <label>
            起点
            <select className="sm-field" value={edgeFrom} onChange={e => setEdgeFrom(e.target.value)}>
              {Object.entries(labels).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
          </label>
          <label>
            终点
            <select className="sm-field" value={edgeTo} onChange={e => setEdgeTo(e.target.value)}>
              {Object.entries(labels).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
          </label>
          <button className="sm-btn"
            onClick={() => {
              if (!rule.edges.some(([a, b]) => a === edgeFrom && b === edgeTo)) {
                setRule({ ...rule, edges: [...rule.edges, [edgeFrom, edgeTo]] })
              }
            }}
          >
            添加连线
          </button>
          <button className="sm-btn"
            onClick={() => setRule({ ...rule, edges: rule.edges.filter(([a, b]) => a !== edgeFrom || b !== edgeTo) })}
          >
            移除连线
          </button>
        </details>
        <button
          className="sm-btn"
          onClick={() =>
            void run(async () => {
              const positions = Object.fromEntries(nodes.map(n => [n.id, n.position]))
              const result = await request<{ revision: number }>(
                endpoint + '/layout',
                post({ revision: state.layoutRevision, positions }, 'PUT'),
              )
              setState({ ...state, layoutRevision: result.revision, positions })
              setStatus('布局已保存')
            })
          }
        >
          保存布局
        </button>
        <div className="method-fields">
          <p className="skill-purpose">选材案例与表达要求会写入试做结果。留空时不添加说明，素材事实以审核记录为准。</p>
          {Object.entries(fields).map(([key, label]) => (
            <label className="field-label" key={key} data-method-step={key==='input'?'source':key==='manualCriterion'?'review':undefined}>
              {label}
              {key==='capability'?<select className="sm-field" value={rule.capability}
                onChange={event=>setRule({ ...rule,capability:event.target.value })}>
                {rule.capability!=='crop-cover'&&<option value={rule.capability} disabled>原方式不可用，请重新选择</option>}
                <option value="crop-cover">本机裁切首图</option>
              </select>:<input
                className="sm-field field"
                placeholder={hints[key]}
                maxLength={500}
                value={rule[key as keyof typeof fields]}
                onChange={e => setRule({ ...rule, [key]: e.target.value })}
              />}
            </label>
          ))}
          <label className="field-label" data-method-step="cover">
            首图边长
            <input
              className="sm-field field"
              type="number"
              min={32}
              max={2048}
              value={rule.size}
              onChange={e => setRule({ ...rule, size: Number(e.target.value) })}
            />
          </label>
          <label className="field-label">
            像素上限
            <input
              className="sm-field field"
              type="number"
              min={1}
              max={16777216}
              value={rule.budget}
              onChange={e => setRule({ ...rule, budget: Number(e.target.value) })}
            />
          </label>
        </div>
        <fieldset className="method-criteria">
          <legend>检查要求</legend>
          {Object.entries(criteria).map(([key, label]) => (
            <label key={key}>
              <input
                type="checkbox"
                checked={rule.criteria.includes(key)}
                onChange={e =>
                  setRule({
                    ...rule,
                    criteria: e.target.checked ? [...rule.criteria, key] : rule.criteria.filter(c => c !== key),
                  })
                }
              />
              {label}
            </label>
          ))}
        </fieldset>
        <button
          className="sm-btn"
          onClick={() =>
            void run(async () => {
              const next = await save()
              setStatus('已保存方法 v' + next)
            })
          }
        >
          保存候选版本
        </button>
        <div className="method-fields method-trial">
          <label className="field-label">
            试做输入名称
            <input className="sm-field field" value={inputName} onChange={(e) => {setInputName(e.target.value);setProduct(null);setBaseline(null)}} />
          </label>
          <label className="field-label">
            试做素材
            <select className="sm-field field" value={asset} onChange={(e) => {setAsset(e.target.value);setProduct(null);setBaseline(null)}}>
              <option value="">选择内容库素材</option>
              {assets.map(a => (
                <option key={a.id} value={a.id}>
                  {a.name} · {a.sku}/{a.variant} · {a.use==='production'?'可用于制作':a.use==='research'?'仅供研究':'用途待核'}
                </option>
              ))}
            </select>
          </label>
        </div>
        {changed&&<p className="skill-purpose">试做会将当前修改另存为候选，不改变有效版。</p>}
        <button
          className="sm-btn sm-btn--primary"
          disabled={!asset}
          onClick={() =>
            void run(async () => {
              setProduct(null)
              setBaseline(null)
              const frozen = changed ? await save() : version
              const candidate = await request<Product>(
                endpoint + '/compilations',
                post({ version: frozen, assetId: asset, inputName }),
              )
              if (frozen !== state.activeVersion) {
                const original = state.versions.find(v => v.version === state.activeVersion)!
                setBaseline(
                  await request<Product>(
                    endpoint + '/compilations',
                    post({ version: original.version, assetId: asset, inputName: original.definition.input }),
                  ),
                )
              }
              setProduct(candidate)
            })
          }
        >
          试做首图
        </button>
        {product && (
          <section className="method-output" aria-label="首图试做结果">
            {(changed||version!==product.definitionVersion)&&<p role="status">此处为上次试做结果，当前定义已变化。</p>}
            <h3>{product.outputName}</h3>
            <TrialCover
              linked
              alt="打开试做首图"
              url={endpoint + '/compilations/' + product.compileId + '/preview.png'}
            />
            {baseline && (
              <details>
                <summary>比较有效版与候选</summary>
                <TrialCover
                  alt="有效版首图"
                  url={endpoint + '/compilations/' + baseline.compileId + '/preview.png'}
                />
                <p>
                  有效 v{baseline.definitionVersion} · {baseline.mediaRecipe.width}px ·{' '}
                  {baseline.expressionBrief.direction || '未填写表达要求'}
                </p>
                <p>
                  候选 v{product.definitionVersion} · {product.mediaRecipe.width}px ·{' '}
                  {product.expressionBrief.direction || '未填写表达要求'}
                </p>
              </details>
            )}
            <p>
              方法 v{product.definitionVersion} · 账号包 v{product.packageVersion}
            </p>
            <p>
              选择理由 · {product.selectionManifest.reason || '未填写选材理由'}
            </p>
            <details><summary>素材与方案编号</summary>
              <p>素材 {product.selectionManifest.assetId}</p><p>编译 {product.compileId}</p>
            </details>
            <p>表达简报 · {product.expressionBrief.direction || '未填写表达要求'}</p>
            {product.expressionBrief.audience && <p>账号受众 · {product.expressionBrief.audience}</p>}
            {product.expressionBrief.rules && <p>账号规则 · {product.expressionBrief.rules}</p>}
            <p>
              图片尺寸 · {product.mediaRecipe.width} × {product.mediaRecipe.height}
            </p>
            <ul>
              {product.acceptancePlan.map(c => (
                <li key={c.criterion} data-pass={c.passed===null?'review':String(c.passed)}>
                  {criteria[c.criterion] ?? c.criterion} ·{' '}
                  {c.passed === null ? '待人工审核' : c.passed ? '通过' : '未通过'}
                  {c.criterion==='production-rights' && c.passed!==null
                    ? <details><summary>查看授权依据</summary>{c.evidence}</details>
                    : ' · '+c.evidence}
                </li>
              ))}
            </ul>
          </section>
        )}
      </>}
      {status && <p role="status">{status}</p>}
    </fieldset>
  )
}

export default function MethodCanvas({ skill }: { skill: string }) {
  const [open, setOpen] = useState(false)
  const [ownerEpoch,changeOwner]=useState(0)
  const reset=useCallback(()=>changeOwner(value=>value+1),[])
  useEffect(()=>onAccountSelectionChange(reset),[reset])
  return (
    <details className="panel" onToggle={e => setOpen(e.currentTarget.open)}>
      <summary className="panel-title">账号方法画布</summary>
      {open && <Editor key={JSON.stringify([ownerEpoch,skill])} skill={skill} reset={reset} />}
    </details>
  )
}
