// Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
import { splitTask } from '../lib/skillMaterials'
import SkillRecords from './SkillRecords'
import FeedbackSkill from './FeedbackSkill'
import SkillTaskInput from './SkillTaskInput'
import SkillTransfer from './SkillTransfer'
import type { SkillItem } from '../lib/api'
import { useChatRequirements } from './useChatRequirements'
import { ChatChecks } from './ChatRequirements'
import type { GenerationSelection } from '../lib/api'
import { cycleDialogFocus } from '../lib/navigationFocus'
import type { SettingsTarget } from './SettingsPanel'
import { saveSkillInput, skillPreferenceDraft, saveSkillPreferenceDraft } from '../lib/store'
import SkillPreparation from './SkillPreparation'
import { missingService, skillPreparation } from '../lib/skillPreparation'
import BriefPlanExport from './BriefPlanExport'
import SettingsSelect from './SettingsSelect'
import { useState, useEffect, useLayoutEffect, useMemo, useRef, lazy, Suspense } from 'react'
import { fetchSkillDetail, executeSkill, saveEnv } from '../lib/api'
import type { ApiKeySpec, SkillDetail } from '../lib/api'
import { renderMarkdown } from '../lib/sanitize'
import { linkifyOutputs, externalizeMediaLinks } from '../lib/linkifyOutputs'
import { displayName } from '../lib/skillDisplayNames'
import { skillDescription } from '../lib/skillPresentation'
import { fetchSkillPreferences, saveSkillPreferences, PreferenceConflict, rebasePreferences } from '../lib/skillPreferences'
import type { SkillPreferences } from '../lib/skillPreferences'

const MethodCanvas = lazy(() => import('./MethodCanvas'))

type ConflictReview = {
  fields: (keyof SkillPreferences)[]
  original: SkillPreferences
  mine: SkillPreferences
  choices: Partial<Record<keyof SkillPreferences, 'mine' | 'latest'>>
}

const PREFERENCE_FIELDS: { key: keyof SkillPreferences; label: string; placeholder: string }[] = [
  { key: 'targetAudience', label: '目标读者', placeholder: '例如：第一次了解产品的社区居民' },
  { key: 'tone', label: '语气', placeholder: '例如：亲切、简洁' },
  { key: 'outputRequirements', label: '交付要求', placeholder: '例如：提供标题、正文和评论引导' },
  { key: 'avoidPhrases', label: '避免的表述', placeholder: '例如：不要使用夸张词或未经确认的承诺' },
]

type SkillDraft = { count?: number; input: string; existingFootageOnly: boolean }

// In-progress edits survive a cross-tab account switch. Never cache environment secrets.
type PreferenceDraft = { base: SkillPreferences; mine: SkillPreferences; review: ConflictReview | null }
function restorePreferences(key: string) {
  const draft = skillPreferenceDraft(key) as PreferenceDraft | null
  const valid = (values?: SkillPreferences) => PREFERENCE_FIELDS.every(({ key }) => typeof values?.[key] === 'string')
  if (!draft || !valid(draft.base) || !valid(draft.mine)) return
  const review = draft.review
  if (review && (!valid(review.mine) || !valid(review.original) || !Array.isArray(review.fields) ||
    !review.choices || !review.fields.every(id => PREFERENCE_FIELDS.some(item => item.key === id)))) return
  return draft
}

interface SkillDrawerProps {
  catalog: SkillItem[]
  onTransfer: (target: string, material: string, count: number) => boolean
  scope: string
  skillName: string
  persona: string
  apiDirect: boolean
  onClose: () => void
  draft?: SkillDraft
  settingsOpen: boolean
  onSettings: (target: SettingsTarget) => void
  onConfigured: () => void   // 保存 API 后通知父组件刷新卡片状态
  onRun?: (skillName: string, input: string, generation?: GenerationSelection, count?: number) => void
  onPrepare: (skillName: string, input: string, generation?: GenerationSelection, count?: number) => void
}

export default function SkillDrawer({
  catalog, onTransfer, scope, skillName, persona, apiDirect, onClose, onConfigured, onRun, onPrepare, draft, settingsOpen, onSettings,
}: SkillDrawerProps) {
  const [detail, setDetail] = useState<SkillDetail | null>(null)
  const [loadErr, setLoadErr] = useState('')

  // API 配置输入（env -> 明文，只提交非空项）
  const [envInputs, setEnvInputs] = useState<Record<string, string>>({})
  const [saving, setSaving] = useState(false)
  const [savedMsg, setSavedMsg] = useState('')

  // 执行区
  const [restored] = useState(!!draft?.input || !!draft?.existingFootageOnly)
  const [input, changeInput] = useState(draft?.input ?? '')
  const [count, setCount] = useState(() => splitTask(input, draft?.count).records.length)
  function setInput(value: string, total: number) {
    changeInput(value)
    setCount(total)
  }
  const [existingFootageOnly, setExistingFootageOnly] = useState(draft?.existingFootageOnly ?? false)
  const preparation = skillPreparation(skillName)
  const serviceTarget = preparation?.target
  const modal = useRef<HTMLDialogElement>(null)
  const scroller = useRef<HTMLDivElement>(null)
  const task = useRef<HTMLTextAreaElement>(null)
  const preferencePanel = useRef<HTMLDetailsElement>(null)
  const feedback = useRef<HTMLParagraphElement>(null)
  const returnToTask = () => {
    if (preferencePanel.current) preferencePanel.current.open = false
    scroller.current?.scrollTo({ top: 0 })
    task.current?.focus({ preventScroll: true })
  }

  // On mobile a keyboard can shrink the visual viewport without resizing
  // the layout viewport. Keep the field inside the visible scroll area.
  useEffect(() => {
    const body = scroller.current
    const viewport = window.visualViewport
    if (!body || !viewport || settingsOpen) return
    let frame = 0
    const reveal = () => {
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(() => {
        const bounds = body.getBoundingClientRect()
        const bottom = Math.min(bounds.bottom, viewport.offsetTop + viewport.height)
        body.style.setProperty('--skill-keyboard', Math.max(0, bounds.bottom - bottom) + 'px')
        const field = document.activeElement
        if (!(field instanceof HTMLElement) || !body.contains(field) || !field.matches('input, select, textarea')) return
        const top = Math.max(bounds.top, viewport.offsetTop) + 12
        const rect = field.getBoundingClientRect()
        if (rect.top < top || rect.bottom > bottom - 12) {
          body.scrollTop += rect.top - top - Math.max(0, (bottom - 12 - top - rect.height) / 2)
        }
      })
    }
    body.addEventListener('focusin', reveal)
    viewport.addEventListener('resize', reveal)
    return () => {
      cancelAnimationFrame(frame)
      body.removeEventListener('focusin', reveal)
      viewport.removeEventListener('resize', reveal)
      body.style.removeProperty('--skill-keyboard')
    }
  }, [settingsOpen])

  useLayoutEffect(() => {
    const dialog = modal.current
    if (!dialog || settingsOpen) return
    dialog.showModal()
    return () => dialog.close()
  }, [settingsOpen])
  useEffect(() => {
    saveSkillInput(persona, skillName, input, existingFootageOnly, scope, count)
  }, [persona, skillName, input, existingFootageOnly, scope, count])
  const [detailRevision, setDetailRevision] = useState(0)
  const localDrama = skillName === 'short-drama' && existingFootageOnly
  const [result, setResult] = useState('')
  const [running, setRunning] = useState(false)
  const [runErr, setRunErr] = useState('')
  const reqSeq = useRef(0)
  const preferencesSeq = useRef(0)
  const [preferences, setPreferences] = useState<SkillPreferences | null>(null)
  const [savedPreferences, setSavedPreferences] = useState<SkillPreferences | null>(null)
  const preferencesKey = JSON.stringify([scope, skillName])
  const requirements = useChatRequirements(skillName, undefined, savedPreferences, scope, input)
  const [receipt, setReceipt] = useState<{ session: string; turn: string }>()
  const [review, setReview] = useState<ConflictReview | null>(null)
  const needsChoice = review?.fields.some(key => !review.choices[key]) ?? false
  const reviewNotice = useRef<HTMLParagraphElement>(null)
  useEffect(() => {
    if (needsChoice) reviewNotice.current?.focus()
  }, [needsChoice])
  const [preferencesLoading, setPreferencesLoading] = useState(true)
  const [preferencesSaving, setPreferencesSaving] = useState(false)
  const [preferencesError, setPreferencesError] = useState('')
  const [preferencesNotice, setPreferencesNotice] = useState('')
  const [preferencesRevision, setPreferencesRevision] = useState(0)
  useEffect(() => {
    if (preferencesNotice || preferencesError) feedback.current?.scrollIntoView({ block: 'nearest' })
  }, [preferencesNotice, preferencesError])

  const loadDetail = () => {
    if (settingsOpen) return
    let ignore = false
    fetchSkillDetail(skillName)
      .then((d) => { if (!ignore) { setDetail(d); setLoadErr('') } })
      .catch(() => { if (!ignore) setLoadErr('加载功能详情失败。') })
    return () => { ignore = true }
  }

  useEffect(loadDetail, [skillName, settingsOpen, detailRevision])

  useEffect(() => {
    const controller = new AbortController()
    const requestEpoch = preferencesSeq
    const seq = ++requestEpoch.current
    fetchSkillPreferences(skillName, controller.signal, scope)
      .then((response) => { if (seq === requestEpoch.current) {
        const saved = restorePreferences(preferencesKey)
        setPreferences(saved?.mine ?? response.preferences)
        setSavedPreferences(saved?.base ?? response.preferences)
        if (saved) {
          setReview(saved.review)
          setPreferencesNotice('已恢复未保存的修改。保存时会核对其他窗口的更新。')
        }
      } })
      .catch((error: unknown) => {
        if (!controller.signal.aborted && seq === requestEpoch.current) {
          setPreferencesError(error instanceof Error ? `读取失败：${error.message}` : '读取失败，请重试。')
        }
      })
      .finally(() => { if (seq === requestEpoch.current) setPreferencesLoading(false) })
    return () => { controller.abort(); requestEpoch.current++ }
  }, [skillName, preferencesRevision, preferencesKey, scope])

  const bodyHtml = useMemo(() => renderMarkdown(detail?.body || ''), [detail?.body])
  const resultHtml = useMemo(() => externalizeMediaLinks(renderMarkdown(linkifyOutputs(result))), [result])

  const handleSavePreferences = async () => {
    if (!preferences || !savedPreferences || preferencesSaving || needsChoice) return
    const seq = preferencesSeq.current
    setPreferencesSaving(true)
    setPreferencesError('')
    setPreferencesNotice('')
    try {
      const response = await saveSkillPreferences(skillName, preferences, savedPreferences, scope)
      if (seq === preferencesSeq.current) {
        setPreferences(response.preferences)
        setSavedPreferences(response.preferences)
        setReview(null)
        const merged = PREFERENCE_FIELDS.some(({ key }) => preferences[key] !== response.preferences[key])
        setPreferencesNotice(merged ? '偏好已保存，已合并其他窗口的修改。' : '长期偏好已保存。')
      }
    } catch (error) {
      if (seq !== preferencesSeq.current) return
      if (error instanceof PreferenceConflict) {
        setReview({ original: savedPreferences, mine: preferences, fields: error.fields, choices: {} })
        setSavedPreferences(error.current)
        setPreferences(rebasePreferences(savedPreferences, preferences, error.current))
      } else {
        setPreferencesError(error instanceof Error ? `保存失败：${error.message}` : '保存失败，请重试。')
      }
    } finally {
      if (seq === preferencesSeq.current) setPreferencesSaving(false)
    }
  }

  const handleSaveEnv = async () => {
    const updates = Object.fromEntries(
      Object.entries(envInputs).filter(([, v]) => v.trim() !== ''),
    )
    if (Object.keys(updates).length === 0) { setSavedMsg('没有填写新值'); return }
    setSaving(true)
    setSavedMsg('')
    try {
      await saveEnv(updates)
      setEnvInputs({})
      onConfigured()
      setSavedMsg('服务配置已保存，正在核对配置状态。')
      try {
        const fresh = await fetchSkillDetail(skillName)
        setDetail(fresh)
        setLoadErr('')
        setSavedMsg(fresh.apiConfigured ? '服务配置已保存。' : '已保存部分配置，请补齐必填项。')
      } catch {
        setDetail(null)
        setLoadErr('服务配置已保存，暂时无法读取最新状态。')
        setSavedMsg('')
      }
    } catch (e) {
      setSavedMsg(e instanceof Error ? e.message : '保存失败')
    } finally {
      setSaving(false)
    }
  }

  const handleRun = async (generation?: GenerationSelection) => {
    if (apiDirect || !detail || (detail.needsApi && !detail.apiConfigured && !localDrama) || !input.trim() || running) return
    const task = taskInput()
    if (onRun) {
      if (count) onRun(skillName, task, generation, count)
      else if (generation) onRun(skillName, task, generation)
      else onRun(skillName, task)
      return
    }
    const seq = ++reqSeq.current
    setRunning(true)
    setRunErr('')
    setResult('')
    try {
      const res = await executeSkill(skillName, task, persona || undefined, generation)
      if (seq === reqSeq.current) {
        setResult(res.response)
        if (res.sessionKey && res.generationTurnId) setReceipt({ session: res.sessionKey, turn: res.generationTurnId })
      }
    } catch (e) {
      if (seq === reqSeq.current) setRunErr(e instanceof Error ? e.message : '执行失败')
    } finally {
      if (seq === reqSeq.current) setRunning(false)
    }
  }

  const renderField = (k: ApiKeySpec) => {
    const value = envInputs[k.env] ?? ''
    const change = (next: string) => {
      setSavedMsg('')
      setEnvInputs(previous => ({ ...previous, [k.env]: next }))
    }
    const capability = k.env === 'VIDEO_CAPABILITIES_JSON'
    return (
      <div key={k.env}>
        <label className="field-label" htmlFor={k.choices.length ? undefined : k.env}>
          {k.label}{k.required ? '' : ' · 可选'}
          {k.configured && <span style={{ color: 'var(--green)', marginLeft: 6, overflowWrap: 'anywhere' }}>
            已配置{k.masked && !capability ? ' · ' + k.masked : ''}
          </span>}
        </label>
        {capability ? (
          <>
            <textarea id={k.env} className="field" rows={4} aria-label={k.label} disabled={saving}
              placeholder={k.masked || '输入模型能力 JSON 对象'} value={value} onChange={e => change(e.target.value)} />
            <small>留空保留现有配置，填写 {'{}'} 可重置。</small>
          </>
        ) : k.choices.length ? (
          <SettingsSelect label={k.label} value={value} disabled={saving}
            options={[{ value: '', label: k.configured ? `当前：${k.masked}` : `请选择 ${k.label}` },
              ...k.choices.map(choice => ({ value: choice, label: choice }))]} onChange={change} />
        ) : (
          <input id={k.env} className="field" disabled={saving} type={k.secret ? 'password' : 'text'}
            placeholder={k.configured ? '留空则保持不变，输入以覆盖' : `请输入 ${k.label}`}
            value={value} onChange={e => change(e.target.value)} />
        )}
      </div>
    )
  }

  const changed = needsChoice || (preferences && savedPreferences &&
    PREFERENCE_FIELDS.some(({ key }) => preferences[key] !== savedPreferences[key]))
  useLayoutEffect(() => {
    if (!preferences || !savedPreferences) return
    if (changed || review) saveSkillPreferenceDraft(preferencesKey, { base: savedPreferences, mine: preferences, review })
    else saveSkillPreferenceDraft(preferencesKey)
  }, [preferences, savedPreferences, review, changed, preferencesKey])
  const configuredCount = PREFERENCE_FIELDS.filter(({ key }) => savedPreferences?.[key].trim()).length
  const [working, setWorking] = useState(false)
  const busy = working || preferencesSaving || saving || running
  useEffect(() => {
    if (!changed && !busy) return
    const guard = (event: Event) => {
      if (event.defaultPrevented) return
      if (busy || !window.confirm('使用偏好尚未保存。暂存修改并离开吗？')) event.preventDefault()
    }
    const unload = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = true }
    window.addEventListener('sm:before-page-change', guard)
    window.addEventListener('beforeunload', unload)
    return () => {
      window.removeEventListener('sm:before-page-change', guard)
      window.removeEventListener('beforeunload', unload)
    }
  }, [busy, changed])
  const close = () => {
    if (busy || (changed && !window.confirm('使用偏好尚未保存，放弃本次修改并关闭吗？'))) return
    saveSkillPreferenceDraft(preferencesKey)
    onClose()
  }
  const localBatch = skillName === 'batch-process'
  const localRecord = skillName === 'skill-record-card'
  const blocked = detail?.needsApi && !detail.apiConfigured && !localDrama
  const taskInput = () => localDrama
    ? '使用已提供的有权本地素材和已安装的系统音色进行分镜、剪辑与合成。不调用云端生成、声音克隆或付费服务。材料不足时报告具体缺口。\n' + input.trim()
    : input.trim()

  return (
    <dialog className="drawer-overlay skill-dialog" ref={modal} aria-labelledby="skill-title"
      onKeyDown={cycleDialogFocus} onCancel={(event) => { event.preventDefault(); close() }}
      onClick={(event) => { if (event.target === event.currentTarget) close() }}>
      <div className="drawer" onClick={e => e.stopPropagation()}>
        <div className="drawer-header">
          <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 12 }}>
            <div>
              <h2 id="skill-title" className="skill-detail-title">{displayName(skillName)}</h2>
              <div className="skill-detail-meta">
                {persona && <span>共享画像 · {persona}</span>}
                {detail?.layer && <span className="badge badge-accent">{{ discover:'发现',plan:'策划',produce:'制作',publish:'发布',attribute:'归因',general:'通用' }[detail.layer] || detail.layer}</span>}
                {detail?.needsApi && (
                  detail.apiConfigured
                    ? <span className="badge badge-ok">✓ 已配置</span>
                    : <span className="badge badge-warn">待配置</span>
                )}
              </div>
            </div>
            <button className="icon-btn" disabled={busy} onClick={close} title="关闭" aria-label="关闭">×</button>
          </div>
          {loadErr && <div role="alert" className="notice-error">{loadErr}
            <button type="button" className="sm-btn" onClick={() => setDetailRevision(v => v + 1)}>重新读取配置</button>
          </div>}
          {savedMsg && <p role="status">{savedMsg}</p>}
        </div>

        <div ref={scroller} className="drawer-body">
          {detail && <p className="skill-purpose skill-intro">{skillDescription(detail.description, skillName)}</p>}
          {localBatch && <SkillTransfer catalog={catalog} skill={skillName} owner={scope} persona={persona} input={input}
            disabled={busy || !!changed} setWorking={setWorking} count={count} transfer={onTransfer} setInput={setInput} />}
          {localRecord && <SkillRecords key={scope + skillName} scope={scope} skill={skillName} disabled={busy || !!changed} />}
          <SkillRequest secondary={localBatch || localRecord}>
            <section className="skill-task" aria-label="运行技能">
              <FeedbackSkill key={scope+skillName} scope={scope} skill={skillName}/>
              <div className="skill-task-heading">
                <label className="sm-section-title" htmlFor="skill-prompt">任务内容</label>
                {restored && <span className="skill-draft-label">已恢复草稿</span>}
              </div>
              <SkillTaskInput input={input} count={count} field={task} onChange={setInput} skill={skillName}
                placeholder={preparation?.placeholder}/>
              <p className="skill-task-note">草稿保存在当前标签页。{!blocked && !apiDirect && '去对话添加素材时不会立即发送。'}</p>
              {detail?.layer === 'publish' && <p className="skill-task-note">
                请注明目标账号与交付方式。人工发布时请在平台提交，再回填作品链接。
              </p>}
              {preparation && (blocked || preparation.brief) && <p className="skill-purpose">{preparation.guide}</p>}
              {detail && preparation?.brief && <SkillPreparation prepare={preparation.brief}
                input={input} preferences={savedPreferences} disabled={busy || !!changed || preferencesLoading} />}
              {apiDirect && <p role="status">当前只能对话。要处理文件，请先切换到支持工具的运行环境。{' '}
                <button type="button" className="sm-btn" disabled={saving}
                  onClick={() => { setSavedMsg(''); onSettings('runtime') }}>打开运行环境设置</button>
              </p>}
              {skillName === 'short-drama' && (
                <label><input type="checkbox" checked={existingFootageOnly}
                  onChange={e => setExistingFootageOnly(e.target.checked)} /> 使用已有镜头和本机音色</label>
              )}
              {blocked && (
                <p role="status">{missingService(detail.apiSpec)}{' '}
                  {serviceTarget && <button type="button" className="sm-btn sm-btn--primary" disabled={busy}
                    onClick={() => { setSavedMsg(''); onSettings(serviceTarget) }}>打开服务设置</button>}
                </p>
              )}
              {changed && <p role="status">长期偏好尚未保存。
                <button className="sm-btn sm-btn--ghost" type="button" onClick={() => {
                  if (preferencePanel.current) {
                    preferencePanel.current.open = true
                    preferencePanel.current.querySelector('summary')?.focus()
                    preferencePanel.current.scrollIntoView({ block: 'start' })
                  }
                }}>去保存或还原</button></p>}
              {requirements.panel}
              {!blocked && !apiDirect && <div className="sm-actions skill-run">
                <button className="sm-btn sm-btn--primary" onClick={() => handleRun(requirements.selection)}
                  disabled={requirements.pending || apiDirect || !detail || busy || !!changed || !input.trim() || blocked}>
                  {running
                    ? <><span className="spinner" style={{ width: 14, height: 14, margin: 0 }} />处理中…</>
                    : '开始处理'}
                </button>
                <button type="button" className="sm-btn" disabled={requirements.pending || !detail || busy || !!changed}
                  onClick={() => onPrepare(skillName, taskInput(), requirements.selection, count)}>去对话添加素材</button>
              </div>}
              {runErr && <div style={{ color: 'var(--red)', fontSize: 13, marginTop: 10 }}>{runErr}</div>}
              {receipt && result ? <ChatChecks {...receipt} reply={result}>
                {draftOnly => draftOnly ? <div className="chat-draft-body">{result}</div>
                  : <div className="skill-result" dangerouslySetInnerHTML={{ __html: resultHtml }} />}
              </ChatChecks> : resultHtml && <div className="skill-result" dangerouslySetInnerHTML={{ __html: resultHtml }} />}
            </section>

          </SkillRequest>
          {!localRecord && <SkillRecords key={scope + skillName} scope={scope} skill={skillName} disabled={busy || !!changed} />}
          {!localBatch && <SkillTransfer catalog={catalog} skill={skillName} owner={scope} persona={persona} input={input}
            disabled={busy || !!changed} setWorking={setWorking} count={count} transfer={onTransfer} setInput={setInput} />}

          {/* API 配置 */}
          {detail?.needsApi && detail.apiSpec && (
            <details className="panel skill-service" open={!detail.apiConfigured}>
              <summary className="panel-title">{detail.apiSpec.label} · 服务配置
              </summary>
              <p className="skill-purpose">只需配置一个服务商。留空保留原值，关闭后不保留未提交的密钥。</p>
              {detail.apiSpec.settings.length > 0 && (
                <div className="provider-block">
                  <div className="provider-head"><strong style={{ fontSize: 13 }}>默认选择与能力</strong></div>
                  {detail.apiSpec.settings.map(renderField)}
                </div>
              )}
              {detail.apiSpec.providers.map((prov) => {
                const provOk = prov.keys.filter(k => k.required).every(k => k.configured)
                return (
                  <div key={prov.id} className={`provider-block ${provOk ? 'configured' : ''}`}>
                    <div className="provider-head">
                      <strong style={{ fontSize: 13 }}>{prov.name}</strong>
                      {provOk
                        ? <span className="badge badge-ok">✓ 就绪</span>
                        : <span className="badge">未配置</span>}
                    </div>
                    {prov.keys.map(renderField)}
                  </div>
                )
              })}
              <div className="sm-actions skill-save">
                <button className="sm-btn sm-btn--primary" onClick={handleSaveEnv} disabled={saving}>
                  {saving ? '保存中…' : '保存配置'}
                </button>
                {!blocked && serviceTarget && <button type="button" className="sm-btn" disabled={saving}
                  onClick={() => { setSavedMsg(''); onSettings(serviceTarget) }}>打开服务设置</button>}
              </div>
            </details>
          )}

          <details className="panel skill-preferences" ref={preferencePanel}
            onToggle={(event) => {
              if (event.currentTarget.open) event.currentTarget.scrollIntoView({ block: 'start' })
            }}>
            <summary className="panel-title">长期偏好
              <span className="skill-preference-state" data-dirty={!!changed}>
                {changed ? '未保存' : configuredCount ? `已设置 ${configuredCount} 项` : '选填'}
              </span>
            </summary>
            <p className="skill-task-note">保存后仅在{scope === 'local' ? '本地工作区' : '当前账号与授权范围内'}使用「{displayName(skillName)}」时生效。个人画像可跨账号选择。</p>
            {preferencesLoading && <p role="status">正在读取偏好…</p>}
            {!preferences && preferencesError && <p className="notice-error" role="alert">{preferencesError}</p>}
            {!preferencesLoading && !preferences && (
              <button className="sm-btn" onClick={() => {
                setPreferencesLoading(true)
                setPreferencesError('')
                setPreferencesRevision(value => value + 1)
              }}>重新读取</button>
            )}
            {preferences && <>
              {review && savedPreferences && <section className="skill-conflict">
                <p ref={reviewNotice} role="alert" tabIndex={-1}>
                  {needsChoice ? '其他窗口也修改了以下偏好。本次尚未保存，请逐项选择。' : '已选好保留的内容。可在下方继续编辑，保存后生效。'}
                </p>
                {PREFERENCE_FIELDS.filter(({ key }) => review.fields.includes(key)).map(({ key, label }) =>
                  <fieldset key={key} disabled={preferencesSaving}>
                    <legend>{label}</legend>
                    <p>编辑前 · {review.original[key] || '未填写'}</p>
                    {(['mine', 'latest'] as const).map(option => <label key={option}>
                      <input type="radio" name={'resolve-' + key} checked={review.choices[key] === option}
                        onChange={() => {
                          const value = option === 'mine' ? review.mine[key] : savedPreferences[key]
                          setPreferences({ ...preferences, [key]: value })
                          setReview({ ...review, choices: { ...review.choices, [key]: option } })
                        }} />
                      <span>{option === 'mine' ? '保留我的版本' : '采用最新版本'}
                        <span>{(option === 'mine' ? review.mine[key] : savedPreferences[key]) || '留空'}</span>
                      </span>
                    </label>)}
                  </fieldset>)}
              </section>}
              {PREFERENCE_FIELDS.map(({ key, label, placeholder }) => (
                <div key={key}>
                  <label className="field-label" htmlFor={`skill-preference-${key}`}>{label}</label>
                  <textarea id={`skill-preference-${key}`} className="field" rows={2} maxLength={2000}
                    placeholder={placeholder} value={preferences[key]}
                    disabled={preferencesSaving || (review?.fields.includes(key) && !review.choices[key])}
                    onChange={(event) => {
                      setPreferences({ ...preferences, [key]: event.target.value })
                      setPreferencesNotice(''); setPreferencesError('')
                    }} />
                </div>
              ))}
              <div className="sm-actions skill-save">
                <button type="button" className="sm-btn sm-btn--ghost skill-return" disabled={preferencesSaving}
                  onClick={returnToTask}>返回本次任务</button>
                {(changed || review) && <button type="button" className="sm-btn" disabled={preferencesSaving}
                  onClick={() => { setPreferences(savedPreferences); setReview(null); setPreferencesError(''); setPreferencesNotice('') }}>还原偏好</button>}
                <button type="button" className="sm-btn sm-btn--primary" onClick={handleSavePreferences}
                  disabled={preferencesSaving || needsChoice || (!changed && !review)}>
                  {preferencesSaving ? '保存中…' : '保存偏好'}
                </button>
              </div>
              {preferencesError && <p ref={feedback} className="notice-error" role="alert">{preferencesError}</p>}
              {preferencesNotice && <p ref={feedback} role="status">{preferencesNotice}</p>}
            </>}
          </details>

          <Suspense fallback={null}><MethodCanvas key={skillName} skill={skillName} /></Suspense>
          {skillName === 'skill-content-strategy' && <BriefPlanExport />}

          {/* 描述 */}
          <details className="panel">
            <summary className="panel-title">查看原始技能说明</summary>
            <div className="skill-detail-rawname">{skillName}</div>
            {detail
              ? <div className="skill-body-md" dangerouslySetInnerHTML={{ __html: bodyHtml }} />
              : !loadErr && <div className="loading"><div className="spinner" />加载中…</div>}
          </details>
        </div>
      </div>
    </dialog>
  )
}


function SkillRequest({ secondary, children }: { secondary: boolean; children: React.ReactNode }) {
  if (!secondary) return <>{children}</>
  return <details className="skill-request">
    <summary>改用对话安排任务</summary>
    {children}
  </details>
}
