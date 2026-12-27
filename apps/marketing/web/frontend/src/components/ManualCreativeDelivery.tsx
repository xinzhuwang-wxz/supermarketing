import { formText } from '../lib/inputText'
import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError, request } from '../lib/api'
import { PLATFORMS } from '../lib/publicationPlatforms'
import FeedbackPanel from './FeedbackPanel'
import { IconArchive, IconCheck, IconCopy, IconRefresh, IconChart, IconFile } from './icons'
import { cycleDialogFocus } from '../lib/navigationFocus'
import './ManualCreativeDelivery.css'

export type Delivery = {
  deliveryId: string
  accountId: string
  accountName: string
  platform: string
  bindingGeneration: number
  versionId: string
  versionNumber: number
  reviewId: string
  title: string
  createdAt: string
  files?: { key: string; name: string; mime: string; sha256: string }[]
  policy: string
  downloadUrl: string
  archiveSha256: string
  archiveServedAt?: string | null
  handoffState: 'prepared' | 'handed_off'
  manualConfirmed: boolean
  simulation: boolean
  manualPublishedOn?: string
  linkPending: boolean
  workLink: string
  platformVerification: { source: string; workId: string } | null
  events: {
    action: 'handoff' | 'confirm'
    actor: string
    recipient: string
    declaredOn: string
    recordedAt: string
    platformChanges?: string
    link: string
  }[]
}
type Props = {
  account: string
  work: string
  version: string
  review: string | null
  approved: boolean
  historical?: boolean
  expanded?: boolean
  onChanged?: () => void
}

function ApprovedCopy({ delivery }: { delivery: Delivery }) {
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const body = delivery.files?.find(file => file.key === 'body')
  if (!body) return null
  async function copy() {
    setBusy(true)
    setMessage('')
    try {
      const result = await request<{ body: string; sha256: string }>(
        '/api/manual-deliveries/' + delivery.deliveryId + '/approved-text')
      if (result.sha256 !== body?.sha256) throw Error('正文与交接包不一致，请刷新核对。')
      const article = document.createElement('article')
      for (const [index, block] of result.body.trimEnd().split(/\n\n/).entries()) {
        const heading = index === 0 && block.startsWith('# ')
        const element = document.createElement(heading ? 'h1' : 'p')
        element.style.whiteSpace = 'pre-wrap'
        element.textContent = heading ? block.slice(2) : block
        article.append(element)
      }
      await navigator.clipboard.write([new ClipboardItem({
        'text/html': new Blob([article.outerHTML], { type: 'text/html' }),
        'text/plain': new Blob([result.body], { type: 'text/plain' }),
      })])
      setMessage('已复制标题和正文，图片与音视频请从交接包上传。')
    } catch (error) {
      setMessage(error instanceof ApiError ? error.message : '复制失败，请下载交接包核对正文。')
    } finally {
      setBusy(false)
    }
  }
  return <>
    <button className="sm-btn" type="button" disabled={busy} onClick={() => void copy()}>
      {busy ? '正在核对正文…' : '复制富文本'}
    </button>
    {message && <p role="status">{message}</p>}
  </>
}

function DeliveryArchive({ delivery, onServed }: { delivery: Delivery; onServed: (id: string, at: string) => void }) {
  const [attempt, setAttempt] = useState(0)
  const { deliveryId, archiveSha256, archiveServedAt } = delivery
  useEffect(() => {
    if (!attempt || archiveServedAt) return
    const controller = new AbortController()
    const { signal } = controller
    let tries = 0
    async function refresh() {
      try {
        const row = await request<Delivery>('/api/manual-deliveries/' + encodeURIComponent(deliveryId), { signal })
        if (signal.aborted || row.deliveryId !== deliveryId || row.archiveSha256 !== archiveSha256) return
        if (row.archiveServedAt) {
          onServed(deliveryId, row.archiveServedAt)
          return
        }
      } catch {
        // The manual refresh remains available after a network interruption.
      }
      if (!signal.aborted && ++tries < 6) timer = window.setTimeout(refresh, Math.min(4000, 300 * 2 ** tries))
    }
    let timer = window.setTimeout(refresh, 300)
    return () => {
      controller.abort()
      window.clearTimeout(timer)
    }
  }, [attempt, deliveryId, archiveSha256, archiveServedAt, onServed])
  const [checking, setChecking] = useState(false)
  const [result, setResult] = useState<{ message: string; error: boolean } | null>(null)
  const pending = useRef<AbortController | null>(null)
  useEffect(() => () => pending.current?.abort(), [])

  async function check() {
    pending.current?.abort()
    const controller = new AbortController()
    pending.current = controller
    const { signal } = controller
    setChecking(true)
    try {
      const archive = await request<{ deliveryId: string; archiveSha256: string; rebuilt: boolean }>(
        '/api/manual-deliveries/' + encodeURIComponent(delivery.deliveryId) + '/archive-repair',
        { method: 'POST', signal },
      )
      if (signal.aborted) return
      if (archive.deliveryId !== delivery.deliveryId || archive.archiveSha256 !== delivery.archiveSha256) {
        throw new Error('交付包校验结果与原记录不一致，请重试。')
      }
      setResult({
        error: false,
        message: archive.rebuilt ? '已恢复交付包，文件与原件一致。' : '交付包与原件一致。',
      })
    } catch (cause) {
      if (!signal.aborted)
        setResult({ error: true, message: cause instanceof Error ? cause.message : '交付包检查失败，请重试。' })
    } finally {
      if (!signal.aborted) setChecking(false)
    }
  }

  const firstDownload = !delivery.archiveServedAt && delivery.handoffState === 'prepared'
  return <div className="handoff-package">
    <div className="handoff-package-main">
      <div className="handoff-art" aria-hidden="true"><IconArchive size={21} /></div>
      <div className="handoff-package-text">
        <span>交接包 · ZIP{delivery.files?.length ? ' · ' + delivery.files.length + ' 项内容' : ''}</span>
        <small>{archiveServedAt ? '已完整传送 · ' + localTime(archiveServedAt) :
          firstDownload ? '下载后即可登记交接' : '按交接时的原始版本保存'}</small>
      </div>
      <div className="sm-actions">
        {!result?.error && <a className={'sm-btn' + (firstDownload ? ' sm-btn--primary' : '')}
          href={delivery.downloadUrl} download onClick={() => setAttempt(n => n + 1)}>
          {firstDownload ? '下载交接包' : '下载 ZIP'}
        </a>}
        <button type="button" className="sm-btn sm-btn--ghost" disabled={checking}
          onClick={() => void check()} title="核对原文件，发现损坏时按原清单恢复">
          {checking ? '正在校验…' : result?.error ? '重试校验' : '校验文件'}
        </button>
      </div>
    </div>
    {result && <p role={result.error ? 'alert' : 'status'}>{result.message}</p>}
  </div>
}

function accountCaption(delivery:Delivery) {
  const platform=PLATFORMS.find(item=>item.key===delivery.platform)?.label
  return platform&&!delivery.accountName.includes(platform)?platform+' · '+delivery.accountName:delivery.accountName
}

function localTime(value: string) {
  if (!value || !Number.isFinite(Date.parse(value))) return '时间待核'
  return new Date(value).toLocaleString('zh-CN', {
    year:'numeric', month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit', hour12:false,
  })
}

function CopyValue({ value, label }: { value: string; label: string }) {
  const [state, setState] = useState<'idle'|'copied'|'manual'>('idle')
  useEffect(() => {
    if (state !== 'copied') return
    const timer = window.setTimeout(() => setState('idle'), 2000)
    return () => window.clearTimeout(timer)
  }, [state])
  return <>
    <button type="button" className="sm-btn sm-btn--ghost" onClick={async () => {
      try { await navigator.clipboard.writeText(value); setState('copied') } catch { setState('manual') }
    }} aria-label={state === 'copied' ? '已复制' : '复制' + label}>
      {state === 'copied' ? <IconCheck size={15}/> : <IconCopy size={15}/>}
      {state === 'copied' ? '已复制' : '复制' + label}
    </button>
    {state === 'manual' && <input className="sm-field" aria-label={label} readOnly value={value} onFocus={e=>e.target.select()}/>}
  </>
}

export function HandoffHistory({ delivery: d }:{ delivery:Delivery }) {
  const dialog = useRef<HTMLDialogElement>(null)
  return <>
    <button type="button" className="sm-btn sm-btn--ghost" aria-haspopup="dialog"
      onClick={() => dialog.current?.showModal()}><IconFile size={16}/>查看凭据</button>
    <dialog className="handoff-proof" aria-label="交付凭据" ref={dialog} onKeyDown={cycleDialogFocus}>
      <header className="sm-inspector-head">
        <h3 className="sm-section-title">交付凭据</h3>
        <button type="button" className="sm-btn sm-btn--ghost" onClick={() => dialog.current?.close()}>关闭</button>
      </header>
      <div className="sm-inspector-body">
        <h4>{d.title} · v{d.versionNumber}</h4>
        <p>{accountCaption(d)}</p>
        <ol>
          <li><span>已生成交接包</span><time>{localTime(d.createdAt)}</time></li>
          {d.archiveServedAt && <li><span>文件传送完成</span><time>{localTime(d.archiveServedAt)}</time></li>}
          {d.events.map((event,i)=><li key={i}>
            <span>{event.action === 'handoff' ? event.actor + ' 交给 ' + event.recipient :
              event.actor + (d.simulation ? ' 登记了演练' : ' 确认人工发表')}</span>
            <time>{event.declaredOn} · 记录于 {localTime(event.recordedAt)}</time>
            {event.platformChanges && <span className="handoff-code">平台改动 · {event.platformChanges}</span>}
            {event.link && <CopyValue value={event.link} label="作品链接"/>}
          </li>)}
        </ol>
        <details><summary>操作编号与文件校验</summary>
          <dl>
            <div><dt>交付方式</dt><dd>{d.policy === 'manual' ? '人工交接' : d.policy}</dd></div>
            <div><dt>交付编号</dt><dd className="handoff-code">{d.deliveryId}</dd></div>
            <div><dt>审阅编号</dt><dd className="handoff-code">{d.reviewId}</dd></div>
            {d.platformVerification && <div><dt>平台核实</dt><dd>{d.platformVerification.source} · {d.platformVerification.workId}</dd></div>}
            <div><dt>ZIP 摘要</dt><dd className="handoff-code">{d.archiveSha256}</dd></div>
          </dl>
          <CopyValue value={d.archiveSha256} label="文件摘要"/>
          {!!d.files?.length && <details><summary>文件清单 · {d.files.length}</summary>
            {d.files.map(item=><div className="handoff-file" key={item.key}><span>{item.name}</span>
              <span className="handoff-code">{item.sha256}</span></div>)}
          </details>}
        </details>
      </div>
    </dialog>
  </>
}

function DeliveryProgress({ delivery:d }:{ delivery:Delivery }) {
  const completed = d.manualConfirmed && d.workLink ? 3 : d.handoffState === 'handed_off' ? 2 : 1
  const steps = ['生成交接包','确认交接',d.linkPending ? '补齐链接' : '发表登记']
  return <ol className="handoff-progress" aria-label="交付进度">
    {steps.map((label,i)=><li key={label} data-done={i<completed} aria-current={i===completed?'step':undefined}>
      <span>{i<completed ? <IconCheck size={13} strokeWidth={2.2}/> : i+1}</span>
      {label}
    </li>)}
  </ol>
}

type Write = (path:string, body: Record<string,unknown>) => Promise<void>

function Declaration({ delivery:d, write, approved, busy, historical }:{
  historical?:boolean
  delivery:Delivery
  write:Write
  approved:boolean
  busy:boolean
}) {
  const [basis, setBasis] = useState(d.manualConfirmed ? d.simulation ? 'simulation' : 'manual' : '')
  const handoff = d.handoffState === 'prepared'
  const next = handoff ? '确认已交接' : d.linkPending ? '补记作品链接' : basis === 'simulation' ? '保存演练记录' : '保存发表记录'
  const date = new Date()
  const today = [date.getFullYear(), String(date.getMonth() + 1).padStart(2,'0'), String(date.getDate()).padStart(2,'0')].join('-')
  if (handoff && !approved) return <p role="status">本版审批已失效，请回到审阅区确认最新版本。</p>
  return <form className="handoff-form" onSubmit={(event)=>{
    event.preventDefault()
    const f = new FormData(event.currentTarget)
    void write('/api/manual-deliveries/' + d.deliveryId + '/declarations', {
      action:handoff?'handoff':'confirm', platform:d.platform, actor:formText(f, 'actor'), on:formText(f, 'on'),
      recipient:handoff?formText(f, 'recipient'):'', link:handoff?'':formText(f, 'link'),
      platformChanges:handoff?'':formText(f, 'platformChanges').trim(),
      simulation:!handoff && basis==='simulation',
    })
  }}>
    <div className="handoff-description">
      <h4>{handoff?'登记接收人':d.linkPending?'补齐作品链接':'登记发表情况'}</h4>
      {!handoff && !d.manualConfirmed && <p>仅保存记录。首次保存后无法更换类型。</p>}
    </div>
    {!handoff && !d.manualConfirmed && <fieldset className="handoff-basis">
      <legend>发表记录类型</legend>
      {['manual','simulation'].map(value=><label key={value}>
        <input type="radio" name="basis" value={value} checked={basis===value} required onChange={()=>setBasis(value)}/>
        {value==='manual'?'实际发表':'本机演练'}
      </label>)}
    </fieldset>}
    <div className="handoff-fields">
      <label>人工记录人<input className="sm-field" name="actor" autoComplete="off" required maxLength={100} placeholder="记录这次交付的人"/></label>
      {handoff && <label>交付接收人<input className="sm-field" name="recipient" autoComplete="off" required maxLength={100} placeholder="姓名或角色"/></label>}
      <label>{handoff?'交接日期':basis==='simulation'?'演练日期':'发表日期'}
        <input className="sm-field" name="on" type="date" readOnly={d.manualConfirmed} required defaultValue={d.manualPublishedOn || today}/>
      </label>
      {!handoff && <label className="handoff-url">{d.linkPending?'补记作品链接地址':'作品链接（可稍后补）'}
        <input className="sm-field" name="link" type="url" placeholder="粘贴该平台的作品链接" required={d.linkPending} maxLength={4096}/>
      </label>}
      {!handoff && <label className="handoff-url">平台改动（选填）
        <textarea name="platformChanges" className="sm-field" maxLength={4000}
          placeholder="如改了标题、替换了封面"/>
      </label>}
    </div>
    <div className="handoff-submit">
      <p>{handoff && !d.archiveServedAt ? '先下载完整交接包' : basis==='simulation'?'不会发布到平台，不计入经营数据。':null}</p>
      <button className="sm-btn sm-btn--primary" disabled={busy || handoff && !d.archiveServedAt}>
        {busy?'保存中…':historical?'第 '+d.versionNumber+' 版 · '+next:next}</button>
    </div>
  </form>
}

function FeedbackHistory({ delivery,visible }:{ delivery:Delivery;visible:boolean }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [visited,visit] = useState(false)
  useEffect(()=>{
    const element = dialog.current
    if (!visible) element?.close()
    const leave = () => element?.close()
    window.addEventListener('hashchange',leave)
    return () => window.removeEventListener('hashchange',leave)
  },[visible])
  return <>
    <button type="button" className="sm-btn sm-btn--primary" aria-haspopup="dialog" onClick={()=>{
      visit(true)
      dialog.current?.showModal()
    }}><IconChart size={16}/>查看作品反馈</button>
    <dialog className="handoff-feedback" aria-label="交付与作品反馈" ref={dialog} onKeyDown={cycleDialogFocus}
      onClick={(event) => {
        // A link back to this exact version does not emit hashchange. Restore focus to the opener.
        if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
        const link = (event.target as Element).closest<HTMLAnchorElement>('a[href^="#/"]')
        if (!link || link.target || link.href !== window.location.href) return
        event.preventDefault()
        event.currentTarget.close()
      }}>
      <header>
        <div><div className="handoff-heading"><strong title={delivery.title}>{delivery.title}</strong>
          <span>{delivery.accountName} · 第 {delivery.versionNumber} 版</span></div>
        {delivery.simulation && <span className="handoff-demo">本机演练</span>}
        </div>
        <button type="button" className="sm-btn sm-btn--ghost" aria-label="关闭反馈并返回交付"
          onClick={()=>dialog.current?.close()}>关闭</button>
      </header>
      <div className="handoff-feedback-content">
        {visited && <FeedbackPanel account={delivery.accountId} deliveryId={delivery.deliveryId}/>}
      </div>
    </dialog>
  </>
}

export default function ManualCreativeDelivery({ account, work, version, review, approved, historical, expanded, onChanged }: Props) {
  const base = '/api/creatives/works/' + work + '/manual-deliveries'
  const [visited, visit] = useState(!!expanded)
  const [selected, select] = useState('')
  const [editingHistory,setEditingHistory] = useState('')
  const [loading, setLoading] = useState(true)
  const [failure, fail] = useState('')
  const [ready, setReady] = useState(false)
  const pendingRequest = useRef(false)
  const open = !!expanded || visited
  const [items, setItems] = useState<Delivery[]>([])
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const pending = useRef({ signature: '', id: '' })
  const epoch = useRef(0)
  const reload = useCallback(() => {
    const seq = ++epoch.current
    return request<Delivery[]>(base).then((rows) => {
      if (seq !== epoch.current) return
      if (rows.some(item=>item.accountId !== account)) throw Error('交付账号已更改，请重新选择原账号。')
      setItems(rows)
      setReady(true)
    }).catch((error) => {
      if (seq === epoch.current) fail(error instanceof Error ? error.message : '读取交付记录失败')
    }).finally(() => {
      if (seq === epoch.current) setLoading(false)
    })
  }, [base, account])
  if (expanded && !visited) visit(true)
  useEffect(() => {
    const requests = epoch
    if (open) void reload()
    return () => {
      requests.current++
    }
  }, [open, reload])
  async function write(path: string, body: Record<string, unknown>) {
    if (pendingRequest.current || loading) return
    if (historical && (body.action!=='confirm'||!editingHistory||path!=='/api/manual-deliveries/'+editingHistory+'/declarations')) return
    pendingRequest.current = true
    fail('')
    const seq = epoch.current
    setBusy(true)
    setMessage('')
    const signature = JSON.stringify([path, account, body])
    if (pending.current.signature !== signature) pending.current = { signature, id: crypto.randomUUID() }
    try {
      const row = await request<Delivery>(path, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...body, accountId: account, commandId: pending.current.id }),
      })
      if (row.accountId !== account || row.versionId !== version) throw Error('交付回执与当前版本不符，请刷新核对。')
      pending.current = { signature: '', id: '' }
      if (seq === epoch.current) {
        setItems(current => [row, ...current.filter(x => x.deliveryId !== row.deliveryId)])
        select(row.deliveryId)
        setEditingHistory('')
        setMessage(row.simulation ? '已保存' : row.manualConfirmed ? '已保存发表声明' :
          row.handoffState === 'handed_off' ? '已登记交接' : '交接包已就绪')
        onChanged?.()
      }
    } catch (e) {
      if (e instanceof ApiError && e.status < 500 && e.status !== 408) pending.current = { signature: '', id: '' }
      if (seq === epoch.current) fail(e instanceof Error ? e.message : String(e))
    } finally {
      pendingRequest.current = false
      setBusy(false)
    }
  }
  useEffect(() => {
    if (!message) return
    const timer = window.setTimeout(()=>setMessage(''),3200)
    return () => window.clearTimeout(timer)
  }, [message])
  const onServed = useCallback((id: string, at: string) => {
    setItems(current => current.map(row => (row.deliveryId === id ? { ...row, archiveServedAt: at } : row)))
  }, [])
  const rows = items.filter(d => d.versionId === version)
  const active = rows.find(d=>d.deliveryId===selected) ?? rows.find(d=>d.reviewId===review) ?? rows[0]
  const eligible = !historical && approved && !!review
  const canPrepare = eligible && !rows.some(d=>d.reviewId===review)
  const complete = !!active?.manualConfirmed && !!active.workLink
  const disabled = loading || busy
  const readOnly = historical && active?.deliveryId!==editingHistory
  const content = <>
    <header className="handoff-title">
      <h3 className="sm-section-title">{!active ? historical?'历史交付':'准备交付' :
        historical?'第 '+active.versionNumber+' 版 · 历史交付' : complete ?
          '已登记' : active.linkPending ? '待补链接' :
            active.handoffState === 'handed_off' ? '待登记发表情况' : active.archiveServedAt ? '待确认交接' : '交接包已就绪'}</h3>
      {active?.simulation && <span className="handoff-demo">本机演练</span>}
      <div className="sm-actions">
        {active && <HandoffHistory delivery={active} />}
        <button type="button" className="sm-btn sm-btn--ghost handoff-reload" aria-label="刷新交付记录"
          title="刷新交付记录" disabled={disabled} onClick={() => { setLoading(true); fail(''); void reload() }}>
          <IconRefresh size={16} />
        </button>
      </div>
    </header>
    {loading && <p role="status">正在读取交付记录…</p>}
    {failure ? <p role="alert">{failure}</p> : message && <p className="handoff-saved" role="status"><IconCheck size={14}/>{message}</p>}
    {rows.length > 1 && <label className="handoff-selection">交接批次
      <select className="sm-field" value={active?.deliveryId} disabled={disabled} onChange={(event)=>{
        setMessage('')
        setEditingHistory('')
        select(event.target.value)
      }}>
        {rows.map((item,index)=><option key={item.deliveryId} value={item.deliveryId}>
          {localTime(item.createdAt)} · {item.simulation?'演练':item.manualConfirmed?'已登记':item.handoffState==='handed_off'?'已交接':'备包'}
          {item.reviewId===review?' · 当前审核':''} · 第 {rows.length-index} 批
        </option>)}
      </select>
    </label>}
    {ready && canPrepare && <div className="handoff-start">
      <div><IconArchive size={22}/><span>{active?'本次审核还未生成交接包':'将已审正文和素材打包，交给发布人'}</span></div>
      <button type="button" className="sm-btn sm-btn--primary" disabled={disabled}
        onClick={()=>void write(base,{ versionId:version,reviewId:review })}>{busy?'正在生成…':'生成交接包'}</button>
    </div>}
    {ready && !active && !eligible && <div className="handoff-start">
      <div><IconArchive size={22}/><span>{historical?'该历史版本没有交接包。':'本版暂无交接包。审核通过后可打包交付。'}</span></div>
    </div>}
    {active && <div key={active.deliveryId} data-manual-delivery={active.deliveryId}>
      <div className="handoff-body">
        <div className="handoff-context">
          <span>{accountCaption(active)}</span>
          <span>第 {active.versionNumber} 版{active.manualPublishedOn && ' · '+active.manualPublishedOn}</span>
        </div>
        {!complete && <DeliveryProgress delivery={active}/>}
        {historical&&<div className="handoff-history-note">
          <p>{readOnly?'仅核对':'正在补记'}第 {active.versionNumber} 版的交接记录，不影响当前稿。</p>
          {active.events.filter(event=>event.action==='handoff').map((event,i)=>
            <p key={i}>{event.declaredOn} · {event.actor} 交给 {event.recipient}</p>)}
          {active.handoffState==='handed_off'&&<button type="button" className="sm-btn"
            disabled={disabled} aria-expanded={!readOnly} onClick={()=>setEditingHistory(readOnly?active.deliveryId:'')}>
            {readOnly?'补记第 '+active.versionNumber+' 版'+(complete?'平台改动':'发表情况'):'取消补记'}
          </button>}
        </div>}
        {complete && <section className="handoff-result">
          <div>
            <h4>{active.simulation ? '作品链接已保存' : active.platformVerification ? '平台已核实' : '人工已确认'}</h4>
            <p>{active.simulation ? '未向平台发布，不计入经营数据。' : '平台核实：' + (active.platformVerification ? '已核实' : '未核实')}</p>
          </div>
          <FeedbackHistory delivery={active} visible={expanded ?? true}/>
          <div className="handoff-link">
            {active.simulation ? null
              : <a href={active.workLink} target="_blank" rel="noreferrer">打开平台作品</a>}
            <CopyValue key={active.workLink} value={active.workLink} label="链接"/>
          </div>
        </section>}
        {!readOnly && active.handoffState==='handed_off' && !complete &&
          <Declaration key={String(active.manualConfirmed)} delivery={active} write={write}
            busy={disabled} approved={eligible} historical={historical}/>}
        {active.manualConfirmed && <p className="handoff-changes">平台改动 · {
          active.events.findLast(event => event.platformChanges)?.platformChanges || '未记录'}</p>}
        {complete && !readOnly && <details open={!!historical}>
          <summary>补记平台改动</summary>
          <form className="handoff-form" key={active.events.length} onSubmit={(event) => {
            event.preventDefault()
            const form = new FormData(event.currentTarget)
            void write('/api/manual-deliveries/' + active.deliveryId + '/declarations', {
              platform:active.platform, action:'confirm', actor:formText(form,'actor'), on:active.manualPublishedOn,
              link:active.workLink, simulation:active.simulation, platformChanges:formText(form,'platformChanges'),
            })
          }}>
            <label>补记人<input className="sm-field" name="actor" required maxLength={100}/></label>
            <label>实际改动<textarea className="sm-field" name="platformChanges" required maxLength={4000}/></label>
            <button type="submit" className="sm-btn sm-btn--primary" disabled={disabled}>
              {historical?'第 '+active.versionNumber+' 版 · 保存补记':'保存补记'}
            </button>
          </form>
        </details>}
        {(eligible && active.reviewId===review || active.handoffState==='handed_off') &&
          <div className="handoff-source">
            <DeliveryArchive delivery={active} onServed={onServed}/>
            <div className="sm-actions">
              {active.files?.some(file=>file.key==='body') &&
                <a href={'/api/creatives/versions/'+active.versionId+'/files/body'} target="_blank" rel="noreferrer"
                  className="sm-btn sm-btn--ghost"><IconFile size={16}/>查看交付原文</a>}
              {eligible && active.reviewId===review && <ApprovedCopy delivery={active}/>}
            </div>
          </div>}
        {!historical && active.handoffState==='prepared' && <Declaration delivery={active}
          write={write} busy={disabled} approved={eligible && active.reviewId===review}/>}
      </div>

    </div>}
  </>
  if (expanded !== undefined) {
    return open ? <section className="manual-creative-delivery" aria-label="人工交付" hidden={!expanded}>{content}</section> : null
  }
  return <details className="manual-creative-delivery" onToggle={(e)=>{
    if (e.target===e.currentTarget && e.currentTarget.open) visit(true)
  }}>
    <summary>已审作品的人工交付</summary>
    {open && content}
  </details>
}
