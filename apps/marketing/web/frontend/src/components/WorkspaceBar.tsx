import { useEffect, useState } from 'react'
import { homeModes, homePreferenceKey, homeMode, preferredHome, type HomeMode } from '../lib/workspaceHome'
import { IconBookmark, IconChat, IconCheck, IconEdit, IconLayout, IconChevron } from './icons'

const icons = { overview: IconCheck, content: IconEdit, agent: IconChat }

export function HomePreference() {
  const [selected, setSelected] = useState(preferredHome)
  const [notice, setNotice] = useState('')
  const [saved, setSaved] = useState(false)
  useEffect(() => {
    if (!saved) return
    const timer = window.setTimeout(() => setSaved(false), 2200)
    return () => window.clearTimeout(timer)
  }, [saved])
  useEffect(() => {
    const sync = (event: StorageEvent) => {
      if (event.key === homePreferenceKey || event.key === null) {
        setSelected(preferredHome())
        setNotice('')
        setSaved(false)
      }
    }
    const refresh = () => setSelected(preferredHome())
    window.addEventListener('storage', sync)
    window.addEventListener('sm:home-changed', refresh)
    return () => {
      window.removeEventListener('storage', sync)
      window.removeEventListener('sm:home-changed', refresh)
    }
  }, [])
  return <div className="home-preference">
    <label title="设置下次打开应用时的首页">
      {saved ? <IconCheck size={16} /> : <IconBookmark size={16} />}
      <span role="status">{saved ? '已设首页' : '默认首页'}</span>
      <select aria-label="默认首页" value={selected} onChange={(event) => {
        const mode = homeMode(event.target.value)
        try {
          localStorage.setItem(homePreferenceKey, mode.key)
          window.dispatchEvent(new Event('sm:home-changed'))
          setSaved(true)
          setNotice('')
        } catch {
          setSaved(false)
          setNotice('浏览器无法保存首页偏好')
        }
      }}>
        {homeModes.map(mode => <option key={mode.key} value={mode.key}>{mode.title}</option>)}
      </select>
    </label>
    {notice && <span role="alert">{notice}</span>}
  </div>
}

export function MobileHomePicker({ mode, current }: { mode: HomeMode; current?: string }) {
  return <label className="home-mobile-picker">
    <span>{mode === 'agent' && current ? current : homeMode(mode).title}</span>
    <IconChevron size={15} />
    <select aria-label="工作台视图" value={mode}
      onChange={(event) => { window.location.hash = homeMode(event.target.value).href }}>
      {homeModes.map(view => <option key={view.key} value={view.key}>{view.title}</option>)}
    </select>
  </label>
}

interface Props {
  mode: HomeMode
  onConfigure?: () => void
  focused: boolean
  onFocusChange: (value: boolean) => void
  context: string
}

export default function WorkspaceBar({ mode, focused, onFocusChange, context, onConfigure }: Props) {
  return <header className="home-toolbar" data-focused={focused}>
    <h1 className="home-title">工作台</h1>
    {focused ? <span className="home-context">{context}</span> : <nav aria-label="工作台视图">
      {homeModes.map((view) => {
        const Icon = icons[view.key]
        return <a key={view.key} href={view.href} aria-current={view.key === mode ? 'page' : undefined}>
          <Icon size={16} />{view.title}
        </a>
      })}
    </nav>}
    <div className="home-tools">
      {onConfigure && <button className="sm-btn sm-btn--ghost home-configure" onClick={onConfigure}>配置对话服务</button>}
      {mode === 'agent' && <button type="button" className="sm-btn sm-btn--ghost"
        aria-pressed={focused} onClick={() => onFocusChange(!focused)}>
        <IconLayout size={16} />{focused ? '退出专注' : '专注对话'}
      </button>}
      {!focused && <HomePreference />}
    </div>
  </header>
}
