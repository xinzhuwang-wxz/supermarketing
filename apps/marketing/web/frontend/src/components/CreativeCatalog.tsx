import { useEffect, useState } from 'react'
import { request } from '../lib/api'

type Observation = {
  id: string
  channel: string
  kind: 'price' | 'stock'
  value: string
  currency?: string
  state: string
  source: string
  validUntil: string
  observedAt: string
  confirmation: { actor: string; evidence: string; confirmedAt: string }
}
type Scope = {
  name: string
  sku: string
  variant: string
  variantId: string
  productId: string
  catalogVersion: number
  activePackage?: boolean
  runPackage?: boolean
  packageVersion: number
  catalogActor: string
  factVersion: number
  observations: Observation[]
}
export type CatalogUse = {
  catalogClaims?: Scope & { text: string; index: number }
  catalogCheck?: { ready: boolean; issues: string[]; checkedAt: string }
}

const date = (s: string) => new Date(s).toLocaleString('zh-CN', { hour12: false })
const label = (o: Observation) => o.channel + ' · ' + (o.kind === 'price' ? '售价 ' + o.value + ' ' + o.currency : '可售库存 ' + o.value + ' 件')
function ScopeTitle({ item }: { item: Scope }) {
  return <p>{item.name} · {item.sku} · {item.variant} · 事实 v{item.factVersion}<br/>
    目录第 {item.catalogVersion} 版 · {item.catalogActor} 确认</p>
}
function ObservationSource({ item }: { item: Observation }) {
  return <p>来源 {item.source} · 更新于 {date(item.observedAt)}<br/>
    {item.confirmation.actor} 于 {date(item.confirmation.confirmedAt)} 确认 · {item.confirmation.evidence}<br/>
    有效至 {date(item.validUntil)}</p>
}

export function CreativeCatalogUse({ catalogClaims: item, catalogCheck: check, head }: CatalogUse & { head: boolean }) {
  if (!item || !check) return null
  return <section className="creative-claims">
    <strong>正文第 {item.index + 1} 段 · 商品目录引用</strong>
    <ScopeTitle item={item}/>
    <p>{item.text}</p>
    {!head && <p>这是历史版本，原引用和交接凭据保留。新交付须使用当前版本。</p>}
    {check.ready ? <p>引用核对通过 · {date(check.checkedAt)}</p>
      : <p role="alert">{check.issues.join('。')}。{head && '本版暂停批准与新交付，请在局部修订中换用或移除目录引用，再重新审阅。'}</p>}
    <details><summary>查看本次引用和确认依据</summary>
      {item.observations.map(o => <div key={o.id}><strong>{label(o)}</strong>
        <ObservationSource item={o}/></div>)}
      <details><summary>查看引用记录</summary>
        <p>账号规则第 {item.packageVersion} 版</p>
        <small>商品 {item.productId} · 规格 {item.variantId}</small>
        {item.observations.map(o=><p key={o.id}>记录 {o.id}</p>)}
      </details>
    </details>
  </section>
}

export function CreativeCatalogPicker({ account, work, run, revise = false, previous }: {
  account: string
  work: string
  run: string
  revise?: boolean
  previous?: CatalogUse['catalogClaims']
}) {
  const [expanded, setExpanded] = useState(revise)
  const [choices, setChoices] = useState<Scope[]>()
  const [error, setError] = useState('')
  const [version, setVersion] = useState('')
  const [remove, setRemove] = useState(false)
  const [revision, reload] = useState(0)
  const [selected, setSelected] = useState<string[]>([])
  const preferred = choices?.find(item => item.activePackage && item.observations.some(o => o.state === 'confirmed'))
  const scope = choices?.find(item => String(item.packageVersion) === version) ?? (revise ? preferred : undefined) ?? choices?.[0]
  const chosen = scope?.observations.filter(item => selected.includes(item.id)) ?? []
  const omitted = previous?.observations.filter(old => !chosen.some(item =>
    item.kind === old.kind && item.channel === old.channel)) ?? []
  useEffect(() => {
    if (!expanded) return
    const controller = new AbortController()
    const { signal } = controller
    request<{ accountId: string; runId: string; choices: Scope[] }>('/api/creatives/works/' + work + '/runs/' + run + '/catalog', { signal })
      .then((data) => {
        if (signal.aborted) return
        if (data.accountId !== account || data.runId !== run) throw Error('请核对原账号和执行记录')
        setChoices(data.choices)
      }).catch((e) => { if (!signal.aborted) setError(e.message) })
    return () => controller.abort()
  }, [expanded, account, work, run, revision])
  return <details className="creative-wide creative-claims" open={revise}
    onToggle={(event) => { if (event.currentTarget.open) setExpanded(true) }}>
    <summary>目录价格与库存{selected.length ? ' · 已选 ' + selected.length + ' 条' : ' · 按需引用'}</summary>
    {previous ? <p>原第 {previous.index + 1} 段 · {previous.text}<br/>请勾选新版需要保留和换用的全部观察。修改后须重审。</p>
      : <p>勾选后会在正文末尾加入渠道和数值。未选的价格与库存不会写入成品。</p>}
    {previous && <label><input type="checkbox" name="removeCatalog" value="true" checked={remove}
      onChange={(e) => { setRemove(e.target.checked); setSelected([]) }}/>移除原目录段落，保留其余正文</label>}
    {!remove && <>
      {error ? <p role="alert">{error} <button type="button" className="sm-btn" onClick={() => { setError(''); reload(n => n + 1) }}>重试</button></p>
        : !choices ? <p>正在读取此账号包的目录…</p> : !scope ? <p>此规格没有可引用的价格或库存。
          <a href="#/profile?package=account" target="_blank" rel="noreferrer">前往账号包核对品牌与商品</a></p>
          : <>
            <label>目录版本<select className="sm-field" name="catalogPackageVersion" value={scope.packageVersion} onChange={(e) => {
              setVersion(e.target.value); setSelected([])
            }}>{choices.map(c => <option key={c.packageVersion} value={c.packageVersion}>
                {c.activePackage ? '当前生效' : '制作时使用'} · 目录第 {c.catalogVersion} 版 · 账号规则第 {c.packageVersion} 版
              </option>)}</select></label>
            <ScopeTitle item={scope}/>
            {!scope.observations.some(o => o.state === 'confirmed') && <p role="alert">此版本的观察均已失效。
              请切到生效版本，或到 <a href="#/profile?package=account" target="_blank" rel="noreferrer">品牌与商品</a> 确认新值、保存目录并启用候选。</p>}
            {scope.observations.map(o => <div key={o.id}>
              <label><input type="checkbox" name="catalogObservationIds" value={o.id} checked={selected.includes(o.id)}
                disabled={o.state !== 'confirmed'} onChange={e => setSelected(e.target.checked ? [...selected, o.id] : selected.filter(id => id !== o.id))}/>
              {label(o)}{o.state !== 'confirmed' && (o.state === 'expired' ? ' · 已过期' : ' · 已失效，请更新目录')}</label>
              <ObservationSource item={o}/>
            </div>)}
          </>}
      {chosen.length > 0 && <p className="creative-claim-preview">新版末段 · {chosen.map(label).join('；')}。</p>}
      {!!chosen.length && !!omitted.length && <label key={selected.join(',')}>
        <input type="checkbox" required/>确认从新版移除 {omitted.map(label).join('、')}
      </label>}
      {choices && <button type="button" className="sm-btn" onClick={() => {
        setChoices(undefined); setSelected([]); setVersion(''); reload(n => n + 1)
      }}>重新读取目录并清空选择</button>}
    </>}
  </details>
}
