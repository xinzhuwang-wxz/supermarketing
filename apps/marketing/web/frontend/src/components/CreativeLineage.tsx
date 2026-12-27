import { formatFen } from '../lib/money'
import { PLATFORMS } from '../lib/publicationPlatforms'
import { formText } from '../lib/inputText'
import { useEffect, useRef, useState } from 'react'
import { request } from '../lib/api'
import { pendingCommandKey, readPendingCommand, storePendingCommand } from '../lib/pendingCommand'

type Rating = { purpose: string; revision: number; decision: string; reason: string; scope: string; state: string }
type Mark = {
  kind: string
  text: string
  source: string
  method: string
  certainty?: string
  confidence?: number
  coverage: string
  seconds?: number[]
  region?: number[]
  supersedes?: number
}
type Material = {
  paragraphs?: Record<string, number>
  annotation?: Mark
  correction?: Mark & { version: number }
  movie?: { speed?: number; sourceSize?: number[]; cropPixels?: number[]; duration: number }
  key: string
  role: string
  outputs: string[]
  state: 'available' | 'unknown' | 'changed' | 'missing' | 'restricted' | 'unavailable'
  name?: string
  assetId?: string
  assetVersion?: number
  sourceSha256?: string
  accessVersion?: string
  fragment?: number
  region?: number[]
  seconds?: number[]
  assessments?: Rating[]
  productionAssessments?: Rating[]
}
type WindowInput = {
  reportId: string
  reportVersion: number
  reportInputs: number
  reportBasis: string
  observationId: string
  revision: number
  source: string
  basis: 'simulation' | 'observed'
  metric: string
  unit: string
  start: string
  end: string
  value: number | null
  numerator: number | null
  denominator: number | null
  denominatorLabel: string
}
type Publication = {
  publicationId: string
  title: string
  source: string
  observedAt: string
  textState: 'same' | 'edited' | 'unknown'
  bodySha256: string
  incomplete?: boolean
  windows: WindowInput[]
}
type Delivery = {
  deliveryId: string
  reviewId: string
  state: 'declared' | 'handed' | 'prepared'
  platform: string
  created: string
  digest: string
  aligned: boolean
  simulation: boolean
  sourceConflict?: boolean
  generation: number
  publications: Publication[]
}
type Lineage = {
  accountId: string
  workId: string
  versionId: string
  packageVersion?: number
  number: number
  bindingGeneration: number
  files: Record<string, { name: string; sha256: string }>
  uses: Material[]
  deliveries: Delivery[]
}
const states = { available: '原件已核对', unknown: '缺少原件关联', changed: '原版本或标注已变化',
  unavailable: '素材目录暂不可用', missing: '原件缺失或摘要不符', restricted: '素材或片段权限受限' }
const origin: Record<string,string> = { manual: '人工登记', import: '手工导入', simulation: '演练' }
const textStates = { same: '声明标题与正文沿用交付版', edited: '实发文字有修改', unknown: '实发文字版本待核对' }
const stages = { declared: '已登记人工发表', handed: '已交接', prepared: '交付包已准备' }
const date = (s: string) => new Date(s).toLocaleString('zh-CN', { hour12: false })
const amount = (v: number | null) => v == null ? '缺失' : v.toLocaleString('zh-CN', { maximumFractionDigits: 2 })
const describe = (item: WindowInput) => item.metric + ' · ' + (item.value == null
  ? item.numerator == null ? '缺失' : '分母不足'
  : item.unit === '分' ? formatFen(item.value) : amount(item.value) + item.unit)


function Windows({ snapshot }: { snapshot: Publication }) {
  return <section className="lineage-snapshot">
    <strong>{origin[snapshot.source]} · {snapshot.title || '未记录标题'}</strong>
    <p>{snapshot.source === 'simulation'
      ? (snapshot.textState === 'same' ? '演练文字沿用交付版' : snapshot.textState === 'edited' ? '演练文字有修改' : '演练文字待核对')
      : textStates[snapshot.textState]} · 媒体是否沿用待核实</p>
    <p>{date(snapshot.observedAt)} · <a href={'#/improvements/publication/' + snapshot.publicationId}>查看作品反馈</a></p>
    {snapshot.bodySha256 && <details><summary>核对记录编号与原文</summary><p>{snapshot.publicationId}<br/>{snapshot.bodySha256}</p></details>}
    {snapshot.incomplete && <p role="alert">有报告缺少可核对的输入，未列入下方结果。</p>}
    {!snapshot.windows.length && <p>没有可核对的作品窗口。</p>}
    {(['observed', 'simulation'] as const).map((basis) => {
      const rows = snapshot.windows.filter(w => w.basis === basis)
      return rows.length > 0 && <details key={basis}>
        <summary>{basis === 'simulation' ? '演练记录' : '人工或导入观测'} · {rows.length} 条报告引用</summary>
        {rows.map(w => <div className="lineage-window" key={w.reportId + w.observationId}>
          <strong>{describe(w)}</strong>
          <p>{date(w.start)} 至 {date(w.end)}</p>
          <p>{origin[w.source]} · 观测修订 {w.revision} · 分母 {amount(w.denominator)}（{w.denominatorLabel}）</p>
          <p>报告 v{w.reportVersion} 纳入 {w.reportInputs} 件 · 此处仅显示本篇输入{w.reportBasis === 'mixed' && ' · 历史报告含混合来源'}</p>
          <details><summary>核对记录编号</summary><small>报告 {w.reportId} · 观测 {w.observationId}</small></details>
        </div>)}
      </details>
    })}
  </section>
}

function Evidence({ mark, label }: { mark: Mark; label: string }) {
  return <p>
    <strong>{label} · {mark.kind}</strong>　{mark.text}<br/>
    {mark.seconds && mark.seconds.join('–') + ' 秒 · '}
    {mark.region && '区域 ' + mark.region.join('，') + ' · '}
    {mark.coverage}<br/>
    {mark.source} · {mark.certainty ?? '待核'} · {mark.method} · 置信度 {mark.confidence == null ? '未记录' : mark.confidence}
    {mark.supersedes && ' · 更正自 v' + mark.supersedes}
  </p>
}

function MoviePosition({ item, url }: { item: Material; url: string }) {
  const [position, setPosition] = useState(0)
  const [failed, setFailed] = useState(false)
  if (!item.movie || !item.seconds) return null
  const { speed = 1, sourceSize, cropPixels } = item.movie
  const [start, end] = item.seconds
  const source = Math.min(end, start + position * speed)
  return <>
    <p>原片 {start}–{end} 秒 · {speed} 倍速 · 导出 {item.movie.duration.toFixed(3)} 秒
      {sourceSize && cropPixels && <><br/>原片 {sourceSize.join(' × ')} 像素 · 左上角 ({cropPixels.slice(0,2).join(', ')})
        ，右下角 ({cropPixels.slice(2).join(', ')})</>}
    </p>
    {item.state === 'available' && <details>
      <summary>播放导出镜头并查原片时间</summary>
      <video controls playsInline preload="none" src={url} style={{ maxWidth: '100%', maxHeight: '45vh' }}
        onError={() => setFailed(true)} onTimeUpdate={e => setPosition(e.currentTarget.currentTime)}/>
      {failed ? <p role="alert">镜头暂不可播放，请刷新记录并核对授权。</p> :
        <p>导出 {position.toFixed(3)} 秒 · 对应原片约 {source.toFixed(3)} 秒</p>}
    </details>}
  </>
}

function Assess({ data, item, refresh }: { data: Lineage; item: Material; refresh: () => void }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [purpose, setPurpose] = useState(item.role)
  const latest = item.assessments?.find(r => r.purpose === purpose.trim())
  const windows = data.deliveries.flatMap(d => d.publications.flatMap(p => p.windows
    .filter(w => w.basis === 'observed' && w.reportBasis === 'observed' && p.textState === 'same')
    .map(w => ({ ...w, publicationId: p.publicationId }))))
  const [reference, setReference] = useState('')
  const selected = windows.find(w => w.reportId === reference)
  async function save(form: HTMLFormElement) {
    const input = new FormData(form)
    const evidence = ['作品 ' + data.versionId, '文件 ' + data.files[item.key].sha256,
      selected && '快照 ' + selected.publicationId + ' · 报告 ' + selected.reportId + ' · 观测 ' + selected.observationId,
      formText(input, 'basis')].filter(Boolean).join(' · ')
    const body = {
      accountId: data.accountId, bindingGeneration: data.bindingGeneration, assetVersion: item.assetVersion,
      accessVersion: item.accessVersion, expected: latest?.revision ?? 0, usage: 'research', purpose: purpose.trim(),
      fragment: item.fragment ?? null, decision: formText(input, 'decision'), dimension: '用途相关性',
      reason: formText(input, 'reason'), evidence, window: selected ? selected.start + ' 至 ' + selected.end : '',
      scope: '账号包 v' + (data.packageVersion ?? '未知') + ' · 作品 v' + data.number + ' · ' + item.role + ' · ' + formText(input, 'scope'),
    }
    setBusy(true)
    setError('')
    try {
      const path = '/api/sku-library/assets/' + item.assetId + '/assessments'
      const signature = await pendingCommandKey('sm_creative_asset_decision', [path, body])
      const commandId = readPendingCommand(signature) ?? crypto.randomUUID()
      storePendingCommand(signature, commandId)
      await request(path, { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ commandId, ...body }) })
      storePendingCommand(signature, null)
      refresh()
    } catch (e) { setError(e instanceof Error ? e.message : '请刷新核对原评价') }
    finally { setBusy(false) }
  }
  return <details>
    <summary>本号内部用途评价 · {item.assessments?.length ?? 0} 项</summary>
    {item.assessments?.map(r => <p key={r.purpose}>{r.purpose} v{r.revision} · {r.state} · {r.decision} · {r.reason}<br/>{r.scope}</p>)}
    <form onSubmit={(event) => { event.preventDefault(); void save(event.currentTarget) }}>
      <fieldset disabled={busy}>
        <p>评价写入本号素材库，仅供内部研究。作品表现受多种因素影响，请写明具体画面或声音依据。</p>
        <label>评价用途<input className="sm-field" value={purpose} onChange={e => setPurpose(e.target.value)} required maxLength={120}/></label>
        <label>判断<select className="sm-field" name="decision" required defaultValue=""><option value="" disabled>请选择</option>
          <option>采纳</option><option>限制</option><option>拒绝</option></select></label>
        <label>适用场景<input className="sm-field" name="scope" required maxLength={360}/></label>
        <label>判断理由<input className="sm-field" name="reason" required maxLength={1000}/></label>
        <label>素材依据<input className="sm-field" name="basis" required maxLength={1000} placeholder="例如，手部遮挡了需展示的刻度，建议补拍"/></label>
        {windows.length > 0 && <label>附作品观察作为背景<select className="sm-field" value={reference} onChange={e => setReference(e.target.value)}>
          <option value="">不附观察</option>
          {windows.map(w => <option key={w.reportId} value={w.reportId}>{describe(w)} · 截至 {date(w.end)} · 报告 v{w.reportVersion}</option>)}
        </select></label>}
        {error && <p role="alert">{error}</p>}
        <button className="sm-btn" disabled={!purpose.trim()}>{busy ? '正在保存…' : latest ? '更新用途评价 v' + latest.revision : '保存本号用途评价'}</button>
      </fieldset>
    </form>
  </details>
}

export default function CreativeLineage({ active, account, work, version, invalidate, output }: {
  output: string
  invalidate: () => void
  active: boolean
  account: string
  work: string
  version: string
}) {
  const root = window.location.pathname.replace(/\/index\.html$|\/$/g, '')
  const [reload, setReload] = useState(0)
  const [data, setData] = useState<Lineage>()
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  function refreshLineage() {
    setError('')
    setData(undefined)
    setReload(n => n + 1)
  }
  const requestId = useRef(0)
  useEffect(() => {
    if (!active) { setData(undefined); return }
    setError('')
    const controller = new AbortController()
    const { signal } = controller
    const id = ++requestId.current
    request<Lineage>('/api/creatives/versions/' + version + '/lineage', { signal }).then((value) => {
      if (signal.aborted || id !== requestId.current) return
      if (value.accountId !== account || value.workId !== work || value.versionId !== version) throw Error('账号或版本不一致，请重新打开原作品')
      if (value.uses.some(item => ['changed', 'restricted', 'missing', 'unavailable'].includes(item.state))) invalidate()
      setData(value)
    }).catch((e) => { if (!signal.aborted) { invalidate(); setError(e.message) } })
    return () => controller.abort()
  }, [active, account, work, version, reload, invalidate])
  const target = useRef<HTMLElement>(null)
  useEffect(() => {
    if (active && output && data) target.current?.focus()
  }, [active, output, data])
  return <section className="creative-lineage">
    <div className="signal-tools">
      <h5>素材去向与作品表现</h5>
      <button type="button" className="sm-btn" onClick={() => { setNotice(''); refreshLineage() }}>刷新记录</button>
    </div>
    {notice && <p role="status">{notice}</p>}
    {error && <p role="alert">{error}</p>}
    {!error && !data && <p role="status">正在核对本版素材、交付和反馈…</p>}
    {data && <>
      <h5>第 {data.number} 版 · 用到 {data.uses.length} 项素材</h5>
      {!data.uses.length && <p>未找到能对应原素材的成品文件。</p>}
      {output && !data.uses.some(item => item.outputs.includes(output)) &&
        <p role="status">未找到这个文件的原件记录。</p>}
      {data.uses.map(item => <section key={item.key} className="lineage-source" tabIndex={-1}
        ref={item.outputs.includes(output) ? target : undefined}>
        <strong>{item.role} · {item.name || states[item.state]}{item.assetVersion && ' · 第 ' + item.assetVersion + ' 版'}</strong>
        <p>成品文件 · {item.outputs.map(key => data.files[key].name + (item.paragraphs?.[key] ? '（正文第 ' + item.paragraphs[key] + ' 段）' : '')).join('、')}</p>
        {item.annotation && <Evidence mark={item.annotation} label={'采用标注 v' + item.fragment}/>}
        {item.correction && <>
          <p role="alert">原标注已失效，旧版仅保留采用依据。请在新一轮制作中重新选入。</p>
          <Evidence mark={item.correction} label={'最新标注 v' + item.correction.version}/>
          {item.assessments?.map(r => <p key={r.purpose}>{r.purpose} · {r.state} · {r.decision} · {r.reason}</p>)}
        </>}
        {item.productionAssessments?.map(r => <p key={r.purpose}>
          本号外发制作 · {r.purpose} v{r.revision} · {r.state} · {r.decision} · {r.reason} · {r.scope}
        </p>)}
        {item.movie && <MoviePosition item={item} url={root + '/api/creatives/versions/' + version + '/files/' + item.key}/>}
        {item.state === 'available' ? <>
          <p>{item.fragment && '标注 v' + item.fragment + ' · '}{item.seconds && item.seconds.join('–') + ' 秒 · '}
            {item.region && '取景区域 ' + item.region.join('，') + ' · '}
            <a href={root + '/api/sku-library/assets/' + item.assetId + '/original'} download={item.name}>下载已核对原件</a></p>
          <details><summary>校验原件和成品</summary>
            <p>素材 {item.assetId} · {item.sourceSha256}</p>
            {item.outputs.map(key => <p key={key}>{data.files[key].name} · {data.files[key].sha256}</p>)}
          </details>
          <Assess data={data} item={item} refresh={() => { setNotice('本号用途评价已保存'); refreshLineage() }}/>
        </> : <p>{item.state === 'unknown' ? '没有可验证的原件对应关系。' : '请核对原件、版本或可用范围，再决定是否补拍。'}</p>}
      </section>)}
      <h5>本版交付 · {data.deliveries.length} 次</h5>
      {!data.deliveries.length && <p>尚无对应本版的交付记录。</p>}
      {data.deliveries.map(d => <section className="lineage-source" key={d.deliveryId}>
        <strong>{d.simulation ? '演练已登记' : stages[d.state]} · {PLATFORMS.find(p=>p.key===d.platform)?.label??d.platform}</strong>
        <p>{date(d.created)} · {d.aligned ? '交付清单与本版文件对应' : '交付清单不一致，暂不关联反馈'}</p>
        <details><summary>查看本次交付凭据</summary><p>交付 {d.deliveryId}<br/>审核 {d.reviewId}<br/>交付包摘要 {d.digest}</p></details>
        {d.sourceConflict && <p role="alert">有记录与原演练交付来源不符，已排除。</p>}
        {!d.publications.length && <p>{d.simulation ? '暂无演练反馈。' : '未核对到实发版本，实际采用的素材未知。'}</p>}
        {d.publications.map(snapshot => <Windows key={snapshot.publicationId} snapshot={snapshot}/>)}
      </section>)}
    </>}
  </section>
}
