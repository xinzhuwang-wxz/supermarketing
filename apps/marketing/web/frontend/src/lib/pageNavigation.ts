import type { ComponentType } from 'react'

type MenuEntry = {
  label: string
  icon: keyof typeof import('../components/icons')
  group: string
  aliases?: string
  quick?: number
  quickLabel?: string
}
type PageDefinition = MenuEntry & {
  section: 'sidebar' | 'workbench' | 'extension'
  // A workspace view is bound to a confirmed account generation. Managed views
  // own their account selectors and recheck access through their business APIs.
  scope: 'workspace' | 'managed'
  view: 'shell' | (() => Promise<{ default: ComponentType }>)
  remount?: boolean
  modelSetup?: boolean
  repeat?: boolean
}

/** A standalone page needs just one entry. Only editors with App-owned props
 * use a shell adapter. Declaration order is also menu order within each group. */
export const definitions = {
  dashboard: { label: '工作台', icon: 'IconDashboard', group: '日常工作', section: 'sidebar',
    scope: 'managed', view: 'shell' },
  tasks: { label: '任务收件箱', icon: 'IconCheck', group: '日常工作', section: 'extension',
    aliases: '待办 任务与回执', quick: 1, scope: 'managed', remount: true, view: () => import('../components/OperationsInbox') },
  calendar: { label: '内容日历', icon: 'IconCalendar', group: '日常工作', section: 'workbench',
    scope: 'managed', remount: true, view: 'shell' },
  chat: { label: '对话', icon: 'IconChat', group: '日常工作', section: 'sidebar',
    scope: 'workspace', modelSetup: true, view: 'shell' },
  ideas: { label: '选题库', icon: 'IconIdea', group: '内容与发布', section: 'workbench',
    aliases: '选题与活动 活动与信号 经营信号 选题线索 活动简报 内容策略与周计划 候选匹配',
    quick: 3, quickLabel: '选题与活动', scope: 'managed', view: 'shell' },
  publish: { label: '发布中心', icon: 'IconPublish', group: '内容与发布', section: 'workbench',
    aliases: '手动发布 人工审核发布', scope: 'managed', remount: true, view: 'shell' },
  outputs: { label: '内容库', icon: 'IconOutputs', group: '内容与发布', section: 'sidebar',
    aliases: '素材库', quick: 4, scope: 'workspace', repeat: true, view: 'shell' },
  trends: { label: '热点雷达', icon: 'IconFire', group: '内容与发布', section: 'workbench',
    scope: 'workspace', view: 'shell' },
  breakdown: { label: '爆款拆解', icon: 'IconContentGap', group: '内容与发布', section: 'workbench',
    scope: 'workspace', view: 'shell' },
  leadRadar: { label: '潜在客户雷达', icon: 'IconCompass', group: '内容与发布', section: 'workbench',
    scope: 'workspace', view: 'shell' },
  accounts: { label: '账号', icon: 'IconAccounts', group: '运营管理', section: 'sidebar',
    aliases: '经营账号', scope: 'managed', view: 'shell' },
  profile: { label: '画像', icon: 'IconProfile', group: '运营管理', section: 'sidebar',
    scope: 'managed', view: 'shell' },
  skills: { label: '技能中心', icon: 'IconSkills', group: '运营管理', section: 'sidebar',
    aliases: '工作规则', scope: 'workspace', modelSetup: true, view: 'shell' },
  flows: { label: '工作流', icon: 'IconLayers', group: '运营管理', section: 'extension',
    scope: 'managed', remount: true, view: () => import('../components/SkillsFlowPage') },
  improvements: { label: '方法改进', icon: 'IconChart', group: '运营管理', section: 'extension',
    scope: 'managed', remount: true, view: () => import('../components/ImprovementLab') },
} as const satisfies Record<string, PageDefinition>

export type Page = keyof typeof definitions
export type ShellPage = { [K in Page]: typeof definitions[K]['view'] extends 'shell' ? K : never }[Page]
export function pageDefinition(page: Page): PageDefinition {
  return definitions[page]
}

// This is a second entry to the publishing editor, never an independent page.
export const studio = {
  page: 'manuscripts', label: '稿件工作室', icon: 'IconEdit', group: definitions.publish.group,
  aliases: '创作与稿件 审稿 草稿', quick: 2,
} as const satisfies MenuEntry & { page: string }

export const pages = (Object.keys(definitions) as Page[]).map(page => ({ page, ...pageDefinition(page) }))
export const sidebarPages = pages.filter(item => item.section === 'sidebar')
export const workbenchPages = pages.filter(item => item.section === 'workbench')
export const extensionPages = pages.filter(item => item.section === 'extension')

type TaskDestination = {
  page: 'ideas' | 'outputs' | 'improvements'
  campaign?: string
  signal?: string
  work?: string
  run?: string
  version?: string
  publication?: string
  shot?: string
  focus?: 'delivery'
}

/** Resolve exact object IDs. A link never selects an operating account. */
export function taskDestination(hash: string): TaskDestination | undefined {
  const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/
  if (hash.startsWith('#/outputs?shot=')) {
    const shot = hash.slice('#/outputs?shot='.length)
    return uuid.test(shot) ? { page: 'outputs', shot } : undefined
  }
  const delivery = hash.endsWith('?focus=delivery')
  const path = delivery ? hash.slice(0, -'?focus=delivery'.length) : hash
  const [prefix, page, kind, ...parts] = path.split('/')
  if (delivery && (page !== 'ideas' || kind !== 'campaign' || parts.length !== 3)) return
  if (prefix !== '#' || parts.length < 1 || parts.length > 3 || !parts.every(id => uuid.test(id))) return
  const [id, work, child] = parts
  if (page === 'ideas' && kind === 'signal') return { page, signal: id, work, run: child }
  if (page === 'ideas' && kind === 'compose' && work && child) return { page, campaign: id, work, run: child }
  if (page === 'ideas' && kind === 'campaign') {
    return delivery ? { page, campaign: id, work, version: child, focus:'delivery' } : { page, campaign: id, work, version: child }
  }
  if (page === 'improvements' && kind === 'publication' && !work) return { page, publication: id }
}

export function librarySection(hash:string) {
  switch(hash){
    case '#/outputs?section=booking': return 'booking'
    case '#/outputs?section=capture': return 'capture'
    case '#/outputs?section=rights': return 'rights'
  }
}

export function pageFromHash(hash: string) {
  if(librarySection(hash))return 'outputs'
  const target = taskDestination(hash)
  if (target) return target.page
  return pages.find(({ page }) => hash === '#/' + page || hash === '#/' + page + '/')?.page
}

let position = 0
let restoring = ''

/** Give the active editor a chance to cancel navigation before the shell unmounts it. */
export function canLeave(hash: string) {
  return window.dispatchEvent(new CustomEvent('sm:before-page-change', { cancelable: true, detail: { hash } }))
}

/** pushState doesn't dispatch hashchange. Its caller owns the corresponding React update. */
export function pushPage(page: Page, hash = '#/' + page) {
  if (window.location.hash === hash || !window.location.hash && hash === '#/dashboard') return true
  if (!canLeave(hash)) return false
  const url = window.location.pathname + window.location.search + hash
  window.history.pushState({ smPosition: ++position }, '', url)
  return true
}

/** Restore a canceled history traversal without replacing its previous URL. */
export function listenForVisits(visit: (hash: string, previousHash?: string) => void) {
  const history = window.history
  const mark = () => history.replaceState({ ...history.state, smPosition: position }, '')
  position = history.state?.smPosition ?? 0
  mark()
  const handle = (event: HashChangeEvent) => {
    if (event.newURL === restoring) { restoring = ''; return }
    const hash = new URL(event.newURL).hash
    const next = history.state?.smPosition
    if (!canLeave(hash)) {
      const distance = next === undefined ? -1 : position - next
      if (distance) {
        restoring = event.oldURL
        history.go(distance)
      } else history.replaceState(history.state, '', event.oldURL)
      return
    }
    position = next ?? position + 1
    if (next === undefined) mark()
    visit(hash, new URL(event.oldURL).hash)
  }
  window.addEventListener('hashchange', handle)
  return () => window.removeEventListener('hashchange', handle)
}
