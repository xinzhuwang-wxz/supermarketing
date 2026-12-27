import { batchTitle, transformationLabel, libraryError } from './libraryModel'
import { useProductionBatch } from './useProductionBatch'
import { useRef, useState } from 'react'
import { ApiError, request } from '../lib/api'
import type { MaterialOwner } from '../lib/materialUpload'

type Original = {
  id: string
  name: string
  batch: string
  version: number
  accessVersion?: string
  revoked: number
  mime: string
  use: string
}
type Receipt = { id: string; transform: string }
type Row = {
  accessVersion: string
  version: number
  override: string
  commandId: string
  result?: Receipt
  error?: string
  uncertain?: boolean
}
type Batch = { batchId: string; hidden?: number; template: string; rows: Record<string, Row> }
const ratios: Record<string, string> = { square: '1', portrait: '3/4', wide: '16/9' }

function restore(key: string): Batch {
  try {
    const item = JSON.parse(sessionStorage.getItem(key) || 'null') as Batch | null
    if (item && Object.hasOwn(ratios, item.template) && typeof item.batchId === 'string' && item.rows &&
      Object.values(item.rows).every(row => typeof row?.commandId === 'string' && typeof row.accessVersion === 'string')) return item
  } catch { /* A new batch still needs a durable identifier before execution. */ }
  return { batchId: crypto.randomUUID(), template: 'square', rows: {} }
}

function preview(id: string, row: Row, owner?: MaterialOwner) {
  const params = new URLSearchParams({
    accountId: owner?.accountId ?? '', assetVersion: String(row.version), accessVersion: row.accessVersion,
  })
  if (owner) params.set('bindingGeneration', String(owner.bindingGeneration))
  const base = window.location.pathname.replace(/\/index\.html$|\/$/g, '')
  return base + '/api/sku-library/assets/' + encodeURIComponent(id) + '/thumbnail?' + params
}

const shapes = <>
  <option value="square">方图 1080 × 1080</option>
  <option value="portrait">竖图 1080 × 1440</option>
  <option value="wide">横图 1280 × 720</option>
</>

export default function AssetTemplates({ assets, owner, busy, open, action }: {
  assets: Original[]
  owner?: MaterialOwner
  busy: boolean
  open: (id: string) => void
  action: (task: () => Promise<string>) => Promise<void>
}) {
  const key = JSON.stringify(['asset-templates-v1', owner?.accountId, owner?.bindingGeneration])
  const [expanded, setExpanded] = useState(false)
  const scope = owner ? owner.accountId + '_' + owner.bindingGeneration : 'local'
  const ledger = useProductionBatch(key, scope, 'templates', () => restore(key), expanded)
  const { template, rows, batchId } = ledger.batch
  const [warning, warn] = useState('')
  function save(next: Batch) {
    try { ledger.save({ ...next, hidden: next.batchId === batchId ? ledger.batch.hidden : 0 }, next.batchId !== batchId) }
    catch { warn('无法暂存本次操作编号，请检查浏览器存储后重试。'); return false }
    warn('')
    return true
  }
  const panel = useRef<HTMLDetailsElement>(null)
  const pictures = assets.filter(item => item.batch !== '套图-' + batchId && !item.revoked && item.accessVersion && item.mime.startsWith('image/'))
  const selected = pictures.filter(item => rows[item.id])
  const pending = selected.filter(item => !rows[item.id].result)
  const started = ledger.started || Object.values(rows).some(row => row.error || row.result || row.uncertain)
  const total = Object.keys(rows).length + (ledger.batch.hidden || 0)
  const hidden = Object.keys(rows).length - selected.length
  function change(item: Original, override?: string) {
    const { id, accessVersion, version } = item
    if (!accessVersion) return
    const next = { ...rows }
    if (override === undefined) delete next[id]
    else next[id] = { accessVersion, version, override, commandId: crypto.randomUUID() }
    save({ rows: next, template, batchId })
  }
  function apply(items: Original[]) {
    void action(async () => {
      await ledger.start({ template, rows: Object.entries(rows).map(([asset, row]) => ({
        asset, commandId: row.commandId, version: row.version, accessVersion: row.accessVersion, override: row.override || null,
      })) }, total)
      let completed = 0
      const next = { ...rows }
      for (const item of items) {
        if (!panel.current) break
        const row = rows[item.id]
        next[item.id] = { ...row, uncertain: true }
        if (!save({ batchId, template, rows: { ...next } })) break
        const payload = { accountId: owner?.accountId ?? null, bindingGeneration: owner?.bindingGeneration ?? null,
          commandId: row.commandId, assetVersion: row.version, accessVersion: row.accessVersion,
          batchId, template, override: row.override || null }
        try {
          const result = await request<Receipt>('/api/sku-library/assets/' + item.id + '/template', {
            method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
          })
          next[item.id] = { ...row, result, uncertain: false, error: undefined }
          completed++
        } catch (error) {
          const rejected = error instanceof ApiError && [400, 403, 404, 409, 422].includes(error.status)
          next[item.id] = { ...row, uncertain: !rejected, error: libraryError(error) }
        }
        if (!panel.current || !save({ batchId, template, rows: { ...next } })) break
      }
      return '本次完成 ' + completed + ' 份，整批待处理 ' + (total - Object.values(next).filter(row => row.result).length) + ' 份'
    })
  }
  return <details name="library-actions" className="library-form-panel" ref={panel}
    onToggle={event => setExpanded(event.currentTarget.open)}>
    <summary>批量套图 · {total}</summary>
    <p>选取当前筛选中的静态图，按中心裁切并另存 PNG。每张沿用原件的读取范围与用途。</p>
    {expanded && ledger.picker(busy)}
    {warning && <p role="alert">{warning}</p>}
    {total > 0 && <p>已处理 {Object.values(rows).filter(row => row.result).length} / {total}
      {ledger.started ? ' · 已按账号保存' : ' · 本标签页保留'}</p>}
    {total>0 && <details><summary>查看批次记录</summary><p>{batchId}</p>
      {pictures.map(item=>rows[item.id] && <p key={item.id}>{item.name} · {rows[item.id].commandId}</p>)}
    </details>}
    {hidden > 0 && <p role="status">{hidden} 件不在当前可见范围，已保留原清单。可调整筛选后查看。</p>}
    <fieldset disabled={busy || ledger.blocked}>
      <legend>居中裁切</legend>
      <label>统一模板<select disabled={started} value={template}
        onChange={event => save({ batchId, rows, template: event.target.value })}>{shapes}</select></label>
      {!pictures.length && <p>当前没有可用图片，请调整筛选。</p>}
      {expanded && pictures.map((item,index) => {
        const row = rows[item.id]
        const result = row?.result
        return <div key={item.id}>
          <label><input type="checkbox" checked={!!row} disabled={ledger.started || !!result || row?.uncertain || (started && !row)}
            onChange={event => change(item, event.target.checked ? '' : undefined)} />
          {index+1}. {item.name} · {batchTitle(item.batch)} · {item.use === 'production' ? '可制作' : '内部研究'}
          </label>
          {row && !result && <img loading="lazy" alt="居中裁切预览" src={preview(item.id, row, owner)}
            style={{ width: 112, objectFit: 'cover', aspectRatio: ratios[row.override || template] }} />}
          {row && !result && <label>单件调整<select disabled={ledger.started || row.uncertain} value={row.override}
            onChange={event => change(item, event.target.value)}>
            <option value="">跟随模板</option>{shapes}
          </select></label>}
          {row && ledger.started && !result && <small>结果尚未确认，请沿用本次操作查回</small>}
          {row?.error && <p role="alert">{row.error}</p>}
          {row && !result && started && <button type="button" className="sm-btn" onClick={() => apply([item])}>
            {row.uncertain || ledger.started ? '继续处理此件' : '仅处理此件'}
          </button>}
          {result && <p>{transformationLabel(result.transform)}
            <button type="button" className="sm-btn" onClick={() => open(result.id)}>查看派生图</button></p>}
        </div>
      })}
      <div className="capture-links">
        {!!pending.length && <button type="button" className="sm-btn sm-btn--primary" onClick={() => apply(pending)}>
          {started ? '继续处理' : '套用模板'} · {pending.length}
        </button>}
        {(started || hidden > 0) && <button type="button" className="sm-btn" onClick={() => {
          if (window.confirm('另建一批？已生成的派生图保留在素材库，已开始的账号批次仍可查回。')) {
            save({ batchId: crypto.randomUUID(), template, rows: {} })
          }
        }}>新建一批</button>}
      </div>
    </fieldset>
  </details>
}
