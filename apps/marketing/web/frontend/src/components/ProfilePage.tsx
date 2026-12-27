// Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
import './ProfileWorkspace.css'
import { useState, useEffect, useCallback } from 'react'
import { type ProfileBuildStatus, ApiError, fetchPersonaFiles, savePersonaFile, deletePersona, fetchAccountAnalytics, profileBuildStatus } from '../lib/api'
import type { PersonaItem, PersonaFile, AccountAnalytics } from '../lib/api'
import { renderMarkdown } from '../lib/sanitize'
import AccountPackages from './AccountPackages'
import { IconProfile, IconPlus, IconLayers, IconChevron } from './icons'
import { useWorkspaceAccount } from './useWorkspaceAccount'
import { accountLabel } from './workspaceNavigation'

// 粉丝量级：把粉丝数映射成人话档位（画像里“粉丝量级”一栏要的是量级而非精确值）
function fanTier(n: number): string {
  if (n <= 0) return '新号 / 0'
  if (n < 500) return '冷启动 <500'
  if (n < 1000) return '数百'
  if (n < 5000) return '千级'
  if (n < 10000) return '数千'
  if (n < 100000) return '万级'
  if (n < 1000000) return '十万级'
  return '百万+'
}

// 用注释围栏包住自动抓取段，重复抓取只替换该段、不动用户手写内容（幂等）
const WX_START = '<!-- wechat-oa:auto:start -->'
const WX_END = '<!-- wechat-oa:auto:end -->'

function buildWechatBlock(a: AccountAnalytics): string {
  const { followers: fans, posts, likes, reads } = a
  const tops = a.notes.filter(n => n.title).slice(0, 3).map(n =>
    [n.title, n.publishedOn, n.articleId].filter(Boolean).join(' · '))
  const stamp = new Date().toLocaleString('zh-CN', { hour12: false })
  const lines = [
    `### 微信公众号（自动抓取 · ${stamp}）`,
    '',
    `- **粉丝量级**：${fans == null ? '暂无数据' : `${fans}（${fanTier(fans)}）`}`,
    `- **公众号发表记录** ${posts ?? '暂无数据'}`,
    `- **本次列表** 累计阅读 ${reads == null ? '暂无数据' : reads + ' 次'}，累计点赞 ${likes ?? '暂无数据'}`,
  ]
  const period = a.periods?.week
  if (period && a.period_metrics?.week) {
    const counts = a.period_metrics.week.filter(m => m.key !== 'days').map(m =>
      m.label + ' ' + (m.value ?? `缺数据（覆盖 ${m.observed ?? 0} 天）`))
    lines.push(`- **全账号** ${period.start} 至 ${period.end}（北京时间，跨日未去重） · ${counts.join(' · ')}`)
  }
  if (tops.length) lines.push(`- **代表内容**：${tops.join('｜')}`)
  return lines.join('\n')
}

function mergeWechatBlock(existing: string, block: string): string {
  if (block.includes(WX_START) || block.includes(WX_END)) throw new Error('抓取结果含有自动段标记，请检查内容')
  const wrapped = `${WX_START}\n${block}\n${WX_END}`
  const s = existing.indexOf(WX_START)
  const e = existing.indexOf(WX_END)
  if (s !== -1 && e > s && s === existing.lastIndexOf(WX_START) && e === existing.lastIndexOf(WX_END)) {
    return existing.slice(0, s) + wrapped + existing.slice(e + WX_END.length)
  }
  if (s !== -1 || e !== -1) throw new Error('自动段标记不完整或重复，请先核对平台运营原文')
  return existing ? `${existing}\n\n${wrapped}` : wrapped
}

interface ProfilePageProps {
  persona: string
  catalogRevision: number
  onUsePersona: (name: string) => void
  onNewProfile: () => void
  onDeleted: (name: string) => void
  loadPersonas: () => Promise<PersonaItem[] | null>
}

const DIM_META: Record<string, { label: string }> = {
  'identity.md': { label: '身份定位' },
  'style.md': { label: '内容风格' },
  'audience.md': { label: '目标受众' },
  'platforms.md': { label: '平台运营' },
  'preferences.md': { label: '偏好与红线' },
  'memory.md': { label: '经验沉淀' },
}

function deliveryRequested() {
  return window.location?.hash === '#/profile?package=delivery'
}
function packageRequested() {
  return deliveryRequested() || window.location?.hash === '#/profile?package=account'
}

function PackageDoor({ open }: { open: () => void }) {
  const account = useWorkspaceAccount()
  return <section className="profile-door">
    <div className="profile-avatar"><IconLayers size={24}/></div>
    <h3>按账号制定运营计划</h3>
    <p>长期目标、受众、素材参考与交稿要求随经营账号和版本保存。</p>
    <p>{account.displayName ? accountLabel(account.displayName, account.platformName ?? '',
      account.duplicate ? account.prefix : '') : account.name}</p>
    <button className="sm-btn" onClick={open}>查看账号包<IconChevron size={15}/></button>
  </section>
}

function ProfileSections({ packages, onChange }: { packages: boolean; onChange: (open: boolean) => void }) {
  const [state, setState] = useState<'busy' | 'dirty' | 'clear'>('clear')
  const closePackages = () => {
    if (state === 'busy' || (state === 'dirty' && !window.confirm('账号包有未保存的修改，放弃并返回画像吗？'))) return
    setState('clear')
    if (packageRequested()) window.history.replaceState(window.history.state, '', '#/profile')
    onChange(false)
  }
  return <div>
    <nav className="profile-sections" aria-label="画像与账号包">
      <button type="button" aria-pressed={!packages} disabled={state === 'busy'} onClick={closePackages}>创作画像</button>
      <button type="button" aria-pressed={packages} onClick={() => onChange(true)}>逐号账号包</button>
    </nav>
    {packages && <AccountPackages onState={setState} deliveryRequested={deliveryRequested()} />}
  </div>
}

export default function ProfilePage(props: ProfilePageProps) {
  const [packages, setPackages] = useState(packageRequested())
  const [search, setSearch] = useState('')
  const [view, setView] = useState({ active: props.persona, name: props.persona })
  const viewedPersona = view.active === props.persona ? view.name : props.persona
  const setViewedPersona = (name: string) => setView({ active: props.persona, name })
  const [personas, setPersonas] = useState<PersonaItem[]>([])
  const [revision, setRevision] = useState(0)
  const catalogKey = JSON.stringify([props.persona, props.catalogRevision, revision])
  const [completed, setCompleted] = useState('')
  const loading = completed !== catalogKey
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const { onDeleted, loadPersonas } = props
  const handleDeleted = useCallback((name: string, alreadyMissing = false) => {
    setPersonas(list => list.filter(p => p.name !== name))
    setView(current => current.name === name ? { ...current, name: '' } : current)
    setNotice(alreadyMissing ? `画像「${name}」已不存在，已更新列表。` : `已删除画像「${name}」`)
    setRevision(n => n + 1)
    onDeleted(name)
  }, [onDeleted])

  useEffect(() => {
    let ignore = false
    loadPersonas().then((list) => {
      if (!ignore) {
        if (list === null) {
          setError('画像列表已更新，请重新加载。')
          return
        }
        setError('')
        setPersonas(list)
        setView((current) => {
          const target = current.active === props.persona ? current.name : props.persona
          return { active: props.persona, name: list.some(p => p.name === target) ? target : '' }
        })
      }
    }).catch(() => {
      if (!ignore) setError('加载画像列表失败，请重试。')
    }).finally(() => { if (!ignore) setCompleted(catalogKey) })
    return () => { ignore = true }
  }, [catalogKey, loadPersonas, props.persona])

  if (!packages && !loading && !error && viewedPersona && personas.some(p => p.name === viewedPersona)) {
    return <ProfileDetail key={viewedPersona} {...props} persona={viewedPersona}
      inUse={viewedPersona === props.persona} onOpenPackages={() => setPackages(true)}
      onBack={() => { setViewedPersona(''); setRevision(n => n + 1) }}
      onDeleted={handleDeleted} />
  }

  const matching = personas.filter(p => [p.name,p.description].some(text => text?.toLowerCase().includes(search.trim().toLowerCase())))
  return (
    <div className="profile-page">
      <ProfileSections packages={packages} onChange={setPackages} />
      <div hidden={packages}>
        <div className="profile-head">
          <div>
            <h1 className="page-title">创作画像</h1>
            <p className="page-subtitle">画像可供不同账号的对话共用。每段对话可自行选择画像，账号包按经营账号分别保存。</p>
          </div>
          {personas.length > 0 && <button className="sm-btn sm-btn--primary" onClick={props.onNewProfile}><IconPlus size={15} /> 新建画像</button>}
        </div>
        <div className="profile-mode-note">
          <IconProfile size={18} />
          <span>{props.persona ? `当前对话使用「${props.persona}」` : '当前对话为通用模式'}<small>查看和编辑画像不会切换对话身份。</small></span>
          {props.persona && <button className="sm-btn" onClick={() => props.onUsePersona('')}>使用通用模式</button>}
        </div>
        {notice && <p role="status">{notice}</p>}
        {loading ? <div className="loading"><div className="spinner" />加载画像…</div>
          : error ? <div className="empty-state"><p role="alert">{error}</p><button className="sm-btn" onClick={() => setRevision(n => n + 1)}>重新加载</button></div>
            : personas.length === 0 ? <div className="profile-starters"><section className="profile-door">
              <div className="profile-avatar"><IconProfile size={28} /></div>
              <h3>创建你的第一个画像</h3>
              <p>保存身份定位、内容风格、常用表达和创作偏好，在对话中按需切换。</p>
              <p>账号私有资料请留在对应账号包中。</p>
              <button className="sm-btn sm-btn--primary" onClick={props.onNewProfile}><IconPlus size={15} /> 新建画像</button>
            </section><PackageDoor open={() => setPackages(true)}/></div> : <>
              <div className="sm-actions profile-list-head"><h2 className="sm-section-title">我的画像 · {personas.length}</h2>
                <input type="search" className="sm-field" value={search} placeholder="搜索画像名称或简介" aria-label="搜索画像名称或简介"
                  onChange={e => setSearch(e.target.value)}/></div>
              {!matching.length && <p role="status">没有匹配的画像 <button className="sm-btn" onClick={()=>setSearch('')}>清除搜索</button></p>}
              <div className="profile-grid">
                {matching.map(p => <article className="profile-summary" key={p.name}>
                  <div className="profile-summary-head">
                    <div className="profile-avatar"><IconProfile size={22} /></div>
                    {p.name === props.persona && <span className="badge badge-accent">当前使用</span>}
                  </div>
                  <div className="profile-identity"><h2>{p.name}</h2>
                    <p className="profile-summary-description">{p.description || '还没有定位简介，打开画像完善你的创作方向。'}</p></div>
                  <div className="profile-summary-actions">
                    <button className="sm-btn sm-btn--ghost" onClick={() => setViewedPersona(p.name)}>查看与编辑</button>
                    <button className="sm-btn" disabled={p.name === props.persona} onClick={() => props.onUsePersona(p.name)}>切换画像</button>
                  </div>
                </article>)}
              </div>
            </>}
      </div>
    </div>
  )
}

function EnhancementStatus({ persona }: { persona: string }) {
  const [build, setBuild] = useState<ProfileBuildStatus>()
  useEffect(() => {
    let active = true
    let waiting = false
    let timer: ReturnType<typeof setTimeout> | undefined
    const poll = async () => {
      try {
        const build = await profileBuildStatus(persona)
        if (!active) return
        waiting = build.state === 'running'
        setBuild(build)
      } catch {
        // A transient read failure does not mean a known build has settled.
      }
      if (active && waiting) timer = setTimeout(poll, 5000)
    }
    void poll()
    return () => {
      active = false
      if (timer !== undefined) clearTimeout(timer)
    }
  }, [persona])

  if (!build || build.state === 'unknown' || build.source === 'form') return null
  const message = build.state === 'running' ? 'AI 正在后台增强，基础画像可继续使用。'
    : build.state === 'failed' ? 'AI 增强未完成，基础画像可继续使用。'
      : 'AI 增强任务已完成，请核对画像内容。'
  return <div className={build.state === 'failed' ? 'notice-error' : 'page-subtitle'} role="status">
    {message}
    {build.buildId && <details style={{ overflowWrap: 'anywhere' }}><summary>任务记录</summary>{build.buildId}</details>}
  </div>
}

function ProfileDetail({ persona, onDeleted, onBack, onUsePersona, inUse, onOpenPackages }: Omit<ProfilePageProps, 'onDeleted'> & {
  onDeleted: (name: string, alreadyMissing?: boolean) => void
  onBack: () => void
  inUse: boolean
  onOpenPackages: () => void
}) {
  const [packages, setPackages] = useState(packageRequested())
  const [selected, setSelected] = useState('')
  const [files, setFiles] = useState<PersonaFile[]>([])
  const [drafts, setDrafts] = useState<Record<string, string>>({})
  const [editing, setEditing] = useState(false)
  const [loading, setLoading] = useState(!!persona)
  const [error, setError] = useState('')
  const [conflicts, setConflicts] = useState<Record<string, PersonaFile>>({})
  const [savingFile, setSavingFile] = useState('')
  const [deleting, setDeleting] = useState(false)
  const [deleteError, setDeleteError] = useState('')
  const [toast, setToast] = useState<{ message: string; kind: 'ok' | 'error' } | null>(null)
  const [fetchingWx, setFetchingWx] = useState(false)
  const [exporting, setExporting] = useState(false)
  const workspace = useWorkspaceAccount()
  const hasUnsavedDrafts = files.some(file => (drafts[file.filename] ?? '') !== file.content)

  const current = files.find(file => file.filename === selected) ?? files[0]
  const conflict = current && conflicts[current.filename]
  const dirty = (file: PersonaFile) => (drafts[file.filename] ?? '') !== file.content
  const label = (filename: string) => DIM_META[filename]?.label || (filename === 'public-reference.md' ? '公开主页参考' : filename)
  useEffect(() => {
    if (!hasUnsavedDrafts && !savingFile) return
    const leave = (event: Event) => {
      if (!event.defaultPrevented && (savingFile || !window.confirm('还有未保存的画像修改。放弃修改并离开吗？'))) event.preventDefault()
    }
    const unload = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = true }
    window.addEventListener('sm:before-page-change', leave)
    window.addEventListener('beforeunload', unload)
    return () => {
      window.removeEventListener('sm:before-page-change', leave)
      window.removeEventListener('beforeunload', unload)
    }
  }, [hasUnsavedDrafts, savingFile])

  useEffect(() => {
    if (!persona) return
    let ignore = false   // 切 persona 丢弃旧请求（F2）
    fetchPersonaFiles(persona)
      .then((d) => {
        if (ignore) return
        setError('')
        setFiles(d.files)
        setDrafts(Object.fromEntries(d.files.map(f => [f.filename, f.content])))
      })
      .catch((e: unknown) => {
        if (ignore) return
        if (e instanceof ApiError && e.status === 404) onDeleted(persona, true)
        else setError(e instanceof Error ? `加载画像失败：${e.message}` : '加载画像失败，请返回列表后重试。')
      })
      .finally(() => { if (!ignore) setLoading(false) })
    return () => { ignore = true }
  }, [persona, onDeleted])

  const showToast = (message: string, kind: 'ok' | 'error' = 'ok') => {
    setToast({ message, kind })
    if (kind === 'ok') setTimeout(() => setToast(old => old?.message === message ? null : old), 2500)
  }

  const downloadProfile = async () => {
    setExporting(true)
    try {
      const [{ files: savedFiles }, build] = await Promise.all([
        fetchPersonaFiles(persona), profileBuildStatus(persona).catch(() => null),
      ])
      const status = build?.state === 'running' ? 'AI 正在后台增强，基础画像可继续使用。'
        : build?.state === 'failed' ? 'AI 增强未完成，基础画像可继续使用。'
          : build?.source === 'form' ? '画像已按表单保存。未填写的资料可稍后补充。'
            : build?.state === 'done' ? 'AI 增强已完成。' : 'AI 增强状态未确认。'
      const sections = [...Object.entries(DIM_META), ...savedFiles.filter(f => !(f.filename in DIM_META))
        .map(f => [f.filename, { label: f.filename === 'public-reference.md' ? '公开主页参考' : f.filename }] as const)].map(([filename, meta]) => {
        const saved = savedFiles.find(file => file.filename === filename)
        return `## ${meta.label}\n\n${saved?.content.trim() ? saved.content : '未填写。'}`
      })
      const markdown = [`# ${persona} · 画像清单`, status, ...sections].join('\n\n') + '\n'
      const url = URL.createObjectURL(new Blob([markdown], { type: 'text/markdown;charset=utf-8' }))
      const link = document.createElement('a')
      link.href = url
      link.download = `${persona}-画像清单.md`
      link.click()
      window.setTimeout(() => URL.revokeObjectURL(url), 1000)
    } catch (error) {
      showToast(error instanceof Error ? error.message : '无法下载画像清单，请重试', 'error')
    } finally {
      setExporting(false)
    }
  }

  const latestDimension = async (filename: string) => {
    const latest = (await fetchPersonaFiles(persona)).files.find(file => file.filename === filename)
    if (!latest) throw new Error('最新画像中没有这一项，请保留草稿并核对文件')
    return latest
  }

  const acceptBase = (base: PersonaFile, replaceDraft: boolean) => {
    setFiles(prev => prev.map(file => file.filename === base.filename ? base : file))
    if (replaceDraft) setDrafts(prev => ({ ...prev, [base.filename]: base.content }))
    setConflicts((prev) => {
      const next = { ...prev }
      delete next[base.filename]
      return next
    })
    setToast(null)
  }

  const handleSave = async (base: PersonaFile) => {
    const { filename, revision } = base
    const content = drafts[filename] ?? ''
    setSavingFile(filename)
    try {
      const saved = await savePersonaFile(persona, filename, content, revision)
      // The user may have continued typing while this request was in flight.
      acceptBase({ filename, content, revision: saved.revision }, false)
      showToast(`已保存 ${label(filename)}`)
    } catch (error) {
      if (error instanceof ApiError && error.status === 409) {
        try {
          const latest = await latestDimension(filename)
          if (latest.revision !== revision) {
            if (latest.content === content) {
              acceptBase(latest, false)
              showToast('已查到本次保存的内容')
            } else {
              setConflicts(prev => ({ ...prev, [filename]: latest }))
              setSelected(filename)
              showToast('已保留你的修改，请对照最新内容再保存', 'error')
            }
            return
          }
        } catch {
          showToast('最新内容暂时无法读取，已保留你的修改，请稍后再试', 'error')
          return
        }
      }
      showToast(error instanceof Error ? error.message : '保存失败', 'error')
    } finally {
      setSavingFile('')
    }
  }

  const handleFetchWechat = async (filename: string) => {
    setFetchingWx(true)
    try {
      const a = await fetchAccountAnalytics('wechat-oa')
      if (!a.loggedIn) {
        showToast('公众号后台未登录，请先到「账号」页扫码登录后再抓取', 'error')
        return
      }
      const base = await latestDimension(filename)
      const content = mergeWechatBlock(base.content, buildWechatBlock(a))
      const saved = await savePersonaFile(persona, filename, content, base.revision)
      acceptBase({ filename, content, revision: saved.revision }, true)
      showToast(`已更新公众号数据（粉丝 ${a.followers ?? '暂无数据'}，发表记录 ${a.posts ?? '暂无数据'}）`)
    } catch (error) {
      showToast(error instanceof Error ? `公众号数据未确认保存，${error.message}` : '请核对公众号登录状态', 'error')
    } finally {
      setFetchingWx(false)
    }
  }

  const handleDelete = async () => {
    if (!window.confirm(`确定删除画像「${persona}」吗？\n此操作不可恢复，将删除该画像的所有资料。`)) return
    setDeleteError('')
    setDeleting(true)
    try {
      await deletePersona(persona, files)
      onDeleted(persona)
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) onDeleted(persona, true)
      else setDeleteError(e instanceof Error ? `删除失败：${e.message}` : '删除失败')
    } finally {
      setDeleting(false)
    }
  }

  const toggleEditing = () => {
    if (editing && hasUnsavedDrafts) {
      if (!window.confirm('还有未保存的修改。放弃修改并结束编辑吗？')) return
      setDrafts(Object.fromEntries(files.map(file => [file.filename, file.content])))
      setConflicts({})
    }
    setEditing(!editing)
  }


  return (
    <div className="profile-page">
      <ProfileSections packages={packages} onChange={(open) => {
        // Preserve unsaved profile edits in place. Otherwise keep the account editor
        // above the active conversation so changing its persona cannot unmount it.
        if (open && !hasUnsavedDrafts && !savingFile && !fetchingWx && !deleting) onOpenPackages()
        else setPackages(open)
      }} />
      <div hidden={packages}>
        <div className="profile-detail-nav">
          <button className="sm-btn" disabled={!!savingFile || fetchingWx || deleting} onClick={() => {
            if (hasUnsavedDrafts && !window.confirm('还有未保存的修改，确定返回画像列表吗？')) return
            onBack()
          }}>← 全部画像</button>
          {inUse ? <span className="badge badge-accent">当前对话使用中</span>
            : <button className="sm-btn" disabled={hasUnsavedDrafts || !!savingFile || fetchingWx} onClick={() => onUsePersona(persona)}>切换画像</button>}
        </div>
        <div className="profile-head">
          <div>
            <h1 className="page-title">{persona}</h1>
            <p className="page-subtitle">{hasUnsavedDrafts ? `${files.filter(dirty).length} 项修改尚未保存` : '本工作区共用画像，修改会影响使用它的对话。逐号规则请在账号包中编辑。'}</p>
          </div>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
            <button className="sm-btn" disabled={loading || !!error || editing || deleting || exporting}
              onClick={downloadProfile}>{exporting ? '正在生成画像清单…' : '下载画像清单'}</button>
            <button className={`sm-btn ${editing ? '' : 'sm-btn--primary'}`}
              disabled={loading || !current || !!savingFile || fetchingWx || deleting} onClick={toggleEditing}>
              {editing ? '完成编辑' : '编辑资料'}
            </button>

          </div>
        </div>

        {error && <div style={{ color: 'var(--red)', fontSize: 14, marginTop: 12 }}>{error}</div>}
        {deleteError && <div className="notice-error" role="alert">{deleteError}</div>}
        {workspace.accountId !== undefined && <EnhancementStatus
          key={JSON.stringify([persona, workspace.accountId, workspace.generation])} persona={persona} />}

        {loading ? (
          <div className="loading" role="status"><div className="spinner" />加载中…</div>
        ) : current && (
          <div className="profile-editor">
            <nav aria-label="画像维度">
              {files.map(file => <button key={file.filename} aria-pressed={current.filename === file.filename}
                onClick={() => setSelected(file.filename)}>
                {label(file.filename)}{dirty(file) && <span>未保存</span>}
              </button>)}
            </nav>
            <select className="sm-field" aria-label="画像维度" value={current.filename} onChange={e => setSelected(e.target.value)}>
              {files.map(file => <option key={file.filename} value={file.filename}>
                {label(file.filename)}{dirty(file) && ' · 未保存'}
              </option>)}
            </select>
            <section className="profile-dim">
              <h2 className="sm-section-title">{label(current.filename)}</h2>
              {editing ? <textarea key={current.filename} aria-label={label(current.filename)} className="sm-field"
                rows={12} value={drafts[current.filename] ?? ''}
                onChange={e => setDrafts(p => ({ ...p, [current.filename]: e.target.value }))} />
                : <div className="profile-content" dangerouslySetInnerHTML={{ __html: renderMarkdown(current.content || '_尚未填写_') }} />}
              {current.filename === 'platforms.md' && !editing && <div className="sm-actions">
                <button className="sm-btn" disabled={fetchingWx || deleting} onClick={() => handleFetchWechat(current.filename)}>
                  {fetchingWx ? '抓取中…' : '抓取公众号数据'}
                </button>
                <small>使用本机原平台会话中的公众号。结果写入这份共用画像，请先在账号中心核对登录主体。</small>
              </div>}
              {editing && conflict && <section className="notice-error" aria-label="画像修改冲突">
                <p>其他窗口或后台已更新本项。上方保留了你的输入，请对照下方最新版合并修改。</p>
                <textarea readOnly aria-label="最新保存内容" className="sm-field" rows={6} value={conflict.content} />
                <div className="sm-actions">
                  <button className="sm-btn" onClick={() => acceptBase(conflict, false)}>已核对，保留输入继续编辑</button>
                  <button className="sm-btn" onClick={() => {
                    if (window.confirm('放弃本项输入并使用最新保存内容？')) acceptBase(conflict, true)
                  }}>使用最新版</button>
                </div>
              </section>}
              {editing && !conflict && <div className="sm-action-bar">
                <button className="sm-btn sm-btn--ghost" disabled={!dirty(current) || !!savingFile}
                  onClick={() => setDrafts(previous => ({ ...previous, [current.filename]: current.content }))}>还原本项</button>
                <button className="sm-btn sm-btn--primary" disabled={!dirty(current) || !!savingFile}
                  onClick={() => handleSave(current)}>
                  {savingFile === current.filename ? '保存中…' : dirty(current) ? '保存本项' : '已保存'}
                </button>
              </div>}
            </section>
          </div>
        )}
        <details className="profile-remove">
          <summary>管理画像</summary>
          <button className="sm-btn" disabled={deleting || hasUnsavedDrafts || !!savingFile || fetchingWx}
            onClick={handleDelete}>{deleting ? '删除中…' : '删除画像'}</button>
        </details>
      </div>
      {toast && <div className={`toast ${toast.kind}`} role={toast.kind === 'error' ? 'alert' : 'status'}>
        <span className="toast-icon" aria-hidden="true">{toast.kind === 'ok' ? '✓' : '!'}</span>{toast.message}
      </div>}
    </div>
  )
}
