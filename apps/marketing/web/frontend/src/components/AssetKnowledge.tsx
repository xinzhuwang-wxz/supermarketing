import { formatFen } from '../lib/money'
import { assetSummary, transformationLabel, libraryError } from './libraryModel'
import ClipQuality from './ClipQuality'
import { useRef, useState, type RefObject, type FormEvent } from 'react'
import { analyzeMedia, type Measurement } from '../lib/assetMeasurement'
import { request } from '../lib/api'
import type { MaterialOwner } from '../lib/materialUpload'

export type Evidence = {
  version: number
  kind: string
  text: string
  source: string
  coverage: string
  asset_version: number
  region: number[] | null
  seconds: number[] | null
  method?: string
  certainty?: '推测' | '已核事实' | null
  confidence?: number | null
  supersedes?: number
  commandId?: string
}
type Decision = {
  purpose: string
  usage: string
  decision: string
  scope: string
  reason: string
  evidence: string
  dimension: string
  window: string
  fragment: number | null
  revision: number
  state: string
  method: string
  created: string
  commandId: string
  assetVersion: number
}
type IndexVersion = { method: string; digest: string; indexed: boolean }
type Recheck = {
  commandId: string
  created: string
  matches: boolean
  summary: string
  spec: string
  model: string
  elapsedMs: number
  externalCostCents: number
  corrections: number[]
  segments: number[][]
  indexVersion: IndexVersion
}
export type Knowledge = {
  indexVersion?: IndexVersion | null
  rechecks?: Recheck[]
  viewer: string | null
  generation: number | null
  accessVersion: string
  measurement: Measurement | null
  analysisError?: string
  evidence: Evidence[]
  history: Evidence[]
  assessments: Decision[]
  lineage: {
    parentVersion: number | null
    children: {
      id: string
      name: string
      transform: string
      version: number
      parentVersion: number | null
    }[]
  }
  works: { versionId: string; number: number; role: string; fragments: number[]; assetVersion: number }[]
  asset: { id: string; version: number; use: string; mime: string }
  readable: boolean
  writable: boolean
}

export function EvidencePosition(e: Pick<Evidence, 'region' | 'seconds'>) {
  return e.region ? '区域 ' + e.region.join(',') : '时码 ' + e.seconds?.join('–') + ' 秒'
}

function WorkPreview({ id, account }: { id: string; account: string | null }) {
  const [message, setMessage] = useState('')
  const [loading, setLoading] = useState(false)
  async function inspect() {
    setLoading(true)
    try {
      const work = await request<{ accountId: string; versionId: string; title: string; files: { name: string }[] }>(
        '/api/creatives/versions/' + id)
      if (work.accountId !== account || work.versionId !== id) throw new Error('账号或作品已切换，请重新查看')
      setMessage(work.title + ' · ' + work.files.map(file => file.name).join('、'))
    } catch (error) { setMessage(libraryError(error)) }
    finally { setLoading(false) }
  }
  return <>
    <button className="sm-btn" type="button" disabled={loading} onClick={() => void inspect()}>{loading ? '核对中…' : '核对作品文件'}</button>
    {message && <p role="status">{message}</p>}
  </>
}

export default function AssetKnowledge({ editor, tab, detail, busy, owner, locate, seek, open, action, adopt, playhead }: {
  editor: RefObject<HTMLFormElement | null>
  tab: string
  detail: Knowledge
  busy: boolean
  owner?: MaterialOwner
  seek: (seconds: number) => void
  adopt: (version: number) => void
  playhead: () => number | undefined
  locate: (e: Evidence) => void
  open: (id: string) => void
  action: (task: () => Promise<string>) => Promise<void>
}) {
  const { asset, history, evidence, works, assessments, lineage, readable, writable } = detail
  const [segment, setSegment] = useState<number[]>()
  const [edit, setEdit] = useState<Evidence>()
  const [review, setReview] = useState<Decision>()
  const [validation, setValidation] = useState('')
  const assessmentPanel = useRef<HTMLDetailsElement>(null)
  const replacement = edit && !evidence.some(item => item.version === edit.version)
    ? evidence.find((item) => {
      let version = item.supersedes
      while (version && version > edit.version) version = history.find(old => old.version === version)?.supersedes
      return version === edit.version
    }) : undefined
  const [confirmed, setConfirmed] = useState<number>()
  const stale = edit && !evidence.some(item => item.version === edit.version)
  const pending = useRef(new Map<string, string>())
  function save(endpoint: 'assessments' | 'evidence', payload: object, done: () => void) {
    const base = { accountId: detail.viewer, bindingGeneration: detail.generation,
      assetVersion: asset.version, accessVersion: detail.accessVersion }
    const key = JSON.stringify([base, endpoint, payload])
    const commandId = pending.current.get(key) ?? crypto.randomUUID()
    pending.current.set(key, commandId)
    const baseline = { ...base, commandId }
    const body = endpoint === 'evidence' ? { ...payload, baseline } : { ...payload, ...baseline }
    void action(async () => {
      const result = await request<{ revision?: number; version?: number }>('/api/sku-library/assets/' + asset.id + '/' + endpoint,
        { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
      pending.current.delete(key)
      done()
      return (result.revision ? '已保存用途评价 v' + result.revision : '证据已登记 v' + result.version)
    })
  }
  function reanalyze() {
    const base = { accountId: detail.viewer, bindingGeneration: detail.generation,
      assetVersion: asset.version, accessVersion: detail.accessVersion }
    const key = JSON.stringify([base, 'reanalyze'])
    const commandId = pending.current.get(key) ?? crypto.randomUUID()
    pending.current.set(key, commandId)
    void action(async () => {
      const result = await request<Recheck>('/api/sku-library/assets/' + asset.id + '/reanalyze', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...base, commandId }),
      })
      pending.current.delete(key)
      return '已重新分析原件 · ' + result.elapsedMs + ' 毫秒 · 外部费用 ' +formatFen(result.externalCostCents)
    })
  }
  function annotate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const { axis, coordinates, confidence, ...fields } = Object.fromEntries(new FormData(form))
    if ((axis !== 'region' && axis !== 'seconds') || typeof coordinates !== 'string') {
      setValidation('请选择标注方式并填写对应位置。')
      return
    }
    const parts = coordinates.split(/[,，]/).map(x => x.trim())
    if (parts.length !== (axis === 'region' ? 4 : 2) || parts.some(x => !x || !Number.isFinite(Number(x)))) {
      setValidation('用逗号分隔四个区域坐标或两个时间点。')
      return
    }
    setValidation('')
    save('evidence', { ...fields, [axis]: parts.map(Number), supersedes: replacement?.version ?? edit?.version,
      confidence: confidence ? Number(confidence) : null }, () => { form.reset(); setEdit(undefined); setSegment(undefined) })
  }
  function mark(boundary: 0 | 1) {
    const time = playhead()
    const form = editor.current
    if (!form || time == null || !Number.isFinite(time)) {
      setValidation('请先打开原件，暂停在需要的时间点。')
      return
    }
    const axis = form.elements.namedItem('axis') as HTMLSelectElement
    const coordinates = form.elements.namedItem('coordinates') as HTMLInputElement
    const parts = axis.value === 'seconds' ? coordinates.value.split(/[,，]/) : ['', '']
    parts[boundary] = String(Number(time.toFixed(3)))
    axis.value = 'seconds'
    coordinates.value = [parts[0], parts[1]].join(',')
    setValidation('')
  }
  function assess(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const fields = Object.fromEntries(new FormData(form))
    if (fields.fragment == null) {
      setValidation('请重新选择评价对象。')
      return
    }
    const fragment = Number(fields.fragment) || null
    const purpose = typeof fields.purpose === 'string' ? fields.purpose.trim() : ''
    if (!purpose) {
      setValidation('请填写本次用途。')
      return
    }
    const previous = assessments.find(row => row.usage === fields.usage && row.purpose === purpose && row.fragment === fragment)
    save('assessments', { ...fields, fragment, purpose, expected: previous?.revision ?? 0 }, () => {
      form.reset()
      setReview(undefined)
    })
  }
  function editFragment(e: Evidence) {
    setConfirmed(undefined)
    setEdit(e)
    setValidation('')
    requestAnimationFrame(() => {
      if (!editor.current?.contains(document.activeElement)) editor.current?.querySelector<HTMLInputElement>('input[name=text]')?.focus()
    })
  }
  return <div className="asset-knowledge">
    <div hidden={tab !== '标注'}>
      {readable && <>
        <h3>原件检查</h3>
        {asset.mime.startsWith('video/') &&
          <ClipQuality key={detail.viewer + '/' + detail.generation + '/' + detail.accessVersion} detail={detail} />}
        {!detail.measurement && detail.analysisError && <p role="alert">{detail.analysisError}</p>}
        {detail.measurement ? <>
          <p>{assetSummary(asset.mime,detail.measurement.summary)}</p>
          <button className="sm-btn" type="button" disabled={busy} onClick={reanalyze}>重新分析原件</button>
          <details><summary>技术参数与分析历史</summary>
            <p>{detail.measurement.summary}</p>
            <p>重新分析保留人工标注，不产生外部费用。</p>
            {detail.indexVersion && <small>标注检索 · {
              detail.indexVersion.indexed ? '已构建' : '按原记录检索'}</small>}
            {detail.rechecks?.map(row => <details key={row.commandId}>
              <summary>重测 {row.created} UTC · {row.matches ? '与原分析一致' : '结果有差异，请复核'}</summary>
              <p>{row.spec} · {row.model} · {row.summary}</p>
              <p>核对范围 · {row.segments.length ? row.segments.map(range => range.join('–') + ' 秒').join('、') : '首帧'}</p>
              <p>{row.elapsedMs} 毫秒 · 外部费用 {formatFen(row.externalCostCents)} · 保留纠正 {
                row.corrections.length ? 'v' + row.corrections.join('、v') : '0 条'}</p>
              <p>索引 {row.indexVersion.method} · {row.indexVersion.digest.slice(0, 12)} · {
                row.indexVersion.indexed ? '已构建' : '按原记录检索'}</p>
              <p>操作 {row.commandId}</p>
            </details>)}
          </details>
          {!!(assessments.length || works.length) && <p>本号待重评 {assessments.filter(row => row.state === '待重评').length} 项，{
            works.filter(work => work.assetVersion !== asset.version ||
              work.fragments.some(v => !evidence.some(e => e.version === v))).length} 处作品引用已变更。请到「用途」和「来源」核对。</p>}

          {!!detail.measurement.segments.length && <>
            <p>首、中、尾抽样核对 · 按时长取段，未识别动作</p>
            {detail.measurement.segments.map(range => <div className="capture-links" key={range[0]}>
              <button type="button" className="sm-btn" onClick={() => seek(range[0])}>定位 {range.join('–')} 秒</button>
              {writable && <button type="button" className="sm-btn" disabled={busy} onClick={() => {
                setSegment(range); setEdit(undefined)
                requestAnimationFrame(() => editor.current?.querySelector<HTMLInputElement>('input[name=text]')?.focus())
              }}>标注此段</button>}
            </div>)}
          </>}
        </> : <button type="button" className="sm-btn" disabled={busy} onClick={() => void action(async () => {
          const measured = await analyzeMedia(detail)
          return '技术分析完成 · ' + measured.summary
        })}>{detail.analysisError ? '重试技术分析' : '分析原件'}</button>}
      </>}
      {!readable && <p>原件读取权限已变化，暂时无法标注。</p>}
      <h3>标注 · {evidence.length}</h3>
      {readable && !!evidence.length && <p>{asset.use === 'research' ? '仅供内部研究，无法选用到外发制作。'
        : !owner ? '选择经营账号后可选用片段。' : !detail.measurement ? '完成技术分析后可选用片段。'
          : '选用会登记到「' + owner.displayName + '」的采用历史，保留本次标注版本。'}</p>}
      {evidence.map(e => <article key={e.version}>
        <strong>{e.kind} v{e.version} · {e.text}</strong>
        <p><EvidencePosition {...e} /> · 来源 {e.source} · 覆盖 {e.coverage}</p>
        <small>{e.certainty ?? '待核'} · {e.method ?? '方法未记录'}{e.confidence != null && ' · 置信度 ' + e.confidence}
          {e.supersedes && ' · 纠正自 v' + e.supersedes}</small>
        <div className="capture-links">
          <button className="sm-btn" disabled={!readable} onClick={() => locate(e)}>定位证据 v{e.version}</button>
          {readable && owner && asset.use === 'production' && detail.measurement &&
          <button type="button" className="sm-btn" disabled={busy} onClick={() => adopt(e.version)}>选用到本号制作</button>}
          {readable && writable && <button className="sm-btn" disabled={busy} onClick={() => editFragment(e)}>纠正标注 v{e.version}</button>}
        </div>
        {e.commandId && <details><summary>操作回执</summary>{e.commandId}</details>}
      </article>)}
      {!!history.length && <details><summary>历史标注 · {history.length}</summary>
        {history.map(e => <p
          key={e.version}>素材 v{e.asset_version} · {e.kind} v{e.version} · {e.text} · <EvidencePosition {...e} /> · {e.source} · {
            e.coverage} · {e.certainty ?? '待核'} · {e.method} · {e.commandId}</p>)}
      </details>}
      {readable && writable && <form key={edit?.version ?? segment?.join(',') ?? 0} ref={editor} onSubmit={annotate}>
        <fieldset disabled={busy}><legend>{edit ? '纠正标注 v' + edit.version : '添加标注'}</legend>
          <label>证据类型 <select name="kind" defaultValue={edit?.kind}>
            {['区域标注','转录','OCR','对象','动作','场景','构图','声音','技术特征'].map(label => <option key={label}>{label}</option>)}
          </select></label>
          <label>定位方式 <select name="axis" defaultValue={edit ? edit.seconds ? 'seconds' : 'region' : segment || /^(audio|video)/.test(asset.mime) ? 'seconds' : 'region'}>
            <option value="region">画面区域</option><option value="seconds">起止秒数</option></select></label>
          <label>位置<input name="coordinates" placeholder="区域 0,0,1,1 或秒数 2,8"
            defaultValue={(edit?.region ?? edit?.seconds ?? segment)?.join(',')} required /></label>
          {asset.mime.startsWith('image/') && <div className="capture-links">
            <button type="button" className="sm-btn" onClick={()=>{
              const form=editor.current
              if(!form)return
              const axis=form.elements.namedItem('axis') as HTMLSelectElement
              const box=form.elements.namedItem('coordinates') as HTMLInputElement
              axis.value='region'
              box.value='0,0,1,1'
              form.querySelector<HTMLInputElement>('input[name=text]')?.focus()
            }}>使用整张图</button>
            <small>也可在原图上点「框选标注区域」，拖动选取局部。</small>
          </div>}
          {!!detail.measurement?.segments.length && <div className="capture-links">
            <button type="button" className="sm-btn" onClick={() => mark(0)}>用当前播放位置作起点</button>
            <button type="button" className="sm-btn" onClick={() => mark(1)}>用当前播放位置作终点</button>
          </div>}
          <label>标注内容<input placeholder="画面或声音中可以核对的内容" name="text" defaultValue={edit?.text} required /></label>
          <label>核实状态 <select name="certainty" defaultValue="推测">
            <option>推测</option><option>已核事实</option>
          </select></label>
          <label>依据<input placeholder="例如 原图左下角" name="source" defaultValue={edit?.source} required /></label>
          <label>适用范围<input placeholder="例如 仅本款正面" name="coverage" defaultValue={edit?.coverage} required /></label>
          <details><summary>标注方法与置信度</summary>
            <label>标注方法与版本 <input name="method" defaultValue={edit ? '人工纠正 v1' : '人工标注 v1'} required /></label>
            <label>置信度（可选）<input name="confidence" type="number" min="0" max="1" step="any" /></label>
          </details>
          {validation && <p role="alert">{validation}</p>}
          {stale && <div role="alert">
            {replacement ? <><p>当前标注 v{replacement.version} · {replacement.text} · <EvidencePosition {...replacement} /></p>
              <label><input type="checkbox" checked={confirmed === replacement.version}
                onChange={event => setConfirmed(event.target.checked ? replacement.version : undefined)} />
                按此版本继续纠正，保留上方输入</label></> : '原标注已失效，请重新选择。'}
          </div>}
          <button className="sm-btn" disabled={stale && (!replacement || confirmed !== replacement.version)}>
            {edit ? '保存纠正版本' : '保存标注'}</button>
          {edit && <button className="sm-btn" type="button" onClick={() => setEdit(undefined)}>取消纠正</button>}
        </fieldset>
      </form>}
    </div>
    <div hidden={tab !== '用途'}>
      <h3>用途评价{owner && ' · ' + owner.displayName}</h3>
      {!owner && <p>选择经营账号后，可单独评价这份素材。</p>}
      {assessments.map(row => <article key={row.commandId}>
        <strong>{row.purpose} · {row.decision} v{row.revision} · {row.state}</strong>
        <p>素材 v{row.assetVersion}{row.fragment && ' · 标注 v' + row.fragment} · {row.usage === 'research' ? '内部研究' : '外发制作'} · {row.scope}</p>
        <p>{row.dimension} · {row.reason}</p><p>证据 · {row.evidence} {row.window}</p>
        <details><summary>评价记录</summary>{row.method} · {row.created} UTC · {row.commandId}</details>
        {row.state !== '历史' && <button className="sm-btn" disabled={busy} onClick={() => {
          setReview(row)
          if (assessmentPanel.current) assessmentPanel.current.open = true
          requestAnimationFrame(() => assessmentPanel.current?.querySelector('input')?.focus())
        }}>重新评价</button>}
      </article>)}
      {owner && readable && <details ref={assessmentPanel}><summary>登记用途评价</summary>
        <form key={review?.commandId ?? 'new'} onSubmit={assess}><fieldset disabled={busy}>
          <legend>{owner.displayName} · 绑定第 {owner.bindingGeneration} 代</legend>
          <label>评价用途<input required name="purpose" placeholder="例如教程首图" defaultValue={review?.purpose} /></label>
          <label>使用条件<select name="usage" defaultValue={review?.usage ?? asset.use}>
            <option value="research">内部研究</option>{asset.use === 'production' && <option value="production">外发制作</option>}
          </select></label>
          <label>评价对象<select name="fragment" required defaultValue={review?.fragment && !evidence.some(e => e.version === review.fragment) ? '' : review?.fragment ?? '0'}>
            {review?.fragment && !evidence.some(e => e.version === review.fragment) && <option value="" disabled>原标注已失效，请重新选择</option>}
            <option value="0">整份素材</option>{evidence.map(e => <option key={e.version} value={e.version}>v{e.version} · {e.text}</option>)}
          </select></label>
          <label>评价维度<select name="dimension" defaultValue={review?.dimension ?? '用途相关性'}>
            {['技术可用性','事实与使用条件','用途相关性','账号契合','返工与成本','平台表现'].map(x => <option key={x}>{x}</option>)}
          </select></label>
          <label>结论<select required name="decision" defaultValue=""><option disabled value="">请选择</option><option>采纳</option><option>限制</option><option>拒绝</option></select></label>
          <label>适用范围<input required name="scope" defaultValue={review?.scope} /></label>
          <label>判断理由<input required name="reason" /></label>
          <label>评价证据<input required name="evidence" /></label>
          <label>观察窗口（可选）<input name="window" /></label>
          <button className="sm-btn sm-btn--primary">保存用途评价</button>
        </fieldset></form>
      </details>}
    </div>
    <div hidden={tab !== '来源'}>
      <h3>派生文件 · {lineage.children.length}</h3>
      {lineage.children.map(child => <p key={child.id}>
        <button className="sm-btn" disabled={busy} onClick={() => open(child.id)}>{child.name} v{child.version}</button>
        {' · '}{transformationLabel(child.transform)} · {child.parentVersion ? '取自 v' + child.parentVersion : '父版本未记录'}
      </p>)}
      <h3>本账号作品引用 · {works.length}</h3>
      {works.map((work,i) => <article key={work.versionId + i}>
        <strong>{work.role} · 素材 v{work.assetVersion} · 作品 v{work.number}</strong>
        {!!work.fragments.length && <p>标注 v{work.fragments.join('、v')}</p>}
        {(!readable || work.assetVersion !== asset.version ||
          work.fragments.some(version => !evidence.some(e => e.version === version))) &&
          <p role="status">原引用已失效，请复核素材版本、授权和标注后再使用。</p>}
        <details><summary>查看版本编号</summary>{work.versionId}</details>
        <WorkPreview id={work.versionId} account={detail.viewer} />
      </article>)}
    </div>
  </div>
}
