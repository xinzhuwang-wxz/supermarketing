import { YuanInput } from './YuanInput'
import { formatFen, parseYuan } from '../lib/money'
import { handoffState,type Delivery } from './captureHandoffState'
import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { request } from '../lib/api'
import MaterialUpload from './MaterialUpload'
import type { UploadScope } from '../lib/materialUpload'
import CaptureMediaDiagnostics from './CaptureMediaDiagnostics'
import { workStates } from './MatrixOperations'

type Asset = { revoked?: number; use?: string; id: string; sku: string; variant: string; name: string; mime: string }
type Fragment = { version: number; text: string; seconds?: number[]; region?: number[] }
type Receipt = {
  handoffPending?:boolean
  simulation?: boolean
  receiptId: string
  usable: boolean
  reason?: string
  assetId?: string
  semanticPass: boolean
  digest?: string
  findings?: string
  cents: number
  settledCents?: number
  technical?: { width: number; height: number; duration?: number }
  proof?: Fragment
  deliveries: Delivery[]
}
type Trace = { shot: { shotId: string; action: string }; receipts: Receipt[] }

async function post<T>(path: string, body: object | FormData) {
  return request<T>(path, {
    method: 'POST',
    ...(body instanceof FormData
      ? { body }
      : { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
  })
}

export default function CaptureReturn({
  targeted,
  onReviewed,
  scope,
  shotId,
  sku,
  variant,
  reviewer,
  users,
}: {
  onReviewed?:()=>Promise<void>
  targeted?: boolean
  scope: UploadScope
  shotId: string
  sku: string
  variant: string
  reviewer: string
  users: { accountId:string; workId:string;title:string;signal?:string|null }[]
}) {
  const [step, setStep] = useState<'mark' | 'review'>('mark')
  const [confirm,setConfirm]=useState('')
  const [unknown,setUnknown]=useState(false)
  const requestId=useRef(0)
  const [loading,setLoading]=useState(false)

  const panel = useRef<HTMLDetailsElement>(null)
  useEffect(() => {
    if (!targeted || !panel.current) return
    panel.current.open = true
    panel.current.closest('section')?.scrollIntoView({ block: 'start' })
  }, [targeted])
  const [assets, setAssets] = useState<Asset[]>([])
  const [selected, setSelected] = useState('')
  const [fragments, setFragments] = useState<Fragment[]>([])
  const [fragment, setFragment] = useState('')
  const [receipts, setReceipts] = useState<Receipt[]>([])
  const [traces, setTraces] = useState<Trace[]>([])
  const [traced,setTraced]=useState('')
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const [reviewFailed, setReviewFailed] = useState(false)
  const command = useRef<{ body: string; id: string } | null>(null)
  const url = '/api/capture/shots/' + shotId + '/returns'
  const asset = assets.find(a => a.id === selected)
  const load = useCallback(async () => {
    const seq=++requestId.current
    setLoading(true)
    try {
      const [ledger, returns] = await Promise.all([
        request<{ assets: Asset[] }>('/api/sku-library'),
        request<Receipt[]>(url),
      ])
      if(seq!==requestId.current)return
      setAssets(ledger.assets.filter(a => a.sku === sku && a.variant === variant))
      setReceipts(returns);setUnknown(false);setConfirm('')
      if(returns.some(r=>r.semanticPass))setReviewFailed(false)
    } finally {if(seq===requestId.current)setLoading(false)}
  }, [url, sku, variant])
  function chooseAsset(id:string) {
    if (selected === id) return
    setStep('mark')
    setFragments([])
    setFragment('')
    setSelected(id)
    setReviewFailed(false)
  }
  useEffect(() => {
    if (!selected) return
    const controller = new AbortController()
    const { signal } = controller
    request<{ evidence: Fragment[] }>('/api/sku-library/assets/' + selected, { signal })
      .then((r) => {
        if (!signal.aborted) {
          setFragments(r.evidence)
          if (r.evidence.length) setStep('review')
          setFragment(String(r.evidence.at(-1)?.version || ''))
        }
      })
      .catch((e) => {
        if (!signal.aborted) setMessage(String(e))
      })
    return () => controller.abort()
  }, [selected])
  async function run(fn: () => Promise<void>) {
    setBusy(true)
    setMessage('')
    try {
      await fn()
    } catch (e) {
      setMessage(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }
  function upload(data: FormData, committed: () => void) {
    void run(async () => {
      const r = await post<{ id: string }>('/api/sku-library/assets', data)
      committed()
      await load()
      chooseAsset(r.id)
      setMessage('原件已登记，请标注并验收')
    })
  }
  function annotate(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const data = new FormData(e.currentTarget)
    const timed = asset?.mime.startsWith('video')
    const coords=data.getAll('position').map(v=>Number(v)/(timed?1:100))
    if(!(timed?coords[0]<coords[1]:coords[0]<coords[2]&&coords[1]<coords[3])){
      setMessage(timed?'结束时间须晚于开始时间。':'请核对取景范围，右边须在左边之后，下边须在上边之后。')
      return
    }
    const body = {
      kind: timed ? '转录' : '区域标注',
      text: data.get('text'),
      source: '逐镜人工标注',
      coverage: data.get('coverage'),
      ...(timed ? { seconds: coords } : { region: coords }),
    }
    void run(async () => {
      const r = await post<{ version: number }>('/api/sku-library/assets/' + selected + '/evidence', body)
      const result = await request<{ evidence: Fragment[] }>('/api/sku-library/assets/' + selected)
      setFragments(result.evidence)
      setFragment(String(r.version))
      setStep('review')
      setMessage('片段已登记')
    })
  }
  function review(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const data = new FormData(e.currentTarget)
    const body = {
      assetId: selected,
      fragment: Number(fragment),
      reviewer: data.get('reviewer'),
      findings: data.get('findings'),
      cents: parseYuan(String(data.get('cents')),1e9),
      semanticPass: data.get('decision') === 'accept',
    }
    const key = JSON.stringify(body)
    if (command.current?.body !== key) command.current = { body: key, id: crypto.randomUUID() }
    const commandId = command.current.id
    setReviewFailed(false)
    void run(async () => {
      try {
        await post(url, { ...body, commandId })
      } catch (error) {
        setReviewFailed(true)
        if (error instanceof TypeError) {
          throw new Error('连接中断，验收结果待核对。请保留当前内容重试，或重新打开查看回执。')
        }
        throw error
      }
      try {
        await Promise.all([load(),onReviewed?.()])
        setMessage('验收结果已登记')
      } catch {
        setMessage('验收结果已登记，回执暂时无法读取。可收起后重新打开逐镜验收查看。')
      }
    })
  }
  const accepted=receipts.find(r=>r.semanticPass)
  const beneficiaries=Array.from(new Map(users.map(u=>[u.workId,u])).values())
  const selectedWork=beneficiaries.filter(u=>u.accountId===scope.owner?.accountId)
  const pending=accepted&&selectedWork.some(u=>!accepted.deliveries.some(d=>d.work===u.workId))
  async function recover(){
    if(!accepted||accepted.receiptId!==confirm||unknown||loading)return
    const directory=await request<{ active:string|null;accounts:{ accountId:string;bindingGeneration:number }[] }>('/api/operating-accounts')
    if((directory.active||'')!==(scope.owner?.accountId||'')||scope.owner&&directory.accounts.find(a=>a.accountId===directory.active)?.bindingGeneration!==scope.owner.bindingGeneration){
      setConfirm('');throw new Error('账号或绑定已变化，请重新读取原镜头。')
    }
    setConfirm('')
    ++requestId.current
    try{
      const next=await post<Receipt[]>('/api/capture/shots/'+shotId+'/dispatch',{})
      const result=next.find(r=>r.receiptId===accepted.receiptId)
      if(!result)throw new Error('回执不一致')
      setReceipts(next);setTraces([])
      setMessage(result.handoffPending?'仍有工作未确认，请刷新核对。':'已查回原验收，逐项交接状态见下方。')
    }catch{
      setUnknown(true)
      setMessage('交接结果未确认。请先刷新原验收与工作状态，再决定是否重试。')
    }
  }
  return (
    <details id={'return-'+shotId} className="capture-return" ref={panel} onToggle={(event) => {
      if (event.currentTarget.open) void load().catch(e => setMessage(String(e)))
      else setConfirm('')
    }}>
      <summary>逐镜回传与验收{receipts.length>0 && (receipts.some(r=>r.semanticPass && r.usable)?' · 已验收':' · 待复核')}</summary>
      {loading&&<p role="status">核对原镜头和验收记录…</p>}
      {(receipts.length>0||message||reviewFailed)&&<section className="shot-delivery">
        {accepted&&<strong>{unknown?'结果待查回':accepted.handoffPending||pending?'验收已保存，交接待确认':!beneficiaries.length?'验收已保存，待关联工作':'原验收与交接记录'}</strong>}
        {accepted&&!accepted.usable&&<p role="alert">{accepted.reason||'当前账号无法复核原素材，请核对授权。'}</p>}
        {selectedWork.map(w=>w.signal&&<p key={w.workId}><a href={'#/ideas/signal/'+w.signal+'/'+w.workId}>回到原工作 · {w.title}</a></p>)}
        {message && <p role="status">{message}</p>}
        {receipts.map(r => (
          <div key={r.receiptId}>
            <p>
              {r.simulation && '演练 · '}{r.semanticPass ? '已验收' : '需补拍'} · {r.findings || r.reason} · 登记 {formatFen(r.cents)} · 结算{' '}
              {r.settledCents==null?'待核对':formatFen(r.settledCents)}
            </p>
            {r.technical && (
              <p>
                {r.technical.width} × {r.technical.height} 像素
                {r.proof?.seconds&&' · '+r.proof.seconds.join(' 至 ')+' 秒'}
                {r.proof?.region&&' · '+(r.proof.region.join(',')==='0,0,1,1'?'整幅画面':
                  r.proof.region.map((v,i)=>['左','上','右','下'][i]+Number((v*100).toFixed(2))+'%').join(' '))}
              </p>
            )}
            {r.deliveries.map(d => (
              <p key={d.work}>
                {beneficiaries.find(u=>u.workId===d.work)?.title||'关联任务'} · {handoffState(r,d.work)} ·{' '}
                {workStates[d.currentState ?? ''] ?? '待核实'}
                <br />验收时 · {d.reason}
              </p>
            ))}
          </div>
        ))}
        <div className="sm-actions">
          <button type="button" className="sm-btn" disabled={busy||loading}
            onClick={() => void run(load)}>刷新验收与工作状态</button>
          {accepted?.usable&&beneficiaries.length>0&&(pending||accepted.handoffPending||accepted.deliveries.some(d=>!d.woken))&&(
            confirm===accepted.receiptId?<section role="group" aria-label="确认本镜头递送">
              <p>将复核本镜头关联的 {beneficiaries.length} 项工作，按原验收递送。已交接的任务不会重复处理。</p>
              <button type="button" className="sm-btn sm-btn--primary" disabled={busy||loading||!scope.ready} onClick={()=>void run(recover)}>确认递送本镜头</button>
              <button type="button" className="sm-btn" disabled={busy} onClick={()=>setConfirm('')}>取消</button>
            </section>:<button type="button" className="sm-btn" disabled={busy||unknown||loading||!scope.ready} onClick={()=>setConfirm(accepted.receiptId)}>
              {pending||accepted.handoffPending?'恢复本镜头交接':'重试工作递送'}</button>
          )}
          {beneficiaries.map(u => (
            <button
              type="button"
              className="sm-btn"
              key={u.accountId + u.workId}
              onClick={() =>
                run(async () => {
                  setTraced(u.workId);setTraces([])
                  setTraces(await request<Trace[]>('/api/capture/works/' + encodeURIComponent(u.workId) + '/capture'))
                })
              }
            >
              追溯工作 · {u.title}
            </button>
          ))}
        </div>
        {traces.map(t => (
          <p key={t.shot.shotId}>
            <a href={'#/outputs?shot='+t.shot.shotId}>{t.shot.action}</a> ·{' '}
            {t.receipts.length
              ? t.receipts.map(r => (r.usable === false ? r.reason : handoffState(r,traced))).join('；')
              : '尚缺合格回传'}
          </p>
        ))}
      </section>}
      <details className="capture-upload" hidden={!!selected}>
        <summary>上传新原件</summary>
        <div>
          <MaterialUpload scope={scope} busy={busy} upload={upload}
            capture={{ shotId, sku, variant, readers: users.map(user => user.accountId) }} />
        </div>
      </details>
      <label>
        待验素材
        <select
          value={selected}
          disabled={busy}
          onChange={e => chooseAsset(e.target.value)}
        >
          <option value="">{selected ? '返回上传新原件' : '选择同变体素材'}</option>
          {assets.map((a,index) => (
            <option key={a.id} value={a.id} disabled={!!a.revoked || a.use === 'research'}>
              {a.revoked ? '已撤权 · ' : a.use === 'research' ? '仅研究 · ' : ''}
              {a.name}{assets.filter(row=>row.name===a.name).length>1 && ' · 第 '+(index+1)+' 件'}
            </option>
          ))}
        </select>
      </label>
      {selected && (!asset || !!asset.revoked || asset.use === 'research') && <p role="alert">原件不可用，请选择其他已获授权的素材。</p>}
      {asset && !asset.revoked && asset.use !== 'research' && (
        <div className="capture-inspect" key={asset.id}>
          <div className="capture-media">
            {asset.mime.startsWith('video') ? (
              <video
                controls
                preload="metadata"
                style={{ maxWidth: '100%', maxHeight: '55vh' }}
                src={'/api/sku-library/assets/' + asset.id + '/original'}
              />
            ) : (
              <img alt="待验原件" style={{ maxWidth: 'min(280px,100%)' }} src={'/api/sku-library/assets/' + asset.id + '/original'} />
            )}
          </div>
          <div>
            <div role="group" aria-label="回传处理" className="asset-tabs">
              <button type="button" className="library-tab" aria-pressed={step === 'mark'} onClick={() => setStep('mark')}>标注实际画面</button>
              <button type="button" className="library-tab" aria-pressed={step === 'review'} disabled={!fragments.length}
                onClick={() => setStep('review')}>逐镜验收 · {fragments.length}</button>
            </div>
            <form hidden={step !== 'mark'} onSubmit={annotate}>
              <fieldset disabled={busy}>
                <legend>标注实际画面</legend>
                {asset.mime.startsWith('video')?<div className="capture-position">
                  <label>开始（秒）<input type="number" min="0" step="any" name="position" required/></label>
                  <label>结束（秒）<input type="number" min="0" step="any" name="position" required/></label>
                </div>:<>
                  <p>默认标注整张图。局部画面请从图片左上角起算，填写四条边所在的百分比。</p>
                  <div className="capture-position">
                    {['左','上','右','下'].map((edge,i)=><label key={edge}>{edge}边（%）
                      <input type="number" min={0} max={100} step="any" defaultValue={i<2?0:100} name="position" required/>
                    </label>)}
                  </div>
                </>}
                <label>
                  画面内容
                  <input name="text" required />
                </label>
                <label>
                  覆盖与缺口
                  <input name="coverage" required />
                </label>
                <button className="sm-btn sm-btn--primary">登记片段</button>
              </fieldset>
            </form>
            <form hidden={step !== 'review'} onSubmit={review}>
              <fieldset disabled={busy}>
                <legend>逐镜验收</legend>
                <label>
                  验收片段
                  <select required value={fragment} onChange={e => setFragment(e.target.value)}>
                    <option value="">选择片段</option>
                    {fragments.map(f => (
                      <option key={f.version} value={f.version}>
                        {f.version} · {f.text}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  验收人姓名
                  <input name="reviewer" required placeholder={reviewer} />
                </label>
                <label>
                  内容与规格检查依据
                  <input name="findings" required />
                </label>
                <label>
                  实际费用（元）
                  <YuanInput required maxFen={1e9} name="cents" />
                </label>
                <label>
                  判定
                  <select name="decision">
                    <option value="redo">需补拍</option>
                    <option value="accept">符合镜头规格</option>
                  </select>
                </label>
                <button className="sm-btn sm-btn--primary">登记验收</button>
                {reviewFailed && (
                  <p role="status">验收结果未确认，素材、片段和填写内容已保留。处理问题后，点击「登记验收」重试。</p>
                )}
              </fieldset>
            </form>
          </div>
        </div>
      )}
      <CaptureMediaDiagnostics/>
    </details>
  )
}
