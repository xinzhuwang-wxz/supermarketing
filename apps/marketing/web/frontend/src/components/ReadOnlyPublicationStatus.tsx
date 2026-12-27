import { useEffect, useId, useRef, useState } from 'react'
import { onAccountBindingChange, onAccountSelectionChange, publishStatus, request, type PublishResult } from '../lib/api';
import './ReadOnlyPublicationStatus.css'
import WeChatReceiptLookup from './WeChatReceiptLookup'
import { PUBLICATION_STATUS_LABELS } from '../lib/publicationPlatforms'
import {
  pendingForReader,
  type PublicationReader as Reader,
  pendingPublicationTitle,
  type PendingPublication,
} from '../lib/publishRecovery'

interface ReadOnlyPublicationStatusProps {
  platforms: readonly { key: string; label: string }[]
  target?: { platform: string; operationId: string; returnTo?: string }
}

type PublicationReference = Pick<PendingPublication, 'platform' | 'operationId'> & { idempotencyKey?: string }

type QueryResult =
  | { state: 'loading' }
  | {
    state: 'found'
    operationId: string
    message: string
    operatingAccount?: PublishResult['operatingAccount']
    localRecord?: string
    observation?: PublishResult['publicationObservation']
  }
  | { state: 'error'; message: string }

const OPERATION_ID = /^[0-9a-f]{32}$/

function readPendingPublications(reader: Reader | null | undefined) {
  try {
    return { rows: pendingForReader(reader) }
  } catch (error) {
    return { rows: [], error: error instanceof Error ? error.message : '发布恢复记录无法读取' }
  }
}

function StatusResult({ result }: { result: QueryResult | undefined }) {
  return (
    <div role="status" aria-atomic="true" style={{ overflowWrap: 'anywhere' }}>
      {result?.state === 'loading' && <small>正在查询…</small>}
      {result?.state === 'found' && <>
        <div>{result.message}</div>
        <details><summary>发布编号</summary><code>{result.operationId}</code></details>
        {result.operatingAccount &&
          <div>经营账号提交</div>}
        {result.localRecord && <div>{result.localRecord}</div>}
        {result.observation && <div>
          抖音状态 {PUBLICATION_STATUS_LABELS[result.observation.status]}{' '}
          <a href={`https://www.douyin.com/video/${result.observation.workId}`} target="_blank" rel="noopener noreferrer">打开抖音作品链接</a>
        </div>}
      </>}
      {result?.state === 'error' && <div style={{ color: 'var(--red)' }}>{result.message}</div>}
    </div>
  )
}

type ReceiptTarget = NonNullable<ReadOnlyPublicationStatusProps['target']>
type ReceiptState =
  | { kind: 'idle' | 'loading' }
  | { kind: 'error'; text: string }
  | { kind: 'found'; status: string; local: string; observed?: string; owner: string; generation?: number }

async function currentReader(signal: AbortSignal) {
  const data = await request<{ active: string | null; accounts: (Reader & { displayName: string })[] }>(
    '/api/operating-accounts', { signal, cache: 'no-store' })
  if (data.active === null) return null
  const active = data.accounts.find(row => row.accountId === data.active)
  if (!active || !Number.isSafeInteger(active.bindingGeneration)) throw Error('账号范围不可用')
  return active
}

async function readReceipt(target: ReceiptTarget, signal: AbortSignal): Promise<ReceiptState> {
  const { platform, operationId } = target
  const changed = { kind: 'error', text: '账号、平台或绑定已变化，请返回原任务核对。' } as const
  const reader = await currentReader(signal)
  if (signal.aborted || (reader && reader.platform !== platform)) return changed
  // No refreshWork: this endpoint reads the existing local record only.
  const result = await publishStatus(platform, operationId)
  if (signal.aborted || result.mode !== 'publish' || result.operationId !== operationId)
    return { kind: 'error', text: '平台返回的结果与这次提交不符，请保留发布记录。' }
  const latest = await currentReader(signal)
  if (signal.aborted || reader?.accountId !== latest?.accountId || reader?.platform !== latest?.platform ||
      reader?.bindingGeneration !== latest?.bindingGeneration) return changed
  if (result.state === 'unknown' && !result.idempotencyKey && !result.receipt && !result.operatingAccount) {
    return { kind: 'error', text: '本机未能确认发布结果，请核对发布账号和内容库连接。' }
  }
  if (reader?.accountId !== result.operatingAccount?.accountId ||
      reader?.bindingGeneration !== result.operatingAccount?.bindingGeneration) return changed
  const saved = result.operationState ?? result.state
  const success = (saved === 'success' || saved === 'remote_succeeded') &&
    result.remoteSucceeded === true && result.receipt?.success !== false
  let status = '发布结果待核实，请勿重复提交'
  if (success && result.receipt?.draft === true) status = '当时已存草稿，未公开'
  else if (success && platform !== 'wechat-oa') status = '平台已受理，公开状态待核实'
  else if (saved === 'failed') status = '本机记录显示提交失败'
  else if (saved === 'prepared') status = '已登记稿件，尚未确认提交'
  else if (saved === 'submitting') status = '已开始提交，等待平台确认'
  const observation = result.publicationObservation
  const observed = platform === 'douyin' && observation && /^[0-9]{1,40}$/.test(observation.workId) &&
    Object.hasOwn(PUBLICATION_STATUS_LABELS, observation.status) &&
    (observation.status !== 'published' || (success && result.receipt?.draft !== true))
    ? PUBLICATION_STATUS_LABELS[observation.status] : undefined
  if (observed && success) status = '已找到平台返回的结果'
  return { kind: 'found', status, observed, owner: reader?.displayName || '本地工作区',
    generation: reader?.bindingGeneration,
    local: result.localRecordState === 'complete' ? '已保存' : result.localRecordState === 'failed'
      ? '保存失败' : success && result.localRecordState === 'pending' ? '待补记' : '尚无完整记录' }
}

function LinkedReceipt({ target, label }: { target: ReceiptTarget; label: string }) {
  const [state, setState] = useState<ReceiptState>({ kind: 'idle' })
  const pending = useRef<AbortController | null>(null)
  useEffect(() => {
    const ref = pending
    const clear = () => {
      ref.current?.abort()
      ref.current = null
      setState({ kind: 'error', text: '账号或绑定已变化，原结果已收起。请回到对应账号再核对。' })
    }
    const selection = onAccountSelectionChange(clear)
    const binding = onAccountBindingChange(clear)
    return () => { ref.current?.abort(); selection(); binding() }
  }, [])
  async function check() {
    if (pending.current) return
    const controller = new AbortController()
    pending.current = controller
    setState({ kind: 'loading' })
    try {
      const result = await readReceipt(target, controller.signal)
      if (!controller.signal.aborted) setState(result)
    } catch (cause) {
      if (controller.signal.aborted) return
      const status = (cause as { status?:number })?.status
      setState({ kind: 'error', text: status === 403 ? '请切回原经营账号并核对绑定。'
        : status === 404 ? '本机未找到该平台的发布记录，请返回任务核对来源。'
          : status === 409 ? '暂时无法核对发布账号或稿件内容。请保留记录，勿重复提交。'
            : '暂时无法读取平台结果。请稍后再查，勿重复提交。' })
    } finally { if (pending.current === controller) pending.current = null }
  }
  return <div className="page-scroll publication-receipt">
    <section aria-label="发布记录">
      <a href={target.returnTo || '#/tasks'} className="sm-btn sm-btn--ghost">
        {target.returnTo?.startsWith('#/publish/') ? '返回渠道条件'
          : target.returnTo?.startsWith('#/dashboard') ? '返回任务总览' : '返回任务收件箱'}
      </a>
      <h1>查看发布结果</h1>
      <p>仅查看本机保存的结果，不会联网或重新提交。</p>
      <div className="receipt-target">
        <div><strong>{label}</strong><details><summary>发布编号</summary><code>{target.operationId}</code></details></div>
        <button type="button" className="sm-btn sm-btn--primary" disabled={state.kind === 'loading'} onClick={() => void check()}>
          {state.kind === 'loading' ? '核对中…' : '查看本机记录'}
        </button>
      </div>
      <div aria-live="polite" aria-atomic="true">
        {state.kind === 'error' && <p role="alert">{state.text}</p>}
        {state.kind === 'found' && <>
          <h2>{state.status}</h2>
          <dl>
            <div><dt>记录归属</dt><dd>{state.owner}</dd></div>
            <div><dt>本地记录</dt><dd>{state.local}</dd></div>
            {state.observed && <div><dt>当时平台状态</dt><dd>{state.observed}</dd></div>}
          </dl>
        </>}
      </div>
      {target.platform === 'wechat-oa' && <WeChatReceiptLookup key={target.operationId} operationId={target.operationId}
        currentReader={currentReader} onScopeLost={() => {
          pending.current?.abort()
          pending.current = null
          setState({ kind: 'idle' })
        }} />}
    </section>
  </div>
}

export default function ReadOnlyPublicationStatus({ platforms, target }: ReadOnlyPublicationStatusProps) {
  if (target) return <LinkedReceipt key={target.operationId} target={target}
    label={platforms.find(p => p.key === target.platform)?.label ?? target.platform}/>
  return <ManualLookup platforms={platforms}/>
}

function ManualLookup({ platforms }: ReadOnlyPublicationStatusProps) {
  const headingId = useId()
  const panel = useRef<HTMLDetailsElement>(null)
  useEffect(() => {
    const dismiss = (event: Event) => {
      const node = panel.current
      if (node?.open && event.target instanceof Node && !node.contains(event.target)) node.open = false
    }
    document.addEventListener('pointerdown', dismiss)
    document.addEventListener('focusin', dismiss)
    return () => {
      document.removeEventListener('pointerdown', dismiss)
      document.removeEventListener('focusin', dismiss)
    }
  }, [])
  const [reader, setReader] = useState<Reader | null>()
  const { rows, error } = readPendingPublications(reader)
  const [platform, setPlatform] = useState('')
  const [operationId, setOperationId] = useState('')
  const [results, setResults] = useState<Record<string, QueryResult>>({})
  const requests = useRef(new Map<string, symbol>())

  useEffect(() => {
    const activeRequests = requests.current
    let revision = 0
    const refresh = () => {
      const expected = ++revision
      activeRequests.clear()
      setResults({})
      setReader(undefined)
      setOperationId('')
      setPlatform('')
      request<{ active: string | null; accounts: Reader[] }>('/api/operating-accounts')
        .then((directory) => {
          if (expected !== revision) return
          setReader(directory.active === null ? null : directory.accounts.find(a => a.accountId === directory.active))
        }).catch(() => { /* Keep direct readback available, without projecting cached private operations. */ })
    }
    refresh()
    const selection = onAccountSelectionChange(refresh)
    const binding = onAccountBindingChange(refresh)
    return () => {
      revision++
      activeRequests.clear()
      selection()
      binding()
    }
  }, [])

  function resetManualQuery() {
    requests.current.delete('manual')
    setResults((previous) => {
      const next = { ...previous }
      delete next.manual
      return next
    })
  }

  async function query(key: string, reference: PublicationReference) {
    const { platform, operationId, idempotencyKey } = reference
    const setResult = (result: QueryResult) => setResults(previous => ({ ...previous, [key]: result }))
    if (!platform || (operationId ? !OPERATION_ID.test(operationId) : !idempotencyKey)) {
      setResult({ state: 'error', message: '请核对平台与发布编号' })
      return
    }
    const token = Symbol()
    requests.current.set(key, token)
    setResult({ state: 'loading' })
    try {
      const result = await publishStatus(platform, operationId, idempotencyKey)
      if (requests.current.get(key) !== token) return
      if (result.mode === 'publish' && result.state === 'unknown' && result.operationId === operationId
          && !result.idempotencyKey && !result.receipt && !result.publicationObservation && !result.operatingAccount) {
        setResult({ state: 'error', message: '发布结果待核实，请保留记录，勿重复提交。' })
        return
      }
      if (result.mode !== 'publish' || typeof result.message !== 'string'
          || typeof result.operationId !== 'string' || !OPERATION_ID.test(result.operationId)
          || (operationId && result.operationId !== operationId)
          || (idempotencyKey && result.idempotencyKey !== idempotencyKey)) {
        throw new Error('收到的状态与这次提交不符')
      }
      if (reader !== undefined && (result.operatingAccount?.accountId !== reader?.accountId
          || result.operatingAccount?.bindingGeneration !== reader?.bindingGeneration
          || (reader && reader.platform !== platform))) {
        throw new Error('原发布账号或绑定已变化，请切回原账号核对。')
      }
      const localRecord = result.localRecordState === 'complete' ? '本地记录已保存'
        : result.localRecordState === 'failed' ? '本地记录保存失败'
          : result.remoteSucceeded && result.localRecordState === 'pending' ? '本地记录待补记' : undefined
      const observation = platform === 'douyin' ? result.publicationObservation : undefined
      const accepted = result.remoteSucceeded && result.receipt?.success !== false &&
        ['success', 'remote_succeeded'].includes(result.operationState ?? result.state ?? '')
      const message = accepted && !observation
        ? result.receipt?.draft === true ? '当时已存草稿，未公开' : '平台已受理，公开状态待核实'
        : result.state === 'unknown' ? '结果待核实，请勿重复提交' : result.message
      setResult({
        state: 'found', operationId: result.operationId, message, operatingAccount: result.operatingAccount, localRecord,
        observation: observation && /^[0-9]{1,40}$/.test(observation.workId)
          && Object.hasOwn(PUBLICATION_STATUS_LABELS, observation.status) ? observation : undefined,
      })
    } catch (error) {
      if (requests.current.get(key) === token) {
        setResult({ state: 'error', message: error instanceof Error ? error.message : '查询失败' })
      }
    } finally {
      if (requests.current.get(key) === token) requests.current.delete(key)
    }
  }

  return (
    <details ref={panel} className="pc-lookup" name="publication-tools" data-pending={!!rows.length || !!error}>
      <summary id={headingId}>{error ? '发布记录读取失败' : rows.length ? `待确认 ${rows.length} 项` : '查询发布记录'}</summary>
      <section className="pc-expand" aria-labelledby={headingId}>
        <h3>查询发布结果</h3>
        <p className="pv-hint">查询已有记录，不会重新提交。</p>
        <p className="pv-hint">{reader ? '仅查当前账号。查询其他平台登录记录请切回本地工作区。'
          : reader === null ? '当前为本地工作区。查询指定账号的稿件请切回发布时的账号。' : '暂未核对当前账号，可直接输入发布编号。'}</p>
        {error && <div role="status">{error}</div>}
        {rows.length > 0 && (
          <ul style={{ paddingInlineStart: 20, margin: '0 0 12px' }}>
            {rows.map((row) => {
              const key = JSON.stringify([row.platform, row.operationId, row.idempotencyKey])
              const label = platforms.find(platform => platform.key === row.platform)?.label ?? row.platform
              const title = reader ? undefined : pendingPublicationTitle(row)
              return (
                <li key={key} tabIndex={-1} style={{ marginBottom: 8, overflowWrap: 'anywhere' }}>
                  <strong>{label}{title && ` · ${title}`}</strong>
                  <details><summary>{row.operationId ? '发布编号' : '待确认编号'}</summary>
                    <code>{row.operationId || row.idempotencyKey}</code>
                  </details>
                  {' '}
                  <button type="button" className="btn btn-sm" disabled={results[key]?.state === 'loading'}
                    onClick={(event) => {
                      event.currentTarget.closest('li')?.focus({ preventScroll:true })
                      void query(key, row)
                    }}>查询状态</button>
                  <StatusResult result={results[key]} />
                </li>
              )
            })}
          </ul>
        )}
        <form tabIndex={-1} aria-label="按编号查询发布结果" onSubmit={(event) => {
          event.preventDefault()
          // The submit button becomes disabled during lookup. Keep Escape within the disclosure.
          event.currentTarget.focus({ preventScroll:true })
          void query('manual', { platform, operationId })
        }}>
          <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'end', gap: 8 }}>
            <label>
              <span className="field-label">发布平台</span>
              <select className="field" value={platform} required onChange={(event) => {
                setPlatform(event.target.value)
                resetManualQuery()
              }}>
                <option value="">请选择平台</option>
                {platforms.map(({ key, label }) => <option key={key} value={key}>{label}</option>)}
              </select>
            </label>
            <label style={{ flex: '1 1 250px', minWidth: 0 }}>
              <span className="field-label">发布编号</span>
              <input className="field" value={operationId} required pattern="[0-9a-f]{32}"
                title="请粘贴完整的 32 位发布编号" autoComplete="off" spellCheck={false}
                onChange={(event) => {
                  setOperationId(event.target.value)
                  resetManualQuery()
                }} />
            </label>
            <button type="submit" className="btn btn-sm" disabled={results.manual?.state === 'loading'}>查询状态</button>
          </div>
          <StatusResult result={results.manual} />
          {platform === 'wechat-oa' && OPERATION_ID.test(operationId) &&
          <a className="sm-btn sm-btn--ghost" href={'#/publish/receipt/wechat-oa/' + operationId + '?from=publish-manual'}>
            核实这篇公众号草稿
          </a>}
        </form>
      </section>
    </details>
  )
}
