// Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
import { useState } from 'react'
import WorkspaceSearch from './WorkspaceSearch'
import AttentionBadge from './AttentionBadge'
import { sectionsFor, type Destination } from './workspaceNavigation'
import { entries } from '../lib/navigationPlugins'
import { IconChevron } from './icons'

interface SubNavProps {
  current: Destination
  onNavigate: (page: Destination) => void
  query: string
  iconOnly: boolean
  accountId?: string
  generation?: number
  closeSearch: () => void
}

export default function SubNav({ current, onNavigate, query, iconOnly, accountId, generation, closeSearch }: SubNavProps) {
  const [folded, setFolded] = useState<Record<string, boolean>>({})
  const match = query.trim().toLowerCase()
  const results = sectionsFor(entries, match)
  const sections = results.map(({ title, items }) => {
    const collapsed = !iconOnly && !match && folded[title] === true
    return <section className="sidebar-group" key={match ? items[0].page : title} aria-label={title}>
      {!iconOnly && <h2>{match ? title :
        <button type="button" className="nav-group-toggle" aria-expanded={!collapsed}
          onClick={() => setFolded(state => ({ ...state, [title]: !collapsed }))}>
          {title}<IconChevron size={13} />
        </button>}
      </h2>}
      {items.filter(item => !collapsed || item.page === current).map(({ page, label, Icon }) => {
        const entry = <button key={page} type="button" data-page-destination={page} className={`nav-item ${current === page ? 'active' : ''}`}
          aria-label={label} aria-current={current === page ? 'page' : undefined} onClick={() => onNavigate(page)}>
          <span className="nav-icon" aria-hidden="true"><Icon size={18} /></span>
          <span className="nav-label">{label}</span>
        </button>
        if (page !== 'tasks' || iconOnly || match || accountId === undefined || accountId && generation === undefined) return entry
        return <div className="nav-inbox" key={page}>
          {entry}
          <AttentionBadge key={JSON.stringify([accountId,generation])} accountId={accountId} generation={generation} close={closeSearch}/>
        </div>
      })}
    </section>
  })
  return <nav className="sidebar-nav" aria-label="主菜单">
    {match && results.length > 0 && <p role="status">找到 {results.reduce((n, group) => n + group.items.length, 0)} 个页面</p>}
    {sections}
    {!sections.length && accountId===undefined && <p role="status">没有匹配的页面，请换个关键词</p>}
    {match && accountId!==undefined && (!accountId || generation!==undefined) && <WorkspaceSearch
      key={JSON.stringify([accountId,generation,query.trim()])} accountId={accountId}
      generation={generation??null} query={query.trim()} close={closeSearch}/>}
    {match && '设置 模型配置 服务配置'.includes(match) && <a className="nav-item" href="#/settings" onClick={closeSearch}>设置</a>}
  </nav>
}
