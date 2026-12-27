// Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
import { useEffect, useState } from 'react'
import { fetchPublishingPolicy, request } from '../lib/api'
import type { PublishingPolicy, ScheduleItem } from '../lib/api'
import { PLATFORMS } from '../lib/publicationPlatforms'
import AutomatedPublishPage from './PublishPage'
import ManuscriptStudio from './ManuscriptStudio'
import { publicationReceiptTarget, type ManuscriptLink } from '../lib/navigation'
import AuthorNotifications from './AuthorNotifications'
import AuthorOperations from './AuthorOperations'
import ManuscriptProduction from './ManuscriptProduction'
import ManualPublishPage from './ManualPublishPage'
import ReadOnlyPublicationStatus from './ReadOnlyPublicationStatus'
import ChannelCapabilities from './ChannelCapabilities'
import './PublicationComposer.css'
import type { CalendarTarget } from '../lib/calendarNavigation'
import type { AnalyticsScope } from './AnalyticsReadiness'

type ModelSelection = { runtime: string; model: string; local: boolean }

function WritingModel() {
  const [selection, setSelection] = useState<ModelSelection>()
  useEffect(() => {
    let controller: AbortController
    const read = () => {
      controller?.abort()
      controller = new AbortController()
      const { signal } = controller
      request<ModelSelection>('/api/manuscript-adapt/model', { signal })
        .then((result) => { if (!signal.aborted) setSelection(result) })
        .catch(() => { if (!signal.aborted) setSelection(undefined) })
    }
    read()
    window.addEventListener('focus', read)
    return () => { controller.abort(); window.removeEventListener('focus', read) }
  }, [])
  const provider = selection?.local ? '本机' : '在线'
  return <span className="pv-hint" style={{ overflowWrap:'anywhere' }}>写作模型 · {selection?.model
    ? provider + ' / ' + selection.model : '请在设置中核对模型'}</span>
}

const recoveryNotices = {
  source_sealed: '工作区已封存，可导出交接包或查回发布记录。',
  writer_transferred: '发布权限已转移，可导出交接包或查回发布记录。',
  restore_frozen: '工作区恢复期间已暂停发布，可导出交接包或查回发布记录。',
  unavailable: '暂时无法核对发布权限，可导出交接包或查回发布记录。',
}

type PublishingPageProps = {
  draftScope?: string
  persona: string
  manualDraft?: ScheduleItem
  initialMode?: 'manual' | 'automated'
  onModeChange?: (mode: 'manual' | 'automated' | 'studio') => void
  manuscriptLink?: ManuscriptLink
  onCalendar: (target?: CalendarTarget) => void
  onAccounts: (target: AnalyticsScope) => void
}

export default function PublishingPage({ draftScope, persona, manualDraft, initialMode, onModeChange, manuscriptLink, onCalendar,
  onAccounts }: PublishingPageProps) {
  // Each publish visit is keyed by App. A settings overlay may temporarily change the hash.
  const [receipt] = useState(window.location?.hash ? publicationReceiptTarget(window.location.hash) : undefined)
  const receiptMode = !!receipt
  const [policy, setPolicy] = useState<PublishingPolicy | null>(null)
  const [mode, setMode] = useState<PublishingPolicy['mode'] | 'studio' | null>(
    manualDraft?.manuscriptId || manuscriptLink ? 'studio' : manualDraft ? 'manual' : initialMode ?? null)
  const [seed, setSeed] = useState<{ title: string; body: string; media?: string[]; nonce: number }>()
  const link = manualDraft?.manuscriptId || (manuscriptLink && JSON.stringify(manuscriptLink))
  const [lastLink, setLastLink] = useState(link)
  if (lastLink !== link) {
    setLastLink(link)
    if (link) setMode('studio')
  }
  const studio = mode === 'studio'
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  useEffect(() => {
    if (receiptMode) return
    let active = true
    let revision = 0
    const refresh = () => {
      const request = ++revision
      fetchPublishingPolicy().then((value) => {
        if (active && request === revision) {
          setPolicy(value)
          setError('')
        }
      }).catch(() => {
        if (active && request === revision) setError('无法读取发布方式，请重试。')
      })
    }
    refresh()
    window.addEventListener('focus', refresh)
    const timer = window.setInterval(refresh, 8000)
    return () => {
      active = false
      window.removeEventListener('focus', refresh)
      window.clearInterval(timer)
    }
  }, [retry, receiptMode])
  if (receipt) return <ReadOnlyPublicationStatus key={receipt.platform + ':' + receipt.operationId} target={receipt} platforms={PLATFORMS}/>
  if (error) return <div className="panel" role="alert">{error}
    <button className="btn btn-sm" onClick={() => setRetry(value => value + 1)}>重新读取</button>
  </div>
  if (!policy) return <div className="dash-empty">正在读取发布方式…</div>
  const draftAllowed = !policy.outputsUnavailable && !policy.recoveryReadOnlyReason
  const automaticAllowed = policy.mode === 'automated' && policy.automaticSubmission && draftAllowed
  const unavailable = mode === 'automated' && !automaticAllowed
  const manual = !studio && !unavailable && (mode === 'manual' || !automaticAllowed)
  const recoveryNotice = policy.outputsUnavailable
    ? '内容库暂不可用。可查回发布记录，恢复连接后再导出或发布。'
    : policy.recoveryReadOnlyReason && recoveryNotices[policy.recoveryReadOnlyReason]
  const showModes = !studio || !onModeChange
  const changeMode = onModeChange ?? setMode
  return <div className="publishing-workspace" data-composer={!studio}>
    {(showModes || recoveryNotice) && <div className="publishing-mode-bar">
      {showModes && <div className="subnav-tabs" role="group" aria-label="发布方式">
        <button type="button" className={`subnav-tab ${studio ? 'active' : ''}`}
          aria-pressed={studio} onClick={() => { if (!studio) changeMode('studio') }}>创作与稿件</button>
        <button type="button" className={`subnav-tab ${!studio && !manual ? 'active' : ''}`}
          aria-pressed={!studio && !manual} disabled={!automaticAllowed} onClick={() => { if (automaticAllowed && (studio || manual)) changeMode('automated') }}>
          自动发布
        </button>
        <button type="button" className={`subnav-tab ${manual ? 'active' : ''}`}
          aria-pressed={manual} onClick={() => { if (!manual) changeMode('manual') }}>
          人工审核发布
        </button>
      </div>}
      {manual && !automaticAllowed && !recoveryNotice && <span className="pc-policy" role="status">自动发布已停用</span>}
      {!studio && <div className="pc-utilities" onKeyDown={(event) => {
        if (event.key === 'Escape') {
          const panel = event.currentTarget.querySelector<HTMLDetailsElement>('details[open]')
          if (panel) {
            panel.open = false
            panel.querySelector('summary')?.focus()
          }
        }
      }}>
        <ChannelCapabilities mode={manual ? 'manual' : 'automated'} onManual={() => { if (!manual) changeMode('manual') }}
          onAutomated={automaticAllowed ? () => { if (manual) changeMode('automated') } : undefined}
          onRefresh={() => setRetry(value => value + 1)} onCalendar={onCalendar} onAccounts={onAccounts} />
        {!automaticAllowed && <ReadOnlyPublicationStatus platforms={PLATFORMS} />}
      </div>}
      {recoveryNotice && <div className="pc-guard"><span className="pv-hint" role="status">{recoveryNotice}</span>
        <button className="btn btn-sm" type="button" onClick={() => setRetry(value => value + 1)}>刷新发布状态</button></div>}
    </div>}
    <div className="publishing-mode-content">
      {unavailable ? <section className="pc-unavailable" aria-labelledby="automatic-title">
        <div>
          <h1 id="automatic-title">自动发布暂不可用</h1>
          <p>{policy.mode === 'manual' ? '当前工作区仅允许人工发布。切换发布方式需要管理员调整工作区配置。' :
            '当前工作区未开放自动提交。请核对发布权限与恢复状态。'}</p>
          <p>已提交的稿件请先查询发布记录，避免重复提交。</p>
          <div className="pc-buttons">
            <button className="sm-btn sm-btn--primary" onClick={() => changeMode('manual')}>转到人工审核发布</button>
            {!recoveryNotice && <button className="sm-btn" onClick={() => setRetry(value => value + 1)}>刷新发布状态</button>}
          </div>
        </div>
      </section> : studio ? policy.outputsUnavailable ? <div className="dash-empty">请先恢复内容库连接，再打开稿件。</div> :
        <ManuscriptStudio initialSourceId={manualDraft?.manuscriptId ?? manuscriptLink?.source}
          initialVariantId={manualDraft?.manuscriptVariantId ?? manuscriptLink?.variant}
          discussedRevision={manualDraft?.manuscriptId ? undefined : manuscriptLink?.revision}
          initialFocus={manualDraft?.manuscriptId ? undefined : manuscriptLink?.focus} persona={persona} seed={seed} renderTools={draft =>
            <ManuscriptProduction key={[draft.sourceId, draft.variantId, draft.platform, draft.format, draft.revision].join(':')}
              draft={draft} allowDraft={draftAllowed} />}>
            <WritingModel />
            <AuthorNotifications />
            <AuthorOperations persona={persona} onCompose={value => setSeed({ ...value, nonce: Date.now() })} />
        </ManuscriptStudio> : draftScope==='' ? <p role="status">正在核对发布账号…</p> : manual ? <ManualPublishPage
        key={draftScope} draftScope={draftScope}
        persona={persona}
        outputsUnavailable={policy.outputsUnavailable}
        recoveredDraft={manualDraft?.manuscriptId ? undefined : manualDraft}
      /> : <AutomatedPublishPage key={draftScope} draftScope={draftScope} persona={persona} />}
    </div>
  </div>
}
