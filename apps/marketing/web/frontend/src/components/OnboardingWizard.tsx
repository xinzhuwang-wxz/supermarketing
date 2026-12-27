// Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
import { useState, useEffect, useRef } from 'react'
import { cycleDialogFocus } from '../lib/navigationFocus'
import './OnboardingWizard.css'
import { buildProfile, profileBuildStatus } from '../lib/api'

const PLATFORMS = ['小红书', '抖音', 'B站', '视频号', '公众号', '微博', '知乎', '今日头条']
const TONES = ['专业严谨', '轻松幽默', '亲切日常', '犀利吐槽', '治愈温暖', '干货实用']

interface OnboardingWizardProps {
  onClose: () => void
  onCreated: (name: string) => void
  returnToList: boolean
}

interface FormState {
  name: string
  platforms: string[]
  accountStage: string
  links: Record<string, string>
  direction: string
  reason: string
  goal: string
  formats: string
  likes: string
  tone: string
  avoid: string
}

const EMPTY: FormState = {
  name: '',
  platforms: [],
  accountStage: '全新起号',
  links: {},
  direction: '',
  reason: '',
  goal: '',
  formats: '',
  likes: '',
  tone: '',
  avoid: '',
}

const STEPS = ['基础信息', '社媒链接', '运营意图', '偏好与红线']

export default function OnboardingWizard({ onClose, onCreated, returnToList }: OnboardingWizardProps) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const node = dialog.current!
    const trigger = document.activeElement
    node.showModal()
    return () => {
      node.close()
      if (trigger instanceof HTMLElement && trigger.isConnected) trigger.focus({ preventScroll: true })
    }
  }, [])
  const [step, setStep] = useState(0)
  const [form, setForm] = useState<FormState>(EMPTY)
  const [submitting, setSubmitting] = useState(false)
  const [phase, setPhase] = useState<'form' | 'enhancing'>('form')
  const [error, setError] = useState('')

  useEffect(() => {
    if (!submitting) {
      const node = dialog.current
      node?.querySelector<HTMLElement>('input, textarea, .sm-btn--primary')?.focus({ preventScroll: true })
      node?.scrollTo(0, 0)
    }
  }, [step, submitting, phase])
  const set = <K extends keyof FormState>(k: K, v: FormState[K]) => setForm(f => ({ ...f, [k]: v }))

  const togglePlatform = (p: string) =>
    setForm(f => ({
      ...f,
      platforms: f.platforms.includes(p) ? f.platforms.filter(x => x !== p) : [...f.platforms, p],
    }))

  const canNext =
    (step === 0 && form.name.trim() !== '') || (step === 2 && form.direction.trim() !== '') || step === 1 || step === 3

  const submit = async () => {
    setSubmitting(true)
    setError('')
    try {
      // 后端异步：立即返回（基线已写、画像可用），不再长阻塞被代理超时掐断
      const links = Object.fromEntries(
        Object.entries(form.links).filter(
          ([platform, url]) => (platform === '公开参考资料' || form.platforms.includes(platform)) && url.trim(),
        ),
      )
      const res = await buildProfile(form.name.trim(), { ...form, links })
      if (res.created) {
        setSubmitting(false)
        if (res.status === 'done') onCreated(res.name)
        else setPhase('enhancing')
      } else {
        setError('画像创建失败，请重试')
        setSubmitting(false)
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : '创建失败')
      setSubmitting(false)
    }
  }

  // 增强阶段：轮询后台 AI 增强进度；完成/失败即进入画像（基线已可用）
  useEffect(() => {
    if (phase !== 'enhancing') return
    let alive = true
    let timer: ReturnType<typeof setTimeout>
    const name = form.name.trim()
    const tick = async () => {
      try {
        const st = await profileBuildStatus(name)
        if (!alive) return
        if (st.state === 'done' || st.state === 'failed' || st.state === 'unknown') {
          onCreated(name)
          return
        }
      } catch {
        /* 轮询失败忽略，继续 */
      }
      if (alive) timer = setTimeout(tick, 5000)
    }
    timer = setTimeout(tick, 4000)
    return () => {
      alive = false
      clearTimeout(timer)
    }
  }, [phase, form.name, onCreated])

  const box: React.CSSProperties = {
    width: '100%',
    padding: '10px 12px',
    marginTop: 6,
    borderRadius: 'var(--radius)',
    border: '1px solid var(--border)',
    background: 'var(--bg-elev)',
    color: 'var(--text)',
    fontSize: 16,
    fontFamily: 'inherit',
  }
  const label: React.CSSProperties = { display: 'block', marginTop: 16, fontSize: 13, color: 'var(--text-secondary)' }

  const chip = (active: boolean): React.CSSProperties => ({
    padding: '6px 13px',
    borderRadius: 'var(--radius)',
    fontSize: 13,
    cursor: 'pointer',
    border: '1px solid var(--border)',
    background: active ? 'var(--accent-soft)' : 'var(--bg-elev)',
    color: active ? 'var(--accent-end)' : 'var(--text)',
  })

  return (
    <dialog className="modal profile-wizard" ref={dialog} aria-label="新建创作画像" onKeyDown={cycleDialogFocus}
      onCancel={(e) => { e.preventDefault(); if (!submitting) onClose() }}>
      <div>
        {/* 头部 + 进度 */}
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <h2 style={{ margin: 0, fontSize: 20 }}>新建创作画像</h2>
          <button
            aria-label="关闭画像配置"
            onClick={onClose}
            disabled={submitting}
            style={{
              background: 'none',
              border: 'none',
              color: 'var(--text-secondary)',
              fontSize: 22,
              cursor: 'pointer',
            }}
          >
            ×
          </button>
        </div>
        <div style={{ display: 'flex', gap: 6, margin: '16px 0 4px' }}>
          {STEPS.map((s, i) => (
            <div key={s} style={{ flex: 1 }}>
              <div
                style={{ height: 4, borderRadius: 2, background: i <= step ? 'var(--accent-start)' : 'var(--border)' }}
              />
              <div style={{ fontSize: 13, color: i === step ? 'var(--text)' : 'var(--text-secondary)', marginTop: 4 }}>
                {s}
              </div>
            </div>
          ))}
        </div>

        {submitting ? (
          <div style={{ padding: '48px 0', textAlign: 'center', color: 'var(--text-secondary)' }}>
            <div className="spinner" style={{ margin: '0 auto 16px' }} />
            正在保存画像…
          </div>
        ) : phase === 'enhancing' ? (
          <div style={{ padding: '40px 0', textAlign: 'center', color: 'var(--text-secondary)' }}>
            <div className="spinner" style={{ margin: '0 auto 16px' }} />
            <div style={{ color: 'var(--text)', fontSize: 15, marginBottom: 6 }}>画像已创建，AI 正在补充资料…</div>
            <span style={{ fontSize: 12 }}>
              正在尝试抓取社媒链接并完善各维度，可能需要 1-2 分钟。
              <br />
              {returnToList ? '可以先返回画像列表，增强会在后台继续。' : '也可以现在就进去用，增强会在后台继续。'}
            </span>
            <div style={{ marginTop: 20 }}>
              <button className="sm-btn sm-btn--primary" onClick={() => onCreated(form.name.trim())}>
                {returnToList ? '返回画像列表' : '先进去用'}
              </button>
            </div>
          </div>
        ) : (
          <div style={{ minHeight: 240 }}>
            {step === 0 && (
              <>
                <label style={label} htmlFor="profile-name">
                  画像名称（必填）
                </label>
                <input
                  id="profile-name"
                  style={box}
                  value={form.name}
                  placeholder="如：科技数码达人"
                  onChange={e => set('name', e.target.value)}
                />
                <label style={label}>运营平台（可多选）</label>
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, marginTop: 6 }}>
                  {PLATFORMS.map(p => (
                    <button
                      key={p}
                      aria-pressed={form.platforms.includes(p)}
                      onClick={() => togglePlatform(p)}
                      style={chip(form.platforms.includes(p))}
                    >
                      {p}
                    </button>
                  ))}
                </div>
                <label style={label}>起号状态</label>
                <div style={{ display: 'flex', gap: 8, marginTop: 6 }}>
                  {['全新起号', '已有账号'].map(s => (
                    <button
                      key={s}
                      aria-pressed={form.accountStage === s}
                      onClick={() => set('accountStage', s)}
                      style={chip(form.accountStage === s)}
                    >
                      {s}
                    </button>
                  ))}
                </div>
              </>
            )}

            {step === 1 && (
              <>
                <p style={{ fontSize: 13, color: 'var(--text-secondary)', marginTop: 12 }}>
                  填写公开主页后，AI 可尝试从已发布内容中提取风格。留空即可按表单创建。
                </p>
                {form.platforms.length === 0 && (
                  <p style={{ fontSize: 13, color: 'var(--text-secondary)' }}>尚未选择运营平台，可跳过此步。</p>
                )}
                {form.platforms.map(p => (
                  <div key={p}>
                    <label style={label} htmlFor={`profile-link-${p}`}>
                      {p} 主页链接
                    </label>
                    <input
                      id={`profile-link-${p}`}
                      style={box}
                      value={form.links[p] || ''}
                      placeholder={'https://…'}
                      onChange={e => set('links', { ...form.links, [p]: e.target.value })}
                    />
                  </div>
                ))}
                <label style={label} htmlFor="profile-public-reference">
                  可复用的公开参考主页（可选）
                </label>
                <input
                  id="profile-public-reference"
                  style={box}
                  type="url"
                  placeholder="公开资料链接"
                  value={form.links['公开参考资料'] || ''}
                  onChange={e => set('links', { ...form.links, 公开参考资料: e.target.value })}
                />
              </>
            )}

            {step === 2 && (
              <>
                <label style={label} htmlFor="profile-direction">
                  内容方向（必填）
                </label>
                <input
                  id="profile-direction"
                  style={box}
                  value={form.direction}
                  placeholder="如：平价护肤测评"
                  onChange={e => set('direction', e.target.value)}
                />
                <label style={label} htmlFor="profile-reason">
                  为什么做这个 / 你的优势·独特经历
                </label>
                <textarea
                  id="profile-reason"
                  style={{ ...box, minHeight: 60, resize: 'vertical' }}
                  value={form.reason}
                  onChange={e => set('reason', e.target.value)}
                />
                <label style={label} htmlFor="profile-goal">
                  运营目标
                </label>
                <input
                  id="profile-goal"
                  style={box}
                  value={form.goal}
                  placeholder="涨粉 / 变现 / 个人品牌 / 引流私域"
                  onChange={e => set('goal', e.target.value)}
                />
                <label style={label} htmlFor="profile-formats">
                  想产出的形式
                </label>
                <input
                  id="profile-formats"
                  style={box}
                  value={form.formats}
                  placeholder="图文 / 短视频 / 中长视频 / 长文"
                  onChange={e => set('formats', e.target.value)}
                />
              </>
            )}

            {step === 3 && (
              <>
                <label style={label} htmlFor="profile-likes">
                  喜欢看的内容 / 对标账号
                </label>
                <textarea
                  id="profile-likes"
                  style={{ ...box, minHeight: 60, resize: 'vertical' }}
                  value={form.likes}
                  onChange={e => set('likes', e.target.value)}
                />
                <label style={label}>期望调性</label>
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, marginTop: 6 }}>
                  {TONES.map(t => (
                    <button
                      key={t}
                      aria-pressed={form.tone === t}
                      onClick={() => set('tone', form.tone === t ? '' : t)}
                      style={chip(form.tone === t)}
                    >
                      {t}
                    </button>
                  ))}
                </div>
                <label style={label} htmlFor="profile-avoid">
                  不做的内容 / 合规红线
                </label>
                <textarea
                  id="profile-avoid"
                  style={{ ...box, minHeight: 60, resize: 'vertical' }}
                  value={form.avoid}
                  placeholder="如：不接医疗功效、不做虚假宣传"
                  onChange={e => set('avoid', e.target.value)}
                />
              </>
            )}

            {error && <div role="alert" style={{ color: 'var(--red)', fontSize: 13, marginTop: 12 }}>{error}</div>}
          </div>
        )}

        {/* 底部按钮 */}
        {phase === 'form' && !submitting && (
          <div style={{ display: 'flex', justifyContent: 'space-between', marginTop: 20 }}>
            <button className="sm-btn" onClick={() => (step === 0 ? onClose() : setStep(step - 1))}>
              {step === 0 ? '取消' : '上一步'}
            </button>
            {step < STEPS.length - 1 ? (
              <button className="sm-btn sm-btn--primary" onClick={() => canNext && setStep(step + 1)} disabled={!canNext}>
                下一步
              </button>
            ) : (
              <button
                className="sm-btn sm-btn--primary"
                onClick={submit}
                disabled={!form.name.trim() || !form.direction.trim()}
              >
                生成画像
              </button>
            )}
          </div>
        )}
      </div>
    </dialog>
  )
}
