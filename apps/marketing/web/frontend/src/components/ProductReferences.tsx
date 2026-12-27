import { useEffect, useState } from 'react'
import { request } from '../lib/api'

type Citation = {
  workId: string; versionId: string; number: number; campaignId: string | null; head: boolean; title: string
  handed: boolean; variantId: string; catalogVersion: number; packageVersion: number
  paragraph: number; text: string; observationIds: string[]; issues: string[]
}

type Props = {
  account: string; product: string; revision: string; variant?: string
}
export default function ProductReferences(props: Props) {
  return <References key={JSON.stringify([props.account, props.product, props.revision])} {...props} />
}
function References({ account, product, revision, variant }: Props) {
  const [items, setItems] = useState<Citation[]>()
  const [error, setError] = useState('')
  const [reload, setReload] = useState(0)
  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    request<{ accountId: string; productId: string; items: Citation[] }>(
      '/api/operating-accounts/' + account + '/package/catalog/' + product + '/references', { signal },
    ).then(data => {
      if (signal.aborted) return
      if (data.accountId !== account || data.productId !== product) throw Error('商品或账号已变化，请刷新')
      setItems(data.items)
    }).catch(e => { if (!signal.aborted) setError(e.message) })
    return () => controller.abort()
  }, [account, product, revision, reload])
  const rows = items?.filter(row => !variant || row.variantId === variant) ?? []
  const affected = rows.filter(row => row.head && row.issues.length)
  const other = rows.filter(row => !row.head || !row.issues.length)
  function entry(row: Citation) {
    return <section key={row.versionId}>
      <strong>{row.title} · 作品 v{row.number} · {row.head ? '当前' : '历史'}{row.handed && ' · 已交接'}</strong>
      <p>引用账号包 v{row.packageVersion} · 目录 v{row.catalogVersion} · 正文第 {row.paragraph} 段</p>
      {row.issues.length ? <p className="catalog-change">{row.issues.join('。')}</p> : <p>{row.text}</p>}
      {row.campaignId && <a className="sm-btn" href={'#/ideas/campaign/' + row.campaignId + '/' + row.workId + '/' + row.versionId}>
        {row.head && row.issues.length ? '修订本版引用' : row.handed ? '查回原版交接' : '查看引用版本'}
      </a>}
    </section>
  }
  return <div className="catalog-references">
    <div className="sm-actions">
      <strong>{variant ? '本号本变体' : '本号本商品'} · {items ? affected.length + ' 篇待核对' : '作品引用'}</strong>
      <button type="button" className="sm-btn sm-btn--ghost" onClick={() => { setItems(undefined); setError(''); setReload(n => n + 1) }}>刷新引用</button>
    </div>
    {error ? <p role="alert">{error}</p> : !items ? <p>核对中…</p> : !rows.length ? <p>暂无作品引用价格或库存。</p> : <>
      {!!affected.length && <p>已交接记录保留。请先确认新观察、冻结目录并启用相应账号包，再换用新值或移除原引用，生成新版重审。</p>}
      {affected.map(entry)}
      {!!other.length && <details><summary>其他引用和历史版本 · {other.length} 版</summary>{other.map(entry)}</details>}
    </>}
  </div>
}
