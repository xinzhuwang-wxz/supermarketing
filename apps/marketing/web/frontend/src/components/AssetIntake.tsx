import { batchTitle, libraryError } from './libraryModel'
import { analyzeMedia } from '../lib/assetMeasurement'
import { useEffect, useRef, useState } from 'react'
import { request } from '../lib/api'
import type { UploadScope } from '../lib/materialUpload'
import SourceReference from './SourceReference'
import MaterialUpload from './MaterialUpload'
import type { Knowledge } from './AssetKnowledge'

type Parent = {
  id: string
  name: string
  visibility: string
  revoked: number
  batch: string
  measurement?: string
  analysisError?: string
}
type Job = {
  id: string
  name: string
  state: string
  form?: FormData
  asset?: string
  error?: string
  reused?: boolean
  summary?: string
}

type Pending = { id: string; name: string; fields: Record<string, string | string[]> }
export type Batch = {
  id: string
  sealed: number
  event: string | null
  manifest?: {
    revision: string
    pending: Pending[]
    unique: number
    total: number
    settings: {
      shoot: string
      topic: string
      place: string
      terms: string
      brief: string
      supplement: string
      target: number
    }
    evaluation: { missing: number; production: number; next: string } | null
  }
}
const batchesUrl = '/api/sku-library/batches'
const base = '/api/sku-library/assets'
export default function AssetIntake({ scope, parents, busy, refresh, open, batches }: {
  batches: Batch[]
  scope: UploadScope
  parents: Parent[]
  busy: boolean
  refresh: () => Promise<void>
  open: (id: string) => void
}) {
  const [jobs, setJobs] = useState<Job[]>([])
  const [working, setWorking] = useState(false)
  const [notice, setNotice] = useState('')
  const { owner } = scope
  const live = useRef(true)
  useEffect(() => {
    live.current = true
    return () => { live.current = false }
  }, [])
  function update(job: Job, patch: Partial<Job>) {
    setJobs(rows => rows.map(row => row.id === job.id ? { ...row, ...patch } : row))
  }
  async function run(rows: Job[]) {
    setWorking(true)
    setNotice('')
    for (const job of rows) {
      if (!live.current) return
      let asset = job.asset
      update(job, { error: undefined, state: asset ? '重新分析' : '上传中' })
      try {
        if (!asset && job.form) {
          const result = await request<{ id: string; reused?: boolean }>(base, { method: 'POST', body: job.form })
          if (!live.current) return
          asset = result.id
          update(job, { asset, form: undefined, reused: result.reused, state: '已入库，分析中' })
        }
        const detail = await request<Knowledge>(base + '/' + asset)
        if (!live.current) return
        if (detail.viewer !== (owner?.accountId ?? null) || detail.generation !== (owner?.bindingGeneration ?? null)) {
          throw new Error('经营账号或绑定已变化，请重新进入素材库。')
        }
        const result = await analyzeMedia(detail)
        update(job, { summary: result.summary, state: '已完成' })
      } catch (error) {
        update(job, { state: asset ? '原件已入库，分析失败' : '入库未确认', error: error instanceof Error ? error.message : String(error) })
      }
    }
    if (!live.current) return
    setWorking(false)
    try { await refresh() }
    catch { setNotice('清单刷新失败，可重新读取已入库文件。') }
  }
  const registration = useRef<HTMLDetailsElement>(null)
  function start(rows: Job[]) {
    setFailedOnly(false)
    setJobs(rows)
    void run(rows)
  }
  function resume(batch: string, slot: Pending, file: File) {
    const form = new FormData()
    for (const [key, value] of Object.entries(slot.fields)) form.set(key, typeof value === 'string' ? value : JSON.stringify(value))
    if (owner) {
      form.set('ownerAccountId',owner.accountId)
      form.set('bindingGeneration',String(owner.bindingGeneration))
    }
    form.set('file',file)
    form.set('batch',batch)
    form.set('commandId',slot.id)
    if (registration.current) registration.current.open = true
    start([{ id: slot.id, name: file.name, form, state: '等待续传' }])
  }
  const pendingUpload = useRef<{ files: File[]; ids: string[]; signature: string } | null>(null)
  async function upload(form: FormData, committed: () => void, files?: File[]) {
    const settings: Record<string, string> = {}
    for (const name of ['shoot','topic','place','brief','terms','target','supplement']) {
      const value = form.get(name)
      if (typeof value === 'string' && value) settings[name] = value
      form.delete(name)
    }
    const fields: Record<string, string | string[]> = {}
    form.forEach((value, key) => {
      if (typeof value === 'string' && !['ownerAccountId','bindingGeneration','batch'].includes(key)) {
        fields[key] = key === 'readers' ? JSON.parse(value) : value
      }
    })
    const selected = files?.length ? files : [form.get('file') as File]
    const signature = JSON.stringify([form.get('batch'), fields, settings])
    const prior = pendingUpload.current
    if (!prior || prior.signature !== signature || prior.files.length !== selected.length ||
      selected.some((file, i) => file !== prior.files[i])) {
      pendingUpload.current = { signature, files: selected, ids: selected.map(() => crypto.randomUUID()) }
    }
    const ids = pendingUpload.current!.ids
    const rows = selected.map((file, index) => {
      const item = new FormData()
      form.forEach((value, key) => { if (key !== 'file') item.set(key, value) })
      const id = ids[index]
      item.set('file',file)
      item.set('commandId',id)
      if (owner) {
        item.set('ownerAccountId',owner.accountId)
        item.set('bindingGeneration',String(owner.bindingGeneration))
      }
      return { name: file.name, id, form: item, state: '等待入库' }
    })
    setWorking(true)
    try {
      await request(batchesUrl, { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ batch: form.get('batch'), fields, settings, accountId: owner?.accountId ?? null,
          bindingGeneration: owner?.bindingGeneration ?? null, files: rows.map(({ name, id }) => ({ name, id })) }) })
      if (!live.current) return
      pendingUpload.current = null
      committed()
      start(rows)
    } catch (error) {
      setWorking(false)
      setNotice(libraryError(error))
      await refresh().catch(() => setNotice('清单读取失败，请刷新页面核实后再上传。'))
    }
  }
  async function seal(batch: Batch, partial: boolean) {
    setWorking(true)
    setNotice('')
    const query = batch.manifest ? '?revision=' + batch.manifest.revision + '&partial=' + partial : ''
    try {
      await request(batchesUrl + '/' + encodeURIComponent(batch.id) + '/seal' + query, { method: 'POST' })
      await refresh()
      setNotice('素材批次已封口 · ' + batchTitle(batch.id))
    } catch (error) { setNotice(libraryError(error)) }
    finally { setWorking(false) }
  }
  const [failedOnly, setFailedOnly] = useState(false)
  const failures = jobs.filter(item => item.error)
  return <>
    <details name="library-actions" className="library-form-panel library-register" ref={registration}><summary>登记素材</summary>
      <p>选择已登记的商品与变体，再填写批次和使用范围。原件仅按下方授权共享。</p>
      <MaterialUpload sealed={batches.filter(item => item.sealed).map(item => item.id)}
        scope={scope} parents={parents} busy={busy || working} upload={upload} multiple />
      {!!jobs.length && <section className="asset-intake" aria-label="本次入库">
        <div className="capture-links">
          <p role="status">已入库 {jobs.filter(job => job.asset).length} / {jobs.length} · 分析完成 {jobs.filter(job => job.summary).length} · 需处理 {failures.length}</p>
          {!!failures.length && <button type="button" className="sm-btn" aria-pressed={failedOnly} onClick={() => setFailedOnly(!failedOnly)}>只看失败项</button>}
        </div>
        <progress aria-label="入库处理进度" value={jobs.filter(job => job.summary || job.error).length} max={jobs.length} />
        <ul>{(failedOnly && failures.length ? failures : jobs).map(job => <li key={job.id}>
          <strong>{job.name}</strong> · {job.reused && '同批内容已复用 · '}{job.state}
          {job.summary && <p>{job.summary}</p>}
          {job.error && <p role="alert">{job.error}</p>}
          {job.asset && <button type="button" className="sm-btn" disabled={busy}
            onClick={() => open(job.asset!)}>查看原件</button>}
          {job.error && <button type="button" className="sm-btn" disabled={working || busy}
            onClick={() => void run([job])}>{job.asset ? '重试分析' : '重试入库'}</button>}
        </li>)}</ul>
        {failures.length > 1 && <button type="button" className="sm-btn" disabled={working || busy}
          onClick={() => void run(failures)}>仅重试失败项</button>}
      </section>}
    </details>
    {!!batches.length && <details name="library-actions" className="library-form-panel"><summary>素材批次 · {batches.length}</summary>
      {batches.map((batch,index) => {
        const m = batch.manifest
        const info = m?.settings
        const supplements = batches.filter(item => item.manifest?.settings.supplement === batch.id)
        const originals = parents.filter(asset => asset.batch === batch.id)
        const missing = m ? Math.max(m.pending.length, m.settings.target - m.unique) : 0
        return <article key={batch.id} className="capture-shot">
          <header className="capture-links"><strong>批次 {batchTitle(batch.id,index)}</strong>
            <span className="library-pill">{batch.sealed ? missing ? '部分封口' : '已封口' : '接收中'}</span></header>
          {info?.supplement && <p>补件原批次 · {batchTitle(info.supplement)}</p>}
          {!!supplements.length && <p>关联补件 · {supplements.map(item => batchTitle(item.id)).join('、')}</p>}
          {info && <p>{[info.shoot.replace('T',' '),info.place,info.topic,info.brief,info.terms].filter(Boolean).join(' · ')}</p>}
          {m && <p>清单 {m.total} 项 · 去重后 {m.unique} 份原件 · 待补 {missing} 份
            {!!m.settings.target && ' · 满 ' + m.settings.target + ' 份自动封口'}</p>}
          {m?.pending.map(slot => <div key={slot.id}>
            <p>待补 · {slot.name} · {slot.fields.source} · {slot.fields.use === 'production' ? '研究与外发制作' : '内部研究'}
              {slot.fields.visibility === 'accounts' ? ' · 指定账号' : ' · 工作区共享'}</p>
            {!batch.sealed && <label>续传 {slot.name}<input type="file" disabled={busy || working}
              onChange={(event) => {
                const file = event.target.files?.[0]
                if (file) resume(batch.id,slot,file)
                event.target.value = ''
              }} /></label>}
          </div>)}
          {!!originals.length && <details><summary>查回原件 · {originals.length}</summary>
            {originals.map((asset,index) => <div key={asset.id} className="capture-links">
              <button type="button" className="sm-btn" disabled={busy || working}
                onClick={() => open(asset.id)}>{index+1}. {asset.name}</button>
              {!asset.revoked && !asset.measurement && <button type="button" className="sm-btn" disabled={busy || working}
                onClick={() => {
                  if (registration.current) registration.current.open = true
                  start([{ id: asset.id, name: asset.name, asset: asset.id, state: '等待分析' }])
                }}>{asset.analysisError ? '重试分析' : '继续分析'}</button>}
            </div>)}
          </details>}
          {m?.evaluation && <p>封口评估 · 当时有制作授权 {m.evaluation.production} 份 · {m.evaluation.next}</p>}
          {batch.event ? <div className="capture-links">
            <details><summary>批次记录编号</summary><code>{batch.event}</code></details>
            <SourceReference source="batch" objectId={batch.event} disabled={busy}/>
            {info?.supplement && <SourceReference source="batch" objectId={batch.event} disabled={busy}
              followOriginal label="沿原批次登记补件" />}
          </div> : <button disabled={busy || working || m?.unique === 0} className="sm-btn"
            onClick={() => void seal(batch, missing > 0)}>{missing ? '确认部分封口，保留缺件' : '确认封口'}</button>}
        </article>
      })}
    </details>}
    {notice && <p role="status">{notice} <button type="button" disabled={working || busy} className="sm-btn" onClick={() => void run([])}>刷新清单</button></p>}
  </>
}
