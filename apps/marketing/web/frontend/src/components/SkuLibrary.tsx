import { assetSummary, batchTitle, transformationLabel, libraryError } from './libraryModel'
import { accountChoices } from './accountChoices'
import { AssetChecks, FrameCrop, type IndexState } from './AssetChecks'
import AssetTemplates from './AssetTemplates'
import { IconImage, IconMusic, IconVideo, IconFile } from './icons'
import { cycleDialogFocus } from '../lib/navigationFocus'
import { useAssetSearch } from './AssetSearch'
import AssetNeighbors, { type Neighbor, type NeighborView } from './AssetNeighbors'
import { useCallback, useEffect, useRef, useState } from 'react'
import type { FormEvent, PointerEvent, Ref } from 'react'
import './SkuLibrary.css'
import AssetKnowledge, { EvidencePosition, type Evidence, type Knowledge } from './AssetKnowledge'
import { ApiError, onAccountBindingChange, onAccountSelectionChange, request } from '../lib/api'
import CaptureBriefs from './CaptureBriefs'
import AssetIntake, { type Batch } from './AssetIntake'
import type { MaterialDrafts, MaterialOwner } from '../lib/materialUpload'

export type LibrarySection = 'files' | 'rights' | 'capture' | 'booking'
export type SectionProps = {
  section: LibrarySection
  navigate: (next:LibrarySection, shot?:string)=>void
  focusShot?: string
  onUnbooked: (count:number)=>void
}

const api = '/api/sku-library'
type Fact = { sku: string; variant: string; fact: string; version: number; source: string }
type Asset = {
  id: string
  sku: string
  variant: string
  version: number
  fact_version: number
  name: string
  visibility:'workspace'|'accounts'
  owner: string|null
  readers: string[]
  aclVersion: number
  mime: string
  digest: string
  use: string
  source: string
  revoked: number
  parent: string | null
  search?: {
    source: 'ledger' | 'rebuilt' | 'index'
    assetVersion: number
    purposes: { purpose: string; usage: string; revision: number; decision: string; fragment: number | null }[]
  }
  labels: string[]
  anchors?: Pick<Evidence, 'version' | 'region' | 'seconds'>[]
  decisions: string[]
  accessVersion?: string
  measurement?: string
  analysisError?: string
  transform: string
  batch: string
}
type Ledger = IndexState & {
  viewer?:string|null
  generation?:number|null
  facts: Fact[]
  assets: Asset[]
  batches: Batch[]
}
function assetPreview(asset:Asset,ledger:Ledger) {
  if(asset.revoked || !asset.accessVersion || !/^image\/(png|jpeg|webp|gif|bmp)$/.test(asset.mime))return
  if(ledger.viewer===undefined || ledger.generation===undefined || (!!ledger.viewer)!==(ledger.generation!==null))return
  const params=new URLSearchParams({
    accountId:ledger.viewer??'',assetVersion:String(asset.version),accessVersion:asset.accessVersion,
  })
  if(ledger.generation!==null)params.set('bindingGeneration',String(ledger.generation))
  const base=window.location.pathname.replace(/\/index\.html$|\/$/g,'')
  return base+api+'/assets/'+encodeURIComponent(asset.id)+'/thumbnail?'+params
}

function AssetPreview({asset,src}:{asset:Asset;src?:string}) {
  const [failed,setFailed]=useState(false)
  const Icon=asset.mime.startsWith('image/')?IconImage:asset.mime.startsWith('video/')?IconVideo:
    asset.mime.startsWith('audio/')?IconMusic:IconFile
  return <span aria-hidden="true" className="asset-format">
    {src && !failed?<img loading="lazy" decoding="async" width={56} height={56} alt="" src={src} onError={()=>setFailed(true)}/>:
      <Icon size={22}/>}
  </span>
}

type AssetPin = Pick<Neighbor, 'id' | 'assetVersion' | 'accessVersion' | 'use' | 'fragment'>
type Comparison = { pin: AssetPin; view: NeighborView }
type Detail = Knowledge & {
  asset: Asset
  readable: boolean
  writable: boolean
  revisions: { version: number; variant: string; fact_version: number }[]
  evidence: Evidence[]
  analysis: { id: string; model: string; parameters: string; spec: string; summary: string }[]
  uses: { id: string; version: number; purpose: string; fragment?: number; current?: boolean }[]
}

// Store only a position, never asset contents. Re-resolve it against the
// fresh, authorized evidence returned on open.
function positionKey(detail: Detail) {
  return ['sm_asset_position', detail.viewer, detail.generation, detail.asset.id,
    detail.asset.version, detail.accessVersion].join(':')
}
function lastPosition(detail: Detail) {
  try {
    const saved = JSON.parse(localStorage.getItem(positionKey(detail)) ?? 'null')
    const evidence = detail.evidence.find(e => e.version === saved?.version)
    return { evidence, seconds: typeof saved?.seconds === 'number' ? saved.seconds : 0 }
  } catch { return { evidence: undefined, seconds: 0 } }
}

function fields(event: FormEvent<HTMLFormElement>) {
  event.preventDefault()
  return new FormData(event.currentTarget)
}
function send<T>(path: string, body?: object | FormData): Promise<T> {
  return request(api + path, { method: 'POST', ...(body instanceof FormData ? { body } :
    body ? { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {}) })
}

function OriginalPreview({ asset, url, region, video, audio, markRegion }: {
  markRegion?: (box: number[]) => void
  asset: Asset
  url: string
  region: number[] | null
  video: Ref<HTMLVideoElement>
  audio: Ref<HTMLAudioElement>
}) {
  const [drawing, setDrawing] = useState(false)
  const origin = useRef<number[]>([])
  const [draft, setDraft] = useState<number[]>()
  const box = draft ?? region
  function point(event: PointerEvent<HTMLImageElement>) {
    const rect = event.currentTarget.getBoundingClientRect()
    return [(event.clientX - rect.left) / rect.width, (event.clientY - rect.top) / rect.height]
      .map(n => Math.round(Math.max(0, Math.min(n, 1)) * 10000) / 10000)
  }
  function drag(event: PointerEvent<HTMLImageElement>, finish = false) {
    if (!drawing || !event.currentTarget.hasPointerCapture(event.pointerId) || !origin.current.length) return
    const [x, y] = point(event)
    const [a, b] = origin.current
    const rect = [Math.min(x, a), Math.min(y, b), Math.max(x, a), Math.max(y, b)]
    setDraft(rect)
    if (finish) {
      origin.current = []
      if (x !== a && y !== b) {
        markRegion?.(rect)
        setDrawing(false)
      }
      setDraft(undefined)
    }
  }
  const [error, setError] = useState('')
  const [checked, setChecked] = useState(false)
  const [checking, setChecking] = useState(false)
  const [revision, setRevision] = useState(0)
  const pending = useRef<AbortController | null>(null)

  useEffect(() => () => pending.current?.abort(), [])

  async function checkOriginal() {
    const controller = new AbortController()
    pending.current?.abort()
    pending.current = controller
    const { signal } = controller
    setChecking(true)
    setChecked(false)
    try {
      const original = await request<{ assetId:string;digest:string }>(
        api + '/assets/' + asset.id + '/original-integrity', { signal },
      )
      if (signal.aborted) return
      if (original.assetId !== asset.id || original.digest !== asset.digest) {
        throw new Error('原件校验结果与当前素材不一致，请重试。')
      }
      setError('')
      setChecked(true)
      setRevision(value => value + 1)
    } catch (cause) {
      if (!signal.aborted) setError(cause instanceof Error ? cause.message : '原件校验失败，请重试。')
    } finally {
      if (!signal.aborted) setChecking(false)
    }
  }

  const mediaError = () => {
    setChecked(false)
    setError('原件预览不可用。请检查原件后重试。')
  }
  return <>
    {error && <p role="alert">{error}</p>}
    {!error && <>
      {asset.mime.startsWith('image/') && <div className="sku-image">
        <img key={revision} src={url} alt={asset.name} onError={mediaError} draggable={false}
          style={drawing ? { cursor: 'crosshair', touchAction: 'none' } : undefined}
          onPointerDown={(event) => {
            if (!drawing || !event.isPrimary || event.button !== 0) return
            event.currentTarget.setPointerCapture(event.pointerId)
            origin.current = point(event)
          }}
          onPointerMove={event => drag(event)} onPointerUp={event => drag(event, true)}
          onPointerCancel={() => { origin.current = []; setDraft(undefined) }} />
        {box && <span aria-label="标注区域" style={{
          left: box[0] * 100 + '%', top: box[1] * 100 + '%',
          width: (box[2] - box[0]) * 100 + '%', height: (box[3] - box[1]) * 100 + '%',
        }} />}
      </div>}
      {asset.mime.startsWith('video/') && <video key={revision} ref={video} controls src={url} onError={mediaError} style={{ maxWidth: '100%' }} />}
      {asset.mime.startsWith('audio/') && <audio key={revision} ref={audio} controls src={url} onError={mediaError} />}
    </>}
    <div className="asset-original-actions">
      {!error && asset.mime.startsWith('image/') && markRegion && <button type="button" className="sm-btn"
        aria-pressed={drawing} onClick={() => { setDrawing(!drawing); setDraft(undefined) }}>
        {drawing ? '在图片上拖动选区，点此取消' : '框选标注区域'}
      </button>}
      <button type="button" className="sm-btn" disabled={checking} onClick={() => void checkOriginal()}>
        {checking ? '正在检查原件…' : '检查原件'}
      </button>
      {!error && <a className="sm-btn" href={url} download={asset.name}>下载原件</a>}
    </div>
    {!error && checked && <p role="status">原件摘要校验通过。</p>}
  </>
}

export default function SkuLibrary({ revision,section,navigate,focusShot,onUnbooked }: SectionProps & { revision: number }) {
  const [search,setSearch]=useState('')
  const [batch, setBatch] = useState('')
  const [permission,setPermission]=useState('all')
  const [ledger, setLedger] = useState<Ledger>({ facts: [], assets: [], batches: [] })
  const [directory,setDirectory]=useState<{
    active: string | null
    accounts: MaterialOwner[]
  }>({ active:null,accounts:[] })
  const [ready, setReady] = useState(false)
  const [previewsAllowed,allowPreviews] = useState(false)
  const [drafts, setDrafts] = useState<MaterialDrafts>({})
  const readers=accountChoices(directory.accounts)
  const owner = directory.accounts.find(account => account.accountId === directory.active)
  const scope = { ready, owner, accounts: directory.accounts, drafts, setDrafts }
  const [scopeReaders,setScopeReaders]=useState<string[]>([])
  const [detail, setDetail] = useState<Detail | null>(null)
  const [location, setLocation] = useState<Evidence | null>(null)
  const [trail, setTrail] = useState<Comparison[]>([])
  const [restored, setRestored] = useState<Comparison>()
  const editor = useRef<HTMLFormElement>(null)
  const video = useRef<HTMLVideoElement>(null)
  const audio = useRef<HTMLAudioElement>(null)
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)
  const [conflict, setConflict] = useState(false)
  const [changedTarget, setChangedTarget] = useState('')
  const pendingUses = useRef(new Map<string, string>())
  const trigger = useRef<HTMLElement | null>(null)
  // A search refresh replaces its rows while the preview is open.
  const returnRow = useRef<{
    id:string
    fragment?:number
  } | null>(null)
  const restoringFocus = useRef(false)
  const searchField = useRef<HTMLInputElement>(null)
  const resultButtons = useRef(new Map<string,HTMLButtonElement>())
  function registerResult(id:string,fragment?:number) {
    const key=JSON.stringify([id,fragment])
    return (button:HTMLButtonElement|null)=>{
      if(button)resultButtons.current.set(key,button)
      else resultButtons.current.delete(key)
    }
  }
  const dialog = useRef<HTMLDialogElement>(null)
  const [tab, setTab] = useState('标注')
  const [kind, setKind] = useState('')
  const closeButton = useRef<HTMLButtonElement>(null)
  const resume = useRef(0)
  const position = detail?.readable ? positionKey(detail) : ''
  useEffect(() => {
    if (!position) return
    const player = video.current ?? audio.current
    const remember = () => {
      try {
        localStorage.setItem(position, JSON.stringify({ version: location?.version, seconds: player?.currentTime }))
      } catch { /* Local storage may be disabled. */ }
    }
    if (!player) { remember(); return }
    player.addEventListener('seeked', remember)
    player.addEventListener('timeupdate', remember)
    player.addEventListener('pause', remember)
    return () => {
      player.removeEventListener('seeked', remember)
      player.removeEventListener('timeupdate', remember)
      player.removeEventListener('pause', remember)
    }
  }, [position, location])
  useEffect(() => {
    if (!position) return
    const player = video.current ?? audio.current
    const target = player ?? document.querySelector('.library-rights .drawer .sku-image')
    if (location) target?.scrollIntoView({ block: 'center' })
    const saved = resume.current
    resume.current = 0
    if (!player || (!location?.seconds && !saved)) return
    const [start, end] = location?.seconds ?? [0, Infinity]
    const cue = () => {
      player.pause()
      player.currentTime = saved >= start && saved < Math.min(player.duration, end) ? saved : start
    }
    const constrain = () => {
      if (player.currentTime < start || player.currentTime >= end) player.currentTime = start
    }
    const stop = () => {
      if (!player.paused && player.currentTime >= end) {
        player.pause()
        player.currentTime = end
      }
    }
    if (player.readyState) cue()
    else player.addEventListener('loadedmetadata', cue)
    player.addEventListener('play', constrain)
    player.addEventListener('timeupdate', stop)
    return () => {
      player.removeEventListener('loadedmetadata', cue)
      player.removeEventListener('play', constrain)
      player.removeEventListener('timeupdate', stop)
    }
  }, [location, position])
  useEffect(() => {
    if (section !== 'rights' || !detail?.asset.id) return
    if (!dialog.current?.open) dialog.current?.showModal()
    closeButton.current?.focus({ preventScroll: true })
  }, [detail?.asset.id, section])
  function closeAsset() {
    if (busy) return
    dialog.current?.close()
    setTrail([])
    setRestored(undefined)
    setDetail(null)
    setLocation(null)
    setNotice('')
    restoringFocus.current=true
    searchField.current?.focus({ preventScroll:true })
  }
  const readSequence = useRef(0)
  const viewerEpoch = useRef(0)
  const reload = useCallback((signal?: AbortSignal) => {
    const sequence = ++readSequence.current
    return Promise.all([request<Ledger>(api, { signal }), request<typeof directory>('/api/operating-accounts', { signal })]).then(([items,accounts]) => {
      if (signal?.aborted || sequence !== readSequence.current) return
      if (items.viewer !== undefined && (items.viewer !== accounts.active ||
        items.generation !== (accounts.accounts.find(row => row.accountId === accounts.active)?.bindingGeneration ?? null))) {
        setLedger({ facts: [], assets: [], batches: [] })
        setReady(false)
        setDetail(null)
        throw new Error('账号已切换，请刷新素材列表')
      }
      setLedger(items);setDirectory(accounts);setReady(true);allowPreviews(document.visibilityState!=='hidden')
    }).catch((error:unknown)=>{
      if(!signal?.aborted && sequence === readSequence.current){allowPreviews(false);throw error}
    })
  }, [])
  useEffect(() => {
    const controller = new AbortController()
    void reload(controller.signal).catch(err => setNotice(libraryError(err)))
    return () => controller.abort()
  }, [reload, revision])
  useEffect(()=>{
    function invalidate(){
      allowPreviews(false)
      setDetail(null);setLocation(null)
      setTrail([]);setRestored(undefined)
      if(document.visibilityState!=='hidden')void reload().catch(e=>setNotice(libraryError(e)))
    }
    function change(e:StorageEvent){if(e.key==='sm_material_rights_change')invalidate()}
    function accountChanged() {
      restoringFocus.current=false
      returnRow.current=null
      trigger.current=null
      ++viewerEpoch.current
      setBatch('')
      setSearch('')
      pendingUses.current.clear()
      ++readSequence.current
      setReady(false)
      setLedger({ facts: [], assets: [], batches: [] })
      setDirectory({ active: null, accounts: [] })
      setNotice('')
      invalidate()
    }
    const stopSelection = onAccountSelectionChange(accountChanged)
    const stopBinding = onAccountBindingChange(accountChanged)
    window.addEventListener('storage',change);window.addEventListener('pageshow',invalidate)
    document.addEventListener('visibilitychange',invalidate)
    return ()=>{stopSelection();stopBinding();window.removeEventListener('storage',change);window.removeEventListener('pageshow',invalidate)
      document.removeEventListener('visibilitychange',invalidate)}
  },[reload])
  async function action(task: () => Promise<string>, selected = detail?.asset.id, fragment?: number,
    comparison?: { pin: AssetPin; show: () => void }) {
    const viewer = viewerEpoch.current
    setBusy(true)
    setConflict(false)
    setChangedTarget('')
    setNotice('')
    try {
      const message = await task()
      if (viewer !== viewerEpoch.current) return
      await reload()
      if (viewer !== viewerEpoch.current) return
      if (selected) {
        const info=await request<Detail>(api+'/assets/'+selected)
        if (viewer !== viewerEpoch.current) return
        if (info.viewer !== directory.active || info.generation !== (owner?.bindingGeneration ?? null)) {
          setDetail(null)
          throw new Error('账号已变化，请重新查看素材')
        }
        if (comparison) {
          const { pin } = comparison
          if (!info.readable || info.asset.id !== pin.id || info.asset.version !== pin.assetVersion ||
              info.accessVersion !== pin.accessVersion || info.asset.use !== pin.use ||
              (pin.fragment !== null && !info.evidence.some(f => f.version === pin.fragment))) {
            throw new ApiError('素材、标注或使用范围已改变，请重新打开原素材进行比较。',409)
          }
          comparison.show()
        }
        const restore = info.readable && !comparison && !fragment && selected !== detail?.asset.id
          ? lastPosition(info) : undefined
        resume.current = restore?.seconds ?? 0
        setLocation((previous) => {
          if (restore) return restore.evidence ?? null
          if (!info.readable) return null
          if (fragment) return info.evidence.find(item => item.version === fragment) ?? null
          if (comparison || selected !== detail?.asset.id) return null
          return previous && info.evidence.some(item => item.version === previous.version) ? previous : null
        })
        if (fragment && !info.evidence.some(item => item.version === fragment)) {
          setNotice('该片段已更新或撤回，请核对现有标注。')
          setDetail(info); setScopeReaders(info.asset.readers)
          return
        }
        setDetail(info);setScopeReaders(info.asset.readers)
      }
      setNotice(message)
    } catch (error) {
      if (viewer !== viewerEpoch.current) return
      if (error instanceof ApiError && error.status === 409) {
        if (comparison) setChangedTarget(comparison.pin.id)
        else setConflict(true)
      }
      if (error instanceof ApiError && error.status === 403 && detail) {
        setDetail(null)
        setLocation(null)
        void reload().catch(e => setNotice(libraryError(e)))
      }
      setNotice(error instanceof Error ? error.message : String(error))
    }
    finally { setBusy(false) }
  }
  function adopt(fragment?: number) {
    if (!detail) return
    const { asset, viewer, generation, accessVersion } = detail
    const body = { fragment, accountId: viewer, bindingGeneration: generation, assetVersion: asset.version, accessVersion }
    const key = JSON.stringify([asset.id, body])
    const commandId = pendingUses.current.get(key) ?? crypto.randomUUID()
    pendingUses.current.set(key, commandId)
    void action(async () => {
      const result = await send<{ receipt: string }>('/assets/' + asset.id + '/adopt', { ...body, commandId })
      pendingUses.current.delete(key)
      return (fragment ? '已登记标注 v' + fragment : '已登记整份素材') + ' · 采用回执 ' + result.receipt
    })
  }
  function open(id: string, fragment?: number) {
    if (!detail) {
      restoringFocus.current=false
      trigger.current=document.activeElement instanceof HTMLElement?document.activeElement:null
      returnRow.current={ id,fragment }
    }
    setTrail([])
    setRestored(undefined)
    setLocation(null)
    setTab('标注')
    void action(async () => '', id, fragment)
  }
  function inspectNeighbor(pin: AssetPin, view?: NeighborView) {
    if (!detail || busy) return
    const origin = detail.asset
    const prior = trail.at(-1)
    void action(async () => '', pin.id, pin.fragment ?? undefined, { pin, show() {
      if (view) {
        // Keep references only. Returning to an earlier result must re-check its permissions.
        setTrail(old => [...old.slice(-7), { view, pin: {
          id:origin.id, assetVersion:origin.version, use:origin.use,
          accessVersion:detail.accessVersion, fragment:location?.version ?? null,
        } }])
        setRestored(undefined)
        setTab('标注')
      } else {
        setTrail(old => old.slice(0,-1))
        setRestored(prior)
        setTab('相近')
      }
      dialog.current?.querySelector('.drawer-body')?.scrollTo(0,0)
    } })
  }
  function fact(event: FormEvent<HTMLFormElement>) {
    const form = fields(event)
    const values = Object.fromEntries(form)
    const old = ledger.facts.find(f => f.sku === values.sku && f.variant === values.variant)
    void action(async () => {
      const result = await send<{ version: number }>('/facts', { ...values, expected: old?.version ?? 0 })
      return '事实已保存 v' + result.version
    })
  }
  const term = search.trim().toLowerCase()
  const nameCount = new Map<string, number>()
  for (const item of ledger.assets) nameCount.set(item.name, (nameCount.get(item.name) ?? 0) + 1)
  const results = useAssetSearch(ledger, term, ready && section === 'rights')
  useEffect(()=>{
    if(!restoringFocus.current || detail || results.loading)return
    restoringFocus.current=false
    const row=returnRow.current
    if(section!=='rights'||!row)return
    if(document.activeElement!==searchField.current && document.activeElement!==document.body)return
    const previous=trigger.current
    const target=previous?.isConnected && previous!==document.body ? previous :
      resultButtons.current.get(JSON.stringify([row.id,row.fragment])) ??
      resultButtons.current.get(JSON.stringify([row.id,null]))
    const control=target??searchField.current
    control?.focus()
  },[detail,results.loading,section])
  const matching = results.assets.filter(item=>
    (!term || !item.revoked || permission === 'revoked') &&
    (!kind || item.mime.startsWith(kind)) &&
    (!batch || item.batch === batch) &&
    (permission==='all' || (item.revoked ? 'revoked' : item.use)===permission))
  const a = detail?.asset
  const original = a ? window.location.pathname.replace(/\/index\.html$/, '').replace(/\/$/, '') + api + '/assets/' + a.id + '/original' : ''
  return <>
    <section hidden={section!=='rights'} className="sku-library library-rights" aria-label="SKU 与素材权利">
      <div className="library-subhead">
        <div><h2 className="sm-section-title">素材与授权</h2>
          <p>{owner?.displayName || '本地工作区'} · {ledger.assets.length} 份素材</p></div>
        <button type="button" className="sm-btn" onClick={()=>navigate('capture')}>查看拍摄单</button>
      </div>
      <div className="rights-actions">
        <details name="library-actions" className="library-form-panel"><summary>产品事实 · {ledger.facts.length}</summary>
          <form onSubmit={fact}><fieldset disabled={busy || !ready}><legend>登记或更新产品事实</legend>
            <label>商品编号（SKU）<input required name="sku" /></label>
            <label>变体名称<input required name="variant" placeholder="例如 白色 350 毫升" /></label>
            <label>产品事实<input required name="fact" placeholder="填写已核实的规格或特征" /></label><label>事实来源 <input required name="source" /></label>
            <button className="sm-btn sm-btn--primary">保存事实版本</button>
          </fieldset></form>
          <ul>{ledger.facts.map(f => <li key={f.sku + '/' + f.variant + '/' + f.version}>{f.sku} · {f.variant} · {f.fact}（{f.source}）</li>)}</ul>
        </details>
        <AssetIntake key={JSON.stringify([owner?.accountId,owner?.bindingGeneration])} scope={scope}
          batches={ledger.batches} parents={ledger.assets} busy={busy} refresh={reload} open={open} />
        {owner && <AssetChecks key={owner.accountId + ':' + owner.bindingGeneration} owner={owner}
          ledger={ledger} busy={busy || !ready} action={action} />}
        <AssetTemplates key={JSON.stringify(['templates',directory.active,owner?.bindingGeneration])} assets={matching}
          owner={owner} busy={busy || !ready} open={open} action={action} />
      </div>
      {!detail && notice && <p role="status">{notice}</p>}
      <div className="library-toolbar">
        <input ref={searchField} type="search" className="sm-field" aria-label="搜索素材"
          maxLength={240} placeholder="搜索素材、标注或用途，关键词用空格分隔"
          value={search} onChange={event=>setSearch(event.target.value)}/>
        <select aria-label="按媒体类型筛选" className="sm-field" value={kind} onChange={event => setKind(event.target.value)}>
          <option value="">全部类型</option><option value="image/">图片</option>
          <option value="video/">视频</option><option value="audio/">音频</option>
        </select>
        {!!ledger.batches.length && <select aria-label="按批次筛选" className="sm-field" value={batch} onChange={event => setBatch(event.target.value)}>
          <option value="">全部批次</option>
          {ledger.batches.map((row,i) => <option key={row.id} value={row.id}>
            {batchTitle(row.id,i)} · {row.sealed ? '已封口' : '接收中'}</option>)}
        </select>}
        <select aria-label="按用途筛选" className="sm-field" value={permission} onChange={event=>setPermission(event.target.value)}>
          <option value="all">全部权限</option><option value="production">可制作</option>
          <option value="research">内部研究</option><option value="revoked">已撤权</option>
        </select>
      </div>
      {!ready && !notice && <p role="status">正在读取素材…</p>}
      {results.loading && <p role="status">正在查找有效标注与用途…</p>}
      {results.error && <p role="alert">{results.error} <button className="sm-btn" onClick={results.retry}>重试检索</button></p>}
      {ready && !results.loading && !results.error && !matching.length && <div className="library-empty">
        <h3 className="sm-section-title">{ledger.assets.length?'没有符合条件的素材':'还没有登记素材'}</h3>
        <p>{ledger.assets.length?'调整搜索词或查看全部权限。':ledger.facts.length?'打开「登记素材」，为现有变体上传原件。':'先添加产品事实，再登记该变体的图片、视频或录音。'}</p>
        {!!ledger.assets.length && <button className="sm-btn" onClick={() => {
          setSearch(''); setKind(''); setBatch(''); setPermission('all')
        }}>清除筛选</button>}
      </div>}
      {ready && !!matching.length && <p className="asset-count">{matching.length} 份素材 · {matching.reduce((sum, item) => sum + (item.anchors?.length ?? 0), 0)} 条{term ? '命中' : '有效'}标注
        {term && (matching.some(item => item.search?.source === 'rebuilt') ? ' · 已按最新标注重建索引' :
          matching.some(item => item.search?.source === 'index') ? ' · 本机索引与当前权限已核对' : ' · 已查本机记录')}</p>}
      <ul className="rights-list">{matching.map((item,index) => {
        const preview=section==='rights' && ready && previewsAllowed?assetPreview(item,ledger):undefined
        return <li key={item.id}>
        <button ref={registerResult(item.id)} disabled={busy} type="button" onClick={() => open(item.id)}>
          <AssetPreview key={preview} asset={item} src={preview}/>
          <span className="asset-label"><strong>{item.name}</strong>
            {(nameCount.get(item.name) ?? 0) > 1 && <small>第 {index+1} 项 · v{item.version}</small>}
            <small className="asset-summary">{assetSummary(item.mime,item.measurement)}</small>
            <small>{item.sku} · {item.variant} · 批次 {batchTitle(item.batch)}</small>
            {item.analysisError && <small>分析未完成 · 打开原件重试</small>}
            {!term && !!item.labels?.length && <small>{item.labels[0]} · 共 {item.labels.length} 条标注</small>}
            {item.search && <small>素材 v{item.search.assetVersion}{item.search.purposes.map(row =>
              ' · ' + row.purpose + ' v' + row.revision + ' ' + row.decision + (row.fragment ? '（标注 v' + row.fragment + '）' : '')).join('')}</small>}
            {!item.search && !!item.decisions?.length && <small>{item.decisions.join(' / ')}</small>}</span>
          <span className="library-pill" data-ready={!item.revoked && item.use==='production'}>
            {item.revoked ? '已撤权' : item.use === 'research' ? '内部研究' : '可制作'}</span>
          <small>{item.visibility==='workspace'?'工作区共享':'指定账号'}</small>
        </button>
        {term && !item.revoked && item.labels?.map((label, index) => {
          const anchor = item.anchors?.[index]
          if (!anchor) return null
          return <button ref={registerResult(item.id,anchor.version)} type="button" className="asset-hit"
            key={anchor.version} disabled={busy}
            onClick={() => open(item.id, anchor.version)}>
            <span>{label}</span><span>定位 v{anchor.version} · <EvidencePosition {...anchor} /></span>
          </button>
        })}
      </li>})}</ul>
      {section === 'rights' && detail && a && <dialog ref={dialog} className="library-preview asset-preview"
        aria-label="SKU 素材预览" onKeyDown={cycleDialogFocus}
        onCancel={(event) => { event.preventDefault(); closeAsset() }}
        onClick={(event) => { if (event.target === event.currentTarget) closeAsset() }}>
        <div className="drawer">
          <header className="sm-inspector-head">
            {!!trail.length && <button type="button" className="sm-btn sm-btn--ghost asset-back" disabled={busy}
              onClick={() => inspectNeighbor(trail[trail.length-1].pin)}>‹ 返回比较</button>}
            <h2 className="sm-section-title">{a.name}</h2>
            <button ref={closeButton} className="icon-btn" aria-label="关闭素材预览" disabled={busy} onClick={closeAsset}>×</button>
          </header>
          {notice && <p className="asset-notice" role="status">{notice}
            {changedTarget && <button type="button" className="sm-btn" onClick={()=>open(changedTarget)}>查看该素材最新版</button>}
            {conflict && <button className="sm-btn" onClick={() => void action(async () => '已更新素材，请核对当前版本与本地输入。')}>读取最新版本</button>}
          </p>}
          <div className="library-workspace">
            <div className="asset-stage">
              {detail.readable ? <OriginalPreview key={a.id + ':' + a.digest} asset={a} url={original}
                markRegion={detail.writable && tab === '标注' && !busy ? (box) => {
                  const form = editor.current
                  if (!form) return
                  const axis = form.elements.namedItem('axis') as HTMLSelectElement
                  const input = form.elements.namedItem('coordinates') as HTMLInputElement
                  axis.value = 'region'
                  input.value = box.join(',')
                  input.focus()
                } : undefined}
                region={location?.region ?? null} video={video} audio={audio} />
                : <p>素材或其来源已撤权</p>}
              {location && detail.readable && <div className="capture-links">
                <strong>v{location.version} · {location.text} · <EvidencePosition {...location} /></strong>
                {owner && detail.measurement && a.use === 'production' &&
              <button className="sm-btn" disabled={busy} onClick={() => adopt(location.version)}>选用到「{owner.displayName}」</button>}
                <button className="sm-btn" onClick={() => setLocation(null)}>查看完整原件</button>
              </div>}
            </div>
            <aside className="sm-inspector">
              <div className="asset-tabs" role="group" aria-label="素材详情">
                {['标注','用途','相近','来源','权限'].map(label => <button key={label} className="library-tab" aria-pressed={tab === label}
                  onClick={() => {
                    if (label !== tab) setRestored(undefined)
                    setTab(label)
                    dialog.current?.querySelector('.drawer-body')?.scrollTo(0, 0)
                  }}>{label}</button>)}
              </div>
              <div className="sm-inspector-body drawer-body" key={a.id}>
                {tab === '相近' && <AssetNeighbors detail={detail} fragment={location?.version} busy={busy}
                  initial={restored?.pin.id === a.id ? restored.view : undefined} onOpen={inspectNeighbor} />}
                <div hidden={tab !== '权限'}>
                  <p>{a.sku} · {a.variant} · 素材 v{a.version} · 事实 v{a.fact_version}</p>
                  <p>来源 {a.source} · 批次 {batchTitle(a.batch,ledger.batches.findIndex(row=>row.id===a.batch))}
                    · {a.use === 'research' ? '仅内部研究' : '研究与外发制作'}</p>
                  {detail.readable && <p>有效读取范围 · {a.visibility==='workspace'?'工作区共享':
                    a.readers.map(id=>readers.find(row=>row.account.accountId===id)?.label || '原账号已不可用').join('、')}</p>}
                  {a.owner && detail.writable && detail.readable && !a.revoked && <fieldset><legend>修改授权读者</legend>
                    {readers.map(({ account:x,label })=><label key={x.accountId}>
                      <input type="checkbox" checked={x.accountId===a.owner||scopeReaders.includes(x.accountId)}
                        disabled={x.accountId===a.owner}
                        onChange={e=>setScopeReaders(prev=>e.target.checked?[...prev,x.accountId]:prev.filter(v=>v!==x.accountId))}/>
                      {label}</label>)}
                    <button type="button" className="sm-btn" onClick={()=>void action(async()=>{
                      await send('/assets/'+a.id+'/scope',{ readers:scopeReaders,expected:a.aclVersion })
                      localStorage.setItem('sm_material_rights_change',crypto.randomUUID());return '素材许可已保存'
                    })}>保存素材许可</button></fieldset>}
                  <p>变体历史 {detail.revisions.map(r => 'v' + r.version + ' ' + r.variant + '（事实 v' + r.fact_version + '）').join(' → ')}</p>
                  <form onSubmit={(event) => { const form = fields(event); void action(async () => {
                    await send('/assets/' + a.id + '/correct', { variant: form.get('variant'), expected: a.version }); return '变体已纠正'
                  }) }}><fieldset disabled={busy || !detail.readable || !detail.writable}><label>纠正到变体 <input name="variant" required /></label><button className="sm-btn">纠正变体</button></fieldset></form>
                  <button className="sm-btn" disabled={busy || !!a.revoked || !detail.writable} onClick={() => void action(async () => {
                    await send('/assets/' + a.id + '/revoke'); localStorage.setItem('sm_material_rights_change',crypto.randomUUID());return '已撤权'
                  })}>撤销使用权</button>
                </div>
                <div hidden={tab !== '来源'}>
                  <p>来源 {a.source} · 批次 {batchTitle(a.batch,ledger.batches.findIndex(row=>row.id===a.batch))}
                    · 素材 v{a.version}</p>
                  <details><summary>核对原件与版本编号</summary><p>素材编号 {a.id}</p>
                    <p>批次 {a.batch} · {a.transform}</p><code>SHA-256 {a.digest}</code></details>
                  {a.parent && <p>派生自 <button className="sm-btn" disabled={busy} onClick={() => open(a.parent!)} title="打开原件">
                    {ledger.assets.find(row=>row.id===a.parent)?.name || '查看原件'}</button>
                    · {detail.lineage.parentVersion ? '父版本 v' + detail.lineage.parentVersion : '父版本未记录'}
                    · {a.transform && transformationLabel(a.transform)}</p>}
                  <details><summary>分析方法与原始记录</summary>{detail.analysis.map(p => <p
                    key={p.id}>解析 {p.id} · {p.model} · {p.parameters} · {p.spec} · {p.summary}</p>)}</details>
                </div>
                {tab === '标注' && detail.readable && a.mime.startsWith('video/') &&
                  <FrameCrop key={detail.accessVersion} detail={detail} busy={busy} action={action}
                    player={() => video.current} open={open} />}
                <AssetKnowledge editor={editor} tab={tab} key={a.id} detail={detail} busy={busy} owner={owner} open={open} action={action}
                  adopt={adopt} playhead={() => (video.current ?? audio.current)?.currentTime}
                  seek={(seconds) => {
                    setLocation(null)
                    const player = video.current ?? audio.current
                    if (player) { player.currentTime = seconds; player.scrollIntoView({ block:'center' }) }
                  }}
                  locate={e => setLocation({ ...e })} />
                <div hidden={tab !== '用途'}>
                  <button className="sm-btn" disabled={busy || !detail.readable || a.use !== 'production' || !!detail.analysisError}
                    onClick={() => adopt()}>采用整份素材用于制作</button>
                  {detail.uses.map(u => <p key={u.id}>采用历史 · 素材 v{u.version} · {u.fragment
                    ? u.current ? <button className="sm-btn" disabled={busy} onClick={() => open(a.id, u.fragment)}>定位标注 v{u.fragment}</button>
                      : '标注 v' + u.fragment + ' 已失效，请重新选用'
                    : u.current === false ? '整份素材已失效，请复核授权与版本' : '整份素材'}</p>)}
                  {!!detail.uses.length && <details><summary>采用记录编号</summary>
                    {detail.uses.map((u,i)=><p key={u.id}>第 {i+1} 次 · {u.id}</p>)}
                  </details>}

                </div>
              </div>
            </aside>
          </div>
        </div>
      </dialog>}
    </section>
    <CaptureBriefs {...{ section,navigate,focusShot,onUnbooked }} scope={scope} facts={ledger.facts} accounts={directory.accounts}
      refreshLibrary={reload} revision={revision} />
  </>
}
