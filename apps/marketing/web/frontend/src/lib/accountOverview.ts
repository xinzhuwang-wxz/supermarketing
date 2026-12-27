export type Product = { productId: string; name: string; variantId: string; sku: string; variant: string }
export type Fact = { sku: string; variant: string; version: number; fact: string; source: string }
export type Ref = { catalogVersion?: number } & Partial<Product> & Pick<Fact, 'sku' | 'variant' | 'version'>

export function readRef(value: string): Ref | undefined {
  if (!value) return
  try { return JSON.parse(value) } catch { return }
}
export function productLabel(value: string) {
  const ref = readRef(value)
  return ref ? [ref.name || '待指定主体', ref.sku, ref.variant, '事实 v' + ref.version, ref.catalogVersion && '目录 v' + ref.catalogVersion].filter(Boolean).join(' · ') : '未关联'
}
export type Overview = {
  version: number; brand: string; group: string; positioning: string; deliveryMode: string
  goal?: string; audience?: string; rules?: string[]; feedbackMode?: string
}

export type Facets = { platform: string; brand: string; group: string }
export const emptyFacets: Facets = { platform: '', brand: '', group: '' }
