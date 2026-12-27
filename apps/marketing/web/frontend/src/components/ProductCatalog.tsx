import { useEffect, useRef, useState } from 'react'
import { formText } from '../lib/inputText'
import { request } from '../lib/api'
import { pendingCommandKey, readPendingCommand, storePendingCommand } from '../lib/pendingCommand'
import type { Fact, Product, Ref } from '../lib/accountOverview'
import ProductReferences from './ProductReferences'
import './ProductCatalog.css'

type Variant = Fact & { variantId: string }
type Observation = {
  id: string
  variantId: string
  kind: 'price' | 'stock'
  value: string
  currency?: string
  channel: string
  source: string
  observedAt: string
  validUntil: string
  recordedAt: string
  missingReason?: string
  state: 'confirmed' | 'pending' | 'superseded' | 'expired' | 'missing'
  confirmation?: { actor: string; evidence: string; confirmedAt: string }
}
type ShopSku = {
  variantId: string
  system: string
  shop: string
  externalSku: string
  evidence: string
  actor: string
  revision: number
  current: boolean
  confirmedAt: string
}
type Snapshot = { shopSkus?: ShopSku[]; version: number; actor: string; created: string; variants: Variant[]; observationIds: string[] }
type Catalog = {
  checkedAt: string
  productId: string
  name: string
  variants: Variant[]
  history: Snapshot[]
  shopSkus: ShopSku[]
  observations: Observation[]
  factsDigest: string
}
type Sample = {
  kind: string
  name: string
  owner: string
  location: string
  sku: string
  variant: string
  availability: string
  start?: string
  end?: string
  reservations: {
    start: string
    end: string
    quantity: number
  }[]
  revision: number
  id: string
}
type Props = {
  account: string
  productId: string
  selected: Ref
  facts: Fact[]
  products: Product[]
  onChange: (value: string) => void
  onLinked: (item: Product) => void
}
const states = { confirmed: '已确认', pending: '待人工确认', superseded: '已有更新', expired: '已过期', missing: '缺失' }
const label = (o: Observation) => (o.kind === 'price' ? '售价 ' : '可售库存 ') +
  (o.value ? o.value + (o.currency ? ' ' + o.currency : ' 件') : '缺失 · ' + o.missingReason)
const date = (value: string) => new Date(value).toLocaleString('zh-CN', { hour12: false })
const factKey = (v: Fact) => JSON.stringify([v.sku, v.variant])

export default function ProductCatalog(props: Props) {
  return <CatalogEditor key={JSON.stringify([props.account, props.productId])} {...props} />
}

function CatalogEditor({ account, productId, selected, facts, products, onChange, onLinked }: Props) {
  const base = '/api/operating-accounts/' + account + '/package/catalog/' + productId
  const [data, setData] = useState<Catalog>()
  const [samples, setSamples] = useState<Sample[]>()
  const [sampleError, setSampleError] = useState(false)
  const [revision, setRevision] = useState(0)
  const [choice, setChoice] = useState(selected.variantId)
  const [kind, setKind] = useState<'price' | 'stock'>('price')
  const [picked, setPicked] = useState<string[]>([])
  const [busy, setBusy] = useState(false)
  const [reading, setReading] = useState(true)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [missing, setMissing] = useState(false)
  const [clock, tick] = useState(Date.now)
  const alive = useRef(true)
  const current = data?.variants.find(v => v.variantId === choice) ?? data?.variants[0]
  const available = data?.observations.filter(o => o.variantId === current?.variantId) ?? []
  const mappings = data?.shopSkus.filter(m => m.variantId === current?.variantId) ?? []
  const actual = samples?.filter(s => s.kind === 'sample' && s.sku === current?.sku && s.variant === current.variant)
  const unlinked = facts.filter((f, index) => facts.findIndex(other => factKey(other) === factKey(f)) === index &&
    !products.some(p => p.sku === f.sku && p.variant === f.variant) &&
    !data?.variants.some(v => v.sku === f.sku && v.variant === f.variant))
  useEffect(() => {
    alive.current = true
    const controller = new AbortController()
    const { signal } = controller
    request<Catalog>(base, { signal }).then((value) => {
      if (signal.aborted) return
      if (value.productId !== productId) throw Error('目录与所选商品不一致')
      setData(value)
      tick(Date.now())
    }).catch((e) => { if (!signal.aborted) { setData(undefined); setError(e.message) } })
      .finally(() => { if (!signal.aborted) setReading(false) })
    request<Sample[]>('/api/capture/resources', { signal }).then((items) => { if (!signal.aborted) setSamples(items) })
      .catch(() => { if (!signal.aborted) setSampleError(true) })
    return () => { alive.current = false; controller.abort() }
  }, [base, productId, revision])
  useEffect(() => {
    const deadlines = [...(data?.observations.map(o => Date.parse(o.validUntil)) ?? []),
      ...(samples?.flatMap(s => [Date.parse(s.start ?? ''), Date.parse(s.end ?? '')]) ?? [])].filter(t => t > clock)
    if (!deadlines.length) return
    const timer = setTimeout(() => tick(Date.now()), Math.min(2147483647, Math.max(0, Math.min(...deadlines) - Date.now() + 10)))
    return () => clearTimeout(timer)
  }, [clock, data, samples])
  function reload() {
    setReading(true)
    setError('')
    setSamples(undefined)
    setSampleError(false)
    setRevision(value => value + 1)
  }
  async function save(body: object, success: string, done?: (result: Product) => void) {
    if (busy || reading) return
    setBusy(true)
    setError('')
    setMessage('')
    try {
      const signature = await pendingCommandKey('sm_catalog', [base, body])
      if (!alive.current) return
      const commandId = readPendingCommand(signature) ?? crypto.randomUUID()
      storePendingCommand(signature, commandId)
      const result = await request<Product>(base, { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...body, commandId }) })
      storePendingCommand(signature, null)
      if (!alive.current) return
      done?.(result)
      setMessage(success)
      reload()
    } catch (cause) {
      if (alive.current) setError(cause instanceof Error ? cause.message : '结果待核实，请刷新目录后查回原记录')
    } finally { if (alive.current) setBusy(false) }
  }
  function state(o: Observation) {
    return o.state !== 'superseded' && o.state !== 'missing' && Date.parse(o.validUntil) <= clock ? 'expired' : o.state
  }
  const outdated = picked.filter(id => !data?.observations.some(o => o.id === id && state(o) === 'confirmed'))
  function chooseVariant(v: Variant, catalogVersion?: number) {
    onChange(JSON.stringify({ productId, variantId: v.variantId, name: data?.name, sku: v.sku, variant: v.variant,
      version: v.version, catalogVersion }))
  }
  return <details className="product-catalog" open={!!selected.catalogVersion}>
    <summary>商品目录 · {data?.variants.length ?? '…'} 种规格{selected.catalogVersion && ' · 本号引用第 ' + selected.catalogVersion+' 版'}</summary>
    <fieldset disabled={busy || reading}>
      <div className="sm-actions">
        <button type="button" className="sm-btn" onClick={reload}>刷新目录与样品</button>
        {(busy || reading) && <span role="status">正在核对…</span>}
      </div>
      {error && <p role="alert">{error}</p>}
      {message && <p role="status">{message}</p>}
      {data && current && <>
        <p>工作区共享此目录。更新目录后，需保存并启用账号设置才能变更引用。</p>
        <label>查看商品规格<select aria-label="查看商品规格" value={current.variantId}
          onChange={(e) => { setChoice(e.target.value); setMissing(false); setKind('price') }}>
          {data.variants.map(v => <option key={v.variantId} value={v.variantId}>{v.sku} · {v.variant}{v.variantId === selected.variantId ? '（本号）' : ''}</option>)}
        </select></label>
        <p>{current.fact ? '事实 v' + current.version + ' · ' + current.fact + ' · 来源 ' + current.source : '缺少原事实，请核对商品库'}</p>
        {current.version && (current.variantId !== selected.variantId || current.version !== selected.version || selected.catalogVersion) &&
          <button type="button" className="sm-btn" onClick={() => chooseVariant(current)}>仅引用当前规格的商品事实</button>}
        <div className="catalog-summary" aria-label="当前商品情况">
          {(['price', 'stock'] as const).map((key) => {
            const latest = available.filter(o => o.kind === key && o.state !== 'superseded')
            return <div key={key}><strong>{key === 'price' ? '售价' : '可售库存'}</strong>
              {!latest.length && <p>暂无数据</p>}
              {latest.map(o => <p key={o.id}>{o.channel} · {label(o)}<br/><span data-state={state(o)}>{states[state(o)]}</span></p>)}
            </div>
          })}
          <div><strong>实物样品</strong>
            <p>{sampleError ? '资源目录读取失败' : !actual ? '读取中…' : !actual.length ? '暂无登记' : actual.length + ' 份登记'}</p>
          </div>
        </div>
        <ProductReferences account={account} product={productId} variant={current.variantId} revision={data.checkedAt + ':' + clock}/>
        <details key={current.variantId}><summary>更新售价或库存</summary>
          <form onSubmit={(e) => {
            e.preventDefault()
            const form = e.currentTarget
            const values = new FormData(form)
            const input = Object.fromEntries(values)
            void save({ ...input, kind, variantId: current.variantId, observedAt: new Date(formText(values, 'observedAt')).toISOString(),
              validUntil: new Date(formText(values, 'validUntil')).toISOString() }, '已保存，请在「记录与确认」中核对来源',
            () => { form.reset(); setMissing(false); setKind('price') })
          }}>
            <div className="catalog-fields">
              <label>记录类型<select value={kind} onChange={e => setKind(e.target.value as typeof kind)}>
                <option value="price">售价</option><option value="stock">可售库存</option>
              </select></label>
              <label>渠道或地点<input required name="channel" maxLength={300} placeholder="例如，上海店"/></label>

              {kind === 'price' && <label>币种<select name="currency">{['CNY','USD','EUR','HKD'].map(c => <option key={c}>{c}</option>)}</select></label>}
            </div>
            <label><input type="checkbox" checked={missing} onChange={e => setMissing(e.target.checked)}/>来源缺少数值</label>
            {missing ? <label>缺失原因<input required name="missingReason" maxLength={300}/></label>
              : <label>{kind === 'price' ? '售价金额' : '可售件数'}<input key={kind} name="value"
                required type="number" min="0" step={kind === 'price' ? '0.01' : '1'}/></label>}
            <div className="catalog-fields">
              <label>来源凭据<input required name="source" maxLength={300} placeholder="单据、报表或核实记录"/></label>
              <label>来源更新时间<input type="datetime-local" required name="observedAt"/></label>
              <label>有效至<input type="datetime-local" required name="validUntil"/></label>
            </div>
            <button className="sm-btn sm-btn--primary">保存记录</button>
          </form>
        </details>
        <details><summary>记录与确认 · {available.filter(o=>state(o)==='pending').length} 条待确认</summary>
          <p>未经确认的数据只用于内部核对。对外引用前须核对渠道、来源、时效和最新版本。库存为零时不可宣称现货。</p>
          {available.map(o => <section key={o.id}>
            <strong>{o.channel} · {label(o)} · {states[state(o)]}</strong>
            <p>{o.source}<br/>来源更新 {date(o.observedAt)} · 取得 {date(o.recordedAt)}<br/>有效至 {date(o.validUntil)}</p>
            <details><summary>查看记录编号</summary><p>{o.id}</p></details>
            {o.confirmation && <p>{o.confirmation.actor} 于 {date(o.confirmation.confirmedAt)} 确认 · {o.confirmation.evidence}</p>}
            {state(o) === 'pending' && <form onSubmit={(e) => {
              e.preventDefault()
              void save({ observationId: o.id, ...Object.fromEntries(new FormData(e.currentTarget)) }, '已经确认这条记录')
            }}>
              <label>确认人<input required name="actor" maxLength={300}/></label>
              <label>确认依据<input required name="evidence" maxLength={300}/></label>
              <button className="sm-btn">确认这条记录</button>
            </form>}
          </section>)}
        </details>
        <details><summary>样品可用时间与预约</summary>
          <p>按拍摄资源目录查询。实际占用以预约结果为准。</p>
          {!sampleError && actual?.map(s => <p key={s.id}>{s.name} · {s.owner} · {s.location} · v{s.revision}<br/>
            {s.availability === 'disabled' ? '停用' : s.availability === 'pending' ? '待确认'
              : s.end && Date.parse(s.end) <= clock ? '窗口已过' : s.start && Date.parse(s.start) > clock ? '尚未开始' : '可申请预约'}
            {s.start && s.end && ' · ' + date(s.start) + ' 至 ' + date(s.end)}
            {s.reservations.map((r, i) => <span key={i}><br/>已预约 {date(r.start)} 至 {date(r.end)} · {r.quantity} 件</span>)}</p>)}
        </details>
        {unlinked.length > 0 && <details><summary>关联已有商品编码</summary>
          <form onSubmit={(e) => {
            e.preventDefault()
            const next = unlinked[Number(new FormData(e.currentTarget).get('index'))]
            if (next) void save({ sku: next.sku, variant: next.variant, version: next.version }, '变体已登记', (item) => {
              onLinked(item); setChoice(item.variantId)
            })
          }}>
            <label>未关联规格<select name="index" required defaultValue="">
              <option value="">请选择</option>
              {unlinked.map((f, i) => <option key={factKey(f)} value={i}>{f.sku} · {f.variant} · {f.fact}</option>)}
            </select></label>
            <button className="sm-btn">确认归入「{data.name}」</button>
          </form>
        </details>}
        <details key={'shops-' + current.variantId}>
          <summary>店铺商品编码 · {mappings.filter(m => m.current).length} 个有效</summary>
          <p>再次确认会替换同一来源、同一店铺的旧编码。已保存的目录版本仍保留原记录。</p>
          {mappings.map(m => <section key={JSON.stringify([m.system, m.shop, m.revision])}>
            <strong>{m.system} · {m.shop} · {m.externalSku}</strong>
            <p>{m.current ? '有效' : '历史'} · v{m.revision} · {m.actor} · {date(m.confirmedAt)}<br/>{m.evidence}</p>
          </section>)}
          <form onSubmit={(e) => {
            e.preventDefault()
            const form = e.currentTarget
            void save({ ...Object.fromEntries(new FormData(form)), variantId: current.variantId, factsDigest: data.factsDigest },
              '已确认店铺 SKU', () => form.reset())
          }}>
            <div className="catalog-fields">
              <label>来源系统<input required name="system" maxLength={300}/></label>
              <label>店铺名称<input required name="shop" maxLength={300}/></label>
              <label>外部 SKU<input required name="externalSku" maxLength={300}/></label>
              <label>确认人<input required name="actor" maxLength={300}/></label>
            </div>
            <label>确认依据<input required name="evidence" maxLength={300}/></label>
            <button className="sm-btn">确认店铺编码</button>
          </form>
        </details>
        <details><summary>保存商品目录版本</summary>
          <form onSubmit={(e) => {
            e.preventDefault()
            void save({ ...Object.fromEntries(new FormData(e.currentTarget)), factsDigest: data.factsDigest,
              expected: data.history[0]?.version ?? 0, observationIds: picked }, '版本已保存，请到「目录历史版本」选择引用', () => setPicked([]))
          }}>
            <p>将保存全部规格的商品事实。勾选要引用的售价或库存。</p>
            {data.variants.map(v => <section key={v.variantId}>
              <p>{v.sku} · {v.variant} · 事实 v{v.version} · {v.fact} · {v.source}</p>
              {data.observations.filter(o => o.variantId === v.variantId && state(o) === 'confirmed').map(o =>
                <label key={o.id}><input type="checkbox" checked={picked.includes(o.id)}
                  onChange={e => setPicked(e.target.checked ? [...picked, o.id] : picked.filter(id => id !== o.id))}/>
                {o.channel} · {label(o)} · 至 {date(o.validUntil)}</label>)}
            </section>)}
            <label>目录确认人<input name="actor" required maxLength={300}/></label>
            {!!outdated.length && <p role="alert">已选观察中有 {outdated.length} 条已失效，请重新核对。
              <button type="button" className="sm-btn" onClick={() => setPicked([])}>清空所选观察</button>
            </p>}
            <p>{picked.length ? '本次固定 ' + picked.length + ' 条观察。' : '仅保存商品事实。要在作品中引用价格或库存，请勾选已确认的记录。'}</p>
            <button className="sm-btn" disabled={!!outdated.length}>确认保存 {data.variants.length} 种规格</button>
          </form>
        </details>
        <details><summary>目录历史版本 · {data.history.length} 版</summary>
          {data.history.map(s => <section key={s.version}>
            <strong>目录 v{s.version} · {s.actor} · {date(s.created)}{s.version === selected.catalogVersion && ' · 本号引用'}</strong>
            {s.variants.map(v => <div key={v.variantId}>
              <p>{v.sku} · {v.variant} · 事实 v{v.version} · {v.fact || '原事实待核对'} · {v.source}
                {data.variants.find(item => item.variantId === v.variantId)?.version !== v.version && ' · 事实已变化'}</p>
              {s.shopSkus?.filter(m => m.variantId === v.variantId).map(m =>
                <p key={JSON.stringify([m.system, m.shop])}>{m.system} · {m.shop} · {m.externalSku} · v{m.revision}</p>)}
              {data.observations.filter(o => o.variantId === v.variantId && s.observationIds.includes(o.id)).map(o =>
                <p key={o.id}>{o.channel} · {label(o)} · {states[state(o)]} · {o.source} · 有效至 {date(o.validUntil)}</p>)}
              {v.fact && <button className="sm-btn" type="button" onClick={() => chooseVariant(v, s.version)}>
                引用第 {s.version} 版 · {v.variant}</button>}
            </div>)}
          </section>)}
          <p>历史版本供查阅和试用。对外使用前请复核时效，并单独确认发布权限。</p>
        </details>
      </>}
    </fieldset>
  </details>
}
