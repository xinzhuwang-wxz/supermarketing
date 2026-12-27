import { useState, type ReactNode } from 'react'
import type { usePreviewTarget } from '../lib/usePreviewTarget'
import { IconCheck, IconChevron, IconFile, IconImage, IconPlus } from './icons'

type Target = { key: string; label: string; bodyLimit: number; titleLimit?: number; hint: string }

export function EditorHeading({ manual, restored }: { manual?: boolean; restored?: boolean }) {
  return <div className="pc-heading">
    <div>
      <h1 className="page-title">{manual ? '人工发布 · 临时稿' : '自动发布'}</h1>
      <p>{restored ? '已载入日历草稿，请重新核对各平台版本。' :
        manual ? '先写母版，再按平台调整。审核后由你发布。' :
          '先选平台，再核对账号与稿件。提交前会再次确认。'}</p>
    </div>
    <a className="btn btn-sm" href="#/manuscripts"><IconFile size={15} />从工作室选稿</a>
  </div>
}

export function TargetPicker({ options, selected, toggle }: {
  options: Target[]
  selected: string[]
  toggle: (key: string) => void
}) {
  const [expanded, setExpanded] = useState(false)
  const show = expanded || !selected.length
  return <section className="pc-targets" aria-label="目标平台">
    <div className="pc-line"><h2>目标平台</h2>
      <small>已选 {selected.length} 个</small>
      {!!selected.length && <button className="pc-link" aria-expanded={show} onClick={() => setExpanded(!show)}>
        {!show && <IconPlus size={14} />}{show ? '完成选择' : '调整平台'}
      </button>}
    </div>
    <div className="pc-options">{options.filter(p => show || selected.includes(p.key)).map((p) => {
      const chosen = selected.includes(p.key)
      return <button key={p.key} aria-pressed={chosen} className={chosen ? 'chip active' : 'chip'}
        onClick={() => { if (!show && chosen) setExpanded(true); toggle(p.key) }}>{chosen && <IconCheck size={14} />}{p.label}</button>
    })}</div>
  </section>
}

function jump(id: string) {
  const target = document.getElementById(id)
  target?.focus({ preventScroll: true })
  target?.scrollIntoView({ block: 'start', inline: 'nearest' })
}

export function PreviewJump({ automatic = false }: { automatic?: boolean }) {
  return <button type="button" className="btn btn-primary pc-jump" onClick={() => jump('pc-versions')}>
    {automatic ? '核对提交目标' : '预览并审核'}<IconChevron size={14} />
  </button>
}

export function PreviewHeading({ view, state, children }: {
  view: ReturnType<typeof usePreviewTarget>
  state?: (key: string) => string
  children: ReactNode
}) {
  return <div className="pc-version-nav">
    <div className="pc-line">
      <h2>平台版本</h2><small>{children}</small>
      <button type="button" className="pc-link pc-jump" onClick={() => jump('pc-composer')}>返回母版</button>
    </div>
    <div role="group" aria-label="切换平台预览" className="pc-tabs">
      {view.targets.map(p => <button type="button" key={p.key} aria-pressed={view.active?.key === p.key}
        onClick={() => view.choose(p.key)}>
        {p.label}{state?.(p.key) && <span>{state(p.key)}</span>}
      </button>)}
    </div>
  </div>
}

export function EmptyPreview({ platform, limit }: { platform: string; limit: number }) {
  return <div className="pc-empty">
    <span><IconImage size={24} /></span>
    <strong>{platform}预览</strong>
    <p>输入母版后可单独修改，正文参考上限 {limit} 字。</p>
  </div>
}
