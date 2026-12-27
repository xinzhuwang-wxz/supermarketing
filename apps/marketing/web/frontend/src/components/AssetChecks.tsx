import { batchTitle } from './libraryModel'
import { useRef, useState, type FormEvent } from 'react'
import { request } from '../lib/api'
import type { Knowledge } from './AssetKnowledge'
import type { MaterialOwner } from '../lib/materialUpload'

type Action = (task: () => Promise<string>) => Promise<void>
type Item = {
  id: string
  name: string
  batch: string
  version: number
  accessVersion?: string
  measurement?: string
  analysisError?: string
}
type History = { commandId: string; created: string; count: number; matched: boolean }
type Check = { split: string; assetId: string; kind: string; inputDigest: string; matched: boolean }
type Report = { commandId: string; rows: Check[]; matched: boolean }
export type IndexState = {
  indexChoice?: { method: string; expires: number | null; revision: number }
  replays?: History[]
}
const groups: Record<string, string> = { development: '开发', selection: '选择', holdout: '留出' }

function submit<T>(path: string, data: object) {
  return request<T>('/api/sku-library/' + path, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data),
  })
}

export function AssetChecks({ ledger, action, owner, busy }: {
  ledger: IndexState & { assets: Item[] }
  action: Action
  owner: MaterialOwner
  busy: boolean
}) {
  const [report, setReport] = useState<Report>()
  const [expanded, setExpanded] = useState(false)
  const choice = ledger.indexChoice
  const pending = useRef(new Map<string, string>())
  const account = { accountId: owner.accountId, bindingGeneration: owner.bindingGeneration }
  const available = ledger.assets.filter(item => item.accessVersion && (item.measurement || item.analysisError))
  function check(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    const items = available.filter(item => fields.get(item.id)).map(item => ({
      assetId: item.id, assetVersion: item.version, accessVersion: item.accessVersion, split: fields.get(item.id),
    }))
    const key = JSON.stringify(items)
    const commandId = pending.current.get(key) ?? crypto.randomUUID()
    pending.current.set(key, commandId)
    setReport(undefined)
    void action(async () => {
      const result = await submit<Report>('analysis-replays', { ...account, commandId, items })
      setReport(result)
      pending.current.delete(key)
      return result.matched ? '重放结果与冻结记录一致' : '部分结果发生变化，请核对'
    })
  }
  return <details name="library-actions" className="library-form-panel" onToggle={event => setExpanded(event.currentTarget.open)}>
    <summary>检索与复查</summary>
    {choice && <>
      <h3>{owner.displayName} · 标注检索</h3>
      <p>{choice.expires ? '单字检索试用至 ' + new Date(choice.expires * 1000).toLocaleString() : '当前按双字检索'}</p>
      <p>试用一小时，仅影响本号及当前绑定的素材和节点检索。到期后新请求自动恢复稳定版。</p>
      <button className="sm-btn" type="button" disabled={busy} onClick={() => void action(async () => {
        await submit('index-choice', { ...account, commandId: crypto.randomUUID(), expected: choice.revision, enable: !choice.expires })
        return choice.expires ? '已恢复稳定版' : '本号已启用单字索引'
      })}>{choice.expires ? '撤回试用' : '试用单字索引'}</button>
    </>}
    <h3>复查历史分析</h3>
    <p>各组选一份或以上不同来源的素材，最多 16 份。本机重新测量并对照上次记录，免费且不外发。</p>
    {available.length<3 && <p>已有 {available.length} 件可复查，请先登记并分析至少 3 件素材。</p>}
    <form onSubmit={check}><fieldset disabled={busy}>
      <legend>选取已有分析记录</legend>
      {expanded && available.map((item,i) => <label key={item.id}>
        {i+1}. {item.name} · {batchTitle(item.batch)}{item.analysisError && ' · 曾失败'}
        <select name={item.id} defaultValue="">
          <option value="">不选</option>
          {Object.entries(groups).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
        </select>
      </label>)}
      <button className="sm-btn" disabled={available.length < 3}>冻结并重放</button>
    </fieldset></form>
    {report?.rows.map(row => <p key={row.assetId}>
      {groups[row.split]} · {available.find(a=>a.id===row.assetId)?.name || '原件'} · {row.matched ? '一致' : '有差异'}
    </p>)}
    {ledger.replays?.map(row => <details key={row.commandId}><summary>
      {row.created} UTC · {row.count} 件 · {row.matched ? '全部一致' : '有差异'}</summary>
    <p>操作编号 {row.commandId}</p>
    </details>)}
  </details>
}

export function FrameCrop({ detail, busy, action, player, open }: {
  detail: Knowledge
  busy: boolean
  action: Action
  player: () => HTMLVideoElement | null
  open: (id: string) => void
}) {
  const [result, setResult] = useState<{ id: string; transform: string }>()
  const pending = useRef(new Map<string, string>())
  function crop(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    const data = Object.fromEntries(Array.from(fields, ([k, v]) => [k, Number(v)]))
    const key = JSON.stringify(data)
    const commandId = pending.current.get(key) ?? crypto.randomUUID()
    pending.current.set(key, commandId)
    setResult(undefined)
    void action(async () => {
      const saved = await submit<{ id: string; transform: string }>('assets/' + detail.asset.id + '/template', {
        ...data, commandId, batchId: commandId, accountId: detail.viewer, bindingGeneration: detail.generation,
        assetVersion: detail.asset.version, accessVersion: detail.accessVersion,
      })
      pending.current.delete(key)
      setResult(saved)
      return '已保存近景 · ' + saved.transform
    })
  }
  return <details>
    <summary>从原片裁切近景</summary>
    <form onSubmit={crop}><fieldset disabled={busy}>
      <legend>按原片像素填写</legend>
      <label>取帧秒数<input name="seconds" required type="number" min="0" step="any" defaultValue="0" /></label>
      <button type="button" className="sm-btn" onClick={(e) => {
        const field = e.currentTarget.form?.elements.namedItem('seconds') as HTMLInputElement
        field.value = String(player()?.currentTime ?? 0)
      }}>用当前播放位置</button>
      {Object.entries({ left: '距左', top: '距上', width: '宽度', height: '高度' }).map(([id, label]) =>
        <label key={id}>{label}<input type="number" name={id} required min={id === 'width' || id === 'height' ? 1 : 0}
          defaultValue={id === 'width' || id === 'height' ? 420 : 0} /></label>)}
      <button className="sm-btn">另存近景</button>
    </fieldset></form>
    {result && <button className="sm-btn" disabled={busy} onClick={() => open(result.id)}>查看近景 · {result.transform}</button>}
  </details>
}
