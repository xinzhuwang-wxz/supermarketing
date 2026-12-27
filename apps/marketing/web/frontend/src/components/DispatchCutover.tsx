import { formatFen } from '../lib/money'
import { useEffect, useRef, useState } from 'react'
import { request } from '../lib/api'
import { accountError } from '../lib/accountOverview'
import { billingLabels } from '../lib/effectBilling'
import { IconChevron, IconRefresh, IconSearch } from './icons'
import './SourceAccounts.css'
import type { OperatingAccount } from './OperatingAccounts'

type Phase = 'unmanaged' | 'shadow' | 'draining' | 'new' | 'manual'
type Current = {
  operationId: string
  requestId: string
  state: string
  billing: string | null
  quote: number | null
  actual: number | null
  epoch: number
  cancellation?: { requestId: string; acknowledgement: 'request_received' | 'original_not_found' | null }
}
type Legacy = { operationId: string; state: string; owner: string | null }
type View = {
  accountId: string
  bindingGeneration: number
  authorityGeneration?: number
  epoch: number
  phase: Phase
  inventoryDigest: string
  legacyProjection: { records: number; files: number; owned: number; unassigned: number; digest: string }
  pending: number
  unknownFees: number
  unresolvedLegacy: number
  inventory: { legacy: Legacy[]; legacyArchive: Legacy[]; current: Current[] }
  history: { epoch: number; phase: Phase; reason: string }[]
}

const endpoint = '/api/dispatch-authority'
const phaseLabel: Record<Phase, string> = {
  unmanaged: '仍使用原排期方式',
  shadow: '只读核对',
  draining: '原排期入口已停止接单',
  new: '本号已接管排期',
  manual: '已改为人工交付',
}
const commands: Record<Phase, { phase: Phase; label: string }[]> = {
  unmanaged: [{ phase: 'shadow', label: '开始只读核对' }],
  shadow: [{ phase: 'draining', label: '停止原入口接收新任务' }],
  draining: [
    { phase: 'new', label: '确认由本号接管排期' },
    { phase: 'manual', label: '改为人工交付' },
  ],
  new: [{ phase: 'manual', label: '改为人工交付' }],
  manual: [],
}

const nextStep: Record<Phase, string> = {
  unmanaged: '仅在把原平台排期迁移到此账号时使用。开始核对会暂停本号新写入，日常创作无需操作。',
  shadow: '先核对原排期和作品归属。停止原入口接收任务会影响同平台的其他账号。',
  draining: '请核对提交中、结果未知和取消待确认的记录。核实后可由本号接管排期，也可改为人工交付。',
  new: '请在内容日历中核对账号后操作。改为人工交付后将停止本号新写入，原记录和旧链接仍可查阅。',
  manual: '请使用人工交付。既有操作仍可核查，旧链接继续可用。',
}
const states: Record<string, string> = {
  scheduled: '已排期', paused: '已暂停', dispatching: '正在发出', unknown: '结果未知',
  record_pending: '待补记结果', remote_succeeded: '渠道成功，待补记', draft: '草稿',
  prepared: '已准备', submitting: '提交中', success: '成功', failed: '失败', accepted: '已受理',
  published: '已发表', cancelled: '已取消', not_sent: '未发出', manual_delivery: '已人工交付',
  awaiting_handoff: '待人工交接', missed: '错过窗口', superseded: '已替换', withdrawn: '已撤回',
}

function Inventory({ view }: { view: View }) {
  const [query, setQuery] = useState('')
  const [limit, setLimit] = useState(10)
  const rows = [
    ...view.inventory.current.map(item => ({ item, group: '本号操作' })),
    ...view.inventory.legacy.map(item => ({ item, group: '旧操作' })),
    ...view.inventory.legacyArchive.map(item => ({ item, group: '已归档' })),
  ]
  const matches = rows.filter(({ item, group }) => {
    const fields = 'requestId' in item
      ? [item.requestId, item.cancellation?.requestId, item.billing && billingLabels[item.billing]]
      : [item.owner ? '已归属' : '待归属']
    return [group, item.operationId, item.state, states[item.state], ...fields].some(
      value => value?.toLowerCase().includes(query.trim().toLowerCase()),
    )
  })
  return <details className="acct-fold">
    <summary>查看排期与提交记录 <small>{rows.length} 项</small><IconChevron size={15}/></summary>
    <p>原文件 {view.legacyProjection.files} 份 · 记录 {view.legacyProjection.records} 条 · 已归属 {view.legacyProjection.owned} 条 · 待认领 {
      view.legacyProjection.unassigned} 条</p>
    <details className="acct-proof"><summary>归属、原始版本与文件摘要校验值</summary>
      <code>{view.legacyProjection.digest}</code>
    </details>
    {rows.length > 0 && <label className="acct-search"><IconSearch size={15}/>
      <input type="search" className="sm-field" placeholder="查找状态、操作编号或请求编号" aria-label="搜索排期与提交记录"
        value={query} onChange={(e) => {setQuery(e.target.value); setLimit(10)}}/>
    </label>}
    {!matches.length && <p>{rows.length ? '未找到匹配操作。请核对编号或清除搜索。' : '暂无排期或提交记录。'}</p>}
    {matches.slice(0, limit).map(({ item, group }, index) => {
      const fee = 'requestId' in item && item.billing ? billingLabels[item.billing] || item.billing : ''
      const cancel = 'requestId' in item ? item.cancellation : null
      return <details className="acct-record" key={group + item.operationId}>
        <summary>
          <span>{group} · 第 {index + 1} 项
            <small>{'requestId' in item ? fee || '暂无费用信息'
              : item.owner ? '本号已归属' : '平台级待归属'}
            {cancel && (cancel.acknowledgement ? ' · 渠道是否停止仍待确认' : ' · 取消结果待核查')}
            </small>
          </span>
          <span>{states[item.state] || '待核对'}</span><IconChevron size={14}/>
        </summary>
        <details className="acct-proof">
          <summary>查看操作编号</summary>
          <p>原操作 <code>{item.operationId}</code></p>
          {'requestId' in item && <p>原请求 <code>{item.requestId}</code></p>}
          {cancel && <p>取消请求 <code>{cancel.requestId}</code></p>}
        </details>
        {'requestId' in item && <>
          <p>预留 {item.quote == null ? '未提供' : formatFen(item.quote)} · 实付
            {item.actual == null ? (item.billing ? '待核' : '未提供') : formatFen(item.actual)}</p>
          {cancel && <>
            <p className="acct-warning">{cancel.acknowledgement === null
              ? '取消结果待核查，请在原作品选择「核查原作业与账单」'
              : cancel.acknowledgement === 'request_received'
                ? '渠道已收到取消请求，渠道是否停止仍待确认'
                : '渠道未找到原作业，渠道是否停止仍待确认'}</p>
          </>}
        </>}
      </details>
    })}
    {matches.length > limit && <button className="sm-btn sm-btn--ghost" type="button"
      onClick={() => setLimit(limit + 10)}>查看更多 · 还有 {matches.length - limit} 项</button>}
  </details>
}

export default function DispatchCutover({ account }: { account: OperatingAccount }) {
  const [view, setView] = useState<View | null>(null)
  const reasonField = useRef<HTMLTextAreaElement>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [reading, setReading] = useState(true)
  const [refresh, setRefresh] = useState(0)
  function reload() {
    setReading(true)
    setError('')
    setRefresh(value => value + 1)
  }
  useEffect(() => {
    const controller = new AbortController()
    request<View>(endpoint, { signal: controller.signal }).then((result) => {
      if (controller.signal.aborted) return
      if (result.accountId !== account.accountId || result.bindingGeneration !== account.bindingGeneration) {
        throw new Error('经营账号或授权已变化，请刷新经营账号后再核对排期。')
      }
      setView(current => !current || current.epoch <= result.epoch ? result : current)
    }).catch((err: Error) => {
      if (!controller.signal.aborted) { setView(null); setError(accountError(err.message)) }
    }).finally(() => { if (!controller.signal.aborted) setReading(false) })
    return () => controller.abort()
  }, [account.accountId, account.bindingGeneration, refresh])

  async function transition(phase: Phase) {
    if (busy || reading || !view || !reasonField.current?.reportValidity()) return
    const reason = reasonField.current.value.trim()
    if (!reason) { setError('请填写排期管理方式变更依据'); reasonField.current.focus(); return }
    setBusy(true)
    setError('')
    try {
      const next = await request<View>(endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          accountId: account.accountId, phase, reason, epoch: view.epoch,
          generation: view.bindingGeneration, inventoryDigest: view.inventoryDigest,
        }),
      })
      if (next.accountId !== account.accountId || next.bindingGeneration !== account.bindingGeneration) {
        setView(null)
        throw new Error('返回的账号或绑定已变化，请刷新经营账号后核对本次结果。')
      }
      setView(next)
      reload()
      if (reasonField.current) reasonField.current.value = ''
    } catch (err) {
      setError(err instanceof Error ? accountError(err.message) : '暂时无法确认变更结果，请刷新后核对')
    } finally {
      setBusy(false)
    }
  }

  return <section className="acct-tools acct-cutover" data-dispatch-account={account.accountId} data-dispatch-epoch={view?.epoch}>
    <header className="sm-actions acct-head">
      <h3 className="sm-section-title">排期迁移与人工交付</h3>
      <button className="sm-btn sm-btn--ghost" type="button" disabled={busy || reading} onClick={reload}>
        <IconRefresh size={15}/>{reading ? '正在读取…' : '刷新排期记录'}
      </button>
    </header>
    {view && <>
      <div className="acct-decision" role="status">
        <span className="acct-state" data-tone="active">{phaseLabel[view.phase]}</span>
        <span>{account.displayName}</span>
        <p>{nextStep[view.phase]}</p>
        {view.authorityGeneration != null && view.authorityGeneration !== account.bindingGeneration &&
          <p className="acct-warning">迁移后账号绑定已更换，请先核对账号和人工交付路径。</p>}
      </div>
      <dl className="acct-counts">
        <div><dt>未决排期</dt><dd>{view.pending} <small>项</small></dd></div>
        <div><dt>旧操作待处理</dt><dd>{view.unresolvedLegacy} <small>项</small></dd></div>
        <div><dt>待核费用</dt><dd>{view.unknownFees} <small>笔</small></dd></div>
      </dl>
      <Inventory view={view}/>
      {view.history.length > 0 && <details className="acct-fold">
        <summary>排期管理方式变更记录 <small>{view.history.length} 条</small><IconChevron size={15}/></summary>
        {[...view.history].reverse().map(event => <div className="acct-log" key={event.epoch}>
          第 {event.epoch} 次 · {phaseLabel[event.phase]}<p>{event.reason}</p>
        </div>)}
      </details>}
      {commands[view.phase].length > 0 && <details key={view.phase} className="acct-fold">
        <summary>更改排期管理方式<IconChevron size={15}/></summary>
        <fieldset disabled={busy || reading}>
          <label>排期管理方式变更依据<textarea className="sm-field" rows={2} ref={reasonField}
            placeholder="填写核对结果与本次变更原因" required maxLength={300}/></label>
          <div className="sm-actions">
            {commands[view.phase].map(command => <button className={'sm-btn' + (command.phase === 'manual' ? '' : ' sm-btn--primary')}
              key={command.phase} type="button" onClick={() => transition(command.phase)}>{command.label}</button>)}
          </div>
        </fieldset>
      </details>}
    </>}
    {busy && <p role="status">正在提交排期管理方式变更…</p>}
    {error && <p role="alert">{error}</p>}
  </section>
}
