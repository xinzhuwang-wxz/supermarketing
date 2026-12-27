import { useEffect, useState } from 'react'
import { request } from '../lib/api'
import ProductCatalog from './ProductCatalog'

import { readRef, productLabel, type Fact, type Ref, type Product } from '../lib/accountOverview'

function factKey(fact: Ref) {
  return JSON.stringify([fact.sku, fact.variant, fact.version])
}

export default function AccountProduct({ account, value, products: existing, onChange }: {
  account: string
  value: string; products: Product[]; onChange: (value: string) => void
}) {
  const [linked, setLinked] = useState<Product[]>([])
  const products = [...existing, ...linked]
  const [facts, setFacts] = useState<Fact[]>()
  const [error, setError] = useState('')
  const [revision, setRevision] = useState(0)
  const ref = readRef(value)
  const selected = ref && factKey(ref)
  const fact = facts?.find(item => factKey(item) === selected)
  const newer = fact && facts?.some(f => f.sku === fact.sku && f.variant === fact.variant && f.version > fact.version)
  useEffect(() => {
    const controller = new AbortController()
    const signal = controller.signal
    request<{ facts: Fact[] }>('/api/sku-library', { signal })
      .then(data => { if (!signal.aborted) setFacts(data.facts) })
      .catch(() => { if (!signal.aborted) setError('商品目录读取失败，原关联已保留。') })
    return () => controller.abort()
  }, [revision])
  function choose(key: string) {
    const next = facts?.find(item => factKey(item) === key)
    if (!next) { onChange(''); return }
    const { sku, variant, version } = next
    const mapping = products.find(p => p.sku === sku && p.variant === variant)
    onChange(JSON.stringify({ ...mapping, sku, variant, version }))
  }
  return <div>
    <h3>经营主体与商品</h3>
    <p>按商品事实版本关联本号。首次归属将在保存候选时登记到共享商品目录，账号启用后才采用这份关联。</p>
    {error ? <p role="alert">{error}<button type="button" className="sm-btn" onClick={() => { setError(''); setRevision(revision + 1) }}>重试</button></p>
      : !facts ? <p role="status">正在读取商品事实…</p> : !facts.length && <p>商品目录暂无事实。可先在内容库登记 SKU 和变体。</p>}
    <label>关联商品
      <select aria-label="关联商品" className="sm-field" value={selected ?? ''} onChange={e => choose(e.target.value)}>
        <option value="">未关联商品</option>
        {selected && !fact && <option value={selected}>{productLabel(value)}</option>}
        {facts?.map(item => <option key={factKey(item)} value={factKey(item)}>{item.sku} · {item.variant} · 事实 v{item.version}</option>)}
      </select>
    </label>
    {ref && (ref.variantId ? <details>
      <summary>{productLabel(value)}</summary>
      <p>主体 ID {ref.productId}<br/>变体 ID {ref.variantId}</p>
    </details> : <>
      <label>归属商品主体<select className="sm-field" value={ref.productId ?? ''} onChange={e => {
        const target = products.find(p => p.productId === e.target.value)
        onChange(JSON.stringify({ ...ref, productId: target?.productId, name: target?.name }))
      }}>
        <option value="">新建商品主体</option>
        {[...new Map(products.map(p => [p.productId, p])).values()].map(p =>
          <option key={p.productId} value={p.productId}>{p.name} · {p.productId.slice(0, 8)}</option>)}
      </select></label>
      {!ref.productId && <label>商品主体名称<input className="sm-field" maxLength={120} required value={ref.name ?? ''}
        onChange={e => onChange(JSON.stringify({ ...ref, name: e.target.value }))}/></label>}
    </>)}
    {fact && <p>{fact.fact}<br/>来源 · {fact.source}</p>}
    {ref?.productId && ref.variantId && <ProductCatalog account={account} key={ref.variantId} productId={ref.productId}
      selected={ref} facts={facts ?? []} products={products} onChange={onChange}
      onLinked={item => setLinked(list => [...list, item])} />}
    {newer && <p role="status">目录已有较新事实，当前仍引用 v{fact.version}。请核对后再更新。</p>}
    {facts && ref && !fact && <p role="alert">目录中未找到原事实，请核对版本。</p>}
  </div>
}
