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
  skills?: string; examples?: string; counterexamples?: string
  goal?: string; audience?: string; rules?: string[]; feedbackMode?: string
}

export type Facets = { platform: string; brand: string; group: string }
export const emptyFacets: Facets = { platform: '', brand: '', group: '' }

type AssetOption = {
  id: string
  name: string
  version: number
  sku?: string
  variant?: string
}

export function assetChoices(assets: AssetOption[]) {
  const labels = assets.map(asset => [asset.name, 'v' + asset.version, asset.variant,
    asset.sku && 'SKU ' + asset.sku].filter(Boolean).join(' · '))
  const totals = new Map<string, number>()
  const seen = new Map<string, number>()
  for (const label of labels) totals.set(label, (totals.get(label) ?? 0) + 1)
  return assets.map(({ id }, index) => {
    const label = labels[index]
    const order = (seen.get(label) ?? 0) + 1
    seen.set(label, order)
    return { id, label: totals.get(label) === 1 ? label : label + ' · 第 ' + order + ' 份' }
  })
}

// Match only explicit service failures. Never rewrite stored account or editorial text.
const accountErrors = new Map([
  ['绑定代次已变更，请刷新经营账号', '账号绑定已更换，请刷新账号列表并确认当前身份。'],
  ['绑定代次已变更，原操作已拒绝', '账号绑定已更换，原授权不能再使用。请核对当前权限。'],
  ['账号或写权代次已变更，请重新盘点', '账号或排期管理权限已变化，请刷新排期记录后再确认。'],
  ['旧领取停点与当前绑定代次不同，请回切人工', '停止原入口后账号已重新绑定，请改为人工交付。'],
  ['当前写权阶段不接受此动作', '排期管理方式已变化，请刷新后选择可用操作。'],
  ['原操作盘点有变更，请刷新后确认', '排期记录已更新，请刷新后再确认。'],
])

export function accountError(message: string) {
  return accountErrors.get(message) ?? message
}
