/** Remember a destination only. Account, document, session and query data stay in their owners. */
export const homeModes = [
  { key: 'overview', title: '任务总览', href: '#/dashboard' },
  { key: 'content', title: '内容创作', href: '#/dashboard/content' },
  { key: 'agent', title: 'Agent 对话', href: '#/chat' },
] as const
export type HomeMode = typeof homeModes[number]['key']
export const homePreferenceKey = 'sm_home_mode'

export function homeMode(value?: string | null) {
  return homeModes.find(mode => mode.key === value) ?? homeModes[0]
}

export function preferredHome(): HomeMode {
  try { return homeMode(localStorage.getItem(homePreferenceKey)).key } catch { return 'overview' }
}

export function openingHash(hash: string, preferred: HomeMode) {
  return hash || (preferred === 'overview' ? '' : homeMode(preferred).href)
}

export function sameAccount<T extends { accountId?: string }>(row: T, accountId?: string) {
  return accountId !== undefined && (row.accountId || '') === accountId
}
