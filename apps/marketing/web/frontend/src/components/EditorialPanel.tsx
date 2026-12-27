import { shanghaiTime } from '../lib/receiptTime'
/** Human controls and three-way review for a single selected platform draft. */
import { Fragment, useLayoutEffect, useRef, useState } from 'react'
import { changesByLine, resolutionKey, type Conflict, type Copy, type History, type ManualCopy, type MediaChoice, type Proposal } from '../lib/editorial'
import { resultLabel, type useEditorialSession } from '../lib/editorialSession'
import { mediaUrl } from '../lib/api'
import { articleSources } from '../lib/articleSources'
import { paragraphs } from '../lib/articleLayout'
import { isVideo, type Variant } from '../lib/manuscripts'

type Session = ReturnType<typeof useEditorialSession>
const reasons: Record<string, string> = {
  source_review: '原说法或出处有变化，需核对引用',
  overlapping_media: '同一张图、图位或出处有不同改法',
  overlapping_summary: '分享摘要有不同改法',
  overlapping_text: '同一处文字有不同改法',
  cross_field_review: '标题与正文分别被改动，请核对事实',
  numeric_mismatch: '标题与正文的数字可能矛盾',
  merged_too_long: '合并后超过字数限制',
  locked_content: '标题和正文已锁定',
  changed_context: '配图、话题或内容设置已变化',
  pending_conflict: '已有其他改动等待处理',
  empty_copy: '合并后内容为空',
}
const btn = 'sm-btn'

function TextChange({ base, value }: { base: string; value: string }) {
  return changesByLine(base, value).map(([prefix, changed, suffix], index) => <Fragment key={index}>
    {prefix}{changed ? <mark>{changed}</mark> : null}{suffix}
  </Fragment>)
}

function Images({ copy }: { copy: Copy }) {
  return copy.media?.map((path, i) => {
    const after = copy.placements?.[path]
    const credit = copy.imageEvidence?.[path]
    const label = !i && !copy.coverMissing ? '封面' : after ? '第 ' + after + ' 段后' : after === 0 ? '未定位' : '素材'
    return <figure key={path} style={{ margin: '8px 0', overflowWrap: 'anywhere' }}>
      <a href={mediaUrl(path)} target="_blank" rel="noreferrer">
        {!isVideo(path) && <img loading="lazy" src={mediaUrl(path)} alt={label} style={{ display: 'block', maxWidth: '100%', maxHeight: 132 }} />}
        {label} · 查看{isVideo(path) ? '视频' : '原图'}
      </a>
      <figcaption>{copy.captions?.[path]}{credit && <p>图源 {credit.source || '待补'} · 授权 {credit.license || '待补'}</p>}
        {copy.mediaHashes?.[i] && <details><summary>核对文件</summary><code>{copy.mediaHashes[i]}</code></details>}
      </figcaption>
    </figure>
  })
}

function CompareCopy({ label, copy, base }: { label: string; copy: Copy; base?: Copy }) {
  return <section aria-label={label} className="ms-compare" tabIndex={0}>
    <h4>{label}</h4>
    <p>{base ? <TextChange base={base.title} value={copy.title} /> : copy.title}</p>
    {(copy.summary || base?.summary) && <p>摘要 · <TextChange base={base?.summary ?? ''} value={copy.summary || '未填写'} /></p>}
    <p>{base ? <TextChange base={base.body} value={copy.body} /> : copy.body}</p>
    <Images copy={copy} />
    {copy.visualReview && <p>选图依据 · {copy.visualReview.reason}</p>}
  </section>
}

function Resolve({ conflict, current, locked, disabled, submit }: {
  conflict: Conflict
  current: Variant
  locked: boolean
  disabled: boolean
  submit: (change: Proposal) => void
}) {
  const key = resolutionKey(current.id, conflict.id)
  const [cache] = useState(() => {
    try {
      const saved = JSON.parse(sessionStorage.getItem(key) || 'null')
      if (saved && typeof saved.title === 'string' && typeof saved.body === 'string') return saved as ManualCopy
    } catch { /* A disabled cache still allows explicit confirmation. */ }
  })
  const [decision, choose] = useState<Conflict['decision']>(cache && !locked ? 'manual' : undefined)
  const verify = conflict.sourceReviewRequired
  const [checked, setChecked] = useState(false)
  const extended = !!conflict.current.media
  const moved = current.title !== conflict.current.title || current.body !== conflict.current.body ||
    extended && (current.summary ?? '') !== conflict.current.summary ||
    extended && (['mediaHashes', 'placements', 'captions', 'imageEvidence', 'coverMissing', 'visualReview'] as const)
      .some(field => JSON.stringify(current[field] ?? null) !== JSON.stringify(conflict.current[field] ?? null))
  const proposed = moved ? undefined : conflict.proposed
  const [draft, setDraft] = useState<ManualCopy>(cache ?? {
    title: proposed?.title ?? current.title, body: proposed?.body ?? current.body,
    ...extended ? { summary: proposed?.summary ?? current.summary ?? '',
      mediaChoice: proposed && !conflict.disputedFields?.length ? 'proposed' : 'current' } : {},
  })
  const selected = draft.mediaChoice && draft.mediaChoice !== 'current' ? conflict[draft.mediaChoice] ?? current : current
  const footer = articleSources(draft.body)
  const [storageError, setStorageError] = useState(false)
  function change(value: ManualCopy) {
    setChecked(false)
    setDraft(value)
    try {
      sessionStorage.setItem(key, JSON.stringify(value))
      setStorageError(false)
    } catch { setStorageError(true) }
  }
  return <fieldset className="ms-resolution">
    <legend>处理冲突 · {reasons[conflict.reason] || '需要人工核对'}</legend>
    <p>标记处是相对共同版本的文字改动。</p>
    <p>{conflict.actor} · {conflict.rationale || '未填写依据'}</p>
    <div className="ms-differences">
      <CompareCopy label={'共同版本 ' + conflict.baseRevision} copy={conflict.base} />
      <CompareCopy label={'当前版本 ' + current.revision} copy={current} base={conflict.base} />
      <CompareCopy label="候选版本" copy={conflict.incoming} base={conflict.base} />
    </div>
    {verify && <p>请对照共同版本和双方改动，核实出处能否支持最新的日期、数字和说法。可保留当前稿，或手动合并后重新送审。</p>}
    {moved && <p>提出冲突后稿件又有改动，请手动合并或保留当前版本</p>}
    {locked && <p>要更改当前文本，请先解除锁定</p>}
    <div className="ms-row ms-decisions">
      {(['current', 'incoming', 'manual'] as const).map((value, index) => <label key={value}>
        <input type="radio" name={'resolution-' + conflict.id} checked={decision === value}
          disabled={disabled || (value !== 'current' && locked) || (value === 'incoming' && (moved || verify))}
          onChange={() => { setChecked(false); choose(value) }} /> {['保留当前版本', '采用候选版本', '手动合并'][index]}
      </label>)}
    </div>
    {cache && <p role="status">已保留本机手动合并稿，请对照当前版本后再确认</p>}
    {storageError && <p role="alert">合并稿暂存失败，请先复制文本再离开</p>}
    {decision === 'manual' && <>
      {extended && <label>合并摘要<textarea className="field" disabled={disabled} maxLength={2000} value={draft.summary ?? ''}
        onChange={e => change({ ...draft, summary: e.target.value })} /></label>}
      <label>合并标题<input disabled={disabled} className="field" value={draft.title} onChange={e => change({ ...draft, title: e.target.value })} /></label>
      <label>合并正文<textarea disabled={disabled} className="field" value={draft.body} onChange={e => change({ ...draft, body: e.target.value })} /></label>
      {(footer.section || articleSources(conflict.incoming.body).section || articleSources(current.body).section) &&
        <label>合并稿末来源<textarea className="field" disabled={disabled} value={footer.section}
          onChange={e => change({ ...draft, body: footer.replace(e.target.value) })} /></label>}
      {extended && [current, conflict.incoming, conflict.base].some(row => row.media?.length) && <>
        <label>封面与配图<select className="field" disabled={disabled} value={draft.mediaChoice ?? 'current'}
          onChange={event => change({ ...draft, mediaChoice: event.target.value as MediaChoice, placements: undefined })}>
          <option value="current">保留当前配图</option>
          <option value="incoming">采用候选配图</option>
          <option value="base">恢复共同版本配图</option>
          {proposed && !conflict.disputedFields?.length && <option value="proposed">合并独立配图改动</option>}
        </select></label>
        <Images copy={{ ...selected, placements: draft.placements ?? selected.placements }} />
        {Object.entries(draft.placements ?? selected.placements ?? {}).map(([path, pos], index) =>
          <label key={path}>配图 {index + 1} · 合并图位<select className="field" disabled={disabled} value={pos}
            onChange={e => change({ ...draft,
              placements: { ...draft.placements ?? selected.placements, [path]: Number(e.target.value) } })}>
            <option value={0}>待定位</option>
            {paragraphs(draft.body).map((_, i) => <option key={i} value={i + 1}>第 {i + 1} 段后</option>)}
          </select></label>)}
      </>}
    </>}
    {verify && decision === 'manual' && <label>
      <input type="checkbox" checked={checked} disabled={disabled} onChange={event => setChecked(event.target.checked)} />
      已核对合并稿中的事实与出处，已移除不适用的引用
    </label>}
    {decision && <small>{decision === 'current'
      ? '保留当前稿件，候选改动留在历史中'
      : '确认后将更新稿件，请核对合并结果'}</small>}
    <button type="button" className={btn + ' sm-btn--primary'} disabled={!decision || disabled ||
      (decision === 'manual' && verify && !checked) ||
      (decision === 'manual' && (!draft.title.trim() && !draft.body.trim()))}
    onClick={() => decision && submit({ action: 'resolve', conflictId: conflict.id, decision,
      ...decision === 'manual' ? draft : {}, ...decision === 'manual' && verify ? { sourceChecked: checked } : {} })}>确认处理冲突</button>
  </fieldset>
}

function Versions({ history, submit, disabled }: {
  history: History
  submit: (change: Proposal) => void
  disabled: boolean
}) {
  const snapshots = Object.values(history.snapshots).sort((a, b) => b.revision - a.revision)
  const operations = new Map<number, History['operations'][string][]>()
  for (const entry of Object.values(history.operations)) {
    const key = entry.result.revision
    const group = operations.get(key) ?? []
    group.push(entry)
    operations.set(key, group)
  }
  return <details>
    <summary>修订历史 · {snapshots.length} 版</summary>
    {snapshots.map(snapshot => <details key={snapshot.revision}>
      <summary>版本 {snapshot.revision} · {snapshot.title}</summary>
      {operations.get(snapshot.revision)?.map(op => <div key={op.result.requestId}>
        <p>
          {op.actorKind === 'agent' ? 'Agent' : '人工'} · {op.actor} · {resultLabel[op.result.status]} ·
          {shanghaiTime(op.createdAt) || op.createdAt}
          <br />{op.rationale || '未填写依据'}</p>
        <details><summary>查看操作记录</summary><code>{op.result.requestId}</code></details>
      </div>)}
      {operations.get(snapshot.revision)?.map((op) => {
        const conflict = op.result.conflictId && history.conflicts[op.result.conflictId]
        if (op.result.status !== 'conflict' || !conflict || conflict.status !== 'resolved') return null
        return <details key={conflict.id}>
          <summary>已处理的冲突 · 版本 {conflict.resolvedRevision} · {conflict.decision === 'manual'
            ? '手动合并' : conflict.decision === 'current' ? '保留当前版本' : '采用候选版本'}</summary>
          {conflict.sourceChecked && conflict.resolution &&
            <CompareCopy label="已人工核对事实与出处的合并稿" copy={conflict.resolution} base={conflict.base} />}
          <CompareCopy label="当时的共同版本" copy={conflict.base} />
          <CompareCopy label="当时的当前版本" copy={conflict.current} base={conflict.base} />
          <CompareCopy label="当时的候选版本" copy={conflict.incoming} base={conflict.base} />
        </details>
      })}
      <CompareCopy label="历史全文"  copy={snapshot} />
      {snapshot.revision !== history.revision && <button className={btn} disabled={disabled} onClick={() => {
        if (window.confirm('将标题和正文撤销到版本 ' + snapshot.revision + '，保留历史并重新送审？')) {
          submit({ action: 'undo', targetRevision: snapshot.revision })
        }
      }}>撤销到版本 {snapshot.revision}</button>}
    </details>)}
  </details>
}

type PanelProps = {
  session: Session
  version: Variant
  busy: boolean
  dirty: boolean
  readOnly: boolean
}

export function EditorialAlerts({ session, version, busy, dirty, readOnly }: PanelProps) {
  const { history, notice, error, locked, conflicts, loading, pending, submit, ahead, saving } = session
  const receiptButton = useRef<HTMLButtonElement>(null)
  const conflictHeading = useRef<HTMLParagraphElement>(null)
  const conflictId = conflicts[0]?.id
  const focusedConflict = useRef<string | undefined>(undefined)
  useLayoutEffect(() => {
    if (!conflictId || pending || loading || saving || conflictId === focusedConflict.current) return
    const heading = conflictHeading.current
    if (!heading) return
    const frame = requestAnimationFrame(() => {
      if (!heading.isConnected || !heading.getClientRects().length) return
      focusedConflict.current = conflictId
      heading.focus({ preventScroll: true })
      heading.scrollIntoView({ block: 'start', inline: 'nearest' })
    })
    return () => cancelAnimationFrame(frame)
  }, [conflictId, pending, loading, saving])
  useLayoutEffect(() => {
    if (error && pending && !saving && !loading) {
      receiptButton.current?.focus({ preventScroll: true })
      receiptButton.current?.scrollIntoView({ block: 'center' })
    }
  }, [error, pending, saving, loading])
  if (!error && !notice && !pending && !ahead && !conflicts.length && !loading && !saving) return null
  const latest = history?.snapshots[history.revision] ?? version
  const blocked = busy || saving || !!pending || loading || readOnly || ahead || dirty
  return <section className="ms-collab ms-alerts" aria-label="协作状态">
    {(notice || loading || saving) && <p role="status">{saving ? '正在核对写入结果…' : loading ? '正在读取协作记录…' : notice}</p>}
    {error && <p role="alert">{error}</p>}
    {(error || pending || ahead) && <div className="ms-row">
      <button ref={receiptButton} className="sm-btn sm-btn--primary" disabled={busy || saving || loading} onClick={() => session.refresh(!dirty)}>
        {pending ? '查回本次操作' : '刷新协作记录'}
      </button>
      {pending && session.retry && <button className={btn} disabled={busy || loading || saving} onClick={session.retry}>按原编号重试</button>}
    </div>}
    {pending && <details><summary>本次操作记录</summary><code>{pending.requestId}</code></details>}
    {ahead && history && <details open>
      <summary>最新版本 {history.revision} · {dirty ? '保存时核对双方改动' : '请刷新协作记录'}</summary>
      <CompareCopy label="服务器最新稿件" copy={latest} base={version} />
    </details>}
    {!!conflicts.length && <>
      <p role="alert" tabIndex={-1} ref={conflictHeading}>
        {conflicts.length} 处冲突待处理{dirty ? '，请先核对并保存或放弃本机修改' : '，请对照三个版本后选择保留的内容'}</p>
      <Resolve key={JSON.stringify([conflicts[0].id, latest.revision])} conflict={conflicts[0]} current={latest}
        locked={locked} disabled={blocked} submit={submit} />
    </>}
  </section>
}

export default function EditorialPanel({ session, busy, dirty, readOnly, open, onOpen }: Omit<PanelProps, 'version'> & {
  open: boolean
  onOpen: (value: boolean) => void
}) {
  const { history, error, locked, conflicts, loading, pending, submit, ahead, saving } = session
  const frozen = busy || saving || !!pending || loading
  const blocked = frozen || readOnly || ahead || dirty
  const granted = !!history?.grantId
  const [copied, setCopied] = useState('')
  async function copyAccess(grant: string) {
    try {
      const port = location.port || (location.protocol === 'https:' ? 443 : 80)
      await navigator.clipboard.writeText('python -m easel.manuscript_mcp --editorial-grant ' + grant + ' --port ' + port)
      setCopied('已复制连接命令，请仅在本机使用')
    } catch { setCopied('复制失败，请允许访问剪贴板后重试') }
  }
  return <details className="ms-collab ms-fold" open={open} onToggle={event => onOpen(event.currentTarget.open)}>
    <summary>协作改稿<small>{granted ? '已授权 Agent' : '授权与修订历史'}{locked && ' · 正文已锁定'}</small></summary>
    {history && <>
      {!error && !pending && !ahead && <button className={btn} disabled={frozen} onClick={() => session.refresh(!dirty)}>
        刷新协作记录
      </button>}
      <div className="ms-row">
        {(!readOnly || granted) && <button className={btn} disabled={frozen || (!granted && (ahead || locked || !!conflicts.length))}
          onClick={() => submit({ action: 'grant', enabled: !granted }, history.revision)}>
          {granted ? '撤销 Agent 授权' : '授权 Agent 改稿'}</button>}
        {!readOnly && <button className={btn} disabled={blocked} onClick={() => submit({ action: 'lock', locked: !locked })}>
          {locked ? '解除锁定' : '锁定标题和正文'}
        </button>}
      </div>
      {!readOnly && <small>授权仅允许本机 Agent 读取本稿、改写标题和正文、补充出处。改稿后请核对最新版本。</small>}
      {granted && <details>
        <summary>已授权 · 查看 Agent 接手信息</summary>
        <p>连接后先让 Agent 读取最新版本，再提交带原链的修改。完成后可撤销授权。</p>
        <button className={btn} type="button" disabled={frozen}
          onClick={() => history.grantId && void copyAccess(history.grantId)}>复制本机连接命令</button>
        {copied && <p role="status">{copied}</p>}
      </details>}
      {!readOnly && <label>修改依据（选填）<input className="field" maxLength={4000} disabled={frozen} value={session.rationale}
        placeholder="记录来源或本次修改原因" onChange={event => session.setRationale(event.target.value)} /></label>}
      <Versions history={history} submit={submit} disabled={blocked || locked || !!conflicts.length} />
    </>}
  </details>
}
