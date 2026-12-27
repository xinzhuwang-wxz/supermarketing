import { useEffect, useState } from 'react'
import { request } from '../lib/api'
import ProductCatalog from './ProductCatalog'

import { readRef, productLabel, type Fact, type Ref, type Product } from '../lib/accountOverview'

function factKey(fact: Ref) {
  return JSON.stringify([fact.sku, fact.variant, fact.version])
}

export default function AccountProduct({ account, value, products: existing, onChange }: {
  account: string
  value: string
  products: Product[]
  onChange: (value: string) => void
}) {
  const [linked, setLinked] = useState<Product[]>([])
  const products = [...existing, ...linked]
  const byVariant = new Map(products.map(p => [JSON.stringify([p.sku, p.variant]), p]))
  const groups = new Map<string, Product[]>()
  for (const product of byVariant.values()) {
    const items = groups.get(product.productId) ?? []
    items.push(product)
    groups.set(product.productId, items)
  }
  const productChoices = [...groups.values()].map((items) => {
    const first = items[0]
    const label = items.length > 1 ? first.variant + ' 等 ' + items.length + ' 种规格' : first.variant
    return { value: first.productId, label: [first.name, label, 'SKU ' + first.sku].join(' · ') }
  })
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
      .then((data) => { if (!signal.aborted) setFacts(data.facts) })
      .catch(() => { if (!signal.aborted) setError('商品目录读取失败，原关联已保留。') })
    return () => controller.abort()
  }, [revision])
  function choose(key: string) {
    const next = facts?.find(item => factKey(item) === key)
    if (!next) { onChange(''); return }
    const { sku, variant, version } = next
    const mapping = byVariant.get(JSON.stringify([sku, variant]))
    onChange(JSON.stringify({ ...mapping, sku, variant, version }))
  }
  return <div>
    <h3>商品与规格</h3>
    <p>先选择商品编码、规格和资料版本。保存候选会把新商品登记到共享目录，启用后才会用于本号。</p>
    {error ? <p role="alert">{error}<button type="button" className="sm-btn" onClick={() => { setError(''); setRevision(revision + 1) }}>重试</button></p>
      : !facts ? <p role="status">正在读取商品事实…</p> : !facts.length && <p>请先在内容库登记商品编码（SKU）、规格和商品资料。</p>}
    <label>关联商品
      <select aria-label="关联商品" className="sm-field" value={selected ?? ''} onChange={e => choose(e.target.value)}>
        <option value="">未关联商品</option>
        {selected && !fact && <option value={selected}>{productLabel(value)}</option>}
        {facts?.map((item) => {
          const product = byVariant.get(JSON.stringify([item.sku, item.variant]))
          return <option key={factKey(item)} value={factKey(item)}>
            {[product?.name, item.variant, 'SKU ' + item.sku, '资料 v' + item.version].filter(Boolean).join(' · ')}
          </option>
        })}
      </select>
    </label>
    {ref && !ref.variantId && <>
      <label>归属商品主体<select className="sm-field" value={ref.productId ?? ''} onChange={(e) => {
        const target = products.find(p => p.productId === e.target.value)
        onChange(JSON.stringify({ ...ref, productId: target?.productId, name: target?.name }))
      }}>
        <option value="">新建商品主体</option>
        {productChoices.map(p => <option key={p.value} value={p.value}>{p.label}</option>)}
      </select></label>
      {!ref.productId && <label>商品主体名称<input className="sm-field" maxLength={120} required value={ref.name ?? ''}
        onChange={e => onChange(JSON.stringify({ ...ref, name: e.target.value }))}/></label>}
    </>}
    {fact && <p>{fact.fact}<br/>来源 · {fact.source}</p>}
    {ref?.productId && ref.variantId && <ProductCatalog account={account} key={ref.variantId} productId={ref.productId}
      selected={ref} facts={facts ?? []} products={products} onChange={onChange}
      onLinked={item => setLinked(list => [...list, item])} />}
    {newer && <p role="status">目录已有更新的商品资料，当前仍引用 v{fact.version}。请核对后再更新。</p>}
    {facts && ref && !fact && <p role="alert">原商品资料暂时不可用，请核对编码、规格和版本。</p>}
  </div>
}
