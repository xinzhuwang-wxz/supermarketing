import { useEffect, useRef, useState } from 'react'
import { onAccountSelectionChange, ApiError, request } from '../lib/api'
import './AuthorProducts.css'

type Photo = { id: string; name: string; source: string }
type Product = { sku: string; variant: string; version: number; fact: string; source: string; images: Photo[] }
type Materials = { product: string; media: string[]; mediaTags: Record<string, string> }
type Props = Materials & { accountId: string; platform: string; onChange: (patch: Partial<Materials>) => void }
const btn = 'btn btn-sm'
const base = window.location.pathname.replace(/\/index\.html$/, '').replace(/\/$/, '')
const explain = (e: unknown) => e instanceof Error ? e.message : '商品库暂不可用，请重试'

/** An explicit choice of shared SKU facts and production images for the current account. */
export default function AuthorProducts(props: Props) {
  return <details className="author-products">
    <summary>从商品库选取资料和配图</summary>
    <Picker key={props.accountId} {...props} />
  </details>
}

function Picker({ accountId, platform, product, media, mediaTags, onChange }: Props) {
  const [items, setItems] = useState<Product[]>()
  const [selection, setSelection] = useState<Product[]>([])
  const [photos, setPhotos] = useState<string[]>([])
  const [query, setQuery] = useState('')
  const [switchNeeded, setSwitchNeeded] = useState(false)
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const [replace, setReplace] = useState(false)
  const controller = useRef<AbortController | null>(null)
  const root = '/api/author-products/' + encodeURIComponent(accountId)
  const relevant = items?.filter(row => [row.sku, row.variant, row.fact].join(' ').toLowerCase().includes(query.trim().toLowerCase())) ?? []
  const facts = selection.map(row => row.sku + '（' + row.variant + '） ' + row.fact).join('\n')
  const combine = (next: string) => [!replace && product.trim(), next].filter(Boolean).join('\n')
  const length = combine(facts).length
  const tooMany = media.length + photos.length > 32
  const chosenPhotos = selection.flatMap(row => row.images)
  const canApply = selection.length > 0 && length <= 4000 && !tooMany
  useEffect(() => {
    function invalidate() {
      controller.current?.abort()
      setItems(undefined)
      setSelection([])
      setPhotos([])
      setNotice('')
      setError('')
      setBusy(false)
      setSwitchNeeded(false)
    }
    const stopSelection = onAccountSelectionChange(invalidate)
    return () => {
      controller.current?.abort()
      stopSelection()
    }
  }, [])
  async function run(task: (signal: AbortSignal) => Promise<void>) {
    if (busy) return
    const ctl = new AbortController()
    controller.current = ctl
    setBusy(true)
    setError('')
    setNotice('')
    try { await task(ctl.signal) }
    catch (e) {
      if (!ctl.signal.aborted) {
        setError(explain(e))
        if (e instanceof ApiError && e.status === 403 && e.message.includes('经营账号')) setSwitchNeeded(true)
      }
    } finally { if (!ctl.signal.aborted) setBusy(false) }
  }
  function load() {
    setSelection([]); setPhotos([]); setItems(undefined); setQuery('')
    void run(async (signal) => {
      const data = await request<{ products: Product[] }>(root, { signal })
      if (!signal.aborted) { setItems(data.products); setSwitchNeeded(false) }
    })
  }
  async function selectAccount() {
    setBusy(true)
    try {
      await request('/api/operating-accounts/' + encodeURIComponent(accountId) + '/select', { method: 'POST' })
      load()
    } catch (e) { setError(explain(e)); setBusy(false) }
  }
  function toggle(row: Product) {
    setNotice(''); setError('')
    if (selection.includes(row)) {
      setSelection(selection.filter(r => r !== row))
      setPhotos(photos.filter(id => !row.images.some(photo => photo.id === id)))
    } else setSelection([...selection, row])
  }
  function apply() {
    void run(async (signal) => {
      const result = await request<Materials>(root + '/apply', {
        method: 'POST', headers: { 'Content-Type':'application/json' }, signal,
        body: JSON.stringify({
          products: selection.map(({ sku,variant,version }) => ({ sku,variant,version })), images: photos, confirmed: true,
        }),
      })
      if (signal.aborted) return
      onChange({ product: combine(result.product), media: [...new Set([...result.media, ...media])],
        mediaTags: { ...mediaTags, ...result.mediaTags } })
      setNotice('已填入 ' + selection.length + ' 件商品和 ' + result.media.length + ' 张图片。请保存配置后再生成。')
      setSelection([]); setPhotos([]); setReplace(false)
    })
  }
  return <fieldset disabled={busy}>
    <p>选择商品规格和最多三张图片。仅展示工作区共享且获准用于制作的商品图。</p>
    <div className="ap-actions">
      {switchNeeded ? <button type="button" className={btn} onClick={selectAccount}>切换到本账号并读取</button> :
        <button type="button" className={btn} onClick={load}>{busy ? '正在处理…' : items ? '刷新商品库' : '读取商品库'}</button>}
      {items && <small>{selection.length} / {items.length} 件已选 · {photos.length} / 3 张图片</small>}
    </div>
    {items && !items.length && <p>商品库为空。请在「内容库」登记商品编码和规格。</p>}
    {!!items?.length && <>
      <input type="search" className="field" aria-label="搜索商品或变体" placeholder="搜索商品、变体或卖点" value={query} onChange={e=>setQuery(e.target.value)} />
      <div className="ap-rows">
        {!relevant.length && <small>没有匹配的商品</small>}
        {relevant.map(row=><div key={JSON.stringify([row.sku,row.variant])} className="ap-row">
          <label><input type="checkbox" checked={selection.includes(row)} onChange={()=>toggle(row)} />
            <strong>{row.sku} · {row.variant}</strong><small>版本 {row.version}</small></label>
          <p>{row.fact}</p><small>来源 · {row.source} · 可选图片 {row.images.length} 张</small>
          {selection.includes(row) && (!row.images.length ? <p>可只用商品资料创作，当前没有可用的商品图。</p> :
            <div className="ap-photos">{row.images.map((photo)=>{
              const index=photos.indexOf(photo.id)
              return <button type="button" key={photo.id} aria-pressed={index>=0} disabled={index<0 && photos.length>=3}
                title={photo.name + ' · ' + photo.source}
                onClick={()=>setPhotos(index<0 ? [...photos,photo.id] : photos.filter(id=>id!==photo.id))}>
                <img loading="lazy" alt={photo.name} src={base+root+'/images/'+photo.id} />
                {index>=0 && <span>{index+1}</span>}
              </button>
            })}</div>)}
        </div>)}
      </div>
    </>}
    {!!selection.length && <div className="ap-confirm">
      <strong>核对本次创作资料</strong><p>{facts}</p>
      {!!product && <label><input type="checkbox" checked={replace} onChange={e=>setReplace(e.target.checked)} />替换已填商品资料，默认追加</label>}
      <div className="ap-actions">
        {!!chosenPhotos.length && <button type="button" className={btn} onClick={()=>{
          const first = selection.flatMap(row => row.images.slice(0,1))
          setPhotos([...new Set([...first,...chosenPhotos].map(photo=>photo.id))].slice(0,3))
        }}>按商品顺序选图，最多三张</button>}
        {photos.length>0 && <button type="button" className={btn} onClick={()=>setPhotos([])}>清除选图</button>}
      </div>
      {photos.map((id,i)=><p key={id}>{i+1}. {chosenPhotos.find(p=>p.id===id)?.name}</p>)}
      {length>4000 && <p role="alert">商品资料共 {length} 字，超过 4000 字，请精简或减少商品。</p>}
      {tooMany && <p role="alert">配图合计超过 32 张，请先移除部分图片。</p>}
      <p>选图会按编号复制到内容库并排在已有素材前。{platform === 'xiaohongshu' ? '小红书商品挂载取决于店铺的小程序绑定和商品权限。' : ''}应用资料不会挂载商品，请在官方发布页确认权限并手动选择。</p>
      <button type="button" className={btn+' btn-primary'} disabled={!canApply} onClick={apply}>确认用于创作</button>
    </div>}
    {error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
  </fieldset>
}
